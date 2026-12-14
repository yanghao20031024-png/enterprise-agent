"""电商三件套工具测试：订单 / 物流 / 库存，全部离线 mock。

覆盖：
1. 注册表共 7 个只读工具，电商工具描述写清使用边界；
2. 三个 handler 返回成功且证据格式与现有工具一致；
3. mock 异常埋点与跨工具关联（订单没发货 → 库存为 0）；
4. Function Calling 工具清单自动包含新工具；
5. ToolPolicy 白名单放行新工具且 facts 提取正确。
"""

from agent.llm_gateway import build_decide_tools
from agent.tool_policy import ALLOWED_TOOLS, ToolPolicy
from core.executor import ToolExecutor
from tools.inventory_tool import query_inventory
from tools.logistics_tool import query_logistics
from tools.order_tool import query_orders
from tools.registry import build_default_registry

ECOMMERCE_TOOLS = {"query_orders", "query_logistics", "query_inventory"}


def test_registry_has_seven_readonly_tools():
    registry = build_default_registry()
    specs = {spec.name: spec for spec in registry.list_tools()}

    assert len(specs) == 7
    assert ECOMMERCE_TOOLS <= set(specs)
    for name in ECOMMERCE_TOOLS:
        spec = specs[name]
        assert spec.risk_level == "read"
        assert spec.required_args == ("question",)
        assert spec.description


def test_handlers_return_standard_evidence_format():
    for handler, question in (
        (query_orders, "订单为什么还没发货"),
        (query_logistics, "包裹到哪了，为什么一直不动"),
        (query_inventory, "这个商品还有库存吗"),
    ):
        result = handler(question)
        assert result["success"] is True
        assert result["source"]
        assert result["summary"]
        assert result["records"]
        assert result["error"] is None


def test_handlers_reject_empty_question():
    for handler in (query_orders, query_logistics, query_inventory):
        result = handler("  ")
        assert result["success"] is False
        assert result["records"] == []
        assert result["error"]


def test_mock_anomalies_are_planted():
    orders = {r["order_id"]: r for r in query_orders("查订单")["records"]}
    # 已付款多日未发货 + 退款超时
    assert orders["ORD-20261210-001"]["status"] == "待发货"
    assert orders["ORD-20261210-001"]["waiting_days"] >= 2
    assert orders["ORD-20261205-002"]["status"] == "退款中"
    assert orders["ORD-20261205-002"]["waiting_days"] >= 7

    logistics = query_logistics("查物流")["records"]
    assert any(
        r["days_without_update"] >= 3 for r in logistics
    ), "应有包裹多日无更新"
    assert any(r["status"] == "派送异常" for r in logistics)

    inventory = query_inventory("查库存")["records"]
    assert any(
        r["stock_quantity"] == 0 and r["pending_order_count"] > 0
        for r in inventory
    ), "应有库存为 0 但仍有待发货订单"
    assert any(0 < r["stock_quantity"] < 5 for r in inventory), "应有低库存预警"


def test_diagnosis_chain_links_order_to_inventory():
    """订单没发货 → 同 SKU 库存为 0，数据可串成完整诊断链。"""
    orders = query_orders("订单为什么没发货")["records"]
    stuck = next(r for r in orders if r["order_id"] == "ORD-20261210-001")
    assert stuck["status"] == "待发货"
    assert stuck["waybill_no"] is None

    inventory = {
        r["sku"]: r for r in query_inventory("查库存")["records"]
    }
    assert inventory[stuck["sku"]]["stock_quantity"] == 0
    assert inventory[stuck["sku"]]["pending_order_count"] > 0

    # 已发货订单的运单能在物流工具里查到同一订单
    shipped = next(r for r in orders if r["status"] == "已发货")
    logistics = {
        r["waybill_no"]: r for r in query_logistics("查物流")["records"]
    }
    assert logistics[shipped["waybill_no"]]["order_id"] == shipped["order_id"]


def test_function_calling_tool_list_includes_ecommerce_tools():
    registry = build_default_registry()
    allowed = [
        {
            "name": spec.name,
            "description": spec.description,
            "required_args": list(spec.required_args),
        }
        for spec in registry.list_tools()
    ]
    tools = build_decide_tools(allowed)
    names = {tool["function"]["name"] for tool in tools}

    assert ECOMMERCE_TOOLS <= names
    # 7 个只读工具 + submit_conclusion
    assert len(tools) == 8
    for tool in tools:
        if tool["function"]["name"] in ECOMMERCE_TOOLS:
            params = tool["function"]["parameters"]
            assert params["required"] == ["question", "reason"]


def test_tool_policy_allows_ecommerce_tools_with_facts():
    assert ECOMMERCE_TOOLS <= set(ALLOWED_TOOLS)

    registry = build_default_registry()
    policy = ToolPolicy(registry, executor=ToolExecutor(registry))
    outcome = policy.execute_call(
        "query_orders", {"question": "订单为什么还没发货"}
    )
    assert outcome.record["success"] is True
    assert outcome.facts["stuck_pending_shipment_count"] >= 1
    assert "ORD-20261210-001" in outcome.facts["stuck_order_ids"]

    outcome = policy.execute_call(
        "query_inventory", {"question": "查库存"}
    )
    assert outcome.record["success"] is True
    assert "SKU-TEE-BLK-M" in outcome.facts["out_of_stock_skus"]
