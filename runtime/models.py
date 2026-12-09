"""TASK-012 持久化基础层数据模型。

所有时间字段均使用带时区的 UTC ``datetime``；写入 SQLite 时由
LeaseManager 统一转换为 ISO 8601 文本。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

LeaseStatus = Literal["active", "expired", "released"]

_ALLOWED_LEASE_STATUSES = {"active", "expired", "released"}


def _require_non_empty_str(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 必须是非空字符串")
    return value


def _require_positive_int(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field} 必须是正整数")
    return value


def _require_utc_datetime(value: object, field: str) -> datetime:
    if not isinstance(value, datetime):
        raise ValueError(f"{field} 必须是 datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} 必须是带时区的 UTC 时间")
    return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class TaskLease:
    """某个任务在数据库中的租约记录。"""

    task_id: str
    owner_id: str
    fencing_token: int
    acquired_at: datetime
    lease_expires_at: datetime
    status: LeaseStatus = "active"

    def __post_init__(self) -> None:
        _require_non_empty_str(self.task_id, "task_id")
        _require_non_empty_str(self.owner_id, "owner_id")
        _require_positive_int(self.fencing_token, "fencing_token")

        acquired = _require_utc_datetime(self.acquired_at, "acquired_at")
        expires = _require_utc_datetime(
            self.lease_expires_at, "lease_expires_at"
        )
        if expires < acquired:
            raise ValueError("lease_expires_at 不能早于 acquired_at")

        if self.status not in _ALLOWED_LEASE_STATUSES:
            raise ValueError(f"非法的租约状态：{self.status}")

        object.__setattr__(self, "acquired_at", acquired)
        object.__setattr__(self, "lease_expires_at", expires)

    def is_active(self, now: datetime) -> bool:
        """判断在给定时刻租约是否仍然有效。"""

        current = _require_utc_datetime(now, "now")
        return self.status == "active" and self.lease_expires_at > current


@dataclass(frozen=True)
class LeaseAcquireResult:
    """获取租约的结果。

    - ``acquired=True``：成功获取或接管，``lease`` 必填；
    - ``acquired=False``：当前 owner 已持有有效租约，应改用 renew；
    - 其他 owner 持有有效租约时由 LeaseManager 抛出 LeaseConflictError。
    """

    acquired: bool
    lease: TaskLease | None = None
    took_over: bool = False
    previous_owner_id: str = ""
    reason: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.acquired, bool):
            raise ValueError("acquired 必须是 bool")
        if self.lease is not None and not isinstance(self.lease, TaskLease):
            raise ValueError("lease 必须是 TaskLease 或 None")
        if not isinstance(self.took_over, bool):
            raise ValueError("took_over 必须是 bool")
        if not isinstance(self.previous_owner_id, str):
            raise ValueError("previous_owner_id 必须是字符串")
        if not isinstance(self.reason, str):
            raise ValueError("reason 必须是字符串")

        if self.acquired:
            if self.lease is None:
                raise ValueError("acquired=True 时必须提供 lease")
            if self.lease.status != "active":
                raise ValueError("acquired=True 时 lease 必须是 active 状态")
        else:
            if self.took_over:
                raise ValueError("未获取租约时 took_over 必须为 False")
            if not self.reason:
                raise ValueError("未获取租约时必须说明 reason")

        if self.took_over and not self.previous_owner_id:
            raise ValueError("took_over=True 时必须提供 previous_owner_id")


@dataclass(frozen=True)
class RuntimeMigration:
    """一条已应用（或待应用）的运行时迁移记录。"""

    version: int
    name: str
    checksum: str = ""
    applied_at: datetime | None = None

    def __post_init__(self) -> None:
        _require_positive_int(self.version, "version")
        _require_non_empty_str(self.name, "name")

        if not isinstance(self.checksum, str):
            raise ValueError("checksum 必须是字符串")

        if self.applied_at is not None:
            applied = _require_utc_datetime(self.applied_at, "applied_at")
            object.__setattr__(self, "applied_at", applied)


__all__ = [
    "LeaseAcquireResult",
    "LeaseStatus",
    "RuntimeMigration",
    "TaskLease",
]
