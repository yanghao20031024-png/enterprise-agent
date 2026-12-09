"""TASK-001：AgentState 数据结构测试。

测试只依赖 agent 包与 LangGraph，不导入 main、database、llm_service，
因此不会读写业务数据库，也不会读取 .env 或调用外部模型。
"""

import inspect
import json
import operator
from typing import Annotated, get_args, get_origin, get_type_hints, is_typeddict

import agent.state as state_module
from agent import (
    AgentState,
    EvidenceItem,
    FinalReport,
    IssueInfo,
    LLMAnalysis,
    RuleAnalysis,
    WorkflowState,
)


def build_issue() -> IssueInfo:
    """构造一条问题信息。"""

    return {
        "ticket_id": "ISSUE-1A2B3C4D",
        "system_name": "LCJ",
        "content": "日历跨天后直播数据不显示，但前一天的数据正常",
        "submitted_at": "2026-11-12T10:00:00+08:00",
    }


def build_rule_analysis() -> RuleAnalysis:
    """构造一条规则分析结果。"""

    return {
        "module": "日历模块",
        "issue_type": "数据异常",
        "priority": "普通",
        "priority_reason": "暂未命中高优先级或低优先级规则。",
        "suggestion": "检查数据查询条件、日期范围和数据同步状态。",
        "troubleshooting_steps": [
            "确认相关数据是否已成功同步",
            "检查查询条件和日期范围",
        ],
        "source": "系统问题分析 Agent",
    }


def build_llm_analysis() -> LLMAnalysis:
    """构造一条 LLM 分析结果。"""

    return {
        "problem_summary": "跨天后直播数据不显示",
        "possible_modules": ["日历", "直播数据"],
        "possible_causes": ["跨天查询条件异常"],
        "troubleshooting_steps": ["检查日期范围和查询条件"],
        "confirmed": False,
    }


def build_evidence(evidence_id: str) -> EvidenceItem:
    """构造一条证据。"""

    return {
        "evidence_id": evidence_id,
        "kind": "log",
        "source": "calendar-service.log",
        "summary": "跨天查询返回 0 条记录",
        "success": True,
        "collected_at": "2026-11-12T10:05:00+08:00",
    }


def test_agent_state_can_be_imported():
    """1. AgentState 可以正常导入，且使用 TypedDict(total=False)。"""

    assert is_typeddict(AgentState)
    assert AgentState.__total__ is False


def test_create_state_with_issue_and_rule_analysis():
    """2. 可以创建包含 issue、rule_analysis 的 State。"""

    state: AgentState = {
        "issue": build_issue(),
        "rule_analysis": build_rule_analysis(),
    }

    assert state["issue"]["ticket_id"] == "ISSUE-1A2B3C4D"
    assert state["issue"]["system_name"] == "LCJ"
    assert state["rule_analysis"]["module"] == "日历模块"
    assert state["rule_analysis"]["priority"] == "普通"


def test_store_llm_analysis():
    """3. 可以正常保存 LLM 分析结果。"""

    state: AgentState = {
        "issue": build_issue(),
        "llm_analysis": build_llm_analysis(),
    }

    llm_analysis = state["llm_analysis"]
    assert llm_analysis["problem_summary"] == "跨天后直播数据不显示"
    assert llm_analysis["confirmed"] is False
    assert llm_analysis["possible_causes"] == ["跨天查询条件异常"]


def test_evidence_reducer_appends_new_items():
    """4. evidence Reducer 可以将新证据追加到原有证据。"""

    # 4.1 先确认类型注解上确实声明了 Annotated[..., operator.add]
    hints = get_type_hints(AgentState, include_extras=True)
    annotation = hints["evidence"]

    assert get_origin(annotation) is Annotated
    assert operator.add in get_args(annotation)[1:]

    # 4.2 再用最小 LangGraph 图验证真实运行时的累积行为
    from langgraph.graph import END, START, StateGraph

    first_evidence = build_evidence("E-0001")
    second_evidence = build_evidence("E-0002")

    def collect_evidence(state: AgentState) -> dict:
        return {"evidence": [second_evidence]}

    builder = StateGraph(AgentState)
    builder.add_node("collect_evidence", collect_evidence)
    builder.add_edge(START, "collect_evidence")
    builder.add_edge("collect_evidence", END)
    graph = builder.compile()

    result = graph.invoke({"evidence": [first_evidence]})

    assert [item["evidence_id"] for item in result["evidence"]] == [
        "E-0001",
        "E-0002",
    ]


def test_state_is_json_serializable():
    """5. State 中的数据可以使用 json.dumps 进行 JSON 序列化。"""

    state: AgentState = {
        "issue": build_issue(),
        "rule_analysis": build_rule_analysis(),
        "llm_analysis": build_llm_analysis(),
        "evidence": [build_evidence("E-0001")],
        "workflow": {
            "stage": "investigating",
            "current_node": "collect_evidence",
            "retry_count": 0,
            "max_retries": 2,
        },
        "final_report": {
            "title": "日历跨天直播数据不显示故障报告",
            "summary": "已采集日志证据，根因待进一步确认。",
            "root_cause": "未确认",
            "evidence_refs": ["E-0001"],
            "recommendations": ["补充跨天查询条件的回归测试"],
            "confirmed": False,
        },
    }

    text = json.dumps(state, ensure_ascii=False)

    assert isinstance(text, str)
    assert "日历跨天" in text
    assert json.loads(text) == state


def test_state_does_not_require_pydantic_basemodel():
    """6. 不存在必需的 Pydantic BaseModel 依赖。"""

    state_types = (
        IssueInfo,
        RuleAnalysis,
        LLMAnalysis,
        EvidenceItem,
        WorkflowState,
        FinalReport,
        AgentState,
    )

    for state_type in state_types:
        assert is_typeddict(state_type)
        for hint in get_type_hints(state_type, include_extras=True).values():
            assert "BaseModel" not in str(hint)

    source = inspect.getsource(state_module)
    assert "import pydantic" not in source
    assert "from pydantic" not in source
