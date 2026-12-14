"""TASK-007：Tool Registry + Executor 测试。

全部离线执行：
- 只使用内置模拟工具与 Mock handler；
- 不调用任何真实外部 API，不读取 .env，不访问数据库。
"""

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from agent.nodes import make_investigate_node
from core.executor import ToolExecutor
from core.registry import (
    DuplicateToolError,
    InvalidToolSpecError,
    ToolNotFoundError,
    ToolRegistry,
    ToolSpec,
)
from tools.registry import (
    QUERY_INVENTORY_TOOL,
    QUERY_KNOWLEDGE_TOOL,
    QUERY_LOGISTICS_TOOL,
    QUERY_LIVE_DATA_TOOL,
    QUERY_LOGS_TOOL,
    QUERY_ORDERS_TOOL,
    QUERY_SYNC_RECORDS_TOOL,
    build_default_registry,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]

ISSUE_CONTENT = "日历跨天后直播数据不显示"


def make_handler(summary: str = "模拟结果") -> Mock:
    """构造一个返回成功结果的 handler。"""

    return Mock(
        return_value={
            "success": True,
            "source": "demo（模拟）",
            "summary": summary,
            "error": None,
        }
    )


def make_spec(**overrides) -> ToolSpec:
    """构造一个默认可用的只读 ToolSpec。"""

    data = {
        "name": "demo_read",
        "description": "演示用只读工具",
        "handler": make_handler(),
        "risk_level": "read",
        "required_args": ("question",),
    }
    data.update(overrides)
    return ToolSpec(**data)


def make_executor(**overrides) -> tuple[ToolRegistry, ToolExecutor, Mock]:
    """构造带单个只读工具的注册表与执行器。"""

    spec = make_spec(**overrides)
    registry = ToolRegistry()
    registry.register(spec)
    return registry, ToolExecutor(registry), spec.handler


# ---------------------------------------------------------------- Registry


def test_register_tool_successfully():
    """1. 可以成功注册工具，并可查询到。"""

    spec = make_spec()
    registry = ToolRegistry()

    registered = registry.register(spec)

    assert registered is spec
    assert registry.has("demo_read") is True
    assert len(registry) == 1


def test_duplicate_name_is_rejected():
    """2. 重复注册同名工具被拒绝，且保留原工具。"""

    registry = ToolRegistry()
    original = make_spec()
    registry.register(original)

    duplicate = make_spec(description="另一个同名工具")

    with pytest.raises(DuplicateToolError):
        registry.register(duplicate)

    assert registry.get("demo_read") is original
    assert len(registry) == 1


def test_get_registered_tool():
    """3. 按名称查询已注册工具，返回同一 ToolSpec。"""

    spec = make_spec()
    registry = ToolRegistry()
    registry.register(spec)

    found = registry.get("demo_read")

    assert found is spec
    assert found.name == "demo_read"
    assert found.risk_level == "read"
    assert found.required_args == ("question",)
    assert callable(found.handler)


def test_get_unknown_tool_raises():
    """4. 查询不存在的工具时抛出可识别的 ToolNotFoundError。"""

    registry = ToolRegistry()

    with pytest.raises(ToolNotFoundError):
        registry.get("not_registered")

    assert registry.has("not_registered") is False


def test_list_tools_is_sorted():
    """5. 工具列表按名称排序且内容正确。"""

    registry = ToolRegistry()
    registry.register(make_spec(name="tool_b", description="B 工具"))
    registry.register(make_spec(name="tool_a", description="A 工具"))

    names = [spec.name for spec in registry.list_tools()]

    assert names == ["tool_a", "tool_b"]


def test_invalid_specs_are_rejected():
    """注册入口拒绝空名称、非法风险等级、不可调用 handler。"""

    with pytest.raises(InvalidToolSpecError):
        make_spec(name="")

    with pytest.raises(InvalidToolSpecError):
        make_spec(name="bad name")

    with pytest.raises(InvalidToolSpecError):
        make_spec(risk_level="admin")

    with pytest.raises(InvalidToolSpecError):
        make_spec(handler="not callable")

    with pytest.raises(InvalidToolSpecError):
        make_spec(required_args=("question", "question"))

    with pytest.raises(InvalidToolSpecError):
        make_spec(optional_args=("question",))


