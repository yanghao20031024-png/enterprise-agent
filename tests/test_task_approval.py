"""TASK-011：Approval-aware Task Orchestration 测试。

全部离线执行：
- 工具 handler、审批、Checkpoint 均为内存对象 / Mock；
- 不调用真实外部 API，不读取 .env，不访问数据库。

覆盖重点：
1. 审批中断与 waiting_approval；
2. Checkpoint 进度保存与暂停步骤恢复；
3. Grant 从审批到 ToolExecutor 的传递与最终校验；
4. 成功步骤不重复执行、重复恢复与并发恢复；
5. 拒绝 / 过期 / 不匹配 / 已消费 / 结果不明确等失败路径。
"""

import threading
from dataclasses import fields, replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agent.session_graph import build_session_graph
from core.approval import (
    ApprovalGrant,
    ApprovalManager,
    GrantExpiredError,
    compute_args_digest,
)
from core.audit import AuditLogger
from core.executor import ToolExecutor
from core.registry import ToolRegistry, ToolSpec
from core.skill_executor import SkillExecutor
from core.skill_registry import SkillRegistry, SkillSpec
from core.task_checkpoint import (
    InvalidCheckpointError,
    TaskCheckpoint,
    TaskCheckpointStore,
)
from core.task_context import TaskExecutionContext
from core.task_executor import TaskExecutor
from core.task_models import PlanStep, TaskPlan
from skills import LCJ_DIAGNOSIS_SKILL, build_default_skill_registry
from tools.registry import build_default_registry

WRITE_TOOL = "write_demo"
READ_TOOL = "read_demo"
TASK_ID = "task-1"

ARGS = {"question": "写入一条测试数据"}
OTHER_ARGS = {"question": "写入另一条测试数据"}


class FakeClock:
    def __init__(self, start: datetime | None = None) -> None:
        self.current = start or datetime(2026, 1, 1, 12, 0, 0)

    def __call__(self) -> datetime:
        return self.current

    def advance(self, seconds: int) -> None:
        self.current = self.current + timedelta(seconds=seconds)


def make_plan(steps: list[tuple[str, str, dict]]) -> TaskPlan:
    return TaskPlan(
        task_id=TASK_ID,
        goal="审批编排测试",
        steps=tuple(
            PlanStep(step_id=step_id, skill_name=skill, input_data=data)
            for step_id, skill, data in steps
        ),
        max_steps=len(steps),
    )


def make_harness(*, clock: FakeClock | None = None) -> SimpleNamespace:
    """构造工具、审批管理器、技能与任务执行器。"""

    clock = clock or FakeClock()
    audit = AuditLogger()

    tool_registry = ToolRegistry()
    write_handler = Mock(return_value={"success": True, "summary": "写入成功"})
    tool_registry.register(
        ToolSpec(
            name=WRITE_TOOL,
            description="测试用写工具",
            handler=write_handler,
            risk_level="write",
            required_args=("question",),
        )
    )
    read_handler = Mock(return_value={"success": True, "summary": "查询成功"})
    tool_registry.register(
        ToolSpec(
            name=READ_TOOL,
            description="测试用只读工具",
            handler=read_handler,
            risk_level="read",
            required_args=("question",),
        )
    )

    manager = ApprovalManager(
        tool_registry=tool_registry,
        now_fn=clock,
        audit_logger=audit,
    )
    tool_executor = ToolExecutor(
        tool_registry,
        approval_manager=manager,
        audit_logger=audit,
    )

    read_calls = {"count": 0}

    def read_runner(data: dict) -> dict:
        read_calls["count"] += 1
        return {"success": True, "summary": "只读步骤完成"}

    def write_runner(data: dict, context: TaskExecutionContext) -> dict:
        return tool_executor.execute(
            WRITE_TOOL,
            {"question": data["question"]},
            execution_context=context,
        )

    skill_registry = SkillRegistry()
    skill_registry.register(
        SkillSpec(
            name="read_skill",
            description="只读步骤",
            when_to_use="测试",
            required_tools=(),
            runner=read_runner,
        )
    )
    skill_registry.register(
        SkillSpec(
            name="write_skill",
            description="写步骤",
            when_to_use="测试",
            required_tools=(WRITE_TOOL,),
            runner=write_runner,
        )
    )

    store = TaskCheckpointStore()
    task_executor = TaskExecutor(
        SkillExecutor(skill_registry, tool_registry),
        approval_manager=manager,
        checkpoint_store=store,
        audit_logger=audit,
    )

    return SimpleNamespace(
        clock=clock,
        audit=audit,
        tool_registry=tool_registry,
        tool_executor=tool_executor,
        write_handler=write_handler,
        read_handler=read_handler,
        read_calls=read_calls,
        manager=manager,
        skill_registry=skill_registry,
        store=store,
        task_executor=task_executor,
    )


