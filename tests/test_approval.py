"""TASK-010：Human Approval + Scoped Permission Control 测试。

全部离线执行：
- 审批、授权、工具 handler 均为内存对象与 Mock；
- 不调用真实外部 API，不读取 .env，不访问数据库。

核心原则（本文件据此组织断言）：
    注册不等于授权，批准不等于永久授权，
    授权只能用于被批准的那一次具体操作。
"""

import json
import threading
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

from agent.session_graph import build_session_graph
from core.approval import (
    ApprovalError,
    ApprovalExpiredError,
    ApprovalGrant,
    ApprovalManager,
    ApprovalNotFoundError,
    ApprovalStateError,
    GrantConsumedError,
    GrantExpiredError,
    GrantMismatchError,
    InvalidApprovalRequestError,
    InvalidGrantError,
    compute_args_digest,
)
from core.audit import AuditLogger
from core.executor import ToolExecutor
from core.registry import ToolRegistry, ToolSpec
from core.skill_executor import SkillExecutor
from core.skill_registry import SkillRegistry, SkillSpec
from core.task_executor import TaskExecutor
from core.task_models import PlanStep, TaskPlan
from skills import LCJ_DIAGNOSIS_SKILL, build_default_skill_registry
from tools.registry import build_default_registry

WRITE_TOOL = "write_demo"
OTHER_WRITE_TOOL = "write_other"
READ_TOOL = "read_demo"

ARGS = {"question": "写入一条测试数据"}
OTHER_ARGS = {"question": "写入另一条测试数据"}


class FakeClock:
    """可推进的测试时钟。"""

    def __init__(self, start: datetime | None = None) -> None:
        self.current = start or datetime(2026, 1, 1, 12, 0, 0)

    def __call__(self) -> datetime:
        return self.current

    def advance(self, seconds: int) -> None:
        self.current = self.current + timedelta(seconds=seconds)


def make_handler(summary: str = "写入成功") -> Mock:
    return Mock(
        return_value={
            "success": True,
            "source": "demo（模拟）",
            "summary": summary,
            "error": None,
        }
    )


def make_tool_registry(
    *,
    handler: Mock | None = None,
    name: str = WRITE_TOOL,
    risk_level: str = "write",
) -> tuple[ToolRegistry, Mock]:
    handler = handler or make_handler()
    registry = ToolRegistry()
    registry.register(
        ToolSpec(
            name=name,
            description="测试用写工具",
            handler=handler,
            risk_level=risk_level,
            required_args=("question",),
        )
    )
    return registry, handler


def make_manager(
    registry: ToolRegistry,
    *,
    clock: FakeClock | None = None,
    request_ttl_seconds: int = 300,
    grant_ttl_seconds: int = 300,
    audit_logger: AuditLogger | None = None,
) -> tuple[ApprovalManager, FakeClock]:
    clock = clock or FakeClock()
    manager = ApprovalManager(
        tool_registry=registry,
        now_fn=clock,
        request_ttl_seconds=request_ttl_seconds,
        grant_ttl_seconds=grant_ttl_seconds,
        audit_logger=audit_logger,
    )
    return manager, clock


def issue_grant(
    manager: ApprovalManager,
    *,
    args: dict | None = None,
    task_id: str = "",
    step_id: str = "",
    approver_id: str = "approver-1",
) -> ApprovalGrant:
    request = manager.create_request(
        WRITE_TOOL,
        args or ARGS,
        summary="测试写入操作",
        task_id=task_id,
        step_id=step_id,
    )
    return manager.approve(request.request_id, approver_id)


# ------------------------------------------------------ 审批申请（1~9）


def test_create_request_binds_tool_args_and_does_not_execute():
    """1. 创建申请只登记信息，不执行工具。"""

    registry, handler = make_tool_registry()
    manager, _ = make_manager(registry)

    request = manager.create_request(
        WRITE_TOOL,
        ARGS,
        summary="需要写入数据",
        task_id="task-1",
        step_id="step-1",
    )

    assert request.status == "pending"
    assert request.tool_name == WRITE_TOOL
    assert request.risk_level == "write"
    assert request.args_digest == compute_args_digest(ARGS)
    assert request.task_id == "task-1"
    assert request.step_id == "step-1"
    assert request.created_at
    assert request.expires_at
    handler.assert_not_called()


