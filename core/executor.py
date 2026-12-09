"""统一工具执行器（TASK-007 / TASK-010 / TASK-011）。

执行入口只有一个：ToolExecutor.execute(tool_name, args, ...)。

固定流程：
1. 从 Registry 查找工具；
2. 工具不存在 → 结构化失败；
3. args 必须是字典；
4. 校验必填参数、未知参数；
5. 风险等级校验：
   - read：直接执行；
   - write / destructive：**必须在 handler 之前**取得由 ApprovalManager
     签发的、绑定本次工具/参数/任务/步骤的一次性 Grant，并通过核销校验；
   - 没有 Grant、没有注入 ApprovalManager、Grant 伪造/过期/已消费/不匹配，
     一律拒绝，handler 不会执行；
   - 在任务编排上下文（execution_context）中，缺少 Grant 或 Grant 已过期时，
     根据**本次实际收到的参数**创建 ApprovalRequest，并抛出
     ApprovalRequiredError，让上层保存进度并等待人工审批；
6. 执行 handler；
7. 统一捕获异常，绝不向上抛出（ApprovalRequiredError 是唯一的“暂停”信号）；
8. 返回标准执行结果，并写入审计日志。

授权与执行严格分离：本模块只校验、核销 Grant 与创建审批申请，
不批准任何请求，也不签发任何 Grant。
"""

from collections.abc import Mapping
from typing import Any, TypedDict

from core.approval import (
    ApprovalError,
    ApprovalManager,
    ApprovalRequiredError,
    GrantExpiredError,
)
from core.audit import AuditLogger
from core.registry import ToolNotFoundError, ToolRegistry
from core.task_context import TaskExecutionContext


class ToolExecutionResult(TypedDict):
    """统一执行结果（保留 TASK-007 字段，仅新增 failure_kind）。

    - success：执行是否成功（工具自身返回 success=False 也算失败）；
    - tool_name：请求的工具名称；
    - risk_level：工具风险等级；未找到工具时为空字符串；
    - result：handler 的原始返回字典；失败时为 None；
    - error：失败原因；成功时为 None；
    - failure_kind：失败类别，用于上层区分授权失败 / 参数失败 /
      handler 异常 / 工具自身失败；成功时为 None。
    """

    success: bool
    tool_name: str
    risk_level: str
    result: dict | None
    error: str | None
    failure_kind: str | None


def _failure(
    tool_name: Any,
    risk_level: str,
    error: str,
    failure_kind: str | None = None,
) -> ToolExecutionResult:
    """构造统一的失败结果。"""

    return {
        "success": False,
        "tool_name": tool_name if isinstance(tool_name, str) else "",
        "risk_level": risk_level,
        "result": None,
        "error": error,
        "failure_kind": failure_kind,
    }


