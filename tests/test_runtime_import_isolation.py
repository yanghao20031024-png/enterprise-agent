"""TASK-012 第一阶段：import 隔离测试。"""

import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def run_python(code: str, cwd: Path) -> None:
    env = {
        **os.environ,
        "PYTHONPATH": str(PROJECT_ROOT),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    subprocess.run(
        [sys.executable, "-c", code],
        cwd=cwd,
        env=env,
        check=True,
    )


def test_pure_runtime_modules_do_not_import_sqlite3(tmp_path: Path) -> None:
    """纯接口/模型/租约/迁移模块不得导入 sqlite3。"""

    code = (
        "import sys; "
        "import runtime; "
        "import runtime.interfaces; "
        "import runtime.models; "
        "import runtime.errors; "
        "import runtime.uow; "
        "import runtime.leases; "
        "import runtime.migrations; "
        "assert 'sqlite3' not in sys.modules"
    )

    run_python(code, tmp_path)

    assert list(tmp_path.glob("*.db")) == []
    assert list(tmp_path.glob("*.db-wal")) == []
    assert list(tmp_path.glob("*.db-shm")) == []


def test_sqlite_store_import_does_not_open_database(tmp_path: Path) -> None:
    """允许 sqlite_store 导入 sqlite3，但 import 时不得创建数据库。"""

    code = (
        "import sys; "
        "import runtime.sqlite_store; "
        "assert 'sqlite3' in sys.modules"
    )

    run_python(code, tmp_path)

    assert not (tmp_path / "agent_runtime.db").exists()


def test_core_planner_and_task_executor_remain_isolated(
    tmp_path: Path,
) -> None:
    """现有 core 导入路径不得因本阶段改动而引入 sqlite3。"""

    code = (
        "import sys; "
        "from core.task_executor import TaskExecutor; "
        "from core.planner import TaskPlanner; "
        "assert 'main' not in sys.modules; "
        "assert 'llm_service' not in sys.modules; "
        "assert 'database' not in sys.modules; "
        "assert 'openai' not in sys.modules; "
        "assert 'sqlite3' not in sys.modules"
    )

    run_python(code, tmp_path)

    assert list(tmp_path.glob("*.db")) == []
