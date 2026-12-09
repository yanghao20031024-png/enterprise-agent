"""TASK-012 UnitOfWork 实现。

约束：
- 进入时开启事务，默认 ``BEGIN IMMEDIATE``；
- 正常退出提交，异常退出回滚；
- 不允许重复进入、重复提交、提交/回滚后继续执行 SQL；
- 每次 UnitOfWork 使用独立连接，退出时关闭；
- 本模块不导入 sqlite3。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from runtime.errors import PersistenceError, TransactionStateError

if TYPE_CHECKING:  # pragma: no cover - 仅用于类型检查
    from runtime.sqlite_store import SQLiteRuntimeStore

_STATE_NEW = "new"
_STATE_ACTIVE = "active"
_STATE_COMMITTED = "committed"
_STATE_ROLLED_BACK = "rolled_back"


class SQLiteUnitOfWork:
    """基于独立 SQLite 连接的显式事务。"""

    def __init__(
        self,
        store: "SQLiteRuntimeStore",
        *,
        immediate: bool = True,
    ) -> None:
        if not isinstance(immediate, bool):
            raise TypeError("immediate 必须是 bool")

        self._store = store
        self._immediate = immediate
        self._connection: Any = None
        self._state = _STATE_NEW
        self._entered = False

    # ------------------------------------------------------------ 生命周期

    def __enter__(self) -> "SQLiteUnitOfWork":
        if self._entered:
            raise TransactionStateError("UnitOfWork 不允许重复进入")

        self._entered = True

        try:
            self._connection = self._store._new_connection()
        except PersistenceError:
            self._close_connection()
            raise
        except Exception as exc:  # pragma: no cover - 防御性兜底
            self._close_connection()
            raise PersistenceError(f"创建数据库连接失败：{exc}") from exc

        begin_sql = (
            "BEGIN IMMEDIATE" if self._immediate else "BEGIN DEFERRED"
        )
        try:
            self._connection.execute(begin_sql)
        except Exception as exc:
            self._close_connection()
            self._state = _STATE_ROLLED_BACK
            raise PersistenceError(f"开启事务失败：{exc}") from exc

        self._state = _STATE_ACTIVE
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool | None:
        try:
            if exc_type is not None:
                if self._state == _STATE_ACTIVE:
                    try:
                        self.rollback()
                    except Exception:
                        # 不掩盖原始异常
                        pass
            else:
                if self._state == _STATE_ACTIVE:
                    self.commit()
        finally:
            self._close_connection()

        return False

    def _close_connection(self) -> None:
        connection = self._connection
        self._connection = None
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass

    def _require_active_connection(self) -> Any:
        if self._state != _STATE_ACTIVE or self._connection is None:
            raise TransactionStateError(
                "事务未处于活动状态，不能继续执行 SQL"
            )
        return self._connection

    # ------------------------------------------------------------ 事务控制

    def commit(self) -> None:
        connection = self._require_active_connection()
        try:
            connection.execute("COMMIT")
        except Exception as exc:
            self._state = _STATE_ROLLED_BACK
            try:
                connection.execute("ROLLBACK")
            except Exception:
                pass
            raise PersistenceError(f"提交事务失败：{exc}") from exc

        self._state = _STATE_COMMITTED

    def rollback(self) -> None:
        connection = self._require_active_connection()
        try:
            connection.execute("ROLLBACK")
        except Exception as exc:
            self._state = _STATE_ROLLED_BACK
            raise PersistenceError(f"回滚事务失败：{exc}") from exc

        self._state = _STATE_ROLLED_BACK

    # ------------------------------------------------------------ SQL 操作

    def execute(self, sql: str, params: Any = ()) -> Any:
        connection = self._require_active_connection()
        # 禁止调用方通过原始 SQL 提前结束事务，导致 SQLite 实际状态与
        # UnitOfWork 内部状态不一致。SQL 的语句边界与关键字过滤由
        # SQLiteRuntimeStore 负责，uow 本模块不导入 sqlite3。
        if isinstance(sql, str):
            self._store.ensure_no_transaction_control(sql)
        try:
            return connection.execute(sql, () if params is None else params)
        except Exception as exc:
            raise PersistenceError(f"数据库执行失败：{exc}") from exc

    def executemany(self, sql: str, seq_of_params: Any) -> Any:
        connection = self._require_active_connection()
        if isinstance(sql, str):
            self._store.ensure_no_transaction_control(sql)
        try:
            return connection.executemany(sql, seq_of_params)
        except Exception as exc:
            raise PersistenceError(f"数据库批量执行失败：{exc}") from exc

    def fetchone(self, sql: str, params: Any = ()) -> Any:
        cursor = self.execute(sql, params)
        try:
            return cursor.fetchone()
        except Exception as exc:  # pragma: no cover - 防御性兜底
            raise PersistenceError(f"读取单行失败：{exc}") from exc

    def fetchall(self, sql: str, params: Any = ()) -> list[Any]:
        cursor = self.execute(sql, params)
        try:
            return cursor.fetchall()
        except Exception as exc:  # pragma: no cover - 防御性兜底
            raise PersistenceError(f"读取多行失败：{exc}") from exc

    # ------------------------------------------------------------ 状态

    @property
    def in_transaction(self) -> bool:
        return self._state == _STATE_ACTIVE and self._connection is not None

    @property
    def closed(self) -> bool:
        return self._entered and self._connection is None


__all__ = ["SQLiteUnitOfWork"]
