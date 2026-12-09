"""TASK-012 第一阶段加固：SQLite 事务边界与迁移原子性测试。"""

import sqlite3
from pathlib import Path

import pytest

import runtime.sqlite_store as sqlite_store_module
from runtime.errors import PersistenceError, TransactionStateError
from runtime.migrations import MigrationRunner
from runtime.sqlite_store import SQLiteRuntimeStore

NOW = "2026-01-01T00:00:00+00:00"


def make_store(tmp_path: Path) -> SQLiteRuntimeStore:
    store = SQLiteRuntimeStore(tmp_path / "runtime.db")
    store.initialize()
    MigrationRunner(store).apply_all()
    return store


def test_run_script_in_transaction_rolls_back_ddl_and_dml(
    tmp_path: Path,
) -> None:
    """测试 C：直接失败后，前半部分的 DDL 与 DML 均已回滚。"""

    store = make_store(tmp_path)
    store.run_script_in_transaction(
        "CREATE TABLE keep_table (id INTEGER);"
    )

    with pytest.raises(PersistenceError) as exc_info:
        store.run_script_in_transaction(
            "CREATE TABLE direct_probe (id INTEGER);"
            "INSERT INTO direct_probe VALUES (1);"
            "INSERT INTO keep_table VALUES (1);"
            "INSERT INTO table_that_does_not_exist VALUES (1);"
        )

    assert isinstance(exc_info.value.__cause__, sqlite3.OperationalError)

    with store.unit_of_work(immediate=False) as uow:
        probe = uow.fetchone(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name = 'direct_probe'"
        )
        assert probe is None

        count = uow.fetchone("SELECT COUNT(*) FROM keep_table")
        assert count is not None
        assert int(count[0]) == 0


@pytest.mark.parametrize(
    "statement",
    [
        "COMMIT;",
        "commit;",
        "ROLLBACK;",
        "BEGIN;",
        "BEGIN IMMEDIATE;",
        "END;",
        "SAVEPOINT sp;",
        "RELEASE sp;",
        "  -- note\nCOMMIT;",
        "/* note */ ROLLBACK;",
    ],
)
def test_store_rejects_transaction_control_statements(
    tmp_path: Path, statement: str
) -> None:
    """测试 D（store 层）：事务控制语句在执行业务 SQL 前被拒绝。"""

    store = make_store(tmp_path)
    script = (
        "CREATE TABLE guard_probe (id INTEGER);\n"
        f"{statement}\n"
        "CREATE TABLE guard_after (id INTEGER);"
    )

    with pytest.raises(TransactionStateError):
        store.run_script_in_transaction(script)

    with store.unit_of_work(immediate=False) as uow:
        for table in ("guard_probe", "guard_after"):
            row = uow.fetchone(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name = ?",
                (table,),
            )
            assert row is None


def test_store_allows_keywords_in_strings_and_comments(
    tmp_path: Path,
) -> None:
    """字符串和注释里的关键字不能造成误判。"""

    store = make_store(tmp_path)
    text = "COMMIT; ROLLBACK; BEGIN; END; SAVEPOINT; RELEASE"

    store.run_script_in_transaction(
        "CREATE TABLE text_probe (value TEXT);"
        "INSERT INTO text_probe VALUES ('"
        f"{text}"
        "');"
        "-- COMMIT; ROLLBACK;\n"
        "CREATE TABLE comment_probe (id INTEGER);"
        "/* SAVEPOINT sp; RELEASE sp; */"
        "INSERT INTO comment_probe VALUES (1);"
    )

    with store.unit_of_work(immediate=False) as uow:
        value = uow.fetchone("SELECT value FROM text_probe")
        count = uow.fetchone("SELECT COUNT(*) FROM comment_probe")

    assert value is not None
    assert value[0] == text
    assert count is not None
    assert int(count[0]) == 1