def test_create_request_rejects_unregistered_tool():
    """2. 未注册的工具不能申请审批。"""

    registry, _ = make_tool_registry()
    manager, _ = make_manager(registry)

    with pytest.raises(InvalidApprovalRequestError):
        manager.create_request("not_registered", ARGS, summary="非法工具")


def test_create_request_rejects_read_tool():
    """3. 只读工具不需要审批，也不能申请审批。"""

    registry, _ = make_tool_registry(name=READ_TOOL, risk_level="read")
    manager, _ = make_manager(registry)

    with pytest.raises(InvalidApprovalRequestError):
        manager.create_request(READ_TOOL, ARGS, summary="只读工具")


def test_create_request_rejects_declared_risk_mismatch():
    """4. 调用方声明风险等级不能覆盖注册表。"""

    registry, _ = make_tool_registry()
    manager, _ = make_manager(registry)

    with pytest.raises(InvalidApprovalRequestError):
        manager.create_request(
            WRITE_TOOL,
            ARGS,
            summary="伪装成删除",
            risk_level="destructive",
        )


def test_create_request_requires_risk_without_registry():
    """5. 没有注册表时必须显式声明风险等级。"""

    manager = ApprovalManager()

    with pytest.raises(InvalidApprovalRequestError):
        manager.create_request(WRITE_TOOL, ARGS, summary="没有风险声明")


def test_create_request_rejects_empty_summary():
    """6. 审批说明不能为空。"""

    manager = ApprovalManager()

    with pytest.raises(InvalidApprovalRequestError):
        manager.create_request(
            WRITE_TOOL, ARGS, summary="   ", risk_level="write"
        )


def test_create_request_rejects_non_mapping_args():
    """7. 参数必须是字典。"""

    manager = ApprovalManager()

    with pytest.raises(InvalidApprovalRequestError):
        manager.create_request(
            WRITE_TOOL, ["question"], summary="错误参数", risk_level="write"
        )


def test_create_request_rejects_invalid_ttl():
    """8. 有效期必须是非负整数。"""

    manager = ApprovalManager()

    with pytest.raises(InvalidApprovalRequestError):
        manager.create_request(
            WRITE_TOOL,
            ARGS,
            summary="非法有效期",
            risk_level="write",
            ttl_seconds=True,
        )


def test_args_digest_is_stable_and_sensitive():
    """9. 参数摘要与键顺序无关，但随参数变化。"""

    first = compute_args_digest({"a": 1, "b": 2})
    second = compute_args_digest({"b": 2, "a": 1})
    changed = compute_args_digest({"a": 1, "b": 3})

    assert first == second
    assert first != changed
    assert first.startswith("sha256:")


# --------------------------------------------------- 批准 / 拒绝（10~17）


def test_approve_issues_bound_grant_without_executing():
    """10. 批准只签发一次性 Grant，不执行工具。"""

    registry, handler = make_tool_registry()
    manager, _ = make_manager(registry)

    grant = issue_grant(manager, task_id="task-1", step_id="step-1")

    assert isinstance(grant, ApprovalGrant)
    assert grant.tool_name == WRITE_TOOL
    assert grant.args_digest == compute_args_digest(ARGS)
    assert grant.risk_level == "write"
    assert grant.task_id == "task-1"
    assert grant.step_id == "step-1"
    assert grant.approver_id == "approver-1"
    assert manager.get_request(grant.request_id).status == "approved"
    assert manager.list_pending() == []
    handler.assert_not_called()


def test_approve_rejects_unknown_request():
    """11. 不存在的申请不能被批准。"""

    manager = ApprovalManager()

    with pytest.raises(ApprovalNotFoundError):
        manager.approve("APR-NOTFOUND", "approver-1")


def test_approve_requires_approver_id():
    """12. 必须由明确的审批人批准（不允许空身份或自动批准）。"""

    registry, _ = make_tool_registry()
    manager, _ = make_manager(registry)
    request = manager.create_request(WRITE_TOOL, ARGS, summary="测试写入")

    with pytest.raises(InvalidApprovalRequestError):
        manager.approve(request.request_id, "   ")

    assert manager.get_request(request.request_id).status == "pending"


