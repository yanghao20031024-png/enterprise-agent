"""TASK-012 第一阶段：SQLite RuntimeStore 测试。

全部使用 pytest tmp_path，不触碰 enterprise_agent.db。
"""

from pathlib import Path

import pytest

from runtime.errors import PersistenceError
from runtime.migrations import MigrationRunner
from runtime.sqlite_store import SQLiteRuntimeStore

PROJECT_ROOT = Path(__file__).resolve().parents[1]
NOW = "2026-01-01T00:00:00+00:00"


def make_store(tmp_path: Path, name: str = "runtime.db") -> SQLiteRuntimeStore:
    store = SQLiteRuntimeStore(tmp_path / name)
    store.initialize()
    MigrationRunner(store).apply_all()
    return store


def insert_task(store: SQLiteRuntimeStore, task_id: str = "T-1") -> None:
    with store.unit_of_work() as uow:
        uow.execute(
            "INSERT INTO tasks("
            "task_id, goal, plan_json, status, created_at, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?)",
            (task_id, "goal", "{}", "running", NOW, NOW),
        )


def test_create_temp_runtime_db(tmp_path: Path) -> None:
    """1. 可以创建临时 Runtime DB。"""

    db_path = tmp_path / "runtime.db"
    store = SQLiteRuntimeStore(db_path)

    assert not db_path.exists()
    store.initialize()

    assert db_path.exists()
    assert store.db_path == str(db_path)
    assert store.closed is False


def test_does_not_touch_enterprise_agent_db(tmp_path: Path) -> None:
    """2. 不会触碰 enterprise_agent.db。"""

    protected = PROJECT_ROOT / "enterprise_agent.db"
    if not protected.exists():
        pytest.skip("项目根目录不存在 enterprise_agent.db")

    before = protected.stat().st_mtime_ns

    store = make_store(tmp_path)
    insert_task(store)
    with store.unit_of_work(immediate=False) as uow:
        uow.fetchone("SELECT COUNT(*) FROM tasks")

    assert protected.stat().st_mtime_ns == before


def test_required_tables_exist(tmp_path: Path) -> None:
    """迁移后基础表存在。"""

    store = make_store(tmp_path)

    with store.unit_of_work(immediate=False) as uow:
        rows = uow.fetchall(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )

    names = {str(row[0]) for row in rows}
    assert {
        "schema_meta",
        "tasks",
        "task_steps",
        "task_leases",
        "audit_events",
    } <= names


def test_foreign_keys_are_enforced(tmp_path: Path) -> None:
    """3. 外键约束有效。"""

    store = make_store(tmp_path)

    with pytest.raises(PersistenceError):
        with store.unit_of_work() as uow:
            uow.execute(
                "INSERT INTO task_steps("
                "task_id, step_index, step_id, skill_name, status, updated_at"
                ") VALUES (?, ?, ?, ?, ?, ?)",
                ("missing-task", 0, "s1", "demo", "pending", NOW),
            )

    with store.unit_of_work(immediate=False) as uow:
        row = uow.fetchone("SELECT COUNT(*) FROM task_steps")
    assert int(row[0]) == 0


def test_each_connection_has_required_pragmas(tmp_path: Path) -> None:
    """4. 每个连接均设置必要 PRAGMA。"""

    store = make_store(tmp_path)

    with store.unit_of_work(immediate=False) as uow:
        foreign_keys = int(uow.fetchone("PRAGMA foreign_keys")[0])
        busy_timeout = int(uow.fetchone("PRAGMA busy_timeout")[0])
        synchronous = int(uow.fetchone("PRAGMA synchronous")[0])
        journal_mode = str(uow.fetchone("PRAGMA journal_mode")[0]).lower()

    assert foreign_keys == 1
    assert busy_timeout == 5000
    assert synchronous == 2  # FULL
    assert journal_mode == "wal"


def test_close_releases_store_and_rejects_new_work(tmp_path: Path) -> None:
    """5. 关闭连接后资源释放，且不能创建新事务。"""

    store = make_store(tmp_path)

    uow = store.unit_of_work()
    with uow:
        assert uow.in_transaction is True
        assert uow.closed is False

    assert uow.in_transaction is False
    assert uow.closed is True

    store.close()
    assert store.closed is True

    with pytest.raises(PersistenceError):
        store.unit_of_work()

    # 幂等
    store.close()


def test_initialize_creates_nested_parent_directory(tmp_path: Path) -> None:
    """初始化会创建缺失的父目录。"""

    db_path = tmp_path / "nested" / "deeper" / "runtime.db"
    store = SQLiteRuntimeStore(db_path)
    store.initialize()

    assert db_path.exists()


def test_initialize_is_idempotent(tmp_path: Path) -> None:
    """重复 initialize 不会破坏数据库。"""

    store = make_store(tmp_path)
    insert_task(store)

    store.initialize()

    with store.unit_of_work(immediate=False) as uow:
        row = uow.fetchone("SELECT COUNT(*) FROM tasks")
    assert int(row[0]) == 1


def test_memory_database_is_rejected() -> None:
    """每个 UnitOfWork 使用独立连接，因此拒绝 :memory:。"""

    with pytest.raises(ValueError):
        SQLiteRuntimeStore(":memory:")


def test_invalid_busy_timeout_is_rejected(tmp_path: Path) -> None:
    for value in (0, -1, True, 1.5, "5000"):
        with pytest.raises(ValueError):
            SQLiteRuntimeStore(tmp_path / "runtime.db", busy_timeout_ms=value)
