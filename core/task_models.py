"""任务规划与执行的数据结构（TASK-009）。

设计原则：
1. 尽量使用 dataclass；
2. Planner 的输出属于**不可信输入**，因此 TaskPlan 在构造时就做确定性校验：
   ID 合法、ID 不重复、步骤非空、max_steps 为正整数、步骤数不超过 max_steps、
   时间字段为 ISO 8601；
3. 不存放 API Key、密码、Token 等敏感信息；
4. 执行器只消费 TaskPlan，不接受裸字典或任意对象。
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

# 任务 ID 与步骤 ID：字母开头，允许字母、数字、下划线、点、冒号、连字符
_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")

# Skill 名称与服务注册表保持同一约束
_SKILL_NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")

# 单步状态：pending → running → success / failed；未执行到的步骤标记 skipped；
# waiting_approval 表示该步骤因需要人工审批而暂停
PlanStepStatus = Literal[
    "pending",
    "running",
    "waiting_approval",
    "success",
    "failed",
    "skipped",
]

# 任务最终 / 中间状态：
# - pending / running / waiting_approval / manual_review 属于未完成状态；
# - success / partial / failed / denied 属于终态；
#   manual_review 表示授权已消费但执行结果不明确，必须人工核查，禁止自动重放。
TaskStatus = Literal[
    "pending",
    "running",
    "waiting_approval",
    "manual_review",
    "success",
    "partial",
    "failed",
    "denied",
]

_ALLOWED_STEP_STATUSES = {
    "pending",
    "running",
    "waiting_approval",
    "success",
    "failed",
    "skipped",
}
_ALLOWED_TASK_STATUSES = {
    "pending",
    "running",
    "waiting_approval",
    "manual_review",
    "success",
    "partial",
    "failed",
    "denied",
}


class TaskModelError(Exception):
    """任务数据结构错误的基类。"""


class InvalidTaskPlanError(TaskModelError, ValueError):
    """TaskPlan / PlanStep 不合法。"""


def _validate_iso8601(value: object, label: str) -> str:
    """校验 ISO 8601 时间字符串。"""

    if not isinstance(value, str) or not value:
        raise InvalidTaskPlanError(f"{label} 必须是 ISO 8601 字符串")

    try:
        datetime.fromisoformat(value)
    except ValueError as exc:
        raise InvalidTaskPlanError(
            f"{label} 不是合法的 ISO 8601 时间：{value}"
        ) from exc

    return value


def _validate_positive_int(value: object, label: str) -> int:
    """校验正整数（显式排除 bool，因为 bool 是 int 的子类）。"""

    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise InvalidTaskPlanError(f"{label} 必须是正整数")

    return value


@dataclass(frozen=True)
class PlanStep:
    """计划中的一步。

    input_data 会在执行时原样传给 SkillExecutor，不做模型或网络调用。
    """

    step_id: str
    skill_name: str
    input_data: dict = field(default_factory=dict)
    description: str = ""
    required: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.step_id, str) or not _ID_PATTERN.match(self.step_id):
            raise InvalidTaskPlanError(f"步骤 ID 不合法：{self.step_id!r}")

        if not isinstance(self.skill_name, str) or not _SKILL_NAME_PATTERN.match(
            self.skill_name
        ):
            raise InvalidTaskPlanError(
                f"步骤 {self.step_id} 的 Skill 名称不合法：{self.skill_name!r}"
            )

        if not isinstance(self.input_data, dict):
            raise InvalidTaskPlanError(
                f"步骤 {self.step_id} 的 input_data 必须是字典"
            )

        if not isinstance(self.description, str):
            raise InvalidTaskPlanError(
                f"步骤 {self.step_id} 的 description 必须是字符串"
            )

        if not isinstance(self.required, bool):
            raise InvalidTaskPlanError(
                f"步骤 {self.step_id} 的 required 必须是布尔值"
            )


@dataclass(frozen=True)
class TaskPlan:
    """一份完整的任务计划。

    构造即校验：非法计划无法被创建，因此执行器不会拿到“格式上就不可用”的计划；
    执行器仍会再次做后端校验，不信任 Planner 生成的值。
    """

    task_id: str
    goal: str
    steps: tuple[PlanStep, ...] = field(default_factory=tuple)
    max_steps: int = 1
    stop_on_failure: bool = True
    created_at: str = ""

    def __post_init__(self) -> None:
        # 允许传入 list，统一归一化为 tuple，保证不可变
        if isinstance(self.steps, list):
            object.__setattr__(self, "steps", tuple(self.steps))

        if not isinstance(self.task_id, str) or not _ID_PATTERN.match(self.task_id):
            raise InvalidTaskPlanError(f"任务 ID 不合法：{self.task_id!r}")

        if not isinstance(self.goal, str) or not self.goal.strip():
            raise InvalidTaskPlanError("任务目标不能为空")

        if not isinstance(self.steps, tuple):
            raise InvalidTaskPlanError("steps 必须是元组或列表")

        if not self.steps:
            raise InvalidTaskPlanError("任务计划不能为空")

        if not all(isinstance(step, PlanStep) for step in self.steps):
            raise InvalidTaskPlanError("steps 中只能包含 PlanStep")

        _validate_positive_int(self.max_steps, "max_steps")

        if len(self.steps) > self.max_steps:
            raise InvalidTaskPlanError(
                f"步骤数 {len(self.steps)} 超过 max_steps={self.max_steps}"
            )

        step_ids = [step.step_id for step in self.steps]
        if len(set(step_ids)) != len(step_ids):
            raise InvalidTaskPlanError("步骤 ID 不能重复")

        if not isinstance(self.stop_on_failure, bool):
            raise InvalidTaskPlanError("stop_on_failure 必须是布尔值")

        if not self.created_at:
            object.__setattr__(self, "created_at", datetime.now().isoformat())

        _validate_iso8601(self.created_at, "created_at")


@dataclass
class TaskStepResult:
    """单步执行结果。"""

    step_id: str
    skill_name: str
    status: str = "pending"
    result: dict | None = None
    error: str | None = None

    def __post_init__(self) -> None:
        if self.status not in _ALLOWED_STEP_STATUSES:
            raise InvalidTaskPlanError(f"非法的步骤状态：{self.status}")


@dataclass(frozen=True)
class TaskExecutionResult:
    """任务执行汇总结果。

    TASK-011 新增字段均为可选，旧构造方式保持兼容：
    - approval_request_id：暂停等待审批时的审批请求 ID；
    - checkpoint_id：对应的任务 Checkpoint ID；
    - next_step_index：下一次恢复应从哪个步骤索引开始。
    """

    task_id: str
    goal: str
    status: str
    step_results: tuple[TaskStepResult, ...] = field(default_factory=tuple)
    completed_steps: int = 0
    failed_steps: int = 0
    error: str | None = None
    started_at: str = ""
    finished_at: str = ""
    approval_request_id: str = ""
    checkpoint_id: str = ""
    next_step_index: int = 0

    def __post_init__(self) -> None:
        if self.status not in _ALLOWED_TASK_STATUSES:
            raise InvalidTaskPlanError(f"非法的任务状态：{self.status}")

        if isinstance(self.step_results, list):
            object.__setattr__(self, "step_results", tuple(self.step_results))

        for value, label in (
            (self.completed_steps, "completed_steps"),
            (self.failed_steps, "failed_steps"),
            (self.next_step_index, "next_step_index"),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise InvalidTaskPlanError(f"{label} 必须是非负整数")

        for value, label in (
            (self.approval_request_id, "approval_request_id"),
            (self.checkpoint_id, "checkpoint_id"),
        ):
            if not isinstance(value, str):
                raise InvalidTaskPlanError(f"{label} 必须是字符串")


__all__ = [
    "InvalidTaskPlanError",
    "PlanStep",
    "PlanStepStatus",
    "TaskExecutionResult",
    "TaskModelError",
    "TaskPlan",
    "TaskStatus",
    "TaskStepResult",
]
