"""TASK-004A：EvidenceReview 证据审查模块测试。

全部使用 Fake Reviewer / Mock，不调用真实 DeepSeek API，
也不读取 .env 或访问数据库。
"""

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

from agent.graph import build_graph
from agent.nodes import make_evidence_review_node

PROJECT_ROOT = Path(__file__).resolve().parents[1]

ISSUE = {
    "ticket_id": "ISSUE-1A2B3C4D",
    "system_name": "LCJ",
    "content": "日历跨天后直播数据不显示",
    "submitted_at": "2026-11-12T10:00:00+08:00",
}

RULE_ANALYSIS = {
    "module": "日历模块",
    "issue_type": "数据异常",
    "priority": "普通",
    "priority_reason": "暂未命中高优先级或低优先级规则。",
    "suggestion": "检查数据查询条件、日期范围和数据同步状态。",
    "troubleshooting_steps": ["确认相关数据是否已成功同步"],
    "source": "系统问题分析 Agent",
}

LLM_ANALYSIS = {
    "problem_summary": "跨天后直播数据不显示",
    "possible_modules": ["日历", "直播数据"],
    "possible_causes": ["跨天查询条件异常"],
    "troubleshooting_steps": ["检查日期范围和查询条件"],
    "confirmed": False,
}

EVIDENCE_LOG = {
    "evidence_id": "E-0001",
    "kind": "log",
    "source": "calendar-service.log（模拟）",
    "summary": "跨天查询未返回直播数据",
    "success": True,
    "collected_at": "2026-11-12T10:05:00+08:00",
}

EVIDENCE_DB = {
    "evidence_id": "E-0002",
    "kind": "db_query",
    "source": "lcj_business.live_stat（模拟）",
    "summary": "2026-11-12 直播时长为 0",
    "success": True,
    "collected_at": "2026-11-12T10:06:00+08:00",
}

EVIDENCE_FAILED = {
    "evidence_id": "E-0003",
    "kind": "metric",
    "source": "data-sync-job（模拟）",
    "summary": "同步记录采集失败",
    "success": False,
    "collected_at": "2026-11-12T10:07:00+08:00",
}


def make_state(evidence: list[dict] | None = None) -> dict:
    return {
        "issue": dict(ISSUE),
        "rule_analysis": dict(RULE_ANALYSIS),
        "llm_analysis": dict(LLM_ANALYSIS),
        "evidence": list(evidence or []),
    }


def make_review(**overrides) -> dict:
    review = {
        "status": "confirmed",
        "candidate_root_cause": "跨天汇总任务失败导致直播统计数据未生成",
        "supporting_evidence_ids": ["E-0001", "E-0002"],
        "contradicting_evidence_ids": [],
        "missing_information": [],
        "reason": "日志与数据库记录相互印证",
        "next_action": "generate_report",
    }
    review.update(overrides)
    return review


def assert_rejected(review: dict, error_fragment: str) -> None:
    assert review["status"] == "invalid"
    assert review["next_action"] == "manual_review"
    assert review["validation_errors"]
    assert any(
        error_fragment in error
        for error in review["validation_errors"]
    )


def test_confirmed_with_valid_evidence_is_accepted():
    """1. 有效证据，LLM 判断 confirmed，后端接受。"""

    reviewer = Mock(return_value=make_review())
    node = make_evidence_review_node(reviewer)

    update = node(make_state([EVIDENCE_LOG, EVIDENCE_DB]))
    review = update["evidence_review"]

    assert review["status"] == "confirmed"
    assert review["llm_status"] == "confirmed"
    assert review["next_action"] == "generate_report"
    assert review["validation_errors"] == []
    assert review["candidate_root_cause"]

    assert update["workflow"]["stage"] == "evidence_reviewed"
    assert update["workflow"]["current_node"] == "evidence_review"

    reviewer.assert_called_once()
    payload = reviewer.call_args.args[0]
    assert set(payload) == {
        "issue",
        "rule_analysis",
        "llm_analysis",
        "evidence",
    }
    assert len(payload["evidence"]) == 2


def test_unknown_evidence_id_is_rejected():
    """2. LLM 引用了不存在的 evidence_id，后端拒绝确认。"""

    reviewer = Mock(
        return_value=make_review(
            supporting_evidence_ids=["E-9999"],
        )
    )
    node = make_evidence_review_node(reviewer)

    review = node(make_state([EVIDENCE_LOG, EVIDENCE_DB]))[
        "evidence_review"
    ]

    assert_rejected(review, "不存在的证据：E-9999")
    assert review["llm_status"] == "confirmed"
    assert review["candidate_root_cause"] == ""


def test_failed_evidence_cannot_support_confirmed():
    """3. LLM 把 success=False 的证据作为支持证据，后端拒绝确认。"""

    reviewer = Mock(
        return_value=make_review(
            supporting_evidence_ids=["E-0001", "E-0003"],
        )
    )
    node = make_evidence_review_node(reviewer)

    review = node(
        make_state([EVIDENCE_LOG, EVIDENCE_DB, EVIDENCE_FAILED])
    )["evidence_review"]

    assert_rejected(review, "未成功采集的证据：E-0003")


def test_insufficient_status_is_not_confirmed():
    """4. LLM 返回 insufficient，不能确认根因。"""

    reviewer = Mock(
        return_value=make_review(
            status="insufficient",
            supporting_evidence_ids=["E-0001"],
            reason="缺少同步任务日志，证据不足以确认根因",
            next_action="manual_review",
        )
    )
    node = make_evidence_review_node(reviewer)

    review = node(make_state([EVIDENCE_LOG, EVIDENCE_DB]))[
        "evidence_review"
    ]

    assert review["status"] == "insufficient"
    assert review["status"] != "confirmed"
    assert review["next_action"] == "manual_review"
    assert review["validation_errors"] == []


