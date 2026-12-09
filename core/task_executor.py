"""有界任务执行器（TASK-009 / TASK-011）。

职责：
1. 接收 TaskPlan，按顺序通过 SkillExecutor 执行每一步，并汇总结果；
2. 未注入 ApprovalManager 时，行为与 TASK-009 完全一致；
3. 注入 ApprovalManager 时，支持审批中断与恢复：
   - Skill 内部调用 write / destructive 工具且没有有效 Grant 时，
     ToolExecutor 创建审批申请并抛出 ApprovalRequiredError；
   - TaskExecutor 保存 Checkpoint，进入 waiting_approval，不把审批等待
     当作普通失败；
   - approve_task() 只签发 Grant，不执行工具；
   - resume() 使用调用方传入的真实 Grant 从暂停步骤继续执行；
   - 已完成步骤直接复用 Checkpoint 中的结果，不会重复执行。

安全边界：
1. Grant 不写入 Checkpoint，也不进入 input_data；
2. 恢复时由 ToolExecutor 重新校验参数摘要、工具、task_id、step_id、
   风险等级与有效期，并一次性消费；
3. 每个任务使用独立 RLock，running 状态禁止重复恢复；
4. Grant 已消费但执行结果不明确时进入 manual_review，禁止自动重放；
5. 不自动批准、不签发 Grant、不重试工具执行。
"""

from dataclasses import replace
from datetime import datetime

from core.approval import ApprovalGrant, ApprovalManager, ApprovalRequiredError
from core.audit import AuditLogger
from core.skill_executor import SkillExecutor
from core.task_checkpoint import (
    InvalidCheckpointError,
    TaskCheckpoint,
    TaskCheckpointStore,
    new_checkpoint_id,
)
from core.task_context import TaskExecutionContext
from core.task_models import (
    TaskExecutionResult,
    TaskPlan,
    TaskStepResult,
)

# 执行器侧的系统硬上限：不复用 Planner 的配置，避免“自己校验自己”
DEFAULT_EXECUTION_MAX_STEPS = 10


def _now_iso() -> str:
    return datetime.now().isoformat()