def register_skill(
    harness: SimpleNamespace,
    name: str,
    runner,
    *,
    required_tools: tuple[str, ...] = (WRITE_TOOL,),
) -> None:
    harness.skill_registry.register(
        SkillSpec(
            name=name,
            description="测试技能",
            when_to_use="测试",
            required_tools=required_tools,
            runner=runner,
        )
    )


def pause_task(harness: SimpleNamespace, plan: TaskPlan | None = None):
    """执行到审批暂停，返回 (pause_result, grant)。"""

    result = harness.task_executor.execute(
        plan or make_plan([("step-1", "write_skill", dict(ARGS))])
    )
    assert result.status == "waiting_approval"
    grant = harness.task_executor.approve_task(TASK_ID, "approver-1")
    return result, grant


# ------------------------------------------------------ 基础流程（1~9）


def test_read_only_task_completes_without_approval():
    """1. 只读任务可以正常完成。"""

    harness = make_harness()

    result = harness.task_executor.execute(
        make_plan([("step-1", "read_skill", {"question": "查询"})])
    )

    assert result.status == "success"
    assert result.completed_steps == 1
    assert result.approval_request_id == ""
    assert harness.read_calls["count"] == 1
    assert harness.manager.list_pending() == []

    checkpoint = harness.task_executor.get_task(TASK_ID)
    assert checkpoint is not None
    assert checkpoint.status == "success"
    assert checkpoint.next_step_index == 1


def test_write_without_grant_creates_approval_request():
    """2. write 工具无 Grant 时创建基于实际参数的审批申请。"""

    harness = make_harness()

    result = harness.task_executor.execute(
        make_plan([("step-1", "write_skill", dict(ARGS))])
    )

    pending = harness.manager.list_pending()
    assert len(pending) == 1
    request = pending[0]
    assert request.request_id == result.approval_request_id
    assert request.tool_name == WRITE_TOOL
    assert request.task_id == TASK_ID
    assert request.step_id == "step-1"
    assert request.args_digest == compute_args_digest(ARGS)


def test_unapproved_handler_is_not_executed():
    """3. 未审批时 handler 不执行；批准本身也不执行。"""

    harness = make_harness()

    result = harness.task_executor.execute(
        make_plan([("step-1", "write_skill", dict(ARGS))])
    )

    assert result.status == "waiting_approval"
    harness.write_handler.assert_not_called()

    harness.task_executor.approve_task(TASK_ID, "approver-1")

    harness.write_handler.assert_not_called()


def test_task_enters_waiting_approval():
    """4. 任务正确进入 waiting_approval。"""

    harness = make_harness()

    result = harness.task_executor.execute(
        make_plan([("step-1", "write_skill", dict(ARGS))])
    )

    checkpoint = harness.task_executor.get_task(TASK_ID)

    assert result.status == "waiting_approval"
    assert checkpoint.status == "waiting_approval"
    assert checkpoint.paused_step_id == "step-1"
    assert checkpoint.next_step_index == 0
    assert checkpoint.step_results[0].status == "waiting_approval"
    assert checkpoint.approval_request_id == result.approval_request_id


def test_checkpoint_saves_completed_steps():
    """5. Checkpoint 正确保存已完成步骤与下一执行位置。"""

    harness = make_harness()
    plan = make_plan(
        [
            ("step-1", "read_skill", {"question": "查询"}),
            ("step-2", "write_skill", dict(ARGS)),
        ]
    )

    result = harness.task_executor.execute(plan)

    checkpoint = harness.task_executor.get_task(TASK_ID)

    assert result.status == "waiting_approval"
    assert result.completed_steps == 1
    assert checkpoint.step_results[0].status == "success"
    assert checkpoint.step_results[1].status == "waiting_approval"
    assert checkpoint.next_step_index == 1
    assert checkpoint.paused_step_id == "step-2"
    assert harness.read_calls["count"] == 1


