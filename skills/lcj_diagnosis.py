"""LCJ 系统故障诊断技能（TASK-008）。

本技能不复制任何诊断逻辑，只是把已经完成并验证过的 LCJ 诊断图
（triage → llm_analyze → investigate → evidence_review）包装成一个
可注册、可查询、可执行的 Skill：

    SkillExecutor.execute("lcj_diagnosis", {"issue": {...}})
        → runner(input_data)
        → build_graph(...).invoke(input_data)
        → investigate 节点内部仍然通过 ToolRegistry + ToolExecutor 调工具

因此：
- 节点与边保持原样，State 结构原样，输出结果原样；
- 工具执行仍然只经过 ToolExecutor，不存在绕过路径；
- 规则分析 / LLM 分析 / 调查工具 / 证据审查都支持注入，便于离线测试。
"""

from collections.abc import Callable

from agent.graph import build_graph
from agent.nodes import EvidenceReviewer, InvestigationTool, LLMAnalyzer
from agent.nodes import RuleAnalyzer
from core.skill_registry import SkillSpec, SkillRunner
from tools.registry import (
    QUERY_LIVE_DATA_TOOL,
    QUERY_LOGS_TOOL,
    QUERY_SYNC_RECORDS_TOOL,
)

# 技能名称：显式调用时使用的唯一标识
LCJ_DIAGNOSIS_SKILL = "lcj_diagnosis"

# 该技能依赖的只读调查工具；必须全部注册在 ToolRegistry 中才能执行
LCJ_REQUIRED_TOOLS = (
    QUERY_LOGS_TOOL,
    QUERY_LIVE_DATA_TOOL,
    QUERY_SYNC_RECORDS_TOOL,
)


def make_lcj_diagnosis_runner(
    *,
    rule_analyzer: RuleAnalyzer | None = None,
    llm_analyzer: LLMAnalyzer | None = None,
    log_tool: InvestigationTool | None = None,
    database_tool: InvestigationTool | None = None,
    sync_tool: InvestigationTool | None = None,
    evidence_reviewer: EvidenceReviewer | None = None,
    graph_builder: Callable[..., object] | None = None,
) -> SkillRunner:
    """构造 LCJ 诊断技能的 runner。

    - 所有依赖原样透传给 build_graph()，不改变旧接口；
    - 图在首次执行时构建并缓存，后续执行复用（构建阶段不执行任何节点）；
    - graph_builder 用于测试注入，默认在调用时从模块全局解析 build_graph，
      这样对 build_graph 打补丁也能生效。
    """

    cached_graph: dict[str, object] = {}

    def _resolve_builder() -> Callable[..., object]:
        # 注意：build_graph 在运行时从模块全局解析，便于测试替换
        return graph_builder or build_graph

    def run(input_data: dict) -> dict:
        issue = input_data.get("issue")
        if not isinstance(issue, dict) or not str(
            issue.get("content") or ""
        ).strip():
            raise ValueError("lcj_diagnosis 需要包含非空 issue.content 的输入")

        graph = cached_graph.get("graph")
        if graph is None:
            graph = _resolve_builder()(
                rule_analyzer=rule_analyzer,
                llm_analyzer=llm_analyzer,
                log_tool=log_tool,
                database_tool=database_tool,
                sync_tool=sync_tool,
                evidence_reviewer=evidence_reviewer,
            )
            cached_graph["graph"] = graph

        return graph.invoke(dict(input_data))

    return run


def make_lcj_diagnosis_skill(
    *,
    runner: SkillRunner | None = None,
    rule_analyzer: RuleAnalyzer | None = None,
    llm_analyzer: LLMAnalyzer | None = None,
    log_tool: InvestigationTool | None = None,
    database_tool: InvestigationTool | None = None,
    sync_tool: InvestigationTool | None = None,
    evidence_reviewer: EvidenceReviewer | None = None,
    graph_builder: Callable[..., object] | None = None,
) -> SkillSpec:
    """构造 lcj_diagnosis 的 SkillSpec。

    传入 runner 时直接使用注入实现（测试常用），否则按依赖参数构造默认 runner。
    """

    skill_runner = runner or make_lcj_diagnosis_runner(
        rule_analyzer=rule_analyzer,
        llm_analyzer=llm_analyzer,
        log_tool=log_tool,
        database_tool=database_tool,
        sync_tool=sync_tool,
        evidence_reviewer=evidence_reviewer,
        graph_builder=graph_builder,
    )

    return SkillSpec(
        name=LCJ_DIAGNOSIS_SKILL,
        description="针对 LCJ 系统问题完成规则分析、模型分析、证据收集与证据审查。",
        when_to_use=(
            "用户描述 LCJ 系统出现登录、权限、视频或数据异常等问题，"
            "需要结合日志、业务数据和同步记录进行诊断时使用。"
        ),
        required_tools=LCJ_REQUIRED_TOOLS,
        runner=skill_runner,
        category="diagnosis",
    )


__all__ = [
    "LCJ_DIAGNOSIS_SKILL",
    "LCJ_REQUIRED_TOOLS",
    "make_lcj_diagnosis_runner",
    "make_lcj_diagnosis_skill",
]
