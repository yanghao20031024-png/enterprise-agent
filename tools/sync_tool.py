"""模拟数据同步记录查询工具（TASK-003）。

仅返回内置模拟数据，不访问真实调度系统、不读取 .env、不修改业务数据。
"""

from typing import TypedDict

# 模拟数据来源名称，会写入 EvidenceItem.source
SYNC_SOURCE = "data-sync-job（模拟）"


class SyncRecord(TypedDict):
    """单条同步记录。"""

    sync_time: str  # 同步时间，ISO 8601
    job_name: str  # 同步任务名
    status: str  # 同步状态：success / failed
    failure_reason: str | None  # 失败原因；成功时为 None


class SyncQueryResult(TypedDict):
    """同步记录查询结果。"""

    success: bool  # 查询本身是否成功
    source: str  # 数据来源名称
    summary: str  # 结果摘要
    records: list[SyncRecord]  # 同步记录
    error: str | None  # 失败原因；成功时为 None


_MOCK_RECORDS: list[SyncRecord] = [
    {
        "sync_time": "2026-11-12T02:00:00+08:00",
        "job_name": "live_daily_summary",
        "status": "failed",
        "failure_reason": "跨天汇总任务未生成直播统计数据",
    },
    {
        "sync_time": "2026-11-11T02:00:00+08:00",
        "job_name": "live_daily_summary",
        "status": "success",
        "failure_reason": None,
    },
]


def query_sync_records(question: str) -> SyncQueryResult:
    """根据用户问题查询模拟数据同步记录。

    参数：
    - question：用户问题或查询条件。

    返回：
    - 结构化的 SyncQueryResult；异常时 success=False 并给出明确 error。
    """

    try:
        if not isinstance(question, str) or not question.strip():
            raise ValueError("查询条件不能为空")

        latest = _MOCK_RECORDS[0]
        if latest["status"] == "failed":
            summary = (
                f"最近一次同步时间 {latest['sync_time']}，状态 failed，"
                f"失败原因：{latest['failure_reason']}。"
            )
        else:
            summary = (
                f"最近一次同步时间 {latest['sync_time']}，状态 success。"
            )

        return {
            "success": True,
            "source": SYNC_SOURCE,
            "summary": summary,
            "records": [dict(record) for record in _MOCK_RECORDS],
            "error": None,
        }

    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        return {
            "success": False,
            "source": SYNC_SOURCE,
            "summary": f"同步记录查询失败：{message}",
            "records": [],
            "error": message,
        }