def test_waiting_tasks_can_be_queried():
    """6. 可以查询待审批任务与任务状态。"""

    harness = make_harness()

    result = harness.task_executor.execute(
        make_plan([("step-1", "write_skill", dict(ARGS))])
    )

    waiting = harness.task_executor.list_waiting_tasks()

    assert len(waiting) == 1
    assert waiting[0].task_id == TASK_ID
    assert harness.task_executor.get_task(TASK_ID) is not None
    assert result.checkpoint_id == waiting[0].checkpoint_id

    harness.task_executor.approve_task(TASK_ID, "approver-1")

    assert harness.task_executor.list_waiting_tasks() == []


def test_approve_issues_grant():
    """7. 人工批准后签发绑定当前任务的 Grant。"""

    harness = make_harness()
    result = harness.task_executor.execute(
        make_plan([("step-1", "write_skill", dict(ARGS))])
    )

    grant = harness.task_executor.approve_task(TASK_ID, "approver-1")

    assert isinstance(grant, ApprovalGrant)
    assert grant.request_id == result.approval_request_id
    assert grant.task_id == TASK_ID
    assert grant.step_id == "step-1"
    assert grant.tool_name == WRITE_TOOL
    assert grant.args_digest == compute_args_digest(ARGS)
    assert (
        harness.manager.get_request(grant.request_id).status == "approved"
    )
    assert harness.task_executor.get_task(TASK_ID).status == "approved"


def test_approval_does_not_execute_tool():
    """8. 批准操作只签发 Grant，不执行工具。"""

    harness = make_harness()
    harness.task_executor.execute(
        make_plan([("step-1", "write_skill", dict(ARGS))])
    )

    harness.task_executor.approve_task(TASK_ID, "approver-1")

    harness.write_handler.assert_not_called()
    assert harness.task_executor.get_task(TASK_ID).next_step_index == 0


def test_resume_executes_write_tool():
    """9. 恢复任务后正确执行写工具。"""

    harness = make_harness()
    result, grant = pause_task(harness)

    resumed = harness.task_executor.resume(TASK_ID, grant)

    assert resumed.status == "success"
    assert resumed.completed_steps == 1
    assert resumed.failed_steps == 0
    harness.write_handler.assert_called_once_with(ARGS["question"])
    assert harness.manager.is_consumed(grant) is True

    checkpoint = harness.task_executor.get_task(TASK_ID)
    assert checkpoint.status == "success"
    assert checkpoint.next_step_index == 1


# ------------------------------------------------ Grant 安全（10~14）


def test_grant_is_consumed_only_once():
    """10. Grant 只消费一次；再次恢复不会重复执行。"""

    harness = make_harness()
    _, grant = pause_task(harness)

    first = harness.task_executor.resume(TASK_ID, grant)
    second = harness.task_executor.resume(TASK_ID, grant)

    assert first.status == "success"
    assert second.status == "failed"
    assert "不允许恢复" in second.error
    assert harness.write_handler.call_count == 1
    assert harness.manager.is_consumed(grant) is True


def test_grant_args_mismatch_is_rejected():
    """11. 恢复执行时重新计算参数摘要；参数不一致拒绝执行。"""

    harness = make_harness()

    request = harness.manager.create_request(
        WRITE_TOOL,
        OTHER_ARGS,
        summary="参数不同的申请",
        task_id="task-x",
        step_id="step-1",
    )
    grant = harness.manager.approve(request.request_id, "approver-1")
    context = TaskExecutionContext(
        task_id="task-x",
        step_id="step-1",
        approval_manager=harness.manager,
        approval_grant=grant,
    )

    outcome = harness.tool_executor.execute(
        WRITE_TOOL,
        dict(ARGS),  # 实际参数与审批参数不同
        execution_context=context,
    )

    assert outcome["success"] is False
    assert "权限拒绝" in outcome["error"]
    assert "参数" in outcome["error"]
    harness.write_handler.assert_not_called()
    assert harness.manager.is_consumed(grant) is False