def test_store_allows_trigger_with_begin_end_body(tmp_path: Path) -> None:
    """合法的 CREATE TRIGGER ... BEGIN ... END 不能被误判。"""

    store = make_store(tmp_path)

    store.run_script_in_transaction(
        "CREATE TABLE trigger_base (id INTEGER);"
        "CREATE TABLE trigger_log (id INTEGER);"
        "CREATE TRIGGER tr_after_insert AFTER INSERT ON trigger_base "
        "BEGIN "
        "INSERT INTO trigger_log "
        "VALUES (CASE WHEN NEW.id > 0 THEN 1 ELSE 0 END); "
        "END;"
        "INSERT INTO trigger_base VALUES (5);"
    )

    with store.unit_of_work(immediate=False) as uow:
        trigger = uow.fetchone(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'trigger' AND name = 'tr_after_insert'"
        )
        count = uow.fetchone("SELECT COUNT(*) FROM trigger_log")

    assert trigger is not None
    assert count is not None
    assert int(count[0]) == 1


def test_executescript_is_called_without_pending_transaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TASK-012-2：executescript 调用前无活动事务，执行期间事务打开。"""

    if not hasattr(sqlite3.Connection, "set_authorizer"):
        pytest.skip("当前 sqlite3 未启用 authorizer")

    observed: list[tuple[str, bool]] = []
    events: list[tuple[int, str | None, bool]] = []

    class RecordingConnection(sqlite3.Connection):
        def executescript(self, script: str):
            observed.append(("before", self.in_transaction))

            def authorizer(action, arg1, arg2, dbname, trigger):
                events.append((action, arg1, self.in_transaction))
                return sqlite3.SQLITE_OK

            self.set_authorizer(authorizer)
            try:
                return super().executescript(script)
            finally:
                self.set_authorizer(None)
                observed.append(("after", self.in_transaction))

    real_connect = sqlite3.connect

    def connect_with_recorder(*args, **kwargs):
        kwargs["factory"] = RecordingConnection
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(
        sqlite_store_module.sqlite3, "connect", connect_with_recorder
    )

    store = sqlite_store_module.SQLiteRuntimeStore(tmp_path / "order.db")
    store.initialize()
    store.run_script_in_transaction(
        "CREATE TABLE order_probe (id INTEGER);"
        "INSERT INTO order_probe VALUES (1);"
    )

    assert observed[0] == ("before", False)
    assert observed[-1] == ("after", False)

    transaction_events = [
        (action, arg1, in_transaction)
        for action, arg1, in_transaction in events
        if action == sqlite3.SQLITE_TRANSACTION
    ]
    assert transaction_events[0] == (sqlite3.SQLITE_TRANSACTION, "BEGIN", False)
    assert transaction_events[-1] == (
        sqlite3.SQLITE_TRANSACTION,
        "COMMIT",
        True,
    )

    # BEGIN 之后的全部 authorizer 事件都发生在事务内；
    # COMMIT 授权时事务仍然是打开状态。
    assert all(in_transaction for _, _, in_transaction in events[1:])

    with store.unit_of_work(immediate=False) as uow:
        row = uow.fetchone("SELECT COUNT(*) FROM order_probe")
    assert row is not None
    assert int(row[0]) == 1

    # 同一录制连接再验证真正的 MigrationRunner 执行路径。
    observed.clear()
    events.clear()
    migration_store = sqlite_store_module.SQLiteRuntimeStore(
        tmp_path / "migration_order.db"
    )
    migration_store.initialize()
    applied = MigrationRunner(migration_store).apply_all()

    assert [record.version for record in applied] == [1]
    assert observed[0] == ("before", False)
    assert observed[-1] == ("after", False)

    transaction_events = [
        (action, arg1, in_transaction)
        for action, arg1, in_transaction in events
        if action == sqlite3.SQLITE_TRANSACTION
    ]
    assert transaction_events[0] == (sqlite3.SQLITE_TRANSACTION, "BEGIN", False)
    assert transaction_events[-1] == (
        sqlite3.SQLITE_TRANSACTION,
        "COMMIT",
        True,
    )
    assert all(in_transaction for _, _, in_transaction in events[1:])
    assert migration_store.schema_version() == 1
