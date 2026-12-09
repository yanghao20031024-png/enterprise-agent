"""确定性任务规划器（TASK-009）。

本模块只负责“把任务目标转换成经过校验的 TaskPlan”，不执行任何技能，
也不调用任何模型或外部 API。

默认规划器是确定性的：
- 需要调用方在 context 中显式给出 skill_name；
- 没有 skill_name 时直接拒绝，不猜测用户未提出的业务操作；
- 不接入 LLM 自主规划。

Planner 的产出属于不可信输入：plan() 会做完整校验（技能是否存在、步骤数量、
重复 step_id、max_steps 上限、时间格式），执行器还会再做一次后端校验。
"""

import uuid
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from core.skill_registry import SkillNotFoundError, SkillRegistry
from core.task_models import (
    InvalidTaskPlanError,
    PlanStep,
    TaskModelError,
    TaskPlan,
)

# planner_fn 的签名：接收 goal 与 context，返回原始计划（dict 或 list）
PlannerFn = Callable[[str, dict], Any]

# 计划步骤数的系统硬上限：无论 Planner 生成什么，都不能超过该值
DEFAULT_MAX_STEPS_LIMIT = 5


class PlannerError(TaskModelError):
    """规划器错误的基类。"""


class PlanGenerationError(PlannerError):
    """规划函数本身异常或返回结构不可解析。"""


