"""LCJ 调查工具的显式注册入口（TASK-007）。

只有这里列出的工具会进入注册表，属于显式白名单：
新增工具必须在 build_default_registry() 中显式登记，不存在按名称
动态导入模块或执行任意函数的入口。

全部工具为 read 级：只读模拟数据，不写库、不调用外部 API。
现有 7 个：日志 / 直播数据 / 同步记录 / 知识库检索，
以及电商三件套订单 / 物流 / 库存。
"""

from collections.abc import Callable

from core.registry import ToolRegistry, ToolSpec
from tools.database_tool import query_live_data
from tools.inventory_tool import query_inventory
from tools.log_tool import query_logs
from tools.logistics_tool import query_logistics
from tools.order_tool import query_orders
from tools.rag_tool import query_knowledge
from tools.sync_tool import query_sync_records

# 工具名常量：调用方通过名称执行工具，避免散落的字符串字面量
QUERY_LOGS_TOOL = "query_logs"
QUERY_LIVE_DATA_TOOL = "query_live_data"
QUERY_SYNC_RECORDS_TOOL = "query_sync_records"
QUERY_KNOWLEDGE_TOOL = "query_knowledge"
QUERY_ORDERS_TOOL = "query_orders"
QUERY_LOGISTICS_TOOL = "query_logistics"
QUERY_INVENTORY_TOOL = "query_inventory"

ToolHandler = Callable[..., dict]


def build_default_registry(
    *,
    log_tool: ToolHandler | None = None,
    database_tool: ToolHandler | None = None,
    sync_tool: ToolHandler | None = None,
    knowledge_tool: ToolHandler | None = None,
    order_tool: ToolHandler | None = None,
    logistics_tool: ToolHandler | None = None,
    inventory_tool: ToolHandler | None = None,
) -> ToolRegistry:
    """构造带有全部只读工具的注册表。

    参数用于测试与后续扩展的依赖注入：
    传入自定义 handler 时，注册表使用注入实现，行为与旧版
    make_investigate_node(log_tool=..., database_tool=..., sync_tool=...)
    完全一致。
    """

    registry = ToolRegistry()

    registry.register(
        ToolSpec(
            name=QUERY_LOGS_TOOL,
            description="查询 calendar-service 模拟日志，定位跨天查询异常。",
            handler=log_tool or query_logs,
            risk_level="read",
            required_args=("question",),
        )
    )

    registry.register(
        ToolSpec(
            name=QUERY_LIVE_DATA_TOOL,
            description="查询 LCJ 模拟直播统计数据，检查时长是否为 0。",
            handler=database_tool or query_live_data,
            risk_level="read",
            required_args=("question",),
        )
    )

    registry.register(
        ToolSpec(
            name=QUERY_SYNC_RECORDS_TOOL,
            description="查询模拟数据同步任务记录，确认跨天汇总是否失败。",
            handler=sync_tool or query_sync_records,
            risk_level="read",
            required_args=("question",),
        )
    )

    registry.register(
        ToolSpec(
            name=QUERY_KNOWLEDGE_TOOL,
            description=(
                "在历史故障处理手册里检索同类问题的处理方案与验证方式。"
                "返回的是历史参考，不是当前环境的事实证据。"
            ),
            handler=knowledge_tool or query_knowledge,
            risk_level="read",
            required_args=("question",),
        )
    )

    registry.register(
        ToolSpec(
            name=QUERY_ORDERS_TOOL,
            description=(
                "查询电商订单状态（待发货/已发货/已签收/退款中）、金额与商品。"
                "用户问订单没发货、退款没到账、订单状态时用它；"
                "包裹轨迹用 query_logistics，库存数量用 query_inventory，"
                "不要用它查这两样。"
            ),
            handler=order_tool or query_orders,
            risk_level="read",
            required_args=("question",),
        )
    )

    registry.register(
        ToolSpec(
            name=QUERY_LOGISTICS_TOOL,
            description=(
                "查询已发货包裹的物流轨迹、承运商与当前节点。"
                "用户问包裹到哪了、物流一直不动、派送异常时用它；"
                "订单还没发货时没有运单，应先用 query_orders 查订单状态。"
            ),
            handler=logistics_tool or query_logistics,
            risk_level="read",
            required_args=("question",),
        )
    )

    registry.register(
        ToolSpec(
            name=QUERY_INVENTORY_TOOL,
            description=(
                "查询商品 SKU 库存数量、所在仓库与待发货订单数。"
                "订单待发货查不出原因、怀疑缺货，或用户问还有没有库存时用它；"
                "订单本身的状态用 query_orders，不要用它查订单。"
            ),
            handler=inventory_tool or query_inventory,
            risk_level="read",
            required_args=("question",),
        )
    )

    return registry


__all__ = [
    "QUERY_INVENTORY_TOOL",
    "QUERY_KNOWLEDGE_TOOL",
    "QUERY_LOGISTICS_TOOL",
    "QUERY_LIVE_DATA_TOOL",
    "QUERY_LOGS_TOOL",
    "QUERY_ORDERS_TOOL",
    "QUERY_SYNC_RECORDS_TOOL",
    "build_default_registry",
]
