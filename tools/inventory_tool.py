"""模拟电商库存查询工具。

只查询内置模拟库存数据，不连接真实仓储系统、不修改库存。
SKU 与订单工具关联：待发货订单的 SKU 在这里库存为 0，
是“订单为什么没发货”诊断链的结论依据。
"""

from typing import TypedDict

INVENTORY_SOURCE = "ecommerce.inventory（模拟）"

# 低库存预警线：库存低于该值视为预警。
LOW_STOCK_THRESHOLD = 5


class InventoryRecord(TypedDict):
    """单条模拟库存。"""

    sku: str  # 商品 SKU，与订单工具关联
    product_name: str  # 商品名
    stock_quantity: int  # 当前库存数量
    warehouse: str  # 仓库
    pending_order_count: int  # 该 SKU 待发货订单数


class InventoryQueryResult(TypedDict):
    """库存查询结果，与现有工具返回格式一致。"""

    success: bool
    source: str
    summary: str
    records: list[InventoryRecord]
    error: str | None


_MOCK_INVENTORY: list[InventoryRecord] = [
    {
        # 异常埋点：库存为 0 但仍有 3 个待发货订单，
        # 其中含订单 ORD-20261210-001——没发货的根因。
        "sku": "SKU-TEE-BLK-M",
        "product_name": "黑色基础款T恤（M码）",
        "stock_quantity": 0,
        "warehouse": "华东仓",
        "pending_order_count": 3,
    },
    {
        # 异常埋点：低库存预警（低于预警线 5）。
        "sku": "SKU-SHOE-WHT-42",
        "product_name": "白色运动鞋（42码）",
        "stock_quantity": 3,
        "warehouse": "华南仓",
        "pending_order_count": 1,
    },
    {
        # 正常库存，做对照。
        "sku": "SKU-BAG-CANVAS",
        "product_name": "帆布托特包",
        "stock_quantity": 128,
        "warehouse": "华东仓",
        "pending_order_count": 0,
    },
    {
        "sku": "SKU-SOCK-3P",
        "product_name": "纯棉短袜（3双装）",
        "stock_quantity": 540,
        "warehouse": "华北仓",
        "pending_order_count": 0,
    },
]


def query_inventory(question: str) -> InventoryQueryResult:
    """根据用户问题查询模拟库存。

    参数：
    - question：用户问题，如“这个商品还有库存吗、为什么发不了货”。

    返回：
    - 结构化的 InventoryQueryResult；异常时 success=False 并给出明确 error。
    """

    try:
        if not isinstance(question, str) or not question.strip():
            raise ValueError("查询问题不能为空")

        out_of_stock = [
            record
            for record in _MOCK_INVENTORY
            if record["stock_quantity"] == 0
            and record["pending_order_count"] > 0
        ]
        low_stock = [
            record
            for record in _MOCK_INVENTORY
            if 0 < record["stock_quantity"] < LOW_STOCK_THRESHOLD
        ]

        summary = f"查询到 {len(_MOCK_INVENTORY)} 条模拟库存。"
        if out_of_stock:
            record = out_of_stock[0]
            summary += (
                f" 异常：{record['product_name']}（SKU {record['sku']}）"
                f"在{record['warehouse']}库存为 0，"
                f"但仍有 {record['pending_order_count']} 个待发货订单。"
            )
        if low_stock:
            record = low_stock[0]
            summary += (
                f" 预警：{record['product_name']}（SKU {record['sku']}）"
                f"库存仅剩 {record['stock_quantity']} 件。"
            )

        return {
            "success": True,
            "source": INVENTORY_SOURCE,
            "summary": summary,
            "records": [dict(record) for record in _MOCK_INVENTORY],
            "error": None,
        }

    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        return {
            "success": False,
            "source": INVENTORY_SOURCE,
            "summary": f"库存查询失败：{message}",
            "records": [],
            "error": message,
        }