def test_grant_task_id_mismatch_is_rejected():
    """12. Grant task_id 不匹配时拒绝执行。"""

    harness = make_harness()

    request = harness.manager.create_request(
        WRITE_TOOL,
        ARGS,
        summary="任务 A 的申请",
        task_id="task-a",
        step_id="step-1",
    )
    grant = harness.manager.approve(request.request_id, "approver-1")
    context = TaskExecutionContext(
        task_id="task-b",
        step_id="step-1",
        approval_manager=harness.manager,
        approval_grant=grant,
    )

    outcome = harness.tool_executor.execute(
        WRITE_TOOL, dict(ARGS), execution_context=context
    )

    assert outcome["success"] is False
    assert "任务 ID 不匹配" in outcome["error"]
    harness.write_handler.assert_not_called()


def test_grant_step_id_mismatch_is_rejected():
    """13. Grant step_id 不匹配时拒绝执行。"""

    harness = make_harness()

    request = harness.manager.create_request(
        WRITE_TOOL,
        ARGS,
        summary="步骤 1 的申请",
        task_id=TASK_ID,
        step_id="step-1",
    )
    grant = harness.manager.approve(request.request_id, "approver-1")
    context = TaskExecutionContext(
        task_id=TASK_ID,
        step_id="step-2",
        approval_manager=harness.manager,
        approval_grant=grant,
    )

    outcome = harness.tool_executor.execute(
        WRITE_TOOL, dict(ARGS), execution_context=context
    )

    assert outcome["success"] is False
    assert "步骤 ID 不匹配" in outcome["error"]
    harness.write_handler.assert_not_called()


def test_expired_grant_requires_new_request():
    """14. Grant 过期时拒绝执行，重新创建 request_id，旧 Grant 失效。"""

    harness = make_harness()
    pause_result, grant = pause_task(harness)
    old_request_id = pause_result.approval_request_id

    harness.clock.advance(301)

    resumed = harness.task_executor.resume(TASK_ID, grant)

    assert resumed.status == "waiting_approval"
    assert resumed.approval_request_id
    assert resumed.approval_request_id != old_request_id
    harness.write_handler.assert_not_called()

    with pytest.raises(GrantExpiredError):
        harness.manager.validate_and_consume(
            grant,
            WRITE_TOOL,
            ARGS,
            task_id=TASK_ID,
            step_id="step-1",
            risk_level="write",
        )

    new_grant = harness.task_executor.approve_task(TASK_ID, "approver-1")
    final = harness.task_executor.resume(TASK_ID, new_grant)

    assert final.status == "success"
    harness.write_handler.assert_called_once_with(ARGS["question"])


# ------------------------------------------------ 拒绝与失败（15~18）


def test_denied_task_cannot_resume():
    """15. 审批拒绝后不能恢复执行。"""

    harness = make_harness()
    harness.task_executor.execute(
        make_plan([("step-1", "write_skill", dict(ARGS))])
    )

    denied = harness.task_executor.deny_task(
        TASK_ID, "approver-1", "风险过高"
    )

    assert denied.status == "denied"

    request = harness.manager.create_request(
        WRITE_TOOL,
        ARGS,
        summary="另一个申请",
        task_id=TASK_ID,
        step_id="step-1",
    )
    grant = harness.manager.approve(request.request_id, "approver-1")

    resumed = harness.task_executor.resume(TASK_ID, grant)

    assert resumed.status == "failed"
    assert "不允许恢复" in resumed.error
    harness.write_handler.assert_not_called()

    with pytest.raises(InvalidCheckpointError):
        harness.task_executor.approve_task(TASK_ID, "approver-1")


def test_successful_steps_are_not_repeated():
    """16. 已成功步骤不会重复执行。"""

    harness = make_harness()
    plan = make_plan(
        [
            ("step-1", "read_skill", {"question": "查询"}),
            ("step-2", "write_skill", dict(ARGS)),
        ]
    )

    harness.task_executor.execute(plan)
    grant = harness.task_executor.approve_task(TASK_ID, "approver-1")
    resumed = harness.task_executor.resume(TASK_ID, grant)

    assert resumed.status == "success"
    assert harness.read_calls["count"] == 1
    assert harness.write_handler.call_count == 1