def test_conflicting_status_is_not_confirmed():
    """5. LLM 返回 conflicting，不能确认根因。"""

    reviewer = Mock(
        return_value=make_review(
            status="conflicting",
            supporting_evidence_ids=["E-0001"],
            contradicting_evidence_ids=["E-0002"],
            reason="日志显示错误，但数据库记录正常，存在冲突",
            next_action="manual_review",
        )
    )
    node = make_evidence_review_node(reviewer)

    review = node(make_state([EVIDENCE_LOG, EVIDENCE_DB]))[
        "evidence_review"
    ]

    assert review["status"] == "conflicting"
    assert review["status"] != "confirmed"
    assert review["next_action"] == "manual_review"
    assert review["validation_errors"] == []


def test_illegal_status_is_rejected():
    """6. LLM 返回非法 status，后端拒绝。"""

    reviewer = Mock(return_value=make_review(status="certain"))
    node = make_evidence_review_node(reviewer)

    review = node(make_state([EVIDENCE_LOG, EVIDENCE_DB]))[
        "evidence_review"
    ]

    assert_rejected(review, "非法 status：certain")
    assert review["llm_status"] == "certain"


def test_malformed_review_result_is_rejected():
    """7. LLM 返回无法解析的内容，后端拒绝。"""

    reviewer = Mock(return_value="这不是 JSON")
    node = make_evidence_review_node(reviewer)

    review = node(make_state([EVIDENCE_LOG, EVIDENCE_DB]))[
        "evidence_review"
    ]

    assert_rejected(review, "无法解析为 JSON")
    assert review["llm_status"] == ""


def test_incomplete_review_result_is_rejected():
    """7b. LLM 返回结构不完整，后端拒绝。"""

    reviewer = Mock(return_value={"status": "confirmed"})
    node = make_evidence_review_node(reviewer)

    review = node(make_state([EVIDENCE_LOG, EVIDENCE_DB]))[
        "evidence_review"
    ]

    assert_rejected(review, "缺少字段：candidate_root_cause")
    assert any(
        "缺少字段：next_action" in error
        for error in review["validation_errors"]
    )


def test_investigate_more_is_converted_to_manual_review():
    """8. LLM 建议 investigate_more，当前转人工复核并记录原因。"""

    reviewer = Mock(
        return_value=make_review(
            status="insufficient",
            supporting_evidence_ids=["E-0001"],
            reason="需要更多日志",
            next_action="investigate_more",
        )
    )
    node = make_evidence_review_node(reviewer)

    review = node(make_state([EVIDENCE_LOG, EVIDENCE_DB]))[
        "evidence_review"
    ]

    assert review["status"] == "insufficient"
    assert review["next_action"] == "manual_review"
    assert review["validation_errors"] == []
    assert "避免重复查询相同模拟数据" in review["reason"]


def test_empty_evidence_cannot_be_confirmed():
    """9. 证据为空时，不允许确认根因。"""

    reviewer = Mock(
        return_value=make_review(supporting_evidence_ids=[])
    )
    node = make_evidence_review_node(reviewer)

    review = node(make_state([]))["evidence_review"]

    assert_rejected(review, "至少需要一条有效支持证据")
    assert review["validation_errors"]


def test_default_reviewer_reports_missing_interface_without_crashing():
    """10. 默认审查器缺少 llm_service 接口时，安全转人工复核。"""

    node = make_evidence_review_node()

    update = node(make_state([EVIDENCE_LOG, EVIDENCE_DB]))
    review = update["evidence_review"]

    assert review["status"] == "invalid"
    assert review["next_action"] == "manual_review"
    assert any(
        "证据审查服务调用失败" in error
        for error in review["validation_errors"]
    )


def test_importing_review_node_does_not_import_llm_service():
    """11. 导入证据审查节点不会加载 llm_service / main / database。"""

    code = (
        "import sys; "
        "from agent.nodes import make_evidence_review_node; "
        "assert 'llm_service' not in sys.modules; "
        "assert 'main' not in sys.modules; "
        "assert 'database' not in sys.modules"
    )

    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    subprocess.run(
        [sys.executable, "-c", code],
        cwd=PROJECT_ROOT,
        env=env,
        check=True,
    )


def test_graph_runs_evidence_review_to_end():
    """12. 完整 Graph 的终点为 evidence_review，且审查结果写入 State。"""

    def _review(payload: dict) -> dict:
        successful_ids = [
            item["evidence_id"]
            for item in payload["evidence"]
            if item["success"]
        ]
        return make_review(
            supporting_evidence_ids=successful_ids[:2],
        )

    reviewer = Mock(side_effect=_review)

    graph = build_graph(
        rule_analyzer=Mock(return_value=dict(RULE_ANALYSIS)),
        llm_analyzer=Mock(return_value=dict(LLM_ANALYSIS)),
        evidence_reviewer=reviewer,
    )

    result = graph.invoke({"issue": dict(ISSUE)})

    assert result["workflow"]["stage"] == "evidence_reviewed"
    assert result["workflow"]["current_node"] == "evidence_review"
    assert result["evidence_review"]["status"] == "confirmed"
    assert len(result["evidence"]) == 3
    reviewer.assert_called_once()