def test_request_can_only_be_decided_once():
    """13. 同一申请不能重复批准。"""

    registry, _ = make_tool_registry()
    manager, _ = make_manager(registry)
    request = manager.create_request(WRITE_TOOL, ARGS, summary="测试写入")

    manager.approve(request.request_id, "approver-1")

    with pytest.raises(ApprovalStateError):
        manager.approve(request.request_id, "approver-1")


def test_deny_closes_request_without_grant():
    """14. 拒绝后请求关闭，且不能再次批准。"""

    registry, _ = make_tool_registry()
    manager, _ = make_manager(registry)
    request = manager.create_request(WRITE_TOOL, ARGS, summary="测试写入")

    denied = manager.deny(request.request_id, "approver-2", "风险过高")

    assert denied.status == "denied"
    assert denied.decision_reason == "风险过高"
    assert denied.approver_id == "approver-2"

    with pytest.raises(ApprovalStateError):
        manager.approve(request.request_id, "approver-1")


def test_expired_request_cannot_be_approved():
    """15. 过期申请不能批准，且会被标记为 expired。"""

    registry, _ = make_tool_registry()
    manager, clock = make_manager(registry, request_ttl_seconds=60)
    request = manager.create_request(WRITE_TOOL, ARGS, summary="测试写入")

    clock.advance(61)

    with pytest.raises(ApprovalExpiredError):
        manager.approve(request.request_id, "approver-1")

    assert manager.get_request(request.request_id).status == "expired"


def test_list_pending_only_contains_pending():
    """16. 待审批列表只包含 pending 请求。"""

    registry, _ = make_tool_registry()
    manager, _ = make_manager(registry)
    first = manager.create_request(WRITE_TOOL, ARGS, summary="第一项")
    second = manager.create_request(
        WRITE_TOOL, OTHER_ARGS, summary="第二项"
    )

    manager.approve(first.request_id, "approver-1")

    assert [item.request_id for item in manager.list_pending()] == [
        second.request_id
    ]

    manager.deny(second.request_id, "approver-1", "不批准")

    assert manager.list_pending() == []


def test_get_request_rejects_unknown_id():
    """17. 查询不存在的申请会抛错。"""

    manager = ApprovalManager()

    with pytest.raises(ApprovalNotFoundError):
        manager.get_request("APR-UNKNOWN")


# ----------------------------------------------------- Grant 校验（18~25）


def test_grant_is_rejected_when_forged():
    """18. 自建 Grant（同字段）不能通过校验，也不能执行工具。"""

    registry, handler = make_tool_registry()
    manager, clock = make_manager(registry)
    executor = ToolExecutor(registry, approval_manager=manager)

    now = clock.current
    forged = ApprovalGrant(
        grant_id="GRT-FORGED",
        request_id="APR-FORGED",
        tool_name=WRITE_TOOL,
        args_digest=compute_args_digest(ARGS),
        risk_level="write",
        issued_at=now.isoformat(),
        expires_at=(now + timedelta(seconds=300)).isoformat(),
    )

    with pytest.raises(InvalidGrantError):
        manager.validate_and_consume(forged, WRITE_TOOL, ARGS)

    outcome = executor.execute(
        WRITE_TOOL, ARGS, approval_grant=forged
    )

    assert outcome["success"] is False
    assert "权限拒绝" in outcome["error"]
    handler.assert_not_called()


def test_grant_copy_is_rejected():
    """19. 复制已签发 Grant 的字段（dataclasses.replace）仍然无效。"""

    registry, _ = make_tool_registry()
    manager, _ = make_manager(registry)
    grant = issue_grant(manager)

    copied = replace(grant)

    assert copied == grant
    assert copied is not grant

    with pytest.raises(InvalidGrantError):
        manager.validate_and_consume(copied, WRITE_TOOL, ARGS)


def test_grant_rejects_tool_mismatch_and_stays_usable():
    """20. Grant 不能用于其他工具；失败校验不消耗凭证。"""

    registry, write_handler = make_tool_registry()
    other_handler = make_handler("另一个工具")
    registry.register(
        ToolSpec(
            name=OTHER_WRITE_TOOL,
            description="另一个测试用写工具",
            handler=other_handler,
            risk_level="write",
            required_args=("question",),
        )
    )
    manager, _ = make_manager(registry)
    executor = ToolExecutor(registry, approval_manager=manager)
    grant = issue_grant(manager)

    denied = executor.execute(
        OTHER_WRITE_TOOL, ARGS, approval_grant=grant
    )

    assert denied["success"] is False
    assert "权限拒绝" in denied["error"]
    assert "工具不匹配" in denied["error"]
    other_handler.assert_not_called()
    write_handler.assert_not_called()

    allowed = executor.execute(WRITE_TOOL, ARGS, approval_grant=grant)

    assert allowed["success"] is True
    write_handler.assert_called_once_with(ARGS["question"])