def test_repeated_resume_does_not_repeat_write():
    """17. 重复恢复不会重复执行写操作。"""

    harness = make_harness()
    _, grant = pause_task(harness)

    harness.task_executor.resume(TASK_ID, grant)
    for _ in range(3):
        again = harness.task_executor.resume(TASK_ID, grant)
        assert again.status == "failed"

    assert harness.write_handler.call_count == 1


def test_missing_checkpoint_fails_safely():
    """18. Checkpoint 丢失时安全失败，不执行任何工具。"""

    harness = make_harness()
    request = harness.manager.create_request(
        WRITE_TOOL,
        ARGS,
        summary="孤立申请",
        task_id="ghost-task",
        step_id="step-1",
    )
    grant = harness.manager.approve(request.request_id, "approver-1")

    result = harness.task_executor.resume("ghost-task", grant)

    assert result.status == "failed"
    assert "Checkpoint 不存在" in result.error
    harness.write_handler.assert_not_called()


# ------------------------------------------------ 上下文与审计（19~24）


def test_skill_executor_passes_execution_context():
    """19. SkillExecutor 正确传递 task_id、step_id 与 Grant。"""

    harness = make_harness()
    captured: list[TaskExecutionContext] = []

    def capture_runner(data: dict, context: TaskExecutionContext) -> dict:
        captured.append(context)
        return {"success": True, "summary": "捕获上下文"}

    register_skill(
        harness,
        "capture_skill",
        capture_runner,
        required_tools=(WRITE_TOOL,),
    )

    plan = make_plan(
        [
            ("step-1", "capture_skill", dict(ARGS)),
            ("step-2", "write_skill", dict(ARGS)),
        ]
    )
    pause_result = harness.task_executor.execute(plan)

    assert captured[0].task_id == TASK_ID
    assert captured[0].step_id == "step-1"
    assert captured[0].approval_manager is harness.manager
    assert captured[0].approval_grant is None

    grant = harness.task_executor.approve_task(TASK_ID, "approver-1")
    resumed = harness.task_executor.resume(TASK_ID, grant)

    assert pause_result.status == "waiting_approval"
    assert resumed.status == "success"
    assert harness.write_handler.call_count == 1


def test_resume_passes_grant_only_to_paused_step():
    """19b. Grant 只出现在被批准的那一个步骤的上下文中。"""

    harness = make_harness()
    contexts: list[TaskExecutionContext] = []

    def capture_write(data: dict, context: TaskExecutionContext) -> dict:
        contexts.append(context)
        return harness.tool_executor.execute(
            WRITE_TOOL,
            {"question": data["question"]},
            execution_context=context,
        )

    register_skill(harness, "capture_write", capture_write)
    harness.task_executor.execute(
        make_plan([("step-1", "capture_write", dict(ARGS))])
    )

    grant = harness.task_executor.approve_task(TASK_ID, "approver-1")
    resumed = harness.task_executor.resume(TASK_ID, grant)

    assert resumed.status == "success"
    assert len(contexts) == 2
    assert contexts[0].approval_grant is None
    assert contexts[1].approval_grant is grant
    assert contexts[1].task_id == TASK_ID
    assert contexts[1].step_id == "step-1"


def test_tool_executor_is_final_checkpoint():
    """20. 即使 Checkpoint 处于 approved，ToolExecutor 仍重新校验 Grant。"""

    harness = make_harness()
    _, grant = pause_task(harness)
    copied = replace(grant)

    resumed = harness.task_executor.resume(TASK_ID, copied)

    assert resumed.status == "failed"
    assert "权限拒绝" in resumed.error
    harness.write_handler.assert_not_called()
    assert harness.manager.is_consumed(grant) is False

    # 原 Grant 未被这次冒用消费，仍可正常恢复
    final = harness.task_executor.resume(TASK_ID, grant)

    assert final.status == "success"
    harness.write_handler.assert_called_once_with(ARGS["question"])


def test_legacy_execute_still_denies_write():
    """21. 旧的 execute(tool_name, args) 调用保持兼容。"""

    harness = make_harness()

    denied = harness.tool_executor.execute(WRITE_TOOL, dict(ARGS))
    allowed = harness.tool_executor.execute(
        READ_TOOL, {"question": "查询"}
    )

    assert denied["success"] is False
    assert "权限拒绝" in denied["error"]
    assert denied["failure_kind"] == "authorization"
    assert allowed["success"] is True
    harness.write_handler.assert_not_called()


