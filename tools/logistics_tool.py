"""模拟电商物流查询工具。

只查询内置模拟物流轨迹，不调用真实承运商接口。
运单号与订单工具的 waybill_no 关联。
"""

from typing import TypedDict

LOGISTICS_SOURCE = "ecommerce.logistics（模拟）"


class LogisticsRecord(TypedDict):
    """单条模拟物流轨迹。"""

    waybill_no: str  # 运单号，与订单工具关联
    order_id: str  # 对应订单号
    carrier: str  # 承运商
    current_node: str  # 当前物流节点
    status: str  # 运输中 / 派送中 / 派送异常 / 已签收
    last_updated_at: str  # 最后更新时间，ISO 8601
    days_without_update: int  # 距最后更新已过天数（异常判断用）


class LogisticsQueryResult(TypedDict):
    """物流查询结果，与现有工具返回格式一致。"""

    success: bool
    source: str
    summary: str
    records: list[LogisticsRecord]
    error: str | None


_MOCK_LOGISTICS: list[LogisticsRecord] = [
    {
        # 异常埋点：包裹在转运中心 4 天无更新，对应已发货订单 ORD-20261208-003。
        "waybill_no": "YT5006007008",
        "order_id": "ORD-20261208-003",
        "carrier": "圆通速递",
        "current_node": "杭州转运中心",
        "status": "运输中",
        "last_updated_at": "2026-12-10T03:12:00+08:00",
        "days_without_update": 4,
    },
    {
        # 异常埋点：派送异常（收件人电话无法接通），对应退款中订单的退货包裹。
        "waybill_no": "SF1002003004",
        "order_id": "ORD-20261205-002",
        "carrier": "顺丰速运",
        "current_node": "深圳南山营业点",
        "status": "派送异常",
        "last_updated_at": "2026-12-13T16:45:00+08:00",
        "days_without_update": 1,
    },
    {
        # 正常已签收，做对照。
        "waybill_no": "ZT9001002003",
        "order_id": "ORD-20261201-004",
        "carrier": "中通快递",
        "current_node": "已签收（本人签收）",
        "status": "已签收",
        "last_updated_at": "2026-12-04T10:30:00+08:00",
        "days_without_update": 0,
    },
]


def query_logistics(question: str) -> LogisticsQueryResult:
    """根据用户问题查询模拟物流轨迹。

    参数：
    - question：用户问题，如“包裹到哪了、为什么一直不动”。

    返回：
    - 结构化的 LogisticsQueryResult；异常时 success=False 并给出明确 error。
    """

    try:
        if not isinstance(question, str) or not question.strip():
            raise ValueError("查询问题不能为空")

        stalled = [
            record
            for record in _MOCK_LOGISTICS
            if record["status"] == "运输中"
            and record["days_without_update"] >= 3
        ]
        delivery_failed = [
            record
            for record in _MOCK_LOGISTICS
            if record["status"] == "派送异常"
        ]

        summary = f"查询到 {len(_MOCK_LOGISTICS)} 条模拟物流轨迹。"
        if stalled:
            record = stalled[0]
            summary += (
                f" 异常：运单 {record['waybill_no']}"
                f"（订单 {record['order_id']}）停在{record['current_node']}，"
                f"已 {record['days_without_update']} 天无更新。"
            )
        if delivery_failed:
            record = delivery_failed[0]
            summary += (
                f" 异常：运单 {record['waybill_no']}"
                f"（订单 {record['order_id']}）派送异常，"
                f"当前节点{record['current_node']}。"
            )

        return {
            "success": True,
            "source": LOGISTICS_SOURCE,
            "summary": summary,
            "records": [dict(record) for record in _MOCK_LOGISTICS],
            "error": None,
        }

    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        return {
            "success": False,
            "source": LOGISTICS_SOURCE,
            "summary": f"物流查询失败：{message}",
            "records": [],
            "error": message,
        }
