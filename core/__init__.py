"""Agent 核心基础模块（TASK-007 ~ TASK-010）。

当前包含统一的注册、执行、任务与审批能力：

- core.registry：ToolSpec / ToolRegistry，显式白名单式工具注册中心；
- core.executor：ToolExecutor，统一的工具执行入口；
- core.skill_registry：SkillSpec / SkillRegistry，显式白名单式技能注册中心；
- core.skill_executor：SkillExecutor，统一的技能执行与依赖检查入口；
- core.task_models：PlanStep / TaskPlan / TaskExecutionResult 等任务数据结构；
- core.planner：TaskPlanner，确定性的任务规划器；
- core.task_executor：TaskExecutor，有界任务执行器，支持审批暂停与恢复；
- core.task_context：TaskExecutionContext，任务步骤执行上下文；
- core.task_checkpoint：TaskCheckpoint / TaskCheckpointStore，任务级进度快照；
- core.approval：ApprovalRequest / ApprovalGrant / ApprovalManager，
  人工审批与一次性授权（核心只校验和核销凭证，不执行工具）；
- core.audit：AuditLogger，只追加的内存审计日志。

本包不导入任何业务模块（main / llm_service / database / tools / skills），
也不发起任何网络或数据库调用。
"""

from .approval import (
    ApprovalError,
    ApprovalExpiredError,
    ApprovalGrant,
    ApprovalManager,
    ApprovalNotFoundError,
    ApprovalRequest,
    ApprovalRequiredError,
    ApprovalStateError,
    GrantConsumedError,
    GrantError,
    GrantExpiredError,
    GrantMismatchError,
    InvalidApprovalRequestError,
    InvalidGrantError,
    compute_args_digest,
)
from .audit import AuditEvent, AuditEventType, AuditLogger
from .executor import ToolExecutionResult, ToolExecutor
from .task_checkpoint import (
    CheckpointError,
    CheckpointNotFoundError,
    CheckpointStatus,
    InvalidCheckpointError,
    TaskCheckpoint,
    TaskCheckpointStore,
    new_checkpoint_id,
)
from .task_context import TaskExecutionContext
from .registry import (
    DuplicateToolError,
    InvalidToolSpecError,
    RiskLevel,
    ToolNotFoundError,
    ToolRegistry,
    ToolSpec,
)
from .planner import (
    DEFAULT_MAX_STEPS_LIMIT,
    PlanGenerationError,
    PlannerError,
    TaskPlanner,
)
from .skill_executor import SkillExecutionResult, SkillExecutor
from .skill_registry import (
    DuplicateSkillError,
    InvalidSkillSpecError,
    SkillNotFoundError,
    SkillRegistry,
    SkillSpec,
)
from .task_executor import DEFAULT_EXECUTION_MAX_STEPS, TaskExecutor
from .task_models import (
    InvalidTaskPlanError,
    PlanStep,
    TaskExecutionResult,
    TaskModelError,
    TaskPlan,
    TaskStepResult,
)

__all__ = [
    "ApprovalError",
    "ApprovalExpiredError",
    "ApprovalGrant",
    "ApprovalManager",
    "ApprovalNotFoundError",
    "ApprovalRequest",
    "ApprovalRequiredError",
    "ApprovalStateError",
    "AuditEvent",
    "AuditEventType",
    "AuditLogger",
    "CheckpointError",
    "CheckpointNotFoundError",
    "CheckpointStatus",
    "DEFAULT_EXECUTION_MAX_STEPS",
    "DEFAULT_MAX_STEPS_LIMIT",
    "DuplicateSkillError",
    "DuplicateToolError",
    "GrantConsumedError",
    "GrantError",
    "GrantExpiredError",
    "GrantMismatchError",
    "InvalidApprovalRequestError",
    "InvalidCheckpointError",
    "InvalidGrantError",
    "InvalidSkillSpecError",
    "InvalidTaskPlanError",
    "InvalidToolSpecError",
    "PlanGenerationError",
    "PlanStep",
    "PlannerError",
    "RiskLevel",
    "SkillExecutionResult",
    "SkillExecutor",
    "SkillNotFoundError",
    "SkillRegistry",
    "SkillSpec",
    "TaskExecutionResult",
    "TaskExecutionContext",
    "TaskExecutor",
    "TaskCheckpoint",
    "TaskCheckpointStore",
    "TaskModelError",
    "TaskPlan",
    "TaskPlanner",
    "TaskStepResult",
    "ToolExecutionResult",
    "ToolExecutor",
    "ToolNotFoundError",
    "ToolRegistry",
    "ToolSpec",
    "compute_args_digest",
    "new_checkpoint_id",
]
