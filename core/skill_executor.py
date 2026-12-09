"""统一技能执行器（TASK-008 / TASK-011）。

固定流程：
1. 从 SkillRegistry 查询技能；
2. 校验 input_data 是字典；
3. 校验技能所需工具是否全部注册在 ToolRegistry 中；
4. 依赖缺失时返回结构化失败，不调用 runner；
5. 依赖满足后调用 SkillSpec.runner；
6. 捕获 runner 异常并结构化返回。

TASK-011 扩展：
- 可选 execution_context 会原样传递给接受第二个参数的 runner，
  由 runner 再传给 ToolExecutor；不放入 input_data，不使用全局变量；
- ApprovalRequiredError 是“暂停等待人工审批”的明确信号，必须原样
  向上抛出，不能被当作普通技能失败吞掉；
- 其余异常仍然结构化返回。

边界：SkillExecutor 只做技能层面的调度与依赖检查。
它不执行工具、不直接访问数据库，也不能因为技能已注册就获得 write /
destructive 权限——真正的工具执行仍然只经过 ToolExecutor。
"""

import inspect
from collections.abc import Callable, Mapping
from typing import Any, TypedDict

from core.approval import ApprovalRequiredError
from core.registry import ToolRegistry
from core.skill_registry import (
    SkillNotFoundError,
    SkillRegistry,
    SkillSpec,
)
from core.task_context import TaskExecutionContext


class SkillExecutionResult(TypedDict):
    """统一技能执行结果。

    - success：技能是否成功执行；
    - skill_name：请求的技能名称；
    - result：runner 返回的原始状态字典；失败时为 None；
    - error：失败原因；成功时为 None。
    """

    success: bool
    skill_name: str
    result: dict | None
    error: str | None


def _failure(skill_name: Any, error: str) -> SkillExecutionResult:
    """构造统一的失败结果。"""

    return {
        "success": False,
        "skill_name": skill_name if isinstance(skill_name, str) else "",
        "result": None,
        "error": error,
    }


def _runner_accepts_context(runner: Callable[..., Any]) -> bool:
    """判断 runner 是否可以接收第二个位置参数（执行上下文）。

    只接受一个参数的旧 runner（如 LCJ 诊断技能）保持原调用方式；
    使用 Mock / *args 的 runner 视为可以接收上下文。
    """

    try:
        signature = inspect.signature(runner)
    except (TypeError, ValueError):
        return False

    positional = 0
    for parameter in signature.parameters.values():
        if parameter.kind == parameter.VAR_POSITIONAL:
            return True
        if parameter.kind in (
            parameter.POSITIONAL_ONLY,
            parameter.POSITIONAL_OR_KEYWORD,
        ):
            positional += 1

    return positional >= 2


class SkillExecutor:
    """基于 SkillRegistry 的统一技能执行器。"""

    def __init__(
        self,
        registry: SkillRegistry,
        tool_registry: ToolRegistry | None = None,
    ) -> None:
        if not isinstance(registry, SkillRegistry):
            raise TypeError("SkillExecutor 需要 SkillRegistry 实例")

        if tool_registry is not None and not isinstance(
            tool_registry, ToolRegistry
        ):
            raise TypeError("tool_registry 必须是 ToolRegistry 实例")

        self._registry = registry
        self._tool_registry = tool_registry

    @property
    def registry(self) -> SkillRegistry:
        return self._registry

    def execute(
        self,
        skill_name: str,
        input_data: Mapping[str, Any] | None = None,
        tool_registry: ToolRegistry | None = None,
        *,
        execution_context: TaskExecutionContext | None = None,
    ) -> SkillExecutionResult:
        """执行一个已注册技能，任何错误都以结构化结果返回。

        ApprovalRequiredError 例外：它表示“任务需要暂停等待审批”，
        必须原样抛给上层任务编排。
        """

        if execution_context is not None and not isinstance(
            execution_context, TaskExecutionContext
        ):
            raise TypeError("execution_context 必须是 TaskExecutionContext")

        # 1. 查找技能
        try:
            skill = self._registry.get(skill_name)
        except SkillNotFoundError as exc:
            return _failure(skill_name, str(exc))

        # 2. 输入结构校验
        if input_data is None:
            input_data = {}

        if not isinstance(input_data, Mapping):
            return _failure(skill.name, "输入必须是字典")

        # 3. 依赖工具校验：以调用参数优先，其次使用实例默认注册表
        active_tool_registry = tool_registry or self._tool_registry
        if skill.required_tools:
            if active_tool_registry is None:
                return _failure(
                    skill.name,
                    "缺少工具注册表，无法校验依赖工具："
                    + ", ".join(skill.required_tools),
                )

            missing = [
                name
                for name in skill.required_tools
                if not active_tool_registry.has(name)
            ]
            if missing:
                return _failure(
                    skill.name,
                    f"缺少依赖工具：{', '.join(missing)}",
                )

        # 4~5. 执行 runner
        try:
            if execution_context is None or not _runner_accepts_context(
                skill.runner
            ):
                payload = skill.runner(dict(input_data))
            else:
                payload = skill.runner(dict(input_data), execution_context)
        except ApprovalRequiredError:
            # 暂停等待审批：不是技能失败，原样上抛给任务编排
            raise
        except Exception as exc:
            return _failure(
                skill.name,
                f"技能执行异常：{type(exc).__name__}: {exc}",
            )

        if not isinstance(payload, dict):
            return _failure(skill.name, "技能返回值必须是字典")

        return {
            "success": True,
            "skill_name": skill.name,
            "result": payload,
            "error": None,
        }


__all__ = ["SkillExecutionResult", "SkillExecutor"]