def test_grant_rejects_args_mismatch():
    """21. Grant 只能用于被批准的参数。"""

    registry, handler = make_tool_registry()
    manager, _ = make_manager(registry)
    grant = issue_grant(manager)

    with pytest.raises(GrantMismatchError):
        manager.validate_and_consume(grant, WRITE_TOOL, OTHER_ARGS)

    # 参数不匹配的失败尝试不会消耗 Grant
    manager.validate_and_consume(grant, WRITE_TOOL, ARGS)
    handler.assert_not_called()


def test_grant_rejects_task_and_step_mismatch():
    """22. Grant 绑定任务 ID 与步骤 ID。"""

    registry, _ = make_tool_registry()
    manager, _ = make_manager(registry)
    grant = issue_grant(manager, task_id="task-1", step_id="step-1")

    with pytest.raises(GrantMismatchError):
        manager.validate_and_consume(
            grant,
            WRITE_TOOL,
            ARGS,
            task_id="task-2",
            step_id="step-1",
        )

    with pytest.raises(GrantMismatchError):
        manager.validate_and_consume(
            grant,
            WRITE_TOOL,
            ARGS,
            task_id="task-1",
            step_id="step-2",
        )

    assert (
        manager.validate_and_consume(
            grant,
            WRITE_TOOL,
            ARGS,
            task_id="task-1",
            step_id="step-1",
        )
        is grant
    )


def test_grant_rejects_risk_mismatch():
    """23. Grant 的风险等级必须与执行请求一致。"""

    registry, _ = make_tool_registry()
    manager, _ = make_manager(registry)
    grant = issue_grant(manager)

    with pytest.raises(GrantMismatchError):
        manager.validate_and_consume(
            grant,
            WRITE_TOOL,
            ARGS,
            risk_level="destructive",
        )


def test_grant_expires():
    """24. Grant 过期后不能使用，handler 不会执行。"""

    registry, handler = make_tool_registry()
    manager, clock = make_manager(registry, grant_ttl_seconds=30)
    executor = ToolExecutor(registry, approval_manager=manager)
    grant = issue_grant(manager)

    clock.advance(31)

    with pytest.raises(GrantExpiredError):
        manager.validate_and_consume(grant, WRITE_TOOL, ARGS)

    outcome = executor.execute(WRITE_TOOL, ARGS, approval_grant=grant)

    assert outcome["success"] is False
    assert "权限拒绝" in outcome["error"]
    assert "过期" in outcome["error"]
    handler.assert_not_called()


def test_grant_can_only_be_consumed_once():
    """25. 同一个 Grant 只能核销一次。"""

    registry, _ = make_tool_registry()
    manager, _ = make_manager(registry)
    grant = issue_grant(manager)

    manager.validate_and_consume(grant, WRITE_TOOL, ARGS)

    with pytest.raises(GrantConsumedError):
        manager.validate_and_consume(grant, WRITE_TOOL, ARGS)


# ------------------------------------------------- 执行链路集成（26~34）


def test_executor_runs_write_tool_with_valid_grant():
    """26. 合法 Grant 让 write 工具真正执行一次。"""

    registry, handler = make_tool_registry()
    manager, _ = make_manager(registry)
    executor = ToolExecutor(registry, approval_manager=manager)
    grant = issue_grant(manager)

    outcome = executor.execute(WRITE_TOOL, ARGS, approval_grant=grant)

    assert outcome["success"] is True
    assert outcome["risk_level"] == "write"
    assert outcome["result"]["summary"] == "写入成功"
    handler.assert_called_once_with(ARGS["question"])


