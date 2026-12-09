"""模拟日志查询工具（TASK-003）。

只查询内置的模拟日志数据，不读取真实日志文件、不访问外部系统。
"""

from typing import TypedDict

# 模拟数据来源名称，会写入 EvidenceItem.source
LOG_SOURCE = "calendar-service.log（模拟）"

# 第一版用于匹配问题的关键词
_LOG_KEYWORDS = ("跨天", "日历", "直播", "数据", "同步")


class LogRecord(TypedDict):
    """单条模拟日志。"""

    timestamp: str  # 日志时间，ISO 8601
    level: str  # 日志级别：INFO / WARN / ERROR
    service: str  # 产生日志的服务
    message: str  # 日志内容


class LogQueryResult(TypedDict):
    """日志查询结果。"""

    success: bool  # 查询本身是否成功（不代表一定命中日志）
    source: str  # 数据来源名称
    summary: str  # 结果摘要
    records: list[LogRecord]  # 命中的日志记录
    error: str | None  # 失败原因；成功时为 None


_MOCK_LOGS: list[LogRecord] = [
    {
        "timestamp": "2026-11-12T01:58:03+08:00",
        "level": "ERROR",
        "service": "calendar-service",
        "message": "跨天查询未返回直播数据：date=2026-11-12, rows=0",
    },
    {
        "timestamp": "2026-11-12T02:00:11+08:00",
        "level": "WARN",
        "service": "calendar-service",
        "message": "直播汇总数据缺失，回退到空的默认结果",
    },
    {
        "timestamp": "2026-11-12T02:03:27+08:00",
        "level": "INFO",
        "service": "video-service",
        "message": "视频处理任务正常完成，未发现异常",
    },
]


def query_logs(question: str) -> LogQueryResult:
    """根据用户问题中的关键词查询模拟日志。

    参数：
    - question：用户问题或查询关键词。

    返回：
    - 结构化的 LogQueryResult；异常时 success=False 并给出明确 error。
    """

    try:
        if not isinstance(question, str) or not question.strip():
            raise ValueError("查询问题不能为空")

        matched = [
            record
            for record in _MOCK_LOGS
            if any(keyword in question for keyword in _LOG_KEYWORDS)
        ]

        error_record = next(
            (record for record in matched if record["level"] == "ERROR"),
            None,
        )

        if matched:
            summary = f"命中 {len(matched)} 条模拟日志，其中 ERROR 1 条。"
            if error_record is not None:
                summary += f" 最新 ERROR：{error_record['message']}"
        else:
            summary = "未命中相关模拟日志。"

        return {
            "success": True,
            "source": LOG_SOURCE,
            "summary": summary,
            "records": matched,
            "error": None,
        }

    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        return {
            "success": False,
            "source": LOG_SOURCE,
            "summary": f"日志查询失败：{message}",
            "records": [],
            "error": message,
        }
