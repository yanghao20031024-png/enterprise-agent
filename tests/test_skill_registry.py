"""TASK-008：Skill Registry + LCJ Diagnosis Skill 测试。

全部离线执行：
- 规则分析 / LLM 分析 / 工具 / 证据审查均使用 Mock 或内置模拟实现；
- 不调用真实 DeepSeek API，不读取 .env，不访问数据库。
"""

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from agent.graph import build_graph
from agent.session_graph import build_session_graph
from core.executor import ToolExecutor
from core.skill_executor import SkillExecutor
from core.skill_registry import (
    DuplicateSkillError,
    InvalidSkillSpecError,
    SkillNotFoundError,
    SkillRegistry,
    SkillSpec,
)
from skills import (
    LCJ_DIAGNOSIS_SKILL,
    build_default_skill_registry,
    make_lcj_diagnosis_skill,
)
from tools.registry import build_default_registry

PROJECT_ROOT = Path(__file__).resolve().parents[1]

ISSUE = {
    "ticket_id": "ISSUE-1A2B3C4D",
    "system_name": "LCJ",
    "content": "日历跨天后直播数据不显示",
    "submitted_at": "2026-11-12T10:00:00+08:00",
}

RULE_RESULT = {
    "module": "日历模块",
    "issue_type": "数据异常",
    "priority": "普通",
    "priority_reason": "暂未命中高优先级或低优先级规则。",
    "suggestion": "检查数据查询条件、日期范围和数据同步状态。",
    "troubleshooting_steps": ["确认相关数据是否已成功同步"],
    "source": "系统问题分析 Agent",
}

LLM_RESULT = {
    "problem_summary": "跨天后直播数据不显示",
    "possible_modules": ["日历", "直播数据"],
    "possible_causes": ["跨天查询条件异常"],
    "troubleshooting_steps": ["检查日期范围和查询条件"],
    "confirmed": False,
}


def make_runner(result: dict | None = None) -> Mock:
    return Mock(return_value=result if result is not None else {"ok": True})


def make_skill(**overrides) -> SkillSpec:
    data = {
        "name": "demo_skill",
        "description": "演示技能",
        "when_to_use": "测试时使用",
        "required_tools": (),
        "runner": make_runner(),
        "category": "general",
    }
    data.update(overrides)
    return SkillSpec(**data)


def make_executor(
    skill: SkillSpec | None = None,
    *,
    tool_registry=None,
) -> tuple[SkillRegistry, SkillExecutor, SkillSpec]:
    skill = skill or make_skill()
    registry = SkillRegistry()
    registry.register(skill)
    return registry, SkillExecutor(registry, tool_registry), skill


# ------------------------------------------------------------ SkillSpec


def test_skill_spec_can_be_created():
    """1. SkillSpec 正常创建，字段完整。"""

    runner = make_runner()
    spec = make_skill(runner=runner, category="diagnosis")

    assert spec.name == "demo_skill"
    assert spec.description == "演示技能"
    assert spec.when_to_use == "测试时使用"
    assert spec.required_tools == ()
    assert spec.runner is runner
    assert spec.category == "diagnosis"


def test_invalid_skill_spec_is_rejected():
    """2. 无效 SkillSpec 拒绝创建。"""

    with pytest.raises(InvalidSkillSpecError):
        make_skill(name="")

    with pytest.raises(InvalidSkillSpecError):
        make_skill(name="bad name")

    with pytest.raises(InvalidSkillSpecError):
        make_skill(description="")

    with pytest.raises(InvalidSkillSpecError):
        make_skill(when_to_use="")

    with pytest.raises(InvalidSkillSpecError):
        make_skill(category="")

    with pytest.raises(InvalidSkillSpecError):
        make_skill(runner="not callable")

    with pytest.raises(InvalidSkillSpecError):
        make_skill(required_tools=("query_logs", "query_logs"))

    with pytest.raises(InvalidSkillSpecError):
        make_skill(required_tools=["query_logs"])


def test_skill_name_and_description_are_immutable():
    """SkillSpec 为 frozen dataclass，注册后不可随意修改。"""

    spec = make_skill()

    with pytest.raises(Exception):
        spec.name = "changed"  # type: ignore[misc]


# -------------------------------------------------------------- Registry


def test_register_skill():
    """3. 正常注册技能。"""

    registry = SkillRegistry()
    spec = make_skill()

    registered = registry.register(spec)

    assert registered is spec
    assert registry.has("demo_skill") is True
    assert len(registry) == 1


def test_duplicate_skill_is_rejected():
    """4. 重复注册同名技能被拒绝，保留原技能。"""

    registry = SkillRegistry()
    original = make_skill()
    registry.register(original)

    with pytest.raises(DuplicateSkillError):
        registry.register(make_skill(description="另一个同名技能"))

    assert registry.get("demo_skill") is original
    assert len(registry) == 1


