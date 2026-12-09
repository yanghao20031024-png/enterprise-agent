"""TASK-009：Planner + 有界任务执行测试。

全部离线执行：
- 技能 runner 使用 Mock；
- LCJ 技能使用 Mock 的规则/模型分析与内置模拟工具；
- 不调用真实 DeepSeek API，不读取 .env，不写数据库。
"""

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from agent.session_graph import build_session_graph
from core.executor import ToolExecutor
from core.planner import PlanGenerationError, TaskPlanner
from core.skill_executor import SkillExecutor
from core.skill_registry import SkillRegistry, SkillSpec
from core.task_executor import TaskExecutor
from core.task_models import (
    InvalidTaskPlanError,
    PlanStep,
    TaskPlan,
)
from core.registry import ToolRegistry, ToolSpec
from skills import LCJ_DIAGNOSIS_SKILL, build_default_skill_registry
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


def ok_runner(result: dict | None = None) -> Mock:
    return Mock(return_value=result if result is not None else {"ok": True})


def fail_runner(message: str = "boom") -> Mock:
    return Mock(side_effect=RuntimeError(message))


def make_skill(name: str, runner) -> SkillSpec:
    return SkillSpec(
        name=name,
        description=f"{name} 测试技能",
        when_to_use="测试",
        required_tools=(),
        runner=runner,
    )


def make_skill_registry(*skills: SkillSpec) -> SkillRegistry:
    registry = SkillRegistry()
    for skill in skills:
        registry.register(skill)
    return registry


def make_skill_executor(*skills: SkillSpec) -> tuple[SkillExecutor, SkillRegistry]:
    registry = make_skill_registry(*skills)
    return SkillExecutor(registry), registry


def step(
    step_id: str,
    skill_name: str,
    input_data: dict | None = None,
) -> PlanStep:
    return PlanStep(
        step_id=step_id,
        skill_name=skill_name,
        input_data=input_data or {},
    )


def make_plan(
    steps: list[PlanStep],
    *,
    max_steps: int | None = None,
    stop_on_failure: bool = True,
    goal: str = "测试目标",
) -> TaskPlan:
    return TaskPlan(
        task_id="TASK-TEST0001",
        goal=goal,
        steps=tuple(steps),
        max_steps=max_steps if max_steps is not None else len(steps),
        stop_on_failure=stop_on_failure,
    )


# ------------------------------------------------------------------ Planner


def test_plan_single_skill_from_context():
    """1. 正常生成单技能计划。"""

    registry = make_skill_registry(make_skill("demo_ok", ok_runner()))
    planner = TaskPlanner(registry)

    plan = planner.plan(
        goal="分析 LCJ 日历跨天后直播数据不显示",
        context={
            "skill_name": "demo_ok",
            "input_data": {"issue": {"content": "直播数据不显示"}},
        },
    )

    assert plan.goal == "分析 LCJ 日历跨天后直播数据不显示"
    assert plan.task_id.startswith("TASK-")
    assert plan.max_steps == 1
    assert plan.stop_on_failure is True
    assert len(plan.steps) == 1

    single = plan.steps[0]
    assert single.skill_name == "demo_ok"
    assert single.step_id == "step-1"
    assert single.input_data == {"issue": {"content": "直播数据不显示"}}
    assert single.required is True


def test_plan_rejects_empty_goal():
    """2. 空 goal 被拒绝。"""

    planner = TaskPlanner(make_skill_registry(make_skill("demo_ok", ok_runner())))

    with pytest.raises(InvalidTaskPlanError):
        planner.plan("")

    with pytest.raises(InvalidTaskPlanError):
        planner.plan("   ")


def test_default_planner_requires_explicit_skill():
    """默认规划器不猜测业务操作，必须显式指定 skill_name。"""

    planner = TaskPlanner(make_skill_registry(make_skill("demo_ok", ok_runner())))

    with pytest.raises(InvalidTaskPlanError):
        planner.plan("帮我看看系统")


def test_planner_fn_exception_is_wrapped():
    """3. planner_fn 异常被包装成可识别错误。"""

    def broken_planner(goal, context):
        raise RuntimeError("规划服务不可用")

    planner = TaskPlanner(
        make_skill_registry(make_skill("demo_ok", ok_runner())),
        planner_fn=broken_planner,
    )

    with pytest.raises(PlanGenerationError) as excinfo:
        planner.plan("测试目标")

    assert "规划函数执行失败" in str(excinfo.value)
    assert "规划服务不可用" in str(excinfo.value)


