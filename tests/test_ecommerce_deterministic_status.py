"""电商确定性事实参与后端判定的回归测试。

背景：测评脚手架第一天发现 _deterministic_status 只认同步故障，
电商工具查到的异常事实不参与判定，结论被误判证据不足。
这里锁住修复后的规则：
- 明确异常事实与问题对齐 → supported；
- 问不存在的订单 / 无关问题 → 仍 insufficient，不许凑证据；
- 已签收只支持该订单的正常结论。
"""

from agent.readonly_agent import _deterministic_status
from agent.tool_policy import _extract_facts


def _evidence(tool_name, facts):
    return [
        {
            "evidence_id": "E-0001",
            "kind": "metric",
            "source": tool_name,
            "summary": "mock",
            "success": True,
            "collected_at": "2026-12-16T00:00:00+00:00",
            "tool_name": tool_name,
            "facts": facts,
        }
    ]


def _tool_calls(tool_name):
    return [
        {
            "call_index": 1,
            "tool_name": tool_name,
            "arguments": {"question": "q"},
            "status": "success",
            "success": True,
            "result_known": True,
            "summary": "mock",
            "error": None,
            "executed_at": "2026-12-16T00:00:00+00:00",
        }
    ]


def _status(tool_name, facts, question):
    status, supporting, _ = _deterministic_status(
        evidence=_evidence(tool_name, facts),
        tool_calls=_tool_calls(tool_name),
        termination_reason="",
        question=question,
    )
    return status, supporting


ORDER_FACTS = {
    "stuck_pending_shipment_count": 1,
    "stuck_order_ids": ["ORD-20261210-001"],
    "refund_timeout_count": 1,
    "refund_timeout_order_ids": ["ORD-20261205-002"],
    "signed_order_ids": ["ORD-20261201-004"],
}

LOGISTICS_FACTS = {
    "stalled_waybill_count": 1,
    "stalled_waybill_nos": ["YT5006007008"],
    "delivery_failed_count": 1,
    "delivery_failed_waybill_nos": ["SF1002003004"],
}

INVENTORY_FACTS = {
    "out_of_stock_with_pending_count": 1,
    "out_of_stock_skus": ["SKU-TEE-BLK-M"],
    "low_stock_count": 1,
    "low_stock_skus": ["SKU-SHOE-WHT-42"],
}


def test_stuck_order_supported():
    status, supporting = _status(
        "query_orders",
        ORDER_FACTS,
        "订单 ORD-20261210-001 付了 4 天还没发货，是什么原因？",
    )
    assert status == "supported"
    assert supporting == ["E-0001"]


def test_refund_timeout_supported():
    status, _ = _status(
        "query_orders",
        ORDER_FACTS,
        "订单 ORD-20261205-002 退款 9 天了还没到账",
    )
    assert status == "supported"


def test_generic_refund_question_supported():
    # 没带订单号时，退款关键词 + 退款超时事实即可支持。
    status, _ = _status("query_orders", ORDER_FACTS, "退款为什么一直没到账？")
    assert status == "supported"


def test_signed_order_supported():
    status, _ = _status(
        "query_orders",
        ORDER_FACTS,
        "订单 ORD-20261201-004 现在是什么状态？",
    )
    assert status == "supported"


def test_nonexistent_order_still_insufficient():
    # 工具返回全量记录、异常事实存在，但问的订单不在其中：
    # 不许拿别人的异常凑证据。
    status, _ = _status(
        "query_orders",
        ORDER_FACTS,
        "订单 ORD-99999999-999 为什么还没发货？",
    )
    assert status == "insufficient"


def test_unrelated_question_not_supported_by_order_facts():
    status, _ = _status(
        "query_orders", ORDER_FACTS, "今天杭州天气怎么样？"
    )
    assert status == "insufficient"


def test_logistics_stalled_supported():
    status, _ = _status(
        "query_logistics",
        LOGISTICS_FACTS,
        "运单 YT5006007008 的包裹停了 4 天没更新",
    )
    assert status == "supported"


def test_delivery_failed_supported():
    status, _ = _status(
        "query_logistics",
        LOGISTICS_FACTS,
        "运单 SF1002003004 派送出问题了",
    )
    assert status == "supported"


def test_unknown_waybill_still_insufficient():
    status, _ = _status(
        "query_logistics",
        LOGISTICS_FACTS,
        "运单 XX1234567890 到哪了？",
    )
    assert status == "insufficient"


def test_low_stock_sku_supported():
    status, _ = _status(
        "query_inventory",
        INVENTORY_FACTS,
        "SKU-SHOE-WHT-42 库存还剩多少？",
    )
    assert status == "supported"


def test_out_of_stock_sku_supported():
    status, _ = _status(
        "query_inventory",
        INVENTORY_FACTS,
        "SKU-TEE-BLK-M 还有库存吗？",
    )
    assert status == "supported"


def test_normal_sku_not_supported():
    # 正常库存 SKU 不在异常名单里，不误判 supported。
    status, _ = _status(
        "query_inventory",
        INVENTORY_FACTS,
        "SKU-BAG-CANVAS 库存还剩多少？",
    )
    assert status == "insufficient"


def test_no_anomaly_facts_insufficient():
    status, _ = _status(
        "query_orders",
        {
            "stuck_pending_shipment_count": 0,
            "stuck_order_ids": [],
            "refund_timeout_count": 0,
            "refund_timeout_order_ids": [],
            "signed_order_ids": [],
        },
        "订单为什么还没发货？",
    )
    assert status == "insufficient"


def test_extract_facts_includes_ids_and_low_stock():
    order_facts = _extract_facts(
        "query_orders",
        {
            "records": [
                {
                    "order_id": "ORD-1",
                    "status": "退款中",
                    "waiting_days": 9,
                },
                {"order_id": "ORD-2", "status": "已签收", "waiting_days": 0},
            ]
        },
    )
    assert order_facts["refund_timeout_order_ids"] == ["ORD-1"]
    assert order_facts["signed_order_ids"] == ["ORD-2"]

    inventory_facts = _extract_facts(
        "query_inventory",
        {
            "records": [
                {
                    "sku": "SKU-LOW",
                    "stock_quantity": 3,
                    "pending_order_count": 1,
                },
                {
                    "sku": "SKU-OK",
                    "stock_quantity": 128,
                    "pending_order_count": 0,
                },
            ]
        },
    )
    assert inventory_facts["low_stock_count"] == 1
    assert inventory_facts["low_stock_skus"] == ["SKU-LOW"]
