"""Agent 技能包（TASK-008）。

当前只包含一个技能：lcj_diagnosis。

默认注册入口 build_default_skill_registry() 只在显式调用时使用；
会话图（agent.session_graph）不会自动进入任何技能，
因此普通聊天不会被路由到 LCJ 诊断。
"""

from core.skill_registry import SkillRegistry, SkillSpec
from skills.lcj_diagnosis import (
    LCJ_DIAGNOSIS_SKILL,
    LCJ_REQUIRED_TOOLS,
    make_lcj_diagnosis_runner,
    make_lcj_diagnosis_skill,
)


def build_default_skill_registry(
    *,
    lcj_skill: SkillSpec | None = None,
    **skill_kwargs,
) -> SkillRegistry:
    """构造带有 LCJ 诊断技能的默认注册表。

    参数：
    - lcj_skill：直接注入完整 SkillSpec（测试常用）；
    - skill_kwargs：其余参数原样传给 make_lcj_diagnosis_skill，
      例如 runner、llm_analyzer、log_tool、graph_builder 等。

    注册表在构造时注册一次，执行技能时不会重复注册。
    """

    registry = SkillRegistry()
    registry.register(
        lcj_skill or make_lcj_diagnosis_skill(**skill_kwargs)
    )
    return registry


__all__ = [
    "LCJ_DIAGNOSIS_SKILL",
    "LCJ_REQUIRED_TOOLS",
    "build_default_skill_registry",
    "make_lcj_diagnosis_runner",
    "make_lcj_diagnosis_skill",
]
