"""TASK-012 任务租约与 fencing token。

真实保证与限制：
- SQLite 事务可以保证同一任务同一时刻只有一个有效租约记录；
- fencing_token 可以阻止旧 owner 续租或释放新租约；
- 数据库租约**不能**绝对阻止已经获得执行许可的旧进程调用外部
  Handler 并产生外部副作用。本模块只实现数据库状态保护。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Callable

from runtime.errors import LeaseConflictError, LeaseLostError
from runtime.models import LeaseAcquireResult, TaskLease

Clock = Callable[[], datetime]

_SELECT_LEASE = (
    "SELECT task_id, owner_id, fencing_token, acquired_at, lease_expires_at "
    "FROM task_leases WHERE task_id = ?"
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _validate_identifier(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 必须是非空字符串")
    return value


def _validate_positive_int(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field} 必须是正整数")
    return value


def _normalize_clock_value(value: object) -> datetime:
    if not isinstance(value, datetime):
        raise ValueError("clock 必须返回 datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("clock 必须返回带时区的 UTC 时间")
    return value.astimezone(timezone.utc)


def _to_text(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _from_text(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"时间字段不是字符串：{value!r}")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


class LeaseManager:
    """基于 RuntimeStore 的租约管理器。"""

    def __init__(self, store, *, clock: Clock | None = None) -> None:
        if not callable(getattr(store, "unit_of_work", None)):
            raise TypeError("store 必须提供 unit_of_work()")
        self._store = store
        self._clock = clock or _utc_now

    # ------------------------------------------------------------ 公共 API

    def acquire(
        self,
        task_id: str,
        owner_id: str,
        ttl_seconds: int,
    ) -> LeaseAcquireResult:
        """获取租约。

        - 无租约：创建，fencing_token=1；
        - 有效租约且 owner 相同：返回 acquired=False，调用方应使用 renew；
        - 有效租约且 owner 不同：抛出 LeaseConflictError；
        - 已过期/已释放：接管并递增 fencing_token。
        """

        _validate_identifier(task_id, "task_id")
        _validate_identifier(owner_id, "owner_id")
        _validate_positive_int(ttl_seconds, "ttl_seconds")

        now = _normalize_clock_value(self._clock())
        expires = now + timedelta(seconds=ttl_seconds)

        with self._store.unit_of_work() as uow:
            row = uow.fetchone(_SELECT_LEASE, (task_id,))

            if row is None:
                uow.execute(
                    "INSERT INTO task_leases("
                    "task_id, owner_id, fencing_token, acquired_at, "
                    "lease_expires_at) VALUES (?, ?, ?, ?, ?)",
                    (
                        task_id,
                        owner_id,
                        1,
                        _to_text(now),
                        _to_text(expires),
                    ),
                )
                lease = TaskLease(
                    task_id=task_id,
                    owner_id=owner_id,
                    fencing_token=1,
                    acquired_at=now,
                    lease_expires_at=expires,
                    status="active",
                )
                return LeaseAcquireResult(
                    acquired=True,
                    lease=lease,
                    reason="acquired",
                )

            existing = self._lease_from_row(row, now)

            if existing.lease_expires_at > now:
                if existing.owner_id == owner_id:
                    return LeaseAcquireResult(
                        acquired=False,
                        lease=existing,
                        reason="already_held",
                    )

                raise LeaseConflictError(
                    f"任务 {task_id} 的有效租约由 {existing.owner_id} "
                    f"持有，到期时间 {existing.lease_expires_at.isoformat()}"
                )

            new_token = existing.fencing_token + 1
            cursor = uow.execute(
                "UPDATE task_leases SET "
                "owner_id = ?, fencing_token = ?, acquired_at = ?, "
                "lease_expires_at = ? "
                "WHERE task_id = ? AND fencing_token = ?",
                (
                    owner_id,
                    new_token,
                    _to_text(now),
                    _to_text(expires),
                    task_id,
                    existing.fencing_token,
                ),
            )
            if cursor.rowcount != 1:
                raise LeaseConflictError(
                    f"任务 {task_id} 租约接管失败：fencing_token 已变化"
                )

            lease = TaskLease(
                task_id=task_id,
                owner_id=owner_id,
                fencing_token=new_token,
                acquired_at=now,
                lease_expires_at=expires,
                status="active",
            )
            return LeaseAcquireResult(
                acquired=True,
                lease=lease,
                took_over=True,
                previous_owner_id=existing.owner_id,
                reason="takeover",
            )

    def renew(
        self,
        task_id: str,
        owner_id: str,
        fencing_token: int,
        ttl_seconds: int,
    ) -> TaskLease:
        """续租；必须同时匹配 task_id、owner_id、fencing_token。

        已过期租约不能通过 renew 恢复，必须重新 acquire。
        """

        _validate_identifier(task_id, "task_id")
        _validate_identifier(owner_id, "owner_id")
        _validate_positive_int(fencing_token, "fencing_token")
        _validate_positive_int(ttl_seconds, "ttl_seconds")

        now = _normalize_clock_value(self._clock())
        new_expires = now + timedelta(seconds=ttl_seconds)

        with self._store.unit_of_work() as uow:
            row = uow.fetchone(_SELECT_LEASE, (task_id,))
            if row is None:
                raise LeaseLostError(f"任务 {task_id} 没有租约记录")

            existing = self._lease_from_row(row, now)

            if (
                existing.owner_id != owner_id
                or existing.fencing_token != fencing_token
            ):
                raise LeaseLostError(
                    f"任务 {task_id} 租约已失效：owner 或 fencing_token 不匹配"
                )

            if existing.lease_expires_at <= now:
                raise LeaseLostError(
                    f"任务 {task_id} 租约已过期，必须重新 acquire"
                )

            cursor = uow.execute(
                "UPDATE task_leases SET lease_expires_at = ? "
                "WHERE task_id = ? AND owner_id = ? AND fencing_token = ? "
                "AND lease_expires_at > ?",
                (
                    _to_text(new_expires),
                    task_id,
                    owner_id,
                    fencing_token,
                    _to_text(now),
                ),
            )
            if cursor.rowcount != 1:
                raise LeaseLostError(
                    f"任务 {task_id} 续租失败：租约已变化或已过期"
                )

            return TaskLease(
                task_id=task_id,
                owner_id=owner_id,
                fencing_token=fencing_token,
                acquired_at=existing.acquired_at,
                lease_expires_at=new_expires,
                status="active",
            )

    def validate(
        self,
        task_id: str,
        owner_id: str,
        fencing_token: int,
    ) -> bool:
        """只读校验租约是否有效；不修改数据库。"""

        _validate_identifier(task_id, "task_id")
        _validate_identifier(owner_id, "owner_id")
        _validate_positive_int(fencing_token, "fencing_token")

        now = _normalize_clock_value(self._clock())

        with self._store.unit_of_work(immediate=False) as uow:
            row = uow.fetchone(_SELECT_LEASE, (task_id,))
            if row is None:
                return False

            existing = self._lease_from_row(row, now)
            return (
                existing.owner_id == owner_id
                and existing.fencing_token == fencing_token
                and existing.lease_expires_at > now
            )

    def release(
        self,
        task_id: str,
        owner_id: str,
        fencing_token: int,
    ) -> bool:
        """释放租约。

        不删除租约行，而是把到期时间设为当前时间，以保留 fencing_token
        单调递增；下一次 acquire 会在此基础上 +1。
        """

        _validate_identifier(task_id, "task_id")
        _validate_identifier(owner_id, "owner_id")
        _validate_positive_int(fencing_token, "fencing_token")

        now = _normalize_clock_value(self._clock())

        with self._store.unit_of_work() as uow:
            row = uow.fetchone(_SELECT_LEASE, (task_id,))
            if row is None:
                return False

            existing = self._lease_from_row(row, now)

            if (
                existing.owner_id != owner_id
                or existing.fencing_token != fencing_token
            ):
                raise LeaseLostError(
                    f"任务 {task_id} 释放失败：owner 或 fencing_token 不匹配"
                )

            cursor = uow.execute(
                "UPDATE task_leases SET lease_expires_at = ? "
                "WHERE task_id = ? AND owner_id = ? AND fencing_token = ?",
                (
                    _to_text(now),
                    task_id,
                    owner_id,
                    fencing_token,
                ),
            )
            if cursor.rowcount != 1:
                raise LeaseLostError(
                    f"任务 {task_id} 释放失败：租约已变化"
                )

            return True

    # ------------------------------------------------------------ 内部

    @staticmethod
    def _lease_from_row(row, now: datetime) -> TaskLease:
        acquired_at = _from_text(row["acquired_at"])
        lease_expires_at = _from_text(row["lease_expires_at"])
        status = (
            "active" if lease_expires_at > now else "expired"
        )
        return TaskLease(
            task_id=str(row["task_id"]),
            owner_id=str(row["owner_id"]),
            fencing_token=int(row["fencing_token"]),
            acquired_at=acquired_at,
            lease_expires_at=lease_expires_at,
            status=status,
        )


__all__ = ["LeaseManager"]