class ToolExecutor:
    """基于 ToolRegistry 的统一执行器，始终是最终权限检查点。"""

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        approval_manager: ApprovalManager | None = None,
        audit_logger: AuditLogger | None = None,
    ) -> None:
        if not isinstance(registry, ToolRegistry):
            raise TypeError("ToolExecutor 需要 ToolRegistry 实例")

        if approval_manager is not None and not callable(
            getattr(approval_manager, "validate_and_consume", None)
        ):
            raise TypeError(
                "approval_manager 必须提供 validate_and_consume() "
                "（通常是 ApprovalManager 实例）"
            )

        self._registry = registry
        self._approval_manager = approval_manager
        self._audit = audit_logger

    @property
    def registry(self) -> ToolRegistry:
        return self._registry

    def execute(
        self,
        tool_name: str,
        args: Mapping[str, Any] | None = None,
        approval_grant: Any = None,
        task_id: str | None = None,
        step_id: str | None = None,
        execution_context: TaskExecutionContext | None = None,
    ) -> ToolExecutionResult:
        """执行一个已注册的工具，任何错误都以结构化结果返回。

        唯一例外：在任务编排上下文中需要人工审批时抛出
        ApprovalRequiredError，表示“暂停”，不是普通失败。
        """

        if execution_context is not None and not isinstance(
            execution_context, TaskExecutionContext
        ):
            raise TypeError("execution_context 必须是 TaskExecutionContext")

        # 1~2. 查找工具
        try:
            spec = self._registry.get(tool_name)
        except ToolNotFoundError as exc:
            self._audit_event(
                "tool_execution_denied",
                tool_name=tool_name if isinstance(tool_name, str) else "",
                task_id=task_id,
                step_id=step_id,
                status="denied",
                error=str(exc),
            )
            return _failure(tool_name, "", str(exc), "validation")

        # 3. 参数必须是字典
        if args is None:
            args = {}

        if not isinstance(args, Mapping):
            return self._deny(
                spec.name,
                spec.risk_level,
                "参数必须是字典",
                task_id=task_id,
                step_id=step_id,
                failure_kind="validation",
            )

        supplied = dict(args)

        # 4. 必填 / 未知参数
        missing = [name for name in spec.required_args if name not in supplied]
        if missing:
            return self._deny(
                spec.name,
                spec.risk_level,
                f"缺少必填参数：{', '.join(missing)}",
                task_id=task_id,
                step_id=step_id,
                failure_kind="validation",
            )

        allowed = set(spec.required_args) | set(spec.optional_args)
        unknown = sorted(set(supplied) - allowed)
        if unknown:
            return self._deny(
                spec.name,
                spec.risk_level,
                f"存在未知参数：{', '.join(unknown)}",
                task_id=task_id,
                step_id=step_id,
                failure_kind="validation",
            )

        # 5. 风险等级：写操作必须先核销一次性授权
        if spec.risk_level != "read":
            denied = self._authorize_write(
                spec_name=spec.name,
                risk_level=spec.risk_level,
                args=supplied,
                approval_grant=approval_grant,
                task_id=task_id,
                step_id=step_id,
                context=execution_context,
            )
            if denied is not None:
                return denied

        # 6. 执行 handler；必填参数按声明顺序位置传递，可选参数关键字传递
        positional = [supplied[name] for name in spec.required_args]
        keyword = {
            name: supplied[name]
            for name in spec.optional_args
            if name in supplied
        }

        try:
            payload = spec.handler(*positional, **keyword)
        except Exception as exc:
            error = f"执行异常：{type(exc).__name__}: {exc}"
            self._audit_event(
                "tool_execution_failed",
                tool_name=spec.name,
                task_id=task_id,
                step_id=step_id,
                risk_level=spec.risk_level,
                status="failed",
                error=error,
            )
            return _failure(spec.name, spec.risk_level, error, "handler")

        if not isinstance(payload, dict):
            error = "执行异常：工具返回值必须是字典"
            self._audit_event(
                "tool_execution_failed",
                tool_name=spec.name,
                task_id=task_id,
                step_id=step_id,
                risk_level=spec.risk_level,
                status="failed",
                error=error,
            )
            return _failure(spec.name, spec.risk_level, error, "handler")

        # 7. 统一结果：工具自身声明 success=False 时也视为失败
        success = True
        if "success" in payload:
            success = payload.get("success") is True

        error = None
        if not success:
            error = str(payload.get("error") or "工具返回 success=False")

        self._audit_event(
            "tool_execution_succeeded" if success else "tool_execution_failed",
            tool_name=spec.name,
            task_id=task_id,
            step_id=step_id,
            risk_level=spec.risk_level,
            status="success" if success else "failed",
            error=error,
        )

        return {
            "success": success,
            "tool_name": spec.name,
            "risk_level": spec.risk_level,
            "result": payload,
            "error": error,
            "failure_kind": None if success else "tool",
        }

    # ---------------------------------------------------------------- 内部

    def _authorize_write(
        self,
        *,
        spec_name: str,
        risk_level: str,
        args: Mapping[str, Any],
        approval_grant: Any,
        task_id: str | None,
        step_id: str | None,
        context: TaskExecutionContext | None,
    ) -> ToolExecutionResult | None:
        """写操作的授权校验；通过返回 None，拒绝返回失败结果。

        在任务编排上下文中，缺少授权或授权过期时创建审批申请并抛出
        ApprovalRequiredError；其余情况保持 TASK-010 的拒绝语义。
        """

        effective_task = (
            context.task_id if context is not None else str(task_id or "")
        )
        effective_step = (
            context.step_id if context is not None else str(step_id or "")
        )

        # 上下文与显式参数不一致时直接拒绝，避免“说一套做一套”
        if context is not None:
            if task_id is not None and str(task_id) != effective_task:
                return self._deny(
                    spec_name,
                    risk_level,
                    "权限拒绝：执行上下文与参数中的 task_id 不一致",
                    task_id=effective_task,
                    step_id=effective_step,
                )
            if step_id is not None and str(step_id) != effective_step:
                return self._deny(
                    spec_name,
                    risk_level,
                    "权限拒绝：执行上下文与参数中的 step_id 不一致",
                    task_id=effective_task,
                    step_id=effective_step,
                )

        manager = (
            context.approval_manager if context is not None else None
        ) or self._approval_manager

        # 上下文中携带的 Grant 与显式参数等价；两者不一致时直接拒绝
        context_grant = context.approval_grant if context is not None else None
        if (
            approval_grant is not None
            and context_grant is not None
            and approval_grant is not context_grant
        ):
            return self._deny(
                spec_name,
                risk_level,
                "权限拒绝：执行上下文与参数中的授权凭证不一致",
                task_id=effective_task,
                step_id=effective_step,
            )

        effective_grant = (
            approval_grant if approval_grant is not None else context_grant
        )

        if effective_grant is None:
            if (
                context is not None
                and context.request_approval
                and manager is not None
            ):
                return self._request_approval(
                    manager=manager,
                    spec_name=spec_name,
                    risk_level=risk_level,
                    args=args,
                    task_id=effective_task,
                    step_id=effective_step,
                )

            return self._deny(
                spec_name,
                risk_level,
                f"权限拒绝：{risk_level} 级工具需要人工审批，"
                "当前未提供有效授权凭证",
                task_id=effective_task,
                step_id=effective_step,
            )

        if manager is None:
            return self._deny(
                spec_name,
                risk_level,
                "权限拒绝：未配置审批管理器，"
                f"即使提供授权凭证也不能执行 {risk_level} 级工具",
                task_id=effective_task,
                step_id=effective_step,
            )

        try:
            # 恢复执行时在这里重新计算参数摘要，并重新校验全部绑定关系
            manager.validate_and_consume(
                effective_grant,
                spec_name,
                args,
                task_id=effective_task,
                step_id=effective_step,
                risk_level=risk_level,  # type: ignore[arg-type]
            )
        except GrantExpiredError as exc:
            # Grant 过期：旧 Grant 永远失效，必须基于本次实际参数重新申请
            if context is not None and context.request_approval:
                return self._request_approval(
                    manager=manager,
                    spec_name=spec_name,
                    risk_level=risk_level,
                    args=args,
                    task_id=effective_task,
                    step_id=effective_step,
                    reason=str(exc),
                )

            return self._deny(
                spec_name,
                risk_level,
                f"权限拒绝：{exc}",
                task_id=effective_task,
                step_id=effective_step,
            )
        except ApprovalError as exc:
            return self._deny(
                spec_name,
                risk_level,
                f"权限拒绝：{exc}",
                task_id=effective_task,
                step_id=effective_step,
            )

        self._audit_event(
            "tool_execution_authorized",
            tool_name=spec_name,
            task_id=effective_task,
            step_id=effective_step,
            risk_level=risk_level,
            grant_id=getattr(effective_grant, "grant_id", ""),
            request_id=getattr(effective_grant, "request_id", ""),
            status="authorized",
        )

        return None

    def _request_approval(
        self,
        *,
        manager: ApprovalManager,
        spec_name: str,
        risk_level: str,
        args: Mapping[str, Any],
        task_id: str,
        step_id: str,
        reason: str = "",
    ) -> ToolExecutionResult | None:
        """基于实际执行参数创建审批申请，并抛出明确的暂停信号。

        该函数永远不会执行 handler，也不会批准任何请求。
        只有创建申请本身失败时才返回结构化拒绝。
        """

        try:
            request = manager.create_request(
                spec_name,
                args,
                summary=(
                    f"任务 {task_id or '未知'} 的步骤 {step_id or '未知'} "
                    f"请求执行 {risk_level} 级工具 {spec_name}"
                ),
                risk_level=risk_level,  # type: ignore[arg-type]
                task_id=task_id,
                step_id=step_id,
            )
        except ApprovalError as exc:
            return self._deny(
                spec_name,
                risk_level,
                f"权限拒绝：无法创建审批申请：{exc}",
                task_id=task_id,
                step_id=step_id,
            )

        self._audit_event(
            "tool_execution_denied",
            tool_name=spec_name,
            task_id=task_id,
            step_id=step_id,
            risk_level=risk_level,
            request_id=request.request_id,
            status="waiting_approval",
            error=f"需要人工审批：{request.request_id}"
            + (f"（{reason}）" if reason else ""),
        )

        raise ApprovalRequiredError(
            request,
            task_id=task_id,
            step_id=step_id,
        )

    def _deny(
        self,
        tool_name: str,
        risk_level: str,
        error: str,
        *,
        task_id: str | None = None,
        step_id: str | None = None,
        failure_kind: str = "authorization",
    ) -> ToolExecutionResult:
        """统一的拒绝路径：记录审计并返回结构化失败。"""

        self._audit_event(
            "tool_execution_denied",
            tool_name=tool_name,
            task_id=task_id,
            step_id=step_id,
            risk_level=risk_level,
            status="denied",
            error=error,
        )
        return _failure(tool_name, risk_level, error, failure_kind)

    def _audit_event(self, event_type: str, **fields: Any) -> None:
        """审计失败不能影响执行流程（更不能绕过授权检查）。"""

        if self._audit is None:
            return

        try:
            self._audit.record(event_type, **fields)  # type: ignore[arg-type]
        except Exception:
            pass


__all__ = ["ToolExecutionResult", "ToolExecutor"]
