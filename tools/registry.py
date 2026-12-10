"""LCJ 调查工具的显式注册入口（TASK-007）。

只有这里列出的工具会进入注册表，属于显式白名单：
新增工具必须在 build_default_registry() 中显式登记，不存在按名称
动态导入模块或执行任意函数的入口。

三个工具当前全部为 read 级：只读模拟数据，不写库、不调用外部 API。
"""

from collections.abc import Callable

from core.registry import ToolRegistry, ToolSpec
from tools.database_tool import query_live_data
from tools.log_tool import query_logs
from tools.rag_tool import query_knowledge
from tools.sync_tool import query_sync_records

# 工具名常量：调用方通过名称执行工具，避免散落的字符串字面量
QUERY_LOGS_TOOL = "query_logs"
QUERY_LIVE_DATA_TOOL = "query_live_data"
QUERY_SYNC_RECORDS_TOOL = "query_sync_records"
QUERY_KNOWLEDGE_TOOL = "query_knowledge"

ToolHandler = Callable[..., dict]


def build_default_registry(
    *,
    log_tool: ToolHandler | None = None,
    database_tool: ToolHandler | None = None,
    sync_tool: ToolHandler | None = None,
    knowledge_tool: ToolHandler | None = None,
) -> ToolRegistry:
    """构造带有三个 LCJ 只读工具的注册表。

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

    return registry


__all__ = [
    "QUERY_KNOWLEDGE_TOOL",
    "QUERY_LIVE_DATA_TOOL",
    "QUERY_LOGS_TOOL",
    "QUERY_SYNC_RECORDS_TOOL",
    "build_default_registry",
]