def test_lcj_readonly_chain_still_runs():
    """22. LCJ 只读诊断链路保持正常。"""

    issue = {
        "ticket_id": "ISSUE-TASK011",
        "system_name": "LCJ",
        "content": "日历跨天后直播数据不显示",
        "submitted_at": "2026-11-12T10:00:00+08:00",
    }
    skill_registry = build_default_skill_registry(
        rule_analyzer=Mock(
            return_value={
                "module": "日历模块",
                "issue_type": "数据异常",
                "priority": "普通",
                "priority_reason": "未命中特殊规则",
                "suggestion": "检查同步状态",
                "troubleshooting_steps": ["确认数据同步"],
                "source": "系统问题分析 Agent",
            }
        ),
        llm_analyzer=Mock(
            return_value={
                "problem_summary": "跨天后数据不显示",
                "possible_modules": ["日历"],
                "possible_causes": ["查询条件异常"],
                "troubleshooting_steps": ["检查日期范围"],
                "confirmed": False,
            }
        ),
    )
    executor = SkillExecutor(skill_registry, build_default_registry())

    outcome = executor.execute(LCJ_DIAGNOSIS_SKILL, {"issue": issue})

    assert outcome["success"] is True
    assert len(outcome["result"]["evidence"]) == 3
    assert outcome["result"]["workflow"]["stage"] == "evidence_reviewed"


