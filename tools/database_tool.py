"""模拟业务数据库查询工具（TASK-003）。

仅返回内置模拟数据：
- 不连接真实 LCJ 数据库；
- 不执行任何 SQL；
- 不读取 .env、不修改任何业务数据。
"""

from typing import TypedDict

# 模拟数据来源名称，会写入 EvidenceItem.source
DATABASE_SOURCE = "lcj_business.live_stat（模拟）"


class LiveStatRow(TypedDict):
    """单条直播统计数据。"""

    stat_date: str  # 统计日期
    room_name: str  # 直播间名称
    duration_minutes: int  # 直播时长（分钟）
    viewer_count: int  # 观看人数


class DatabaseQueryResult(TypedDict):
    """业务数据库查询结果。"""

    success: bool  # 查询本身是否成功
    source: str  # 数据来源名称
    summary: str  # 结果摘要
    rows: list[LiveStatRow]  # 查询到的数据行
    row_count: int  # 数据行数
    error: str | None  # 失败原因；成功时为 None


_MOCK_ROWS: list[LiveStatRow] = [
    {
        "stat_date": "2026-11-10",
        "room_name": "LCJ 直播间 A",
        "duration_minutes": 120,
        "viewer_count": 3560,
    },
    {
        "stat_date": "2026-11-11",
        "room_name": "LCJ 直播间 A",
        "duration_minutes": 135,
        "viewer_count": 4120,
    },
    {
        "stat_date": "2026-11-12",
        "room_name": "LCJ 直播间 A",
        "duration_minutes": 0,
        "viewer_count": 0,
    },
]


def query_live_data(question: str) -> DatabaseQueryResult:
    """根据用户问题查询模拟直播统计数据。

    参数：
    - question：用户问题或查询条件。

    返回：
    - 结构化的 DatabaseQueryResult；异常时 success=False 并给出明确 error。
    """

    try:
        if not isinstance(question, str) or not question.strip():
            raise ValueError("查询条件不能为空")

        zero_rows = [
            row for row in _MOCK_ROWS if row["duration_minutes"] == 0
        ]

        if zero_rows:
            summary = (
                f"查询到 {len(_MOCK_ROWS)} 条模拟直播统计，"
                f"其中 {len(zero_rows)} 条时长为 0"
                f"（{zero_rows[0]['stat_date']}）。"
            )
        else:
            summary = (
                f"查询到 {len(_MOCK_ROWS)} 条模拟直播统计，"
                "未发现时长为 0 的记录。"
            )

        return {
            "success": True,
            "source": DATABASE_SOURCE,
            "summary": summary,
            "rows": [dict(row) for row in _MOCK_ROWS],
            "row_count": len(_MOCK_ROWS),
            "error": None,
        }

    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        return {
            "success": False,
            "source": DATABASE_SOURCE,
            "summary": f"业务数据库查询失败：{message}",
            "rows": [],
            "row_count": 0,
            "error": message,
        }
