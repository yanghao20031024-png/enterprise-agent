"""LCJ Agent 调查工具包（TASK-003）。

所有工具第一版均使用内置模拟数据：
- 不读取 .env；
- 不调用真实外部 API；
- 不连接或修改真实业务数据库。
"""

from .database_tool import DATABASE_SOURCE, DatabaseQueryResult, LiveStatRow, query_live_data
from .inventory_tool import (
    INVENTORY_SOURCE,
    InventoryQueryResult,
    InventoryRecord,
    query_inventory,
)
from .logistics_tool import (
    LOGISTICS_SOURCE,
    LogisticsQueryResult,
    LogisticsRecord,
    query_logistics,
)
from .order_tool import ORDER_SOURCE, OrderQueryResult, OrderRecord, query_orders
from .log_tool import LOG_SOURCE, LogQueryResult, LogRecord, query_logs
from .sync_tool import SYNC_SOURCE, SyncQueryResult, SyncRecord, query_sync_records

__all__ = [
    "DATABASE_SOURCE",
    "INVENTORY_SOURCE",
    "InventoryQueryResult",
    "InventoryRecord",
    "LOGISTICS_SOURCE",
    "LogisticsQueryResult",
    "LogisticsRecord",
    "ORDER_SOURCE",
    "OrderQueryResult",
    "OrderRecord",
    "query_inventory",
    "query_logistics",
    "query_orders",
    "DatabaseQueryResult",
    "LiveStatRow",
    "LOG_SOURCE",
    "LogQueryResult",
    "LogRecord",
    "SYNC_SOURCE",
    "SyncQueryResult",
    "SyncRecord",
    "query_live_data",
    "query_logs",
    "query_sync_records",
]