def test_get_skill():
    """5. 正常查询技能。"""

    registry = SkillRegistry()
    spec = make_skill()
    registry.register(spec)

    assert registry.get("demo_skill") is spec


def test_get_unknown_skill_raises():
    """6. 未注册技能查询失败，异常类型可识别。"""

    registry = SkillRegistry()

    with pytest.raises(SkillNotFoundError):
        registry.get("ghost_skill")

    assert registry.has("ghost_skill") is False


def test_list_skills_is_sorted():
    """7. list_skills 按名称排序。"""

    registry = SkillRegistry()
    registry.register(make_skill(name="skill_b"))
    registry.register(make_skill(name="skill_a"))

    assert [spec.name for spec in registry.list_skills()] == [
        "skill_a",
        "skill_b",
    ]


def test_register_rejects_non_skill_objects():
    """注册入口拒绝非 SkillSpec 对象。"""

    registry = SkillRegistry()
    runner = make_runner()

    with pytest.raises(InvalidSkillSpecError):
        registry.register(runner)  # type: ignore[arg-type]

    runner.assert_not_called()


# -------------------------------------------------------------- Executor


def test_execute_skill_successfully():
    """8. 正常执行技能，runner 收到输入字典。"""

    runner = make_runner({"answer": 42})
    _, executor, _ = make_executor(make_skill(runner=runner))

    outcome = executor.execute("demo_skill", {"question": "你好"})

    assert outcome["success"] is True
    assert outcome["skill_name"] == "demo_skill"
    assert outcome["result"] == {"answer": 42}
    assert outcome["error"] is None
    runner.assert_called_once_with({"question": "你好"})


def test_missing_required_tools_rejects_execution():
    """9. 缺少依赖工具时拒绝执行，runner 不被调用。"""

    runner = make_runner()
    skill = make_skill(required_tools=("query_logs", "ghost_tool"), runner=runner)
    tool_registry = build_default_registry()  # 只有三个真实工具
    _, executor, _ = make_executor(skill, tool_registry=tool_registry)

    outcome = executor.execute("demo_skill", {})

    assert outcome["success"] is False
    assert outcome["result"] is None
    assert "缺少依赖工具" in outcome["error"]
    assert "ghost_tool" in outcome["error"]
    runner.assert_not_called()


def test_missing_tool_registry_rejects_execution():
    """未提供工具注册表时，有依赖的技能也不能执行。"""

    runner = make_runner()
    _, executor, _ = make_executor(
        make_skill(required_tools=("query_logs",), runner=runner)
    )

    outcome = executor.execute("demo_skill", {})

    assert outcome["success"] is False
    assert "缺少工具注册表" in outcome["error"]
    runner.assert_not_called()


def test_runner_exception_is_structured():
    """10. runner 抛异常时返回结构化失败。"""

    runner = Mock(side_effect=RuntimeError("模型服务不可用"))
    _, executor, _ = make_executor(make_skill(runner=runner))

    outcome = executor.execute("demo_skill", {})

    assert outcome["success"] is False
    assert outcome["result"] is None
    assert "技能执行异常" in outcome["error"]
    assert "模型服务不可用" in outcome["error"]


def test_unknown_skill_cannot_be_executed():
    """11. 未注册技能不会执行，也不存在字符串动态导入通道。"""

    registry = SkillRegistry()
    runner = make_runner()
    registry.register(make_skill(runner=runner))
    executor = SkillExecutor(registry)

    outcome = executor.execute("os.system", {})

    assert outcome["success"] is False
    assert outcome["error"] == "未注册的技能：os.system"
    assert registry.has("os.system") is False
    runner.assert_not_called()


def test_non_dict_input_is_rejected():
    """输入不是字典时拒绝执行。"""

    runner = make_runner()
    _, executor, _ = make_executor(make_skill(runner=runner))

    outcome = executor.execute("demo_skill", ["not", "a", "dict"])  # type: ignore[arg-type]

    assert outcome["success"] is False
    assert "输入必须是字典" in outcome["error"]
    runner.assert_not_called()


def test_runner_must_return_dict():
    """runner 返回非字典时视为失败。"""

    _, executor, _ = make_executor(make_skill(runner=Mock(return_value="ok")))

    outcome = executor.execute("demo_skill", {})

    assert outcome["success"] is False
    assert "技能返回值必须是字典" in outcome["error"]


# ------------------------------------------------- LCJ Diagnosis Skill