def test_executor_denies_write_tool_after_grant_consumed():
    """27. Grant 被消费后再次执行必须拒绝。"""

    registry, handler = make_tool_registry()
    manager, _ = make_manager(registry)
    executor = ToolExecutor(registry, approval_manager=manager)
    grant = issue_grant(manager)

    first = executor.execute(WRITE_TOOL, ARGS, approval_grant=grant)
    second = executor.execute(WRITE_TOOL, ARGS, approval_grant=grant)

    assert first["success"] is True
    assert second["success"] is False
    assert "权限拒绝" in second["error"]
    assert "已被消费" in second["error"]
    handler.assert_called_once_with(ARGS["question"])


def test_executor_denies_write_without_manager_even_with_grant():
    """28. 未注入 ApprovalManager 时，即使提供 Grant 也必须拒绝。"""

    registry, handler = make_tool_registry()
    manager, _ = make_manager(registry)
    grant = issue_grant(manager)
    executor = ToolExecutor(registry)  # 故意不注入审批管理器

    outcome = executor.execute(WRITE_TOOL, ARGS, approval_grant=grant)

    assert outcome["success"] is False
    assert "权限拒绝" in outcome["error"]
    assert "未配置审批管理器" in outcome["error"]
    handler.assert_not_called()

    # 未注入管理器时，旧的无授权调用行为保持不变
    legacy = executor.execute(WRITE_TOOL, ARGS)

    assert legacy["success"] is False
    assert "权限拒绝" in legacy["error"]
    handler.assert_not_called()


def test_read_tool_needs_no_approval_even_with_manager():
    """29. 只读工具不需要审批，注入管理器也不受影响。"""

    registry = ToolRegistry()
    handler = make_handler("查询结果")
    registry.register(
        ToolSpec(
            name=READ_TOOL,
            description="测试用只读工具",
            handler=handler,
            risk_level="read",
            required_args=("question",),
        )
    )
    manager, _ = make_manager(registry)
    executor = ToolExecutor(registry, approval_manager=manager)

    outcome = executor.execute(READ_TOOL, {"question": "查询"})

    assert outcome["success"] is True
    assert outcome["risk_level"] == "read"
    handler.assert_called_once_with("查询")


