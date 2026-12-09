"""TASK-012 持久化基础层接口。

本模块只定义协议与类型，不导入 sqlite3，不包含任何具体实现，
也不在 import 时连接数据库。
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from runtime.models import LeaseAcquireResult, TaskLease


@runtime_checkable
class UnitOfWork(Protocol):
    """显式事务边界。

    进入时开启事务；正常退出提交；异常退出回滚。事务结束后
    不允许继续执行 SQL 或重复提交。
    """

    def __enter__(self) -> "UnitOfWork": ...

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool | None: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...

    def execute(self, sql: str, params: Any = ()) -> Any: ...

    def executemany(self, sql: str, seq_of_params: Any) -> Any: ...

    def fetchone(self, sql: str, params: Any = ()) -> Any: ...

    def fetchall(self, sql: str, params: Any = ()) -> list[Any]: ...

    @property
    def in_transaction(self) -> bool: ...

    @property
    def closed(self) -> bool: ...


@runtime_checkable
class LeaseRepository(Protocol):
    """任务租约仓储/管理器接口。"""

    def acquire(
        self, task_id: str, owner_id: str, ttl_seconds: int
    ) -> LeaseAcquireResult: ...

    def renew(
        self,
        task_id: str,
        owner_id: str,
        fencing_token: int,
        ttl_seconds: int,
    ) -> TaskLease: ...

    def validate(
        self, task_id: str, owner_id: str, fencing_token: int
    ) -> bool: ...

    def release(
        self, task_id: str, owner_id: str, fencing_token: int
    ) -> bool: ...


@runtime_checkable
class TaskRepository(Protocol):
    """任务基础仓储接口（本阶段只定义，不实现业务操作）。"""

    def get(self, task_id: str) -> Any | None: ...

    def create(
        self,
        task_id: str,
        goal: str,
        plan_json: str,
        *,
        status: str = "pending",
    ) -> None: ...

    def update_status(
        self,
        task_id: str,
        status: str,
        *,
        expected_version: int | None = None,
    ) -> int: ...


@runtime_checkable
class RuntimeStore(Protocol):
    """运行时存储门面。

    具体实现可以持有数据库路径与连接工厂，但不得把连接暴露给
    Skill 或业务层。
    """

    @property
    def db_path(self) -> str: ...

    def initialize(self) -> None: ...

    def unit_of_work(self, *, immediate: bool = True) -> UnitOfWork: ...

    def schema_version(self) -> int: ...

    def run_script_in_transaction(self, script: str) -> None: ...

    def close(self) -> None: ...


__all__ = [
    "LeaseRepository",
    "RuntimeStore",
    "TaskRepository",
    "UnitOfWork",
]