# ---------------------------------------------------------------- Executor


def test_executor_runs_read_tool():
    """6. Executor 正常执行只读工具并返回标准结果。"""

    registry, executor, handler = make_executor()

    outcome = executor.execute("demo_read", {"question": ISSUE_CONTENT})

    assert outcome["success"] is True
    assert outcome["tool_name"] == "demo_read"
    assert outcome["risk_level"] == "read"
    assert outcome["error"] is None
    assert outcome["result"]["summary"] == "模拟结果"
    handler.assert_called_once_with(ISSUE_CONTENT)


def test_missing_required_argument_is_rejected():
    """7. 缺少必填参数时拒绝执行，handler 不会被调用。"""

    registry, executor, handler = make_executor()

    outcome = executor.execute("demo_read", {})

    assert outcome["success"] is False
    assert outcome["result"] is None
    assert "缺少必填参数" in outcome["error"]
    assert "question" in outcome["error"]
    handler.assert_not_called()


def test_unknown_argument_is_rejected():
    """8. 传入未知参数时拒绝执行。"""

    registry, executor, handler = make_executor()

    outcome = executor.execute(
        "demo_read",
        {"question": ISSUE_CONTENT, "sql": "DROP TABLE tickets"},
    )

    assert outcome["success"] is False
    assert "未知参数" in outcome["error"]
    assert "sql" in outcome["error"]
    handler.assert_not_called()


def test_non_dict_arguments_are_rejected():
    """参数不是字典时拒绝执行。"""

    registry, executor, handler = make_executor()

    outcome = executor.execute("demo_read", ["question"])  # type: ignore[arg-type]

    assert outcome["success"] is False
    assert "参数必须是字典" in outcome["error"]
    handler.assert_not_called()


def test_handler_exception_is_structured():
    """9. handler 抛异常时返回结构化失败，不向上抛出。"""

    handler = Mock(side_effect=RuntimeError("日志服务不可用"))
    registry, executor, _ = make_executor(handler=handler)

    outcome = executor.execute("demo_read", {"question": ISSUE_CONTENT})

    assert outcome["success"] is False
    assert outcome["result"] is None
    assert "执行异常" in outcome["error"]
    assert "日志服务不可用" in outcome["error"]


def test_tool_reported_failure_is_propagated():
    """工具自身返回 success=False 时，执行结果同样为失败。"""

    handler = Mock(
        return_value={
            "success": False,
            "source": "demo（模拟）",
            "summary": "查询失败",
            "error": "TimeoutError: 模拟超时",
        }
    )
    registry, executor, _ = make_executor(handler=handler)

    outcome = executor.execute("demo_read", {"question": ISSUE_CONTENT})

    assert outcome["success"] is False
    assert outcome["result"]["summary"] == "查询失败"
    assert "模拟超时" in outcome["error"]


def test_write_tool_is_denied():
    """10. write 级工具默认拒绝执行。"""

    handler = make_handler()
    registry, executor, _ = make_executor(
        name="demo_write",
        risk_level="write",
        handler=handler,
    )

    outcome = executor.execute("demo_write", {"question": ISSUE_CONTENT})

    assert outcome["success"] is False
    assert outcome["risk_level"] == "write"
    assert "权限拒绝" in outcome["error"]
    handler.assert_not_called()


def test_destructive_tool_is_denied():
    """11. destructive 级工具默认拒绝执行。"""

    handler = make_handler()
    registry, executor, _ = make_executor(
        name="demo_destructive",
        risk_level="destructive",
        handler=handler,
    )

    outcome = executor.execute(
        "demo_destructive",
        {"question": ISSUE_CONTENT},
    )

    assert outcome["success"] is False
    assert outcome["risk_level"] == "destructive"
    assert "权限拒绝" in outcome["error"]
    handler.assert_not_called()