def test_lcj_skill_preserves_graph_result():
    """12. LCJ 技能执行后保留原始 Graph 结果结构。"""

    tool_registry = build_default_registry()
    registry = build_default_skill_registry(
        rule_analyzer=Mock(return_value=dict(RULE_RESULT)),
        llm_analyzer=Mock(return_value=dict(LLM_RESULT)),
    )
    executor = SkillExecutor(registry, tool_registry)

    outcome = executor.execute(LCJ_DIAGNOSIS_SKILL, {"issue": dict(ISSUE)})

    assert outcome["success"] is True
    result = outcome["result"]

    assert result["rule_analysis"] == RULE_RESULT
    assert result["llm_analysis"] == LLM_RESULT
    assert len(result["evidence"]) == 3
    assert [item["kind"] for item in result["evidence"]] == [
        "log",
        "db_query",
        "metric",
    ]
    assert result["evidence_review"]["status"] == "invalid"
    assert result["workflow"]["stage"] == "evidence_reviewed"
    assert result["workflow"]["current_node"] == "evidence_review"


def test_lcj_skill_calls_existing_build_graph():
    """13. LCJ Diagnosis Skill 确实调用现有 build_graph()。"""

    fake_graph = Mock()
    fake_graph.invoke.return_value = {"workflow": {"stage": "evidence_reviewed"}}
    fake_builder = Mock(return_value=fake_graph)

    with patch("skills.lcj_diagnosis.build_graph", fake_builder):
        registry = build_default_skill_registry()
        executor = SkillExecutor(registry, build_default_registry())

        outcome = executor.execute(
            LCJ_DIAGNOSIS_SKILL,
            {"issue": dict(ISSUE)},
        )

    assert outcome["success"] is True
    assert outcome["result"] == {"workflow": {"stage": "evidence_reviewed"}}
    fake_builder.assert_called_once()
    fake_graph.invoke.assert_called_once()


def test_lcj_skill_uses_tool_executor():
    """14. LCJ 技能执行工具时必须经过 ToolExecutor，不能绕过。"""

    original_execute = ToolExecutor.execute
    called_tools: list[str] = []

    def spy(self, tool_name, args=None):
        called_tools.append(tool_name)
        return original_execute(self, tool_name, args)

    registry = build_default_skill_registry(
        rule_analyzer=Mock(return_value=dict(RULE_RESULT)),
        llm_analyzer=Mock(return_value=dict(LLM_RESULT)),
    )
    executor = SkillExecutor(registry, build_default_registry())

    with patch.object(ToolExecutor, "execute", autospec=True, side_effect=spy):
        outcome = executor.execute(
            LCJ_DIAGNOSIS_SKILL,
            {"issue": dict(ISSUE)},
        )

    assert outcome["success"] is True
    assert called_tools == [
        "query_logs",
        "query_live_data",
        "query_sync_records",
    ]


def test_lcj_skill_requires_valid_issue():
    """缺少 issue.content 时由 runner 明确拒绝。"""

    executor = SkillExecutor(build_default_skill_registry(), build_default_registry())

    outcome = executor.execute(LCJ_DIAGNOSIS_SKILL, {"issue": {"content": ""}})

    assert outcome["success"] is False
    assert "issue.content" in outcome["error"]


def test_default_skill_registry_contains_only_lcj():
    """默认注册表只包含 LCJ 诊断技能，且重复构建不会互相影响。"""

    first = build_default_skill_registry()
    second = build_default_skill_registry()

    assert [skill.name for skill in first.list_skills()] == [LCJ_DIAGNOSIS_SKILL]
    assert len(first) == 1
    assert len(second) == 1
    assert first is not second


def test_injected_runner_is_used():
    """支持注入测试用 runner。"""

    runner = make_runner({"injected": True})
    registry = build_default_skill_registry(runner=runner)

    outcome = SkillExecutor(registry, build_default_registry()).execute(
        LCJ_DIAGNOSIS_SKILL,
        {"issue": dict(ISSUE)},
    )

    assert outcome["result"] == {"injected": True}
    runner.assert_called_once()


# ------------------------------------------- 会话模块与导入隔离


def test_session_graph_is_unaffected():
    """15. 对话 Session Graph 不受技能注册中心影响。"""

    session_graph = build_session_graph()
    result = session_graph.invoke(
        {
            "messages": [
                {
                    "role": "user",
                    "content": "你好",
                    "created_at": "2026-11-12T10:00:00+08:00",
                }
            ]
        }
    )

    assert result["messages"][-1]["role"] == "assistant"
    nodes = set(session_graph.get_graph().nodes)
    assert "chat" in nodes
    assert LCJ_DIAGNOSIS_SKILL not in nodes

    # LCJ 图本身也未增加技能节点
    lcj_nodes = set(build_graph().get_graph().nodes)
    assert LCJ_DIAGNOSIS_SKILL not in lcj_nodes


def test_skill_modules_do_not_import_business_services():
    """导入技能模块不会加载 main / llm_service / database / openai。"""

    code = (
        "import sys; "
        "import skills; "
        "from core.skill_executor import SkillExecutor; "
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
