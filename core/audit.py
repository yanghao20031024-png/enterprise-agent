"""轻量级审计日志（TASK-010）。

设计要点：
1. 事件不可变（frozen dataclass），只能追加，不能修改历史；
2. 只记录标识、状态与错误摘要，**不记录完整参数**，避免把秘密写进日志；
3. 内存实现，不接数据库；
4. AuditLogger.record() 自身异常不得影响调用方流程——调用方负责吞掉异常，
   保证“日志失败”永远不会变成“未经授权的操作被执行”。
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from threading import Lock
from typing import Literal

# 审计事件类型
AuditEventType = Literal[
    "approval_requested",
    "approval_approved",
    "approval_denied",
    "approval_expired",
    "tool_execution_authorized",
    "tool_execution_denied",
    "tool_execution_succeeded",
    "tool_execution_failed",
]


@dataclass(frozen=True)
class AuditEvent:
    """一条审计事件。

    注意：这里没有 args / summary 字段，避免把可能敏感的完整参数写入审计。
    """

    event_id: str
    event_type: str
    request_id: str = ""
    grant_id: str = ""
    tool_name: str = ""
    task_id: str = ""
    step_id: str = ""
    risk_level: str = ""
    actor: str = ""
    status: str = ""
    error: str | None = None
    created_at: str = ""


class AuditLogger:
    """只追加的内存审计日志。"""

    def __init__(self) -> None:
        self._events: list[AuditEvent] = []
        self._lock = Lock()

    def record(
        self,
        event_type: AuditEventType,
        *,
        request_id: str = "",
        grant_id: str = "",
        tool_name: str = "",
        task_id: str = "",
        step_id: str = "",
        risk_level: str = "",
        actor: str = "",
        status: str = "",
        error: str | None = None,
    ) -> AuditEvent:
        """追加一条审计事件并返回它。"""

        event = AuditEvent(
            event_id=f"AUD-{uuid.uuid4().hex[:10].upper()}",
            event_type=event_type,
            request_id=request_id,
            grant_id=grant_id,
            tool_name=tool_name,
            task_id=task_id,
            step_id=step_id,
            risk_level=risk_level,
            actor=actor,
            status=status,
            error=error,
            created_at=datetime.now().isoformat(),
        )

        with self._lock:
            self._events.append(event)

        return event

    def list_events(self) -> tuple[AuditEvent, ...]:
        """返回事件快照；调用方无法通过返回值修改内部历史。"""

        with self._lock:
            return tuple(self._events)

    def __len__(self) -> int:
        with self._lock:
            return len(self._events)


__all__ = ["AuditEvent", "AuditEventType", "AuditLogger"]
