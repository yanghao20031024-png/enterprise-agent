"""任务执行上下文（TASK-011）。

用途：把 task_id / step_id / ApprovalManager / 当前步骤 Grant 从
TaskExecutor 显式传递到 SkillExecutor → Skill Runner → ToolExecutor。

安全约束：
1. 上下文是显式的关键字参数，绝不放入 `input_data`，也不使用全局变量；
2. Grant 只存在于本次执行的调用栈与上下文中，不写入 Checkpoint、不持久化；
3. 上下文本身不授予任何权限——ToolExecutor 仍会重新调用
   ApprovalManager.validate_and_consume() 做最终校验；
4. 上下文可以由调用方构造，但伪造的 Grant 无法通过 ApprovalManager
   的对象身份校验。
"""

from dataclasses import dataclass

from core.approval import ApprovalGrant, ApprovalManager
from core.audit import AuditLogger


@dataclass(frozen=True)
class TaskExecutionContext:
    """一次任务步骤的执行上下文。

    参数：
    - task_id：所属任务 ID，参与 Grant 绑定；
    - step_id：当前步骤 ID，参与 Grant 绑定；
    - approval_manager：审批管理器；提供后，无 Grant 的写操作会创建审批申请；
    - approval_grant：仅用于“刚从审批恢复”的那一个步骤，绝不用于后续步骤；
    - audit_logger：可选审计日志；
    - request_approval：是否允许在缺少授权时自动创建审批申请（默认允许）。
    """

    task_id: str
    step_id: str
    approval_manager: ApprovalManager | None = None
    approval_grant: ApprovalGrant | None = None
    audit_logger: AuditLogger | None = None
    request_approval: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.task_id, str) or not self.task_id.strip():
            raise ValueError("task_id 必须是非空字符串")

        if not isinstance(self.step_id, str) or not self.step_id.strip():
            raise ValueError("step_id 必须是非空字符串")

        if self.approval_manager is not None and not callable(
            getattr(self.approval_manager, "validate_and_consume", None)
        ):
            raise TypeError("approval_manager 必须提供 validate_and_consume()")

        if self.approval_grant is not None and not isinstance(
            self.approval_grant, ApprovalGrant
        ):
            raise TypeError("approval_grant 必须是 ApprovalGrant 实例")

        if self.audit_logger is not None and not isinstance(
            self.audit_logger, AuditLogger
        ):
            raise TypeError("audit_logger 必须是 AuditLogger 实例")

        if not isinstance(self.request_approval, bool):
            raise TypeError("request_approval 必须是布尔值")


__all__ = ["TaskExecutionContext"]