class TaskExecutor:
    """按计划调度技能的执行器，可选支持审批中断与恢复。"""

    def __init__(
        self,
        skill_executor: SkillExecutor,
        *,
        max_steps_limit: int = DEFAULT_EXECUTION_MAX_STEPS,
        approval_manager: ApprovalManager | None = None,
        checkpoint_store: TaskCheckpointStore | None = None,
        audit_logger: AuditLogger | None = None,
    ) -> None:
        if not isinstance(skill_executor, SkillExecutor):
            raise TypeError("TaskExecutor 需要 SkillExecutor 实例")

        if (
            isinstance(max_steps_limit, bool)
            or not isinstance(max_steps_limit, int)
            or max_steps_limit <= 0
        ):
            raise ValueError("max_steps_limit 必须是正整数")

        if approval_manager is not None and not callable(
            getattr(approval_manager, "validate_and_consume", None)
        ):
            raise TypeError("approval_manager 必须提供 validate_and_consume()")

        if checkpoint_store is not None and not isinstance(
            checkpoint_store, TaskCheckpointStore
        ):
            raise TypeError("checkpoint_store 必须是 TaskCheckpointStore 实例")

        if audit_logger is not None and not isinstance(audit_logger, AuditLogger):
            raise TypeError("audit_logger 必须是 AuditLogger 实例")

        self._skill_executor = skill_executor
        self._max_steps_limit = max_steps_limit
        self._approval_manager = approval_manager
        self._checkpoints = (
            checkpoint_store
            if checkpoint_store is not None
            else TaskCheckpointStore()
        )
        self._audit = audit_logger

    # ------------------------------------------------------------ 执行入口

    def execute(self, plan: TaskPlan) -> TaskExecutionResult:
        """执行一份计划；带审批时可能返回 waiting_approval。"""

        started_at = _now_iso()

        validation_error = self._validate_plan(plan)
        if validation_error is not None:
            return self._failure_result(plan, validation_error, started_at)

        # 未启用审批编排：保持 TASK-009 行为完全不变
        if self._approval_manager is None:
            return self._execute_legacy(plan, started_at)

        with self._checkpoints.lock_for(plan.task_id):
            if self._checkpoints.get(plan.task_id) is not None:
                return self._bare_failure(
                    plan.task_id,
                    started_at,
                    "任务已存在 Checkpoint，请使用 resume() 恢复"
                    "或使用新的 task_id",
                    goal=plan.goal,
                )

            checkpoint = TaskCheckpoint(
                checkpoint_id=new_checkpoint_id(),
                task_id=plan.task_id,
                plan=plan,
                status="running",
                step_results=tuple(
                    TaskStepResult(
                        step_id=step.step_id,
                        skill_name=step.skill_name,
                    )
                    for step in plan.steps
                ),
                next_step_index=0,
                created_at=started_at,
                updated_at=started_at,
            )
            self._checkpoints.save(checkpoint)

            return self._continue(
                checkpoint,
                started_at,
                grant=None,
                grant_index=None,
            )

    # ------------------------------------------------------------ 审批操作

    def approve_task(self, task_id: str, approver_id: str) -> ApprovalGrant:
        """批准暂停中的任务：只签发 Grant，不执行任何工具。"""

        if self._approval_manager is None:
            raise InvalidCheckpointError("未配置审批管理器，不能批准任务")

        with self._checkpoints.lock_for(task_id):
            checkpoint = self._checkpoints.require(task_id)

            if checkpoint.status != "waiting_approval":
                raise InvalidCheckpointError(
                    f"任务状态为 {checkpoint.status}，不能批准"
                )

            grant = self._approval_manager.approve(
                checkpoint.approval_request_id,
                approver_id,
            )

            self._checkpoints.save(
                checkpoint.evolve(
                    status="approved",
                    updated_at=_now_iso(),
                    error=None,
                )
            )

            return grant

    def deny_task(
        self,
        task_id: str,
        approver_id: str,
        reason: str = "",
    ) -> TaskCheckpoint:
        """拒绝暂停中的任务：任务进入 denied，此后不能恢复。"""

        if self._approval_manager is None:
            raise InvalidCheckpointError("未配置审批管理器，不能拒绝任务")

        with self._checkpoints.lock_for(task_id):
            checkpoint = self._checkpoints.require(task_id)

            if checkpoint.status != "waiting_approval":
                raise InvalidCheckpointError(
                    f"任务状态为 {checkpoint.status}，不能拒绝"
                )

            self._approval_manager.deny(
                checkpoint.approval_request_id,
                approver_id,
                reason,
            )

            denied = checkpoint.evolve(
                status="denied",
                updated_at=_now_iso(),
                error=str(reason or "") or None,
            )
            self._checkpoints.save(denied)
            return denied

    # ------------------------------------------------------------ 恢复

    def resume(self, task_id: str, grant: ApprovalGrant) -> TaskExecutionResult:
        """使用真实 Grant 恢复暂停任务；任何不安全状态都安全失败。"""

        started_at = _now_iso()

        if not isinstance(task_id, str) or not task_id:
            return self._bare_failure(
                "", started_at, "task_id 必须是非空字符串"
            )

        if not isinstance(grant, ApprovalGrant):
            return self._bare_failure(
                task_id,
                started_at,
                "授权凭证无效：必须是 ApprovalManager 签发的 ApprovalGrant",
            )

        with self._checkpoints.lock_for(task_id):
            checkpoint = self._checkpoints.get(task_id)
            if checkpoint is None:
                return self._bare_failure(
                    task_id,
                    started_at,
                    f"Checkpoint 不存在：{task_id}",
                )

            validation_error = self._validate_plan(checkpoint.plan)
            if validation_error is not None:
                failed = self._save_snapshot(
                    checkpoint,
                    [replace(item) for item in checkpoint.step_results],
                    status="failed",
                    error=validation_error,
                )
                return self._report(failed, started_at, status="failed")

            if checkpoint.status == "running":
                return self._report(
                    checkpoint,
                    started_at,
                    status="failed",
                    error="任务正在执行，禁止重复恢复",
                )

            if checkpoint.status not in {"waiting_approval", "approved"}:
                return self._report(
                    checkpoint,
                    started_at,
                    status="failed",
                    error=f"任务状态为 {checkpoint.status}，不允许恢复",
                )

            if grant.request_id != checkpoint.approval_request_id:
                return self._report(
                    checkpoint,
                    started_at,
                    status="failed",
                    error="授权与当前任务的审批请求不匹配",
                )

            if grant.task_id != checkpoint.task_id:
                return self._report(
                    checkpoint,
                    started_at,
                    status="failed",
                    error="授权 task_id 不匹配",
                )

            if grant.step_id != checkpoint.paused_step_id:
                return self._report(
                    checkpoint,
                    started_at,
                    status="failed",
                    error="授权 step_id 不匹配",
                )

            # 原子状态转换：拿到任务锁后才置为 running
            running = self._save_snapshot(
                checkpoint,
                [replace(item) for item in checkpoint.step_results],
                status="running",
                error=None,
            )

            return self._continue(
                running,
                started_at,
                grant=grant,
                grant_index=running.next_step_index,
            )

    # ------------------------------------------------------------ 查询

    def get_task(self, task_id: str) -> TaskCheckpoint | None:
        """查询任务当前状态；不存在返回 None。"""

        return self._checkpoints.get(task_id)

    def list_waiting_tasks(self) -> list[TaskCheckpoint]:
        """查询所有等待人工审批的任务。"""

        return self._checkpoints.list_waiting()

    # ------------------------------------------------ TASK-009 兼容执行

    def _execute_legacy(
        self,
        plan: TaskPlan,
        started_at: str,
    ) -> TaskExecutionResult:
        """未启用审批时的原有执行逻辑（行为保持不变）。"""

        step_results = [
            TaskStepResult(step_id=step.step_id, skill_name=step.skill_name)
            for step in plan.steps
        ]

        stopped_early = False

        for index, step in enumerate(plan.steps):
            if stopped_early:
                step_results[index].status = "skipped"
                continue

            step_result = step_results[index]
            step_result.status = "running"

            outcome = self._skill_executor.execute(
                step.skill_name,
                step.input_data,
            )

            if outcome.get("success") is True:
                step_result.status = "success"
                step_result.result = outcome.get("result")
                step_result.error = None
            else:
                step_result.status = "failed"
                step_result.result = None
                step_result.error = str(
                    outcome.get("error") or "技能执行失败"
                )
                if plan.stop_on_failure:
                    stopped_early = True

        completed_steps = sum(
            1 for item in step_results if item.status == "success"
        )
        failed_steps = sum(
            1 for item in step_results if item.status == "failed"
        )

        if completed_steps == len(step_results):
            status = "success"
        elif completed_steps > 0:
            status = "partial"
        else:
            status = "failed"

        errors = [
            f"{item.step_id}: {item.error}"
            for item in step_results
            if item.status == "failed"
        ]

        return TaskExecutionResult(
            task_id=plan.task_id,
            goal=plan.goal,
            status=status,
            step_results=tuple(step_results),
            completed_steps=completed_steps,
            failed_steps=failed_steps,
            error="；".join(errors) if errors else None,
            started_at=started_at,
            finished_at=_now_iso(),
        )

    # ------------------------------------------------ 审批编排执行核心

    def _continue(
        self,
        checkpoint: TaskCheckpoint,
        started_at: str,
        *,
        grant: ApprovalGrant | None,
        grant_index: int | None,
    ) -> TaskExecutionResult:
        """从 checkpoint.next_step_index 开始执行剩余步骤。"""

        plan = checkpoint.plan
        results = [replace(item) for item in checkpoint.step_results]
        index = checkpoint.next_step_index

        while index < len(plan.steps):
            step = plan.steps[index]
            current = results[index]
            current.status = "running"

            grant_for_step = (
                grant
                if grant is not None and grant_index == index
                else None
            )

            context = TaskExecutionContext(
                task_id=plan.task_id,
                step_id=step.step_id,
                approval_manager=self._approval_manager,
                approval_grant=grant_for_step,
                audit_logger=self._audit,
            )

            # 先保存“正在执行”且执行位置不推进，防止崩溃后重复执行
            checkpoint = self._save_snapshot(
                checkpoint,
                results,
                status="running",
                next_step_index=index,
                paused_step_id=step.step_id,
                error=None,
            )

            try:
                outcome = self._skill_executor.execute(
                    step.skill_name,
                    step.input_data,
                    execution_context=context,
                )
            except ApprovalRequiredError as exc:
                # 审批暂停：不是失败，保存进度并停止
                current.status = "waiting_approval"
                current.result = None
                current.error = None
                checkpoint = self._save_snapshot(
                    checkpoint,
                    results,
                    status="waiting_approval",
                    next_step_index=index,
                    paused_step_id=step.step_id,
                    approval_request_id=exc.request_id,
                    error=None,
                )
                return self._report(
                    checkpoint,
                    started_at,
                    status="waiting_approval",
                )
            except Exception as exc:
                # 编排层自身异常：可能在授权消费前后发生
                error = f"任务执行异常：{type(exc).__name__}: {exc}"
                if grant_for_step is not None:
                    if self._is_consumed(grant_for_step):
                        current.status = "failed"
                        current.error = error
                        checkpoint = self._save_snapshot(
                            checkpoint,
                            results,
                            status="manual_review",
                            next_step_index=index,
                            paused_step_id=step.step_id,
                            error=error,
                        )
                        return self._report(
                            checkpoint,
                            started_at,
                            status="manual_review",
                        )

                    # Grant 尚未消费：保留原 Grant，允许再次 resume
                    current.status = "waiting_approval"
                    current.error = error
                    checkpoint = self._save_snapshot(
                        checkpoint,
                        results,
                        status="approved",
                        next_step_index=index,
                        paused_step_id=step.step_id,
                        error=error
                        + "（原授权尚未消费，可使用同一 Grant 再次恢复）",
                    )
                    return self._report(
                        checkpoint,
                        started_at,
                        status="failed",
                    )

                current.status = "failed"
                current.error = error
                return self._handle_step_failure(
                    checkpoint,
                    results,
                    index,
                    started_at,
                    error,
                )

            outcome_kind, error, failure_kind = self._interpret_outcome(outcome)

            # 技能层失败且 Grant 已被消费：无法确认 handler 是否已执行，
            # 结果不明确，必须进入人工核查，禁止自动重放
            if (
                outcome_kind == "skill_failure"
                and grant_for_step is not None
                and self._is_consumed(grant_for_step)
            ):
                outcome_kind = "unclear"

            if outcome_kind == "success":
                current.status = "success"
                current.result = (
                    outcome.get("result")
                    if isinstance(outcome.get("result"), dict)
                    else None
                )
                current.error = None

                # 原子地“保存结果 + 推进执行位置”，避免重复执行
                checkpoint = self._save_snapshot(
                    checkpoint,
                    results,
                    status="running",
                    next_step_index=index + 1,
                    paused_step_id="",
                    approval_request_id="",
                    error=None,
                )
                index += 1
                # 一个 Grant 只用于被批准的那一个步骤
                grant = None
                grant_index = None
                continue

            if outcome_kind == "unclear":
                # 授权已消费但结果不明确：禁止自动重放
                current.status = "failed"
                current.error = error
                checkpoint = self._save_snapshot(
                    checkpoint,
                    results,
                    status="manual_review",
                    next_step_index=index,
                    paused_step_id=step.step_id,
                    error=error,
                )
                return self._report(
                    checkpoint,
                    started_at,
                    status="manual_review",
                )

            if (
                outcome_kind == "skill_failure"
                and grant_for_step is not None
                and not self._is_consumed(grant_for_step)
            ):
                # 技能在调用 ToolExecutor 之前就失败：原 Grant 仍未消费
                current.status = "waiting_approval"
                current.error = error
                checkpoint = self._save_snapshot(
                    checkpoint,
                    results,
                    status="approved",
                    next_step_index=index,
                    paused_step_id=step.step_id,
                    error=error
                    + "（原授权尚未消费，可使用同一 Grant 再次恢复）",
                )
                return self._report(
                    checkpoint,
                    started_at,
                    status="failed",
                )

            if (
                outcome_kind == "tool_failure"
                and grant_for_step is not None
                and not self._is_consumed(grant_for_step)
                and failure_kind == "authorization"
            ):
                # 授权校验未通过且没有任何执行发生：保留已批准状态，
                # 允许使用其他有效 Grant 再次恢复（不会自动重放工具）
                current.status = "waiting_approval"
                current.error = error
                checkpoint = self._save_snapshot(
                    checkpoint,
                    results,
                    status="approved",
                    next_step_index=index,
                    paused_step_id=step.step_id,
                    error=error
                    + "（授权校验未通过，原授权尚未消费，"
                    "可使用其他有效 Grant 再次恢复）",
                )
                return self._report(
                    checkpoint,
                    started_at,
                    status="failed",
                )

            # 工具执行失败（handler 异常或工具返回失败）：
            # Grant 已消费也不允许自动重放
            current.status = "failed"
            current.error = error
            handled = self._handle_step_failure(
                checkpoint,
                results,
                index,
                started_at,
                error,
            )
            if handled is not None:
                return handled

            checkpoint = self._checkpoints.require(plan.task_id)
            results = [replace(item) for item in checkpoint.step_results]
            index = checkpoint.next_step_index
            grant = None
            grant_index = None

        return self._finalize(checkpoint, results, started_at)

    def _handle_step_failure(
        self,
        checkpoint: TaskCheckpoint,
        results: list[TaskStepResult],
        index: int,
        started_at: str,
        error: str,
    ) -> TaskExecutionResult | None:
        """处理普通步骤失败；返回 None 表示继续执行后续步骤。"""

        plan = checkpoint.plan

        if not plan.stop_on_failure:
            checkpoint = self._save_snapshot(
                checkpoint,
                results,
                status="running",
                next_step_index=index + 1,
                paused_step_id="",
                approval_request_id="",
                error=None,
            )
            return None

        for later in results[index + 1 :]:
            later.status = "skipped"

        status = self._aggregate_status(results)
        checkpoint = self._save_snapshot(
            checkpoint,
            results,
            status=status,
            next_step_index=index,
            paused_step_id="",
            approval_request_id="",
            error=error,
        )
        return self._report(checkpoint, started_at, status=status)

    def _finalize(
        self,
        checkpoint: TaskCheckpoint,
        results: list[TaskStepResult],
        started_at: str,
    ) -> TaskExecutionResult:
        status = self._aggregate_status(results)

        errors = [
            f"{item.step_id}: {item.error}"
            for item in results
            if item.status == "failed" and item.error
        ]

        checkpoint = self._save_snapshot(
            checkpoint,
            results,
            status=status,
            next_step_index=len(checkpoint.plan.steps),
            paused_step_id="",
            approval_request_id="",
            error="；".join(errors) if errors else None,
        )

        return self._report(checkpoint, started_at, status=status)

    # ------------------------------------------------------------ 工具方法

    @staticmethod
    def _interpret_outcome(
        outcome: dict,
    ) -> tuple[str, str | None, str | None]:
        """把 SkillExecutor 结果归类。

        - success：步骤成功；
        - tool_failure：工具返回失败（授权失败或 handler 失败）；
        - skill_failure：技能层失败（runner 抛错等）。

        “Grant 已消费但结果不明确”由调用方结合 is_consumed() 判定。
        """

        if outcome.get("success") is not True:
            return (
                "skill_failure",
                str(outcome.get("error") or "技能执行失败"),
                None,
            )

        payload = outcome.get("result")
        if isinstance(payload, dict) and payload.get("success") is False:
            return (
                "tool_failure",
                str(payload.get("error") or "工具执行失败"),
                str(payload.get("failure_kind") or ""),
            )

        return "success", None, None

    def _is_consumed(self, grant: ApprovalGrant) -> bool:
        if self._approval_manager is None:
            return False
        return self._approval_manager.is_consumed(grant)

    def _save_snapshot(
        self,
        checkpoint: TaskCheckpoint,
        results: list[TaskStepResult],
        **changes: object,
    ) -> TaskCheckpoint:
        updated = checkpoint.evolve(
            step_results=tuple(results),
            updated_at=_now_iso(),
            **changes,
        )
        self._checkpoints.save(updated)
        return updated

    @staticmethod
    def _aggregate_status(results: list[TaskStepResult]) -> str:
        completed = sum(1 for item in results if item.status == "success")
        if completed == len(results):
            return "success"
        if completed > 0:
            return "partial"
        return "failed"

    def _report(
        self,
        checkpoint: TaskCheckpoint,
        started_at: str,
        *,
        status: str | None = None,
        error: str | None = None,
    ) -> TaskExecutionResult:
        final_status = status or checkpoint.status

        completed = sum(
            1
            for item in checkpoint.step_results
            if item.status == "success"
        )
        failed = sum(
            1 for item in checkpoint.step_results if item.status == "failed"
        )

        final_error = error if error is not None else checkpoint.error
        if final_status == "waiting_approval" and not final_error:
            final_error = f"等待人工审批：{checkpoint.approval_request_id}"

        return TaskExecutionResult(
            task_id=checkpoint.task_id,
            goal=checkpoint.plan.goal,
            status=final_status,
            step_results=tuple(
                replace(item) for item in checkpoint.step_results
            ),
            completed_steps=completed,
            failed_steps=failed,
            error=final_error,
            started_at=started_at,
            finished_at=_now_iso(),
            approval_request_id=checkpoint.approval_request_id,
            checkpoint_id=checkpoint.checkpoint_id,
            next_step_index=checkpoint.next_step_index,
        )

    def _bare_failure(
        self,
        task_id: str,
        started_at: str,
        error: str,
        *,
        goal: str = "",
    ) -> TaskExecutionResult:
        return TaskExecutionResult(
            task_id=task_id,
            goal=goal,
            status="failed",
            step_results=(),
            completed_steps=0,
            failed_steps=0,
            error=error,
            started_at=started_at,
            finished_at=_now_iso(),
        )

    def _failure_result(
        self,
        plan: object,
        error: str,
        started_at: str,
    ) -> TaskExecutionResult:
        """计划校验失败时的结果：任何步骤都不执行。"""

        task_id = plan.task_id if isinstance(plan, TaskPlan) else ""
        goal = plan.goal if isinstance(plan, TaskPlan) else ""

        return TaskExecutionResult(
            task_id=task_id,
            goal=goal,
            status="failed",
            step_results=(),
            completed_steps=0,
            failed_steps=0,
            error=error,
            started_at=started_at,
            finished_at=_now_iso(),
        )

    def _validate_plan(self, plan: object) -> str | None:
        """返回错误描述；None 表示校验通过。"""

        if not isinstance(plan, TaskPlan):
            return "计划类型错误：必须是 TaskPlan"

        if not plan.steps:
            return "任务计划不能为空"

        if plan.max_steps > self._max_steps_limit:
            return (
                f"max_steps={plan.max_steps} 超过系统上限 "
                f"{self._max_steps_limit}"
            )

        if len(plan.steps) > plan.max_steps:
            return f"步骤数 {len(plan.steps)} 超过 max_steps={plan.max_steps}"

        if len(plan.steps) > self._max_steps_limit:
            return f"步骤数 {len(plan.steps)} 超过系统上限 {self._max_steps_limit}"

        step_ids = [step.step_id for step in plan.steps]
        if len(set(step_ids)) != len(step_ids):
            return "步骤 ID 不能重复"

        missing = [
            step.skill_name
            for step in plan.steps
            if not self._skill_executor.registry.has(step.skill_name)
        ]
        if missing:
            return "计划引用了未注册的技能：" + ", ".join(sorted(set(missing)))

        return None


__all__ = ["DEFAULT_EXECUTION_MAX_STEPS", "TaskExecutor"]