def test_planner_rejects_invalid_plan_structure():
    """4. 返回非法计划被拒绝。"""

    registry = make_skill_registry(make_skill("demo_ok", ok_runner()))

    with pytest.raises(PlanGenerationError):
        TaskPlanner(registry, planner_fn=lambda g, c: "不是计划").plan("目标")

    with pytest.raises(InvalidTaskPlanError):
        TaskPlanner(registry, planner_fn=lambda g, c: {"steps": "不是列表"}).plan(
            "目标"
        )

    with pytest.raises(InvalidTaskPlanError):
        TaskPlanner(
            registry,
            planner_fn=lambda g, c: {"steps": ["不是字典"]},
        ).plan("目标")


def test_plan_rejects_unknown_skill():
    """5. 引用不存在的 Skill 被拒绝。"""

    planner = TaskPlanner(make_skill_registry(make_skill("demo_ok", ok_runner())))

    with pytest.raises(InvalidTaskPlanError) as excinfo:
        planner.plan(
            "目标",
            context={"skill_name": "ghost_skill"},
        )

    assert "不存在的技能" in str(excinfo.value)


def test_plan_rejects_too_many_steps():
    """6. 超过最大步骤数被拒绝。"""

    registry = make_skill_registry(make_skill("demo_ok", ok_runner()))

    def many_steps(goal, context):
        return {
            "steps": [
                {"step_id": f"step-{index}", "skill_name": "demo_ok"}
                for index in range(1, 7)
            ],
            "max_steps": 6,
        }

    planner = TaskPlanner(registry, planner_fn=many_steps, max_steps_limit=5)

    with pytest.raises(InvalidTaskPlanError) as excinfo:
        planner.plan("目标")

    assert "超过系统上限" in str(excinfo.value)

    # max_steps 声明超过上限同样拒绝
    def oversized_max(goal, context):
        return {
            "steps": [{"step_id": "step-1", "skill_name": "demo_ok"}],
            "max_steps": 99,
        }

    planner = TaskPlanner(registry, planner_fn=oversized_max, max_steps_limit=5)
    with pytest.raises(InvalidTaskPlanError):
        planner.plan("目标")

    # 非正整数 max_steps 同样拒绝
    planner = TaskPlanner(
        registry,
        planner_fn=lambda g, c: {
            "steps": [{"step_id": "step-1", "skill_name": "demo_ok"}],
            "max_steps": 0,
        },
    )
    with pytest.raises(InvalidTaskPlanError):
        planner.plan("目标")


def test_plan_rejects_duplicate_step_ids():
    """7. 重复 step_id 被拒绝。"""

    registry = make_skill_registry(make_skill("demo_ok", ok_runner()))

    def duplicate_steps(goal, context):
        return {
            "steps": [
                {"step_id": "dup", "skill_name": "demo_ok"},
                {"step_id": "dup", "skill_name": "demo_ok"},
            ],
            "max_steps": 2,
        }

    planner = TaskPlanner(registry, planner_fn=duplicate_steps)

    with pytest.raises(InvalidTaskPlanError):
        planner.plan("目标")


def test_plan_rejects_empty_steps():
    """8. 空步骤被拒绝。"""

    registry = make_skill_registry(make_skill("demo_ok", ok_runner()))

    planner = TaskPlanner(
        registry,
        planner_fn=lambda g, c: {"steps": []},
    )

    with pytest.raises(InvalidTaskPlanError) as excinfo:
        planner.plan("目标")

    assert "不能为空" in str(excinfo.value)


# ------------------------------------------------------------ Task Executor


def test_execute_single_skill_success():
    """9. 正常执行一个 Skill。"""

    runner = ok_runner({"answer": 42})
    skill_executor, _ = make_skill_executor(make_skill("demo_ok", runner))
    executor = TaskExecutor(skill_executor)

    result = executor.execute(make_plan([step("s1", "demo_ok")], goal="单步任务"))

    assert result.status == "success"
    assert result.completed_steps == 1
    assert result.failed_steps == 0
    assert result.error is None
    assert len(result.step_results) == 1
    assert result.step_results[0].status == "success"
    assert result.step_results[0].result == {"answer": 42}
    assert result.task_id == "TASK-TEST0001"
    assert result.goal == "单步任务"
    runner.assert_called_once()


def test_execute_multiple_skills_in_order():
    """10. 按顺序执行多个 Skill。"""

    calls: list[str] = []

    def record(name):
        def runner(input_data):
            calls.append(name)
            return {"skill": name}

        return runner

    skill_executor, _ = make_skill_executor(
        make_skill("skill_a", record("a")),
        make_skill("skill_b", record("b")),
        make_skill("skill_c", record("c")),
    )
    executor = TaskExecutor(skill_executor)

    plan = make_plan(
        [step("s1", "skill_a"), step("s2", "skill_b"), step("s3", "skill_c")]
    )
    result = executor.execute(plan)

    assert calls == ["a", "b", "c"]
    assert result.status == "success"
    assert [item.step_id for item in result.step_results] == ["s1", "s2", "s3"]


