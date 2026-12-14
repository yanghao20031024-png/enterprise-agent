"""模拟电商订单查询工具。

只查询内置模拟订单数据，不连接真实电商后台、不修改订单状态。
mock 数据与物流、库存工具用相同订单号 / SKU 关联，可支撑
“订单为什么没发货 → 查库存为 0”的完整诊断链。
"""

from typing import TypedDict

ORDER_SOURCE = "ecommerce.orders（模拟）"


class OrderRecord(TypedDict):
    """单条模拟订单。"""

    order_id: str  # 订单号
    status: str  # 待发货 / 已发货 / 已签收 / 退款中
    amount_yuan: float  # 订单金额（元）
    created_at: str  # 下单时间，ISO 8601
    paid_at: str | None  # 付款时间；未付款为 None
    product_name: str  # 商品名
    sku: str  # 商品 SKU，与库存工具关联
    quantity: int  # 购买数量
    waiting_days: int  # 当前状态已持续天数（待发货/退款中异常判断用）
    waybill_no: str | None  # 运单号，与物流工具关联；未发货为 None


class OrderQueryResult(TypedDict):
    """订单查询结果，与现有工具返回格式一致。"""

    success: bool
    source: str
    summary: str
    records: list[OrderRecord]
    error: str | None


_MOCK_ORDERS: list[OrderRecord] = [
    {
        # 异常埋点：已付款 4 天仍待发货；其 SKU 在库存工具里库存为 0，
        # 是“订单没发货”诊断链的起点。
        "order_id": "ORD-20261210-001",
        "status": "待发货",
        "amount_yuan": 129.0,
        "created_at": "2026-12-10T09:15:00+08:00",
        "paid_at": "2026-12-10T09:16:00+08:00",
        "product_name": "黑色基础款T恤（M码）",
        "sku": "SKU-TEE-BLK-M",
        "quantity": 1,
        "waiting_days": 4,
        "waybill_no": None,
    },
    {
        # 异常埋点：退款中已 9 天未处理完，超过常见 7 天退款时限。
        "order_id": "ORD-20261205-002",
        "status": "退款中",
        "amount_yuan": 299.0,
        "created_at": "2026-12-03T20:40:00+08:00",
        "paid_at": "2026-12-03T20:41:00+08:00",
        "product_name": "白色运动鞋（42码）",
        "sku": "SKU-SHOE-WHT-42",
        "quantity": 1,
        "waiting_days": 9,
        "waybill_no": "SF1002003004",
    },
    {
        # 已发货但物流多日无更新，异常在物流工具里。
        "order_id": "ORD-20261208-003",
        "status": "已发货",
        "amount_yuan": 89.0,
        "created_at": "2026-12-08T14:02:00+08:00",
        "paid_at": "2026-12-08T14:03:00+08:00",
        "product_name": "帆布托特包",
        "sku": "SKU-BAG-CANVAS",
        "quantity": 1,
        "waiting_days": 6,
        "waybill_no": "YT5006007008",
    },
    {
        # 正常已签收订单，做对照。
        "order_id": "ORD-20261201-004",
        "status": "已签收",
        "amount_yuan": 59.0,
        "created_at": "2026-12-01T11:20:00+08:00",
        "paid_at": "2026-12-01T11:21:00+08:00",
        "product_name": "纯棉短袜（3双装）",
        "sku": "SKU-SOCK-3P",
        "quantity": 2,
        "waiting_days": 0,
        "waybill_no": "ZT9001002003",
    },
]


def query_orders(question: str) -> OrderQueryResult:
    """根据用户问题查询模拟电商订单。

    参数：
    - question：用户问题，如“订单为什么还没发货”。

    返回：
    - 结构化的 OrderQueryResult；异常时 success=False 并给出明确 error。
    """

    try:
        if not isinstance(question, str) or not question.strip():
            raise ValueError("查询问题不能为空")

        stuck = [
            order
            for order in _MOCK_ORDERS
            if order["status"] == "待发货" and order["waiting_days"] >= 2
        ]
        refund_timeout = [
            order
            for order in _MOCK_ORDERS
            if order["status"] == "退款中" and order["waiting_days"] >= 7
        ]

        summary = f"查询到 {len(_MOCK_ORDERS)} 条模拟订单。"
        if stuck:
            order = stuck[0]
            summary += (
                f" 异常：订单 {order['order_id']} 已付款 "
                f"{order['waiting_days']} 天仍待发货"
                f"（商品 {order['product_name']}，SKU {order['sku']}）。"
            )
        if refund_timeout:
            order = refund_timeout[0]
            summary += (
                f" 异常：订单 {order['order_id']} 退款中已 "
                f"{order['waiting_days']} 天未处理完。"
            )

        return {
            "success": True,
            "source": ORDER_SOURCE,
            "summary": summary,
            "records": [dict(order) for order in _MOCK_ORDERS],
            "error": None,
        }

    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        return {
            "success": False,
            "source": ORDER_SOURCE,
            "summary": f"订单查询失败：{message}",
            "records": [],
            "error": message,
        }