def test_unknown_tool_cannot_be_executed():
    """12. 不存在的工具不能被执行。"""

    registry, executor, handler = make_executor()

    outcome = executor.execute("not_registered", {"question": ISSUE_CONTENT})

    assert outcome["success"] is False
    assert outcome["risk_level"] == ""
    assert "未注册的工具" in outcome["error"]
    handler.assert_not_called()


def test_unregistered_function_cannot_be_executed():
    """13. 未经注册的函数/模块路径不能被执行（显式白名单）。"""

    registry, executor, handler = make_executor()

    before = set(registry.list_tools())

    outcome = executor.execute(
        "os.system",
        {"question": "echo hi"},
    )

    assert outcome["success"] is False
    assert "未注册的工具" in outcome["error"]
    assert registry.has("os.system") is False
    assert set(registry.list_tools()) == before

    # 也不能把裸函数当作“工具”塞给注册表
    with pytest.raises(InvalidToolSpecError):
        registry.register(handler)  # type: ignore[arg-type]

    handler.assert_not_called()


# ------------------------------------------------- 与现有 LCJ 工具/节点兼容


def test_default_registry_contains_expected_readonly_tools():
    """默认注册表只包含白名单里的只读工具，且全部满足只读契约。

    注意这个测试的用意是"有没有多出不该有的工具"，
    所以白名单里新增工具时，这里必须同步——这是有意设计的回归点。
    """

    registry = build_default_registry()

    specs = {spec.name: spec for spec in registry.list_tools()}

    assert set(specs) == {
        QUERY_LOGS_TOOL,
        QUERY_LIVE_DATA_TOOL,
        QUERY_SYNC_RECORDS_TOOL,
        QUERY_KNOWLEDGE_TOOL,
        QUERY_ORDERS_TOOL,
        QUERY_LOGISTICS_TOOL,
        QUERY_INVENTORY_TOOL,
    }
    assert all(spec.risk_level == "read" for spec in specs.values())
    assert all(spec.required_args == ("question",) for spec in specs.values())
    assert all(spec.description for spec in specs.values())


def test_executor_runs_real_mock_log_tool():
    """通过 Executor 执行真实模拟日志工具，返回结构保持不变。"""

    executor = ToolExecutor(build_default_registry())

    outcome = executor.execute(QUERY_LOGS_TOOL, {"question": ISSUE_CONTENT})

    assert outcome["success"] is True
    assert outcome["tool_name"] == QUERY_LOGS_TOOL
    assert outcome["result"]["source"] == "calendar-service.log（模拟）"
    assert outcome["result"]["records"]
    assert outcome["result"]["error"] is None


def test_investigate_node_uses_executor_with_injection():
    """14. investigate 节点经 Executor 调用注入工具，证据结构保持不变。"""

    log_mock = Mock(
        return_value={
            "success": True,
            "source": "calendar-service.log（模拟）",
            "summary": "命中 1 条模拟日志",
            "records": [],
            "error": None,
        }
    )
    investigate = make_investigate_node(log_tool=log_mock)

    evidence = investigate({"issue": {"content": ISSUE_CONTENT}})["evidence"]

    assert len(evidence) == 3
    assert {item["kind"] for item in evidence} == {"log", "db_query", "metric"}
    # 必填参数按位置传递，保持旧调用方式
    log_mock.assert_called_once_with(ISSUE_CONTENT)

    log_evidence = next(item for item in evidence if item["kind"] == "log")
    assert log_evidence["success"] is True
    assert log_evidence["source"] == "calendar-service.log（模拟）"
    assert log_evidence["summary"] == "命中 1 条模拟日志"
    assert log_evidence["evidence_id"].startswith("E-")


def test_core_package_imports_no_business_modules():
    """15. 导入 core 不会加载业务模块或外部 SDK。"""

    code = (
        "import sys; "
        "import core; "
        "from core.executor import ToolExecutor; "
        "assert 'main' not in sys.modules; "
        "assert 'llm_service' not in sys.modules; "
        "assert 'database' not in sys.modules; "
        "assert 'openai' not in sys.modules"
    )

    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    subprocess.run(
        [sys.executable, "-c", code],
        cwd=PROJECT_ROOT,
        env=env,
        check=True,
    )