def test_stop_on_failure_skips_remaining_steps():
    """11. stop_on_failure=True：失败后后续步骤 skipped，不再执行。"""

    second = ok_runner()
    skill_executor, _ = make_skill_executor(
        make_skill("skill_bad", fail_runner("第一步失败")),
        make_skill("skill_ok", second),
    )
    executor = TaskExecutor(skill_executor)

    plan = make_plan(
        [step("s1", "skill_bad"), step("s2", "skill_ok")],
        stop_on_failure=True,
    )
    result = executor.execute(plan)

    assert result.status == "failed"
    assert [item.status for item in result.step_results] == ["failed", "skipped"]
    assert result.failed_steps == 1
    assert result.completed_steps == 0
    assert "第一步失败" in result.error
    second.assert_not_called()


def test_continue_after_failure_returns_partial():
    """12. stop_on_failure=False：继续执行，最终状态为 partial。"""

    second = ok_runner({"ok": True})
    skill_executor, _ = make_skill_executor(
        make_skill("skill_bad", fail_runner("第一步失败")),
        make_skill("skill_ok", second),
    )
    executor = TaskExecutor(skill_executor)

    plan = make_plan(
        [step("s1", "skill_bad"), step("s2", "skill_ok")],
        stop_on_failure=False,
    )
    result = executor.execute(plan)

    assert [item.status for item in result.step_results] == ["failed", "success"]
    assert result.status == "partial"
    assert result.completed_steps == 1
    assert result.failed_steps == 1
    assert result.error is not None
    second.assert_called_once()


def test_unregistered_skill_is_rejected_before_execution():
    """13. 计划引用未注册 Skill 时拒绝执行，且不执行任何步骤。"""

    runner = ok_runner()
    skill_executor, _ = make_skill_executor(make_skill("demo_ok", runner))
    executor = TaskExecutor(skill_executor)

    plan = make_plan([step("s1", "demo_ok"), step("s2", "ghost_skill")])
    result = executor.execute(plan)

    assert result.status == "failed"
    assert result.step_results == ()
    assert "未注册的技能" in result.error
    assert "ghost_skill" in result.error
    runner.assert_not_called()


def test_failed_execution_reports_error():
    """14. 执行失败返回正确错误信息。"""

    skill_executor, _ = make_skill_executor(
        make_skill("skill_bad", fail_runner("模型服务不可用"))
    )
    executor = TaskExecutor(skill_executor)

    result = executor.execute(make_plan([step("s1", "skill_bad")]))

    assert result.status == "failed"
    assert result.step_results[0].status == "failed"
    assert "模型服务不可用" in result.step_results[0].error
    assert "模型服务不可用" in result.error


def test_all_steps_success_status():
    """15. 所有步骤成功时任务状态为 success。"""

    skill_executor, _ = make_skill_executor(
        make_skill("skill_a", ok_runner()),
        make_skill("skill_b", ok_runner()),
    )
    executor = TaskExecutor(skill_executor)

    result = executor.execute(
        make_plan([step("s1", "skill_a"), step("s2", "skill_b")])
    )

    assert result.status == "success"
    assert result.failed_steps == 0


def test_partial_status():
    """16. 部分成功时任务状态为 partial。"""

    skill_executor, _ = make_skill_executor(
        make_skill("skill_ok", ok_runner()),
        make_skill("skill_bad", fail_runner()),
    )
    executor = TaskExecutor(skill_executor)

    result = executor.execute(
        make_plan(
            [step("s1", "skill_ok"), step("s2", "skill_bad")],
            stop_on_failure=False,
        )
    )

    assert result.status == "partial"
    assert result.completed_steps == 1
    assert result.failed_steps == 1


def test_all_steps_failed_status():
    """17. 所有步骤失败时任务状态为 failed。"""

    skill_executor, _ = make_skill_executor(
        make_skill("skill_bad", fail_runner()),
    )
    executor = TaskExecutor(skill_executor)

    result = executor.execute(
        make_plan(
            [step("s1", "skill_bad"), step("s2", "skill_bad")],
            stop_on_failure=False,
        )
    )

    assert result.status == "failed"
    assert result.completed_steps == 0
    assert result.failed_steps == 2