def test_session_graph_stays_independent():
    """23. Session Graph 保持独立、可运行。"""

    graph = build_session_graph()
    outcome = graph.invoke(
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


def test_audit_logs_approval_and_execution():
    """24. 审计日志继续正常记录审批与执行。"""

    harness = make_harness()
    _, grant = pause_task(harness)

    harness.task_executor.resume(TASK_ID, grant)

    event_types = [event.event_type for event in harness.audit.list_events()]

    assert "approval_requested" in event_types
    assert "approval_approved" in event_types
    assert "tool_execution_denied" in event_types
    assert "tool_execution_authorized" in event_types
    assert "tool_execution_succeeded" in event_types


# ------------------------------------------------ 失败与恢复边界（25~31）


def test_handler_exception_marks_task_failed_without_replay():
    """25. handler 异常：任务失败、Grant 已消费、禁止自动重放。"""

    harness = make_harness()
    harness.write_handler.side_effect = RuntimeError("boom")

    _, grant = pause_task(harness)
    resumed = harness.task_executor.resume(TASK_ID, grant)

    assert resumed.status == "failed"
    assert "执行异常" in resumed.error
    assert "RuntimeError" in resumed.error
    assert harness.manager.is_consumed(grant) is True
    assert harness.write_handler.call_count == 1

    checkpoint = harness.task_executor.get_task(TASK_ID)
    assert checkpoint.status == "failed"

    again = harness.task_executor.resume(TASK_ID, grant)
    assert again.status == "failed"
    assert harness.write_handler.call_count == 1


def test_pre_execution_exception_allows_same_grant_resume():
    """26. 批准后、执行前的异常：原 Grant 未消费，可用同一 Grant 恢复。"""

    harness = make_harness()
    attempts = {"count": 0}

    def flaky_runner(data: dict, context: TaskExecutionContext) -> dict:
        attempts["count"] += 1
        if attempts["count"] == 2:  # 第一次恢复时、调用工具之前抛错
            raise RuntimeError("恢复前异常")
        return harness.tool_executor.execute(
            WRITE_TOOL,
            {"question": data["question"]},
            execution_context=context,
        )

    register_skill(harness, "flaky_write", flaky_runner)
    plan = make_plan([("step-1", "flaky_write", dict(ARGS))])

    harness.task_executor.execute(plan)
    grant = harness.task_executor.approve_task(TASK_ID, "approver-1")

    first_resume = harness.task_executor.resume(TASK_ID, grant)

    assert first_resume.status == "failed"
    assert "原授权尚未消费" in first_resume.error
    assert harness.manager.is_consumed(grant) is False
    assert harness.task_executor.get_task(TASK_ID).status == "approved"
    harness.write_handler.assert_not_called()

    second_resume = harness.task_executor.resume(TASK_ID, grant)

    assert second_resume.status == "success"
    assert attempts["count"] == 3
    harness.write_handler.assert_called_once_with(ARGS["question"])


def test_consumed_grant_with_unclear_result_enters_manual_review():
    """27. Grant 已消费但结果不明确：进入人工核查，禁止自动重放。"""

    harness = make_harness()

    def crash_after_tool(data: dict, context: TaskExecutionContext) -> dict:
        harness.tool_executor.execute(
            WRITE_TOOL,
            {"question": data["question"]},
            execution_context=context,
        )
        raise RuntimeError("工具已执行，但流程异常")

    register_skill(harness, "crash_after_tool", crash_after_tool)
    plan = make_plan([("step-1", "crash_after_tool", dict(ARGS))])

    harness.task_executor.execute(plan)
    grant = harness.task_executor.approve_task(TASK_ID, "approver-1")

    resumed = harness.task_executor.resume(TASK_ID, grant)

    assert resumed.status == "manual_review"
    assert harness.manager.is_consumed(grant) is True
    assert harness.write_handler.call_count == 1

    checkpoint = harness.task_executor.get_task(TASK_ID)
    assert checkpoint.status == "manual_review"

    again = harness.task_executor.resume(TASK_ID, grant)
    assert again.status == "failed"
    assert "不允许恢复" in again.error
    assert harness.write_handler.call_count == 1


def test_concurrent_resume_executes_once():
    """28. 并发恢复同一任务：只执行一次，另一个安全失败。"""

    harness = make_harness()
    _, grant = pause_task(harness)

    barrier = threading.Barrier(2)
    results: list = []

    def worker() -> None:
        barrier.wait()
        results.append(harness.task_executor.resume(TASK_ID, grant))

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    statuses = sorted(item.status for item in results)

    assert statuses == ["failed", "success"]
    assert harness.write_handler.call_count == 1


def test_multiple_write_steps_require_separate_approvals():
    """29. 多个写步骤分别审批，一次 Grant 不能跨步骤复用。"""

    harness = make_harness()
    plan = make_plan(
        [
            ("step-1", "write_skill", {"question": "第一次写入"}),
            ("step-2", "write_skill", {"question": "第二次写入"}),
        ]
    )

    paused = harness.task_executor.execute(plan)
    first_request_id = paused.approval_request_id
    first_grant = harness.task_executor.approve_task(TASK_ID, "approver-1")

    second_pause = harness.task_executor.resume(TASK_ID, first_grant)

    assert second_pause.status == "waiting_approval"
    assert second_pause.next_step_index == 1
    assert second_pause.completed_steps == 1
    assert second_pause.approval_request_id != first_request_id
    assert harness.write_handler.call_count == 1

    second_grant = harness.task_executor.approve_task(TASK_ID, "approver-1")
    final = harness.task_executor.resume(TASK_ID, second_grant)

    assert final.status == "success"
    assert harness.write_handler.call_count == 2
    assert [
        call.args[0] for call in harness.write_handler.call_args_list
    ] == ["第一次写入", "第二次写入"]


def test_checkpoint_tampering_cannot_bypass_authorization():
    """30. 修改 Checkpoint 参数无法绕过 Grant 参数校验。"""

    harness = make_harness()
    _, grant = pause_task(harness)

    checkpoint = harness.task_executor.get_task(TASK_ID)
    # 直接篡改计划中的实际执行参数（PlanStep 冻结，但 input_data 可变）
    checkpoint.plan.steps[0].input_data["question"] = "篡改后的参数"

    resumed = harness.task_executor.resume(TASK_ID, grant)

    assert resumed.status == "failed"
    assert "权限拒绝" in resumed.error
    assert "参数" in resumed.error
    harness.write_handler.assert_not_called()
    assert harness.manager.is_consumed(grant) is False


def test_grant_is_not_stored_in_checkpoint():
    """31. Grant 不写入 Checkpoint，也不进入普通 input_data。"""

    harness = make_harness()
    _, grant = pause_task(harness)

    checkpoint = harness.task_executor.get_task(TASK_ID)
    checkpoint_fields = {item.name for item in fields(TaskCheckpoint)}

    assert "grant" not in " ".join(checkpoint_fields).lower()
    assert grant.grant_id not in repr(checkpoint)
    assert grant.grant_id not in repr(checkpoint.plan)
