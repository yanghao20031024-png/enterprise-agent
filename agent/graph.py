"""LCJ 企业系统智能故障诊断 Agent 的 LangGraph 工作流（TASK-002 ~ TASK-004A）。

当前流程：

    START → triage → llm_analyze → investigate → evidence_review → END

说明：
- 图定义只依赖 agent 包和 LangGraph，导入本模块不会读取 .env、初始化数据库
  或调用 DeepSeek；
- 默认节点使用 agent.nodes 中的延迟导入适配器，真正执行时才访问旧代码；
- 三个调查工具默认使用模拟数据，只在 investigate 节点执行时调用；
- evidence_review 节点对 LLM 审查结果执行后端确定性校验；
- 测试通过 build_graph 注入 Fake 分析函数、工具与证据审查器，实现完全离线运行。
"""

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from agent.nodes import (
    EvidenceReviewer,
    InvestigationTool,
    LLMAnalyzer,
    RuleAnalyzer,
    make_evidence_review_node,
    make_investigate_node,
    make_llm_analyze_node,
    make_triage_node,
)
from agent.state import AgentState


def build_graph(
    *,
    rule_analyzer: RuleAnalyzer | None = None,
    llm_analyzer: LLMAnalyzer | None = None,
    log_tool: InvestigationTool | None = None,
    database_tool: InvestigationTool | None = None,
    sync_tool: InvestigationTool | None = None,
    evidence_reviewer: EvidenceReviewer | None = None,
) -> CompiledStateGraph:
    """创建并编译工作流。

    参数：
    - rule_analyzer：可选的规则分析函数；不传时复用 main.analyze_problem；
    - llm_analyzer：可选的 LLM 分析函数；不传时复用 llm_service.analyze_with_llm；
    - log_tool：可选日志查询工具，默认 tools.log_tool.query_logs；
    - database_tool：可选业务数据库查询工具，默认 tools.database_tool.query_live_data；
    - sync_tool：可选同步记录查询工具，默认 tools.sync_tool.query_sync_records；
    - evidence_reviewer：可选证据审查函数；默认实现会明确报告 llm_service
      尚缺证据审查接口，并转人工复核。

    测试传入 Fake 函数即可避免真实数据库访问、DeepSeek 调用和工具执行。
    图创建阶段只注册节点，不会执行任何调查操作。
    """

    graph = StateGraph(AgentState)

    graph.add_node("triage", make_triage_node(rule_analyzer))
    graph.add_node("llm_analyze", make_llm_analyze_node(llm_analyzer))
    graph.add_node(
        "investigate",
        make_investigate_node(
            log_tool=log_tool,
            database_tool=database_tool,
            sync_tool=sync_tool,
        ),
    )
    graph.add_node(
        "evidence_review",
        make_evidence_review_node(evidence_reviewer),
    )

    graph.add_edge(START, "triage")
    graph.add_edge("triage", "llm_analyze")
    graph.add_edge("llm_analyze", "investigate")
    graph.add_edge("investigate", "evidence_review")
    graph.add_edge("evidence_review", END)

    return graph.compile()


__all__ = ["build_graph"]
