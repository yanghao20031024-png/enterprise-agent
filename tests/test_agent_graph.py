"""TASK-002：LangGraph 最小工作流测试。

测试不导入 main / llm_service / database，也不访问网络或数据库。
规则分析和 LLM 分析均通过 unittest.mock.Mock 注入，保证零外部调用。
"""

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

from agent.graph import build_graph
from agent.nodes import make_llm_analyze_node, make_triage_node

PROJECT_ROOT = Path(__file__).resolve().parents[1]

RULE_RESULT = {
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

LLM_RESULT = {
    "problem_summary": "跨天后直播数据不显示",
    "possible_modules": ["日历", "直播数据"],
    "possible_causes": ["跨天查询条件异常"],
    "troubleshooting_steps": ["检查日期范围和查询条件"],
    "confirmed": False,
}


def make_issue() -> dict:
    """构造最小 issue。"""

    return {
        "ticket_id": "ISSUE-1A2B3C4D",
        "system_name": "LCJ",
        "content": "日历跨天后直播数据不显示",
        "submitted_at": "2026-11-12T10:00:00+08:00",
    }


def make_rule_mock() -> Mock:
    return Mock(return_value=dict(RULE_RESULT))


def make_llm_mock() -> Mock:
    return Mock(return_value=dict(LLM_RESULT))


def test_graph_can_be_built_and_compiled():
    """1. Graph 可以成功创建和编译。"""

    graph = build_graph(
        rule_analyzer=make_rule_mock(),
        llm_analyzer=make_llm_mock(),
    )

    node_names = set(graph.get_graph().nodes)
    assert {
        "triage",
        "llm_analyze",
        "investigate",
        "evidence_review",
    } <= node_names
    assert hasattr(graph, "invoke")


def test_triage_node_updates_rule_analysis():
    """2. triage_node 能更新 rule_analysis。"""

    rule_analyzer = make_rule_mock()
    triage = make_triage_node(rule_analyzer)

    update = triage({"issue": make_issue()})

    assert update["rule_analysis"] == RULE_RESULT
    assert update["workflow"]["stage"] == "triaged"
    assert update["workflow"]["current_node"] == "triage"
    assert update["workflow"]["retry_count"] == 0
    assert update["workflow"]["max_retries"] == 2

    rule_analyzer.assert_called_once_with(
        "LCJ",
        "日历跨天后直播数据不显示",
    )


def test_llm_analyze_node_updates_llm_analysis():
    """3. llm_analyze_node 能更新 llm_analysis。"""

    llm_analyzer = make_llm_mock()
    llm_node = make_llm_analyze_node(llm_analyzer)

    update = llm_node({"issue": make_issue()})

    assert update["llm_analysis"] == LLM_RESULT
    assert update["workflow"]["stage"] == "analyzed"
    assert update["workflow"]["current_node"] == "llm_analyze"

    llm_analyzer.assert_called_once_with(
        "LCJ",
        "日历跨天后直播数据不显示",
    )


def test_graph_runs_from_start_to_end():
    """4. 完整 Graph 能从 START 执行到 END。"""

    rule_analyzer = make_rule_mock()
    llm_analyzer = make_llm_mock()
    graph = build_graph(
        rule_analyzer=rule_analyzer,
        llm_analyzer=llm_analyzer,
    )

    result = graph.invoke({"issue": make_issue()})

    assert result["workflow"]["stage"] == "evidence_reviewed"
    assert result["workflow"]["current_node"] == "evidence_review"
    rule_analyzer.assert_called_once()
    llm_analyzer.assert_called_once()


def test_graph_result_contains_both_analyses():
    """5. 完整执行后 State 同时包含 rule_analysis 和 llm_analysis。"""

    graph = build_graph(
        rule_analyzer=make_rule_mock(),
        llm_analyzer=make_llm_mock(),
    )

    result = graph.invoke({"issue": make_issue()})

    assert "rule_analysis" in result
    assert "llm_analysis" in result
    assert result["rule_analysis"] == RULE_RESULT
    assert result["llm_analysis"] == LLM_RESULT


def test_external_llm_is_mocked_and_not_called():
    """6. 外部 LLM 被 Mock 替代，不会真实调用 DeepSeek。

    另外在独立子进程中验证：导入 agent.graph 不会导入 main、llm_service、
    database，因此不会读取 .env、初始化数据库或创建 OpenAI Client。
    """

    llm_analyzer = make_llm_mock()
    graph = build_graph(
        rule_analyzer=make_rule_mock(),
        llm_analyzer=llm_analyzer,
    )

    graph.invoke({"issue": make_issue()})

    llm_analyzer.assert_called_once_with(
        "LCJ",
        "日历跨天后直播数据不显示",
    )

    code = (
        "import sys, agent.graph; "
        "assert 'main' not in sys.modules; "
        "assert 'llm_service' not in sys.modules; "
        "assert 'database' not in sys.modules"
    )

    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    subprocess.run(
        [sys.executable, "-c", code],
        cwd=PROJECT_ROOT,
        env=env,
        check=True,
    )
