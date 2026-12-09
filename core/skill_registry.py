"""技能注册中心（TASK-008）。

Skill 与 Tool 的职责边界：
- Tool：单一、原子、可复用的动作（如查询一次日志），由 ToolExecutor 执行；
- Skill：面向某类任务的完整流程，由多个步骤/工具编排而成，由 SkillExecutor 执行。

本模块只负责“技能的声明与登记”，不执行任何技能，也不导入业务代码。
技能必须显式 register，注册表本身就是白名单；不存在按字符串动态导入模块
或执行任意函数的通道。
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field

# 技能名与工具名保持一致的命名约束：字母/数字/下划线/点，不能以数字开头
_SKILL_NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")

# runner 的统一签名：接收结构化输入字典，返回结构化结果字典
SkillRunner = Callable[[dict], dict]


class SkillRegistryError(Exception):
    """技能注册相关错误的基类。"""


class InvalidSkillSpecError(SkillRegistryError, ValueError):
    """SkillSpec 本身不合法。"""


class DuplicateSkillError(SkillRegistryError, ValueError):
    """重复注册同名技能。"""


class SkillNotFoundError(SkillRegistryError, LookupError):
    """查询或执行了未注册的技能。"""


@dataclass(frozen=True)
class SkillSpec:
    """一个技能的完整声明。

    字段说明：
    - name：技能唯一名称，注册表内唯一标识；
    - description：技能做什么；
    - when_to_use：什么场景下应该使用，供后续 LLM 选择技能时阅读；
    - required_tools：执行该技能必须具备的工具名称（必须已在 ToolRegistry 注册）；
    - runner：实际执行技能的函数，签名固定为 runner(input_data: dict) -> dict；
    - category：技能类别，便于分组展示与后续权限策略。

    frozen=True 保证技能声明注册后不可被随意修改。
    """

    name: str
    description: str
    when_to_use: str
    required_tools: tuple[str, ...]
    runner: SkillRunner
    category: str = "general"

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise InvalidSkillSpecError("技能名称不能为空")

        if not _SKILL_NAME_PATTERN.match(self.name):
            raise InvalidSkillSpecError(
                f"技能名称不合法：{self.name}"
                "（只允许字母、数字、下划线和点，且不能以数字开头）"
            )

        for label, value in (
            ("用途描述", self.description),
            ("使用场景", self.when_to_use),
            ("类别", self.category),
        ):
            if not isinstance(value, str) or not value.strip():
                raise InvalidSkillSpecError(
                    f"技能 {self.name} 缺少{label}"
                )

        if not callable(self.runner):
            raise InvalidSkillSpecError(f"技能 {self.name} 的 runner 不可调用")

        if not isinstance(self.required_tools, tuple):
            raise InvalidSkillSpecError(
                f"技能 {self.name} 的 required_tools 必须是元组"
            )

        for tool_name in self.required_tools:
            if not isinstance(tool_name, str) or not _SKILL_NAME_PATTERN.match(
                tool_name
            ):
                raise InvalidSkillSpecError(
                    f"技能 {self.name} 的依赖工具名不合法：{tool_name!r}"
                )

        if len(set(self.required_tools)) != len(self.required_tools):
            raise InvalidSkillSpecError(
                f"技能 {self.name} 的 required_tools 存在重复项"
            )


class SkillRegistry:
    """显式白名单式技能注册中心。"""

    def __init__(self) -> None:
        self._skills: dict[str, SkillSpec] = {}

    def register(self, skill_spec: SkillSpec) -> SkillSpec:
        """注册一个技能；重复名称会被拒绝。"""

        if not isinstance(skill_spec, SkillSpec):
            raise InvalidSkillSpecError("只能注册 SkillSpec 实例")

        if skill_spec.name in self._skills:
            raise DuplicateSkillError(
                f"技能已注册，不能重复注册：{skill_spec.name}"
            )

        self._skills[skill_spec.name] = skill_spec
        return skill_spec

    def get(self, skill_name: str) -> SkillSpec:
        """按名称查询技能；不存在时抛出 SkillNotFoundError。"""

        if not isinstance(skill_name, str) or not skill_name:
            raise SkillNotFoundError("技能名称必须是非空字符串")

        skill = self._skills.get(skill_name)
        if skill is None:
            raise SkillNotFoundError(f"未注册的技能：{skill_name}")

        return skill

    def has(self, skill_name: str) -> bool:
        """判断技能是否已注册。"""

        return isinstance(skill_name, str) and skill_name in self._skills

    def list_skills(self) -> list[SkillSpec]:
        """按名称排序返回全部已注册技能。"""

        return [self._skills[name] for name in sorted(self._skills)]

    def __len__(self) -> int:
        return len(self._skills)


__all__ = [
    "DuplicateSkillError",
    "InvalidSkillSpecError",
    "SkillNotFoundError",
    "SkillRegistry",
    "SkillRegistryError",
    "SkillRunner",
    "SkillSpec",
]