def test_executor_enforces_its_own_max_steps():
    """18. 执行器有自己的步骤上限，不信任 Plan 中的 max_steps。"""

    runner = ok_runner()
    skill_executor, _ = make_skill_executor(make_skill("demo_ok", runner))
    executor = TaskExecutor(skill_executor, max_steps_limit=2)

    plan = make_plan(
        [
            step("s1", "demo_ok"),
            step("s2", "demo_ok"),
            step("s3", "demo_ok"),
        ],
        max_steps=3,
    )
    result = executor.execute(plan)

    assert result.status == "failed"
    assert result.step_results == ()
    assert "超过系统上限" in result.error
    runner.assert_not_called()


def test_executor_calls_skill_executor_only():
    """19. Task Executor 只调用 SkillExecutor，不直接调用工具。"""

    skill_executor, _ = make_skill_executor(make_skill("demo_ok", ok_runner()))
    executor = TaskExecutor(skill_executor)

    original_execute = SkillExecutor.execute
    calls: list[tuple[str, dict]] = []

    def spy(self, skill_name, input_data=None, tool_registry=None):
        calls.append((skill_name, input_data))
        return original_execute(self, skill_name, input_data, tool_registry)

    with patch.object(SkillExecutor, "execute", autospec=True, side_effect=spy):
        result = executor.execute(
            make_plan([step("s1", "demo_ok", {"question": "你好"})])
        )

    assert result.status == "success"
    assert calls == [("demo_ok", {"question": "你好"})]


def test_invalid_plan_is_rejected():
    """20. 空计划/非法对象不执行。"""

    runner = ok_runner()
    skill_executor, _ = make_skill_executor(make_skill("demo_ok", runner))
    executor = TaskExecutor(skill_executor)

    none_result = executor.execute(None)
    assert none_result.status == "failed"
    assert "必须是 TaskPlan" in none_result.error

    dict_result = executor.execute({"task_id": "TASK-X"})
    assert dict_result.status == "failed"
    assert "必须是 TaskPlan" in dict_result.error

    runner.assert_not_called()


# ------------------------------------------------------------- 兼容性


def test_lcj_skill_runs_through_task_executor():
    """21. LCJ Diagnosis Skill 仍能通过 Task Executor 调用。"""

    skill_registry = build_default_skill_registry(
        rule_analyzer=Mock(return_value=dict(RULE_RESULT)),
        llm_analyzer=Mock(return_value=dict(LLM_RESULT)),
    )
    skill_executor = SkillExecutor(skill_registry, build_default_registry())
    planner = TaskPlanner(skill_registry)
    executor = TaskExecutor(skill_executor)

    plan = planner.plan(
        goal="分析 LCJ 日历跨天后直播数据不显示",
        context={
            "skill_name": LCJ_DIAGNOSIS_SKILL,
            "input_data": {"issue": dict(ISSUE)},
        },
    )
    result = executor.execute(plan)

    assert result.status == "success"
    assert result.completed_steps == 1

    state = result.step_results[0].result
    assert len(state["evidence"]) == 3
    assert state["workflow"]["stage"] == "evidence_reviewed"


def test_session_graph_is_unaffected():
    """22. Session Graph 不受 Planner / Task Executor 影响。"""

    session_graph = build_session_graph()
    outcome = session_graph.invoke(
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

    assert outcome["messages"][-1]["role"] == "assistant"
    assert "chat" in set(session_graph.get_graph().nodes)


def test_tool_risk_control_is_still_effective():
    """23. Tool Registry / Executor 的风险控制仍然有效。"""

    handler = Mock(return_value={"success": True, "summary": "写入了数据"})
    tool_registry = ToolRegistry()
    tool_registry.register(
        ToolSpec(
            name="write_tool",
            description="写操作（测试用）",
            handler=handler,
            risk_level="write",
            required_args=("question",),
        )
    )

    outcome = ToolExecutor(tool_registry).execute(
        "write_tool", {"question": "写入"}
    )

    assert outcome["success"] is False
    assert "权限拒绝" in outcome["error"]
    handler.assert_not_called()


def test_no_external_services_imported():
    """24/25. 导入 Planner / Task Executor 不加载业务模块或外部 SDK。"""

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

    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    subprocess.run(
        [sys.executable, "-c", code],
        cwd=PROJECT_ROOT,
        env=env,
        check=True,
    )


def test_database_file_is_not_modified():
    """25. 运行计划与执行流程不会修改原有 SQLite 文件。"""

    db_path = PROJECT_ROOT / "enterprise_agent.db"
    if not db_path.exists():
        pytest.skip("项目根目录不存在 enterprise_agent.db，跳过文件校验")

    before = db_path.stat().st_mtime_ns

    skill_executor, _ = make_skill_executor(make_skill("demo_ok", ok_runner()))
    TaskExecutor(skill_executor).execute(make_plan([step("s1", "demo_ok")]))

    assert db_path.stat().st_mtime_ns == before
