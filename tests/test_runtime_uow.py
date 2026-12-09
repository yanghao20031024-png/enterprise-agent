"""TASK-012 第一阶段：UnitOfWork 事务测试。"""

from pathlib import Path

import pytest

from runtime.errors import PersistenceError, TransactionStateError
from runtime.migrations import MigrationRunner
from runtime.sqlite_store import SQLiteRuntimeStore

NOW = "2026-01-01T00:00:00+00:00"


def make_store(tmp_path: Path) -> SQLiteRuntimeStore:
    store = SQLiteRuntimeStore(tmp_path / "runtime.db")
    store.initialize()
    MigrationRunner(store).apply_all()
    return store


def insert_task(
    uow,
    task_id: str = "T-1",
) -> None:
    uow.execute(
        "INSERT INTO tasks("
        "task_id, goal, plan_json, status, created_at, updated_at"
        ") VALUES (?, ?, ?, ?, ?, ?)",
        (task_id, "goal", "{}", "running", NOW, NOW),
    )


def count_tasks(store: SQLiteRuntimeStore) -> int:
    with store.unit_of_work(immediate=False) as uow:
        row = uow.fetchone("SELECT COUNT(*) FROM tasks")
    return int(row[0])


def test_commit_persists(tmp_path: Path) -> None:
    """1. 正常提交。"""

    store = make_store(tmp_path)

    with store.unit_of_work() as uow:
        insert_task(uow)

    assert count_tasks(store) == 1


def test_exception_rolls_back(tmp_path: Path) -> None:
    """2. 异常回滚。"""

    store = make_store(tmp_path)

    with pytest.raises(RuntimeError):
        with store.unit_of_work() as uow:
            insert_task(uow)
            raise RuntimeError("boom")

    assert count_tasks(store) == 0


def test_double_commit_is_rejected(tmp_path: Path) -> None:
    """3. 重复提交被拒绝。"""

    store = make_store(tmp_path)

    with store.unit_of_work() as uow:
        insert_task(uow)
        uow.commit()

        with pytest.raises(TransactionStateError):
            uow.commit()

        with pytest.raises(TransactionStateError):
            uow.execute("SELECT 1")

    assert count_tasks(store) == 1


def test_double_enter_is_rejected(tmp_path: Path) -> None:
    """嵌套进入同一个 UnitOfWork 被拒绝。"""

    store = make_store(tmp_path)

    with store.unit_of_work() as uow:
        with pytest.raises(TransactionStateError):
            with uow:
                pass


def test_operation_after_rollback_is_rejected(tmp_path: Path) -> None:
    store = make_store(tmp_path)

    with store.unit_of_work() as uow:
        uow.rollback()

        with pytest.raises(TransactionStateError):
            uow.execute("SELECT 1")

        with pytest.raises(TransactionStateError):
            uow.commit()


def test_rollback_after_commit_is_rejected(tmp_path: Path) -> None:
    store = make_store(tmp_path)

    with store.unit_of_work() as uow:
        insert_task(uow)
        uow.commit()

        with pytest.raises(TransactionStateError):
            uow.rollback()


def test_failed_statement_rolls_back_and_connection_is_reusable(
    tmp_path: Path,
) -> None:
    """4. 事务异常后数据库连接可继续使用。"""

    store = make_store(tmp_path)

    with pytest.raises(PersistenceError):
        with store.unit_of_work() as uow:
            uow.execute(
                "INSERT INTO task_steps("
                "task_id, step_index, step_id, skill_name, status, updated_at"
                ") VALUES (?, ?, ?, ?, ?, ?)",
                ("missing-task", 0, "s1", "demo", "pending", NOW),
            )

    with store.unit_of_work() as uow:
        insert_task(uow, "T-AFTER-ERROR")

    assert count_tasks(store) == 1


def test_in_transaction_and_closed_flags(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    uow = store.unit_of_work()

    assert uow.in_transaction is False
    assert uow.closed is False

    with uow:
        assert uow.in_transaction is True
        assert uow.closed is False

    assert uow.in_transaction is False
    assert uow.closed is True


def test_deferred_transaction_is_supported(tmp_path: Path) -> None:
    store = make_store(tmp_path)

    with store.unit_of_work(immediate=False) as uow:
        assert uow.in_transaction is True
        row = uow.fetchone("SELECT COUNT(*) FROM tasks")

    assert int(row[0]) == 0


@pytest.mark.parametrize(
    "sql",
    [
        "BEGIN",
        "BEGIN IMMEDIATE",
        "COMMIT",
        "cOmMiT",
        "END",
        "ROLLBACK",
        "ROLLBACK TO SAVEPOINT sp",
        "SAVEPOINT sp",
        "RELEASE sp",
        "  -- note\nCOMMIT",
        "/* note */ ROLLBACK",
    ],
)
def test_uow_rejects_transaction_control_sql(
    tmp_path: Path, sql: str
) -> None:
    """原始 SQL 不能提前结束 UnitOfWork 的事务。"""

    store = make_store(tmp_path)

    with store.unit_of_work() as uow:
        with pytest.raises(TransactionStateError):
            uow.execute(sql)

        # 被拒绝后事务仍然有效，可以继续正常写入并提交。
        insert_task(uow, "T-GUARD")

    assert count_tasks(store) == 1


def test_uow_rejects_transaction_control_in_executemany(
    tmp_path: Path,
) -> None:
    store = make_store(tmp_path)

    with store.unit_of_work() as uow:
        with pytest.raises(TransactionStateError):
            uow.executemany("COMMIT", [()])

        insert_task(uow, "T-EXECMANY")

    assert count_tasks(store) == 1


def test_uow_allows_transaction_keywords_in_strings_and_comments(
    tmp_path: Path,
) -> None:
    """字符串和注释中的关键字不能被误判为事务控制语句。"""

    store = make_store(tmp_path)
    goal = "COMMIT; ROLLBACK; -- not a transaction control statement"

    with store.unit_of_work() as uow:
        insert_task(uow, "T-TEXT")
        uow.execute(
            "UPDATE tasks SET goal = ? WHERE task_id = ?",
            (goal, "T-TEXT"),
        )
        uow.execute("-- COMMIT\nSELECT 1")
        uow.execute("/* ROLLBACK */ SELECT 1")
        uow.execute(
            "WITH cte AS (SELECT 1 AS value) "
            "SELECT CASE WHEN value = 1 THEN 'COMMIT' ELSE 'ROLLBACK' END "
            "FROM cte"
        )

        row = uow.fetchone(
            "SELECT goal FROM tasks WHERE task_id = ?", ("T-TEXT",)
        )

    assert row is not None
    assert row[0] == goal
    assert count_tasks(store) == 1


def test_uow_named_parameters_and_executemany_still_work(
    tmp_path: Path,
) -> None:
    store = make_store(tmp_path)

    with store.unit_of_work() as uow:
        row = uow.fetchone("SELECT :value AS value", {"value": 7})
        assert row is not None
        assert int(row["value"]) == 7

        uow.executemany(
            "INSERT INTO tasks("
            "task_id, goal, plan_json, status, created_at, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("T-E1", "goal", "{}", "running", NOW, NOW),
                ("T-E2", "goal", "{}", "running", NOW, NOW),
            ],
        )

    assert count_tasks(store) == 2