def test_concurrent_validation_consumes_grant_once():
    """30. 并发核销同一个 Grant，只有一个线程成功。"""

    registry, _ = make_tool_registry()
    manager, _ = make_manager(registry)
    grant = issue_grant(manager)

    workers = 8
    barrier = threading.Barrier(workers)
    outcomes: list[str] = []

    def attempt() -> None:
        barrier.wait()
        try:
            manager.validate_and_consume(grant, WRITE_TOOL, ARGS)
        except ApprovalError as exc:
            outcomes.append(type(exc).__name__)
        else:
            outcomes.append("success")

    threads = [threading.Thread(target=attempt) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert len(outcomes) == workers
    assert outcomes.count("success") == 1
    assert set(outcomes) - {"success"} == {"GrantConsumedError"}


def test_concurrent_execution_runs_handler_once():
    """31. 并发执行同一个 Grant，handler 只被调用一次。"""

    registry, handler = make_tool_registry()
    manager, _ = make_manager(registry)
    executor = ToolExecutor(registry, approval_manager=manager)
    grant = issue_grant(manager)

    workers = 8
    barrier = threading.Barrier(workers)
    outcomes: list[dict] = []

    def attempt() -> None:
        barrier.wait()
        outcomes.append(
            executor.execute(
                WRITE_TOOL, ARGS, approval_grant=grant
            )
        )

    threads = [threading.Thread(target=attempt) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert len(outcomes) == workers
    assert sum(1 for item in outcomes if item["success"] is True) == 1
    denied = [item for item in outcomes if item["success"] is False]
    assert len(denied) == workers - 1
    assert all("权限拒绝" in item["error"] for item in denied)
    handler.assert_called_once_with(ARGS["question"])


def test_handler_exception_is_structured_after_authorization():
    """32. 授权通过后 handler 异常被结构化捕获，Grant 已消耗。"""

    handler = Mock(side_effect=RuntimeError("boom"))
    registry, _ = make_tool_registry(handler=handler)
    audit = AuditLogger()
    manager, _ = make_manager(registry, audit_logger=audit)
    executor = ToolExecutor(
        registry,
        approval_manager=manager,
        audit_logger=audit,
    )
    grant = issue_grant(manager)

    outcome = executor.execute(WRITE_TOOL, ARGS, approval_grant=grant)

    assert outcome["success"] is False
    assert outcome["result"] is None
    assert "RuntimeError" in outcome["error"]
    assert "boom" in outcome["error"]
    assert [event.event_type for event in audit.list_events()][-1] == (
        "tool_execution_failed"
    )

    second = executor.execute(WRITE_TOOL, ARGS, approval_grant=grant)

    assert second["success"] is False
    assert "已被消费" in second["error"]
    assert handler.call_count == 1


def test_audit_trail_is_complete():
    """33. 请求 → 批准 → 授权 → 执行 全程可审计。"""

    registry, _ = make_tool_registry()
    audit = AuditLogger()
    manager, _ = make_manager(registry, audit_logger=audit)
    executor = ToolExecutor(
        registry,
        approval_manager=manager,
        audit_logger=audit,
    )
    request = manager.create_request(
        WRITE_TOOL, ARGS, summary="审计测试", task_id="task-1", step_id="step-1"
    )
    grant = manager.approve(request.request_id, "approver-1")

    executor.execute(
        WRITE_TOOL,
        ARGS,
        approval_grant=grant,
        task_id="task-1",
        step_id="step-1",
    )

    events = audit.list_events()
    assert [event.event_type for event in events] == [
        "approval_requested",
        "approval_approved",
        "tool_execution_authorized",
        "tool_execution_succeeded",
    ]
    assert events[0].request_id == request.request_id
    assert events[0].tool_name == WRITE_TOOL
    assert events[1].grant_id == grant.grant_id
    assert events[1].actor == "approver-1"
    assert events[2].grant_id == grant.grant_id
    assert events[2].request_id == request.request_id
    assert events[2].task_id == "task-1"
    assert events[2].step_id == "step-1"
    assert events[3].status == "success"


def test_audit_does_not_store_summary_or_args():
    """34. 审计日志不记录审批说明与完整参数（避免敏感信息落日志）。"""

    registry, _ = make_tool_registry()
    audit = AuditLogger()
    manager, _ = make_manager(registry, audit_logger=audit)
    executor = ToolExecutor(
        registry,
        approval_manager=manager,
        audit_logger=audit,
    )

    secret_args = {"question": "绝密参数-XYZ"}
    request = manager.create_request(
        WRITE_TOOL, secret_args, summary="机密说明-只给审批人看"
    )
    grant = manager.approve(request.request_id, "approver-1")
    executor.execute(WRITE_TOOL, secret_args, approval_grant=grant)

    dumped = json.dumps(
        [asdict(event) for event in audit.list_events()],
        ensure_ascii=False,
    )

    assert "机密说明" not in dumped
    assert "绝密参数" not in dumped


# ------------------------------------------------------ 兼容性（35~37）


def test_session_graph_still_runs():
    """35. TASK-010 不改变会话内核：Session graph 仍可运行。"""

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
    assert outcome["messages"][-1]["content"]


def test_lcj_diagnosis_chain_still_runs():
    """36. TASK-010 不改变 LCJ 链路：只读工具无需审批即可执行。"""

    issue = {
        "ticket_id": "ISSUE-TASK010",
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


def test_task_executor_cannot_bypass_approval():
    """37. 通过 Skill / Task 链路同样无法绕过写操作审批。"""

    registry, handler = make_tool_registry()
    tool_executor = ToolExecutor(registry)  # 没有审批管理器

    def runner(input_data: dict) -> dict:
        return tool_executor.execute(
            WRITE_TOOL, {"question": input_data["question"]}
        )

    skill_registry = SkillRegistry()
    skill_registry.register(
        SkillSpec(
            name="write_skill",
            description="尝试执行写工具",
            when_to_use="测试用",
            required_tools=(WRITE_TOOL,),
            runner=runner,
        )
    )
    task_executor = TaskExecutor(SkillExecutor(skill_registry, registry))
    plan = TaskPlan(
        task_id="task-bypass",
        goal="尝试绕过审批",
        steps=(
            PlanStep(
                step_id="step-1",
                skill_name="write_skill",
                input_data={"question": ARGS["question"]},
            ),
        ),
        max_steps=1,
    )

    outcome = task_executor.execute(plan)

    assert outcome.status == "success"  # 技能本身执行成功
    inner = outcome.step_results[0].result
    assert inner["success"] is False
    assert "权限拒绝" in inner["error"]
    handler.assert_not_called()
