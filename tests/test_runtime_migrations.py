"""TASK-012 第一阶段：迁移系统测试。"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from runtime.errors import MigrationError
from runtime.migrations import (
    MigrationRunner,
    MigrationSpec,
    load_default_migrations,
)
from runtime.models import RuntimeMigration
from runtime.sqlite_store import SQLiteRuntimeStore

PROJECT_ROOT = Path(__file__).resolve().parents[1]
NOW = "2026-01-01T00:00:00+00:00"


def make_store(tmp_path: Path) -> SQLiteRuntimeStore:
    store = SQLiteRuntimeStore(tmp_path / "runtime.db")
    store.initialize()
    return store


def insert_task(store: SQLiteRuntimeStore, task_id: str = "T-1") -> None:
    with store.unit_of_work() as uow:
        uow.execute(
            "INSERT INTO tasks("
            "task_id, goal, plan_json, status, created_at, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?)",
            (task_id, "goal", "{}", "running", NOW, NOW),
        )


def test_initial_migration_applies(tmp_path: Path) -> None:
    """1. 初次迁移成功。"""

    store = make_store(tmp_path)
    runner = MigrationRunner(store)

    applied = runner.apply_all()

    assert [record.version for record in applied] == [1]
    assert runner.current_version() == 1
    assert store.schema_version() == 1


def test_repeat_migration_does_not_destroy_data(tmp_path: Path) -> None:
    """2. 重复迁移不重复创建或破坏数据。"""

    store = make_store(tmp_path)
    runner = MigrationRunner(store)
    runner.apply_all()
    insert_task(store, "T-KEEP")

    second = runner.apply_all()

    assert second == []
    assert runner.current_version() == 1

    with store.unit_of_work(immediate=False) as uow:
        row = uow.fetchone(
            "SELECT task_id FROM tasks WHERE task_id = ?", ("T-KEEP",)
        )
    assert row is not None
    assert str(row[0]) == "T-KEEP"


def test_migration_version_is_queryable(tmp_path: Path) -> None:
    """3. 迁移版本正确且可查询。"""

    store = make_store(tmp_path)
    runner = MigrationRunner(store)
    runner.apply_all()

    records = runner.list_applied()

    assert len(records) == 1
    record = records[0]
    assert isinstance(record, RuntimeMigration)
    assert record.version == 1
    assert record.name == "initial_runtime_schema"
    assert record.checksum
    assert record.applied_at is not None
    assert record.applied_at.tzinfo is not None


def test_failed_migration_rolls_back(tmp_path: Path) -> None:
    """4. 中途失败回滚，版本保持在上一个成功迁移。"""

    store = make_store(tmp_path)
    default_specs = list(load_default_migrations())
    broken = MigrationSpec(
        version=2,
        name="broken_migration",
        sql=(
            "CREATE TABLE fail_probe (id INTEGER);"
            "INSERT INTO table_that_does_not_exist VALUES (1);"
        ),
    )

    runner = MigrationRunner(store, migrations=[*default_specs, broken])

    with pytest.raises(MigrationError):
        runner.apply_all()

    assert store.schema_version() == 1

    with store.unit_of_work(immediate=False) as uow:
        row = uow.fetchone(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name = 'fail_probe'"
        )
    assert row is None


def test_checksum_drift_is_rejected(tmp_path: Path) -> None:
    """已应用迁移内容变化会被校验和检测。"""

    store = make_store(tmp_path)
    runner = MigrationRunner(store)
    runner.apply_all()

    original = load_default_migrations()[0]
    changed = MigrationSpec(
        version=original.version,
        name=original.name,
        sql=original.sql + "\n-- changed after apply\n",
    )

    with pytest.raises(MigrationError):
        MigrationRunner(store, migrations=[changed]).apply_all()


def test_version_gap_is_rejected(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    runner = MigrationRunner(
        store,
        migrations=[
            MigrationSpec(version=2, name="gap", sql="SELECT 1;")
        ],
    )

    with pytest.raises(MigrationError):
        runner.apply_all()


def test_duplicate_versions_are_rejected(tmp_path: Path) -> None:
    store = make_store(tmp_path)

    with pytest.raises(ValueError):
        MigrationRunner(
            store,
            migrations=[
                MigrationSpec(1, "a", "SELECT 1;"),
                MigrationSpec(1, "b", "SELECT 2;"),
            ],
        )


def test_migration_spec_validation() -> None:
    for version in (0, -1, True, "1"):
        with pytest.raises(ValueError):
            MigrationSpec(version=version, name="x", sql="SELECT 1;")

    with pytest.raises(ValueError):
        MigrationSpec(version=1, name="", sql="SELECT 1;")

    with pytest.raises(ValueError):
        MigrationSpec(version=1, name="x", sql="   ")


def test_import_does_not_create_or_migrate_database(tmp_path: Path) -> None:
    """5. import 模块不会自动创建数据库或迁移。"""

    code = (
        "import pathlib; "
        "import runtime.migrations; "
        "import runtime.sqlite_store; "
        "assert not pathlib.Path('agent_runtime.db').exists()"
    )
    env = {
        **os.environ,
        "PYTHONPATH": str(PROJECT_ROOT),
        "PYTHONDONTWRITEBYTECODE": "1",
    }

    subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        env=env,
        check=True,
    )

    assert not (tmp_path / "agent_runtime.db").exists()


def test_failed_migration_rolls_back_ddl_dml_and_metadata(
    tmp_path: Path,
) -> None:
    """测试 A：迁移失败后，DDL、DML 和迁移元数据全部回滚。"""

    store = make_store(tmp_path)
    default_specs = list(load_default_migrations())
    broken = MigrationSpec(
        version=2,
        name="broken_with_metadata",
        sql=(
            "CREATE TABLE probe_before (id INTEGER);"
            "INSERT INTO schema_meta(key, value) "
            "VALUES ('schema_version', '2');"
            "INSERT INTO schema_meta(key, value) "
            "VALUES ('migration_2_name', 'broken_with_metadata');"
            "INSERT INTO schema_meta(key, value) "
            "VALUES ('migration_2_checksum', 'deadbeef');"
            "INSERT INTO schema_meta(key, value) "
            "VALUES ('migration_2_applied_at', "
            "'2026-01-01T00:00:00+00:00');"
            "CREATE TABLE probe_after (id INTEGER);"
            "INSERT INTO table_that_does_not_exist VALUES (1);"
        ),
    )

    runner = MigrationRunner(store, migrations=[*default_specs, broken])

    with pytest.raises(MigrationError):
        runner.apply_all()

    assert store.schema_version() == 1

    with store.unit_of_work(immediate=False) as uow:
        for table in ("probe_before", "probe_after"):
            row = uow.fetchone(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name = ?",
                (table,),
            )
            assert row is None

        rows = uow.fetchall(
            "SELECT key, value FROM schema_meta "
            "WHERE key LIKE 'migration_2_%'"
        )
        assert rows == []

        version = uow.fetchone(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'"
        )
        assert version is not None
        assert str(version[0]) == "1"


def test_corrected_migration_can_run_after_failure(tmp_path: Path) -> None:
    """测试 B：失败后使用相同版本号的修正迁移可以正常应用。"""

    store = make_store(tmp_path)
    default_specs = list(load_default_migrations())
    broken = MigrationSpec(
        version=2,
        name="broken_migration",
        sql=(
            "CREATE TABLE fail_probe (id INTEGER);"
            "INSERT INTO table_that_does_not_exist VALUES (1);"
        ),
    )

    with pytest.raises(MigrationError):
        MigrationRunner(
            store, migrations=[*default_specs, broken]
        ).apply_all()

    assert store.schema_version() == 1

    with store.unit_of_work(immediate=False) as uow:
        assert uow.fetchone(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name = 'fail_probe'"
        ) is None
        assert uow.fetchall(
            "SELECT key FROM schema_meta "
            "WHERE key LIKE 'migration_2_%'"
        ) == []

    corrected = MigrationSpec(
        version=2,
        name="corrected_migration",
        sql="CREATE TABLE corrected_v2 (id INTEGER);",
    )
    runner = MigrationRunner(
        store, migrations=[*default_specs, corrected]
    )

    applied = runner.apply_all()

    assert [record.version for record in applied] == [2]
    assert runner.current_version() == 2

    records = runner.list_applied()
    assert [record.version for record in records] == [1, 2]
    assert [record.name for record in records] == [
        "initial_runtime_schema",
        "corrected_migration",
    ]

    with store.unit_of_work(immediate=False) as uow:
        count = uow.fetchone(
            "SELECT COUNT(*) FROM schema_meta "
            "WHERE key = 'migration_2_name'"
        )
    assert count is not None
    assert int(count[0]) == 1


@pytest.mark.parametrize("control", ["COMMIT", "ROLLBACK"])
def test_migration_transaction_control_is_rejected(
    tmp_path: Path, control: str
) -> None:
    """测试 D（迁移层）：事务控制语句必须被拒绝，且不得部分执行。"""

    store = make_store(tmp_path)
    specs = [
        *load_default_migrations(),
        MigrationSpec(
            version=2,
            name="transaction_control",
            sql=(
                "CREATE TABLE tx_probe (id INTEGER);"
                f"{control};"
                "CREATE TABLE tx_after (id INTEGER);"
            ),
        ),
    ]

    with pytest.raises(MigrationError):
        MigrationRunner(store, migrations=specs).apply_all()

    assert store.schema_version() == 1

    with store.unit_of_work(immediate=False) as uow:
        for table in ("tx_probe", "tx_after"):
            assert uow.fetchone(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name = ?",
                (table,),
            ) is None
        assert uow.fetchall(
            "SELECT key FROM schema_meta "
            "WHERE key LIKE 'migration_2_%'"
        ) == []