class TaskPlanner:
    """确定性的任务规划器。"""

    def __init__(
        self,
        skill_registry: SkillRegistry,
        *,
        planner_fn: PlannerFn | None = None,
        max_steps_limit: int = DEFAULT_MAX_STEPS_LIMIT,
    ) -> None:
        if not isinstance(skill_registry, SkillRegistry):
            raise TypeError("TaskPlanner 需要 SkillRegistry 实例")

        if (
            isinstance(max_steps_limit, bool)
            or not isinstance(max_steps_limit, int)
            or max_steps_limit <= 0
        ):
            raise ValueError("max_steps_limit 必须是正整数")

        self._skills = skill_registry
        self._planner_fn = planner_fn
        self._max_steps_limit = max_steps_limit

    def plan(
        self,
        goal: str,
        context: Mapping[str, Any] | None = None,
    ) -> TaskPlan:
        """生成并校验任务计划；无法生成合法计划时抛出 InvalidTaskPlanError。"""

        if not isinstance(goal, str) or not goal.strip():
            raise InvalidTaskPlanError("任务目标不能为空")

        if context is None:
            context = {}

        if not isinstance(context, Mapping):
            raise InvalidTaskPlanError("context 必须是字典")

        raw_plan = self._build_raw_plan(goal, dict(context))
        return self._normalize_plan(goal, raw_plan)

    # ---------------------------------------------------------------- 内部

    def _build_raw_plan(self, goal: str, context: dict) -> Any:
        """调用注入或默认规划函数，异常统一转换为 PlanGenerationError。"""

        if self._planner_fn is None:
            return self._default_plan(context)

        try:
            return self._planner_fn(goal, context)
        except Exception as exc:
            raise PlanGenerationError(
                f"规划函数执行失败：{type(exc).__name__}: {exc}"
            ) from exc

    def _default_plan(self, context: dict) -> dict:
        """最小确定性规划器：显式 skill_name → 单步骤计划。"""

        skill_name = context.get("skill_name")
        if not isinstance(skill_name, str) or not skill_name.strip():
            raise InvalidTaskPlanError(
                "默认规划器需要 context.skill_name，"
                "不会猜测用户未提出的业务操作"
            )

        input_data = context.get("input_data") or {}
        if not isinstance(input_data, dict):
            raise InvalidTaskPlanError("context.input_data 必须是字典")

        return {
            "steps": [
                {
                    "step_id": "step-1",
                    "skill_name": skill_name,
                    "input_data": input_data,
                    "description": f"执行技能 {skill_name}",
                    "required": True,
                }
            ],
            "max_steps": context.get("max_steps", 1),
            "stop_on_failure": context.get("stop_on_failure", True),
        }

    def _normalize_plan(self, goal: str, raw_plan: Any) -> TaskPlan:
        """把原始计划规范化为 TaskPlan，并执行全部确定性校验。"""

        if isinstance(raw_plan, list):
            raw_steps = raw_plan
            raw_max_steps = None
            raw_stop_on_failure = None
        elif isinstance(raw_plan, Mapping):
            raw_steps = raw_plan.get("steps")
            raw_max_steps = raw_plan.get("max_steps")
            raw_stop_on_failure = raw_plan.get("stop_on_failure")
        else:
            raise PlanGenerationError(
                "规划结果结构错误：期望包含 steps 的字典或步骤列表，"
                f"实际为 {type(raw_plan).__name__}"
            )

        if not isinstance(raw_steps, (list, tuple)):
            raise InvalidTaskPlanError("规划结果缺少 steps 列表")

        if not raw_steps:
            raise InvalidTaskPlanError("任务计划不能为空")

        if len(raw_steps) > self._max_steps_limit:
            raise InvalidTaskPlanError(
                f"步骤数 {len(raw_steps)} 超过系统上限 {self._max_steps_limit}"
            )

        max_steps = 1 if raw_max_steps is None else raw_max_steps
        if isinstance(max_steps, bool) or not isinstance(max_steps, int):
            raise InvalidTaskPlanError("max_steps 必须是正整数")

        if max_steps <= 0:
            raise InvalidTaskPlanError("max_steps 必须是正整数")

        if max_steps > self._max_steps_limit:
            raise InvalidTaskPlanError(
                f"max_steps={max_steps} 超过系统上限 {self._max_steps_limit}"
            )

        if len(raw_steps) > max_steps:
            raise InvalidTaskPlanError(
                f"步骤数 {len(raw_steps)} 超过 max_steps={max_steps}"
            )

        stop_on_failure = (
            True if raw_stop_on_failure is None else raw_stop_on_failure
        )
        if not isinstance(stop_on_failure, bool):
            raise InvalidTaskPlanError("stop_on_failure 必须是布尔值")

        steps = tuple(
            self._normalize_step(raw_step, index)
            for index, raw_step in enumerate(raw_steps, start=1)
        )

        return TaskPlan(
            task_id=f"TASK-{uuid.uuid4().hex[:8].upper()}",
            goal=goal,
            steps=steps,
            max_steps=max_steps,
            stop_on_failure=stop_on_failure,
            created_at=datetime.now().isoformat(),
        )

    def _normalize_step(self, raw_step: Any, index: int) -> PlanStep:
        """校验单步结构、Skill 是否存在。"""

        if not isinstance(raw_step, Mapping):
            raise InvalidTaskPlanError(
                f"第 {index} 个步骤结构错误：期望字典，"
                f"实际为 {type(raw_step).__name__}"
            )

        skill_name = raw_step.get("skill_name")
        if not isinstance(skill_name, str) or not skill_name.strip():
            raise InvalidTaskPlanError(f"第 {index} 个步骤缺少 skill_name")

        # 技能必须是已注册的，防止计划引用任意名称
        try:
            self._skills.get(skill_name)
        except SkillNotFoundError as exc:
            raise InvalidTaskPlanError(
                f"计划引用了不存在的技能：{skill_name}"
            ) from exc

        step_id = raw_step.get("step_id") or f"step-{index}"
        input_data = raw_step.get("input_data") or {}
        description = raw_step.get("description") or ""
        required = raw_step.get("required", True)

        if not isinstance(input_data, dict):
            raise InvalidTaskPlanError(
                f"步骤 {step_id} 的 input_data 必须是字典"
            )

        if not isinstance(description, str):
            raise InvalidTaskPlanError(
                f"步骤 {step_id} 的 description 必须是字符串"
            )

        if not isinstance(required, bool):
            raise InvalidTaskPlanError(
                f"步骤 {step_id} 的 required 必须是布尔值"
            )

        return PlanStep(
            step_id=str(step_id),
            skill_name=skill_name,
            input_data=dict(input_data),
            description=description,
            required=required,
        )


__all__ = [
    "DEFAULT_MAX_STEPS_LIMIT",
    "PlanGenerationError",
    "PlannerError",
    "PlannerFn",
    "TaskPlanner",
]
