"""测评判分函数的单元测试。

只测判分逻辑本身（关键词 / 工具 / 状态 / 汇总），
全部用假数据，不调用真实模型、不连网络、不花钱。

eval/run_eval.py 不是包（没有 __init__.py），
所以用 importlib 按文件路径加载它。
"""

import importlib.util
import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_run_eval():
    spec = importlib.util.spec_from_file_location(
        "run_eval", REPO_ROOT / "eval" / "run_eval.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


run_eval = _load_run_eval()


# ---------------------------------------------------------------- 关键词判分


def test_keywords_all_hit_passes():
    result = run_eval.score_keywords("原因是库存为 0，无法发货", ["库存", "发货"])
    assert result["passed"] is True
    assert result["missing"] == []


def test_keywords_partial_hit_fails():
    result = run_eval.score_keywords("订单待发货", ["库存"])
    assert result["passed"] is False
    assert result["missing"] == ["库存"]


def test_keywords_empty_expected_passes():
    # 负样本不要求结论包含什么，关键词判分直接过，
    # 靠状态判分保证它老实拒答。
    result = run_eval.score_keywords("证据不足，无法确认", [])
    assert result["passed"] is True


# ---------------------------------------------------------------- 工具判分


def test_tools_expected_all_called_passes():
    result = run_eval.score_tools(
        ["query_orders", "query_inventory"],
        ["query_orders", "query_inventory"],
    )
    assert result["passed"] is True
    assert result["missing"] == []
    assert result["extra"] == []


def test_tools_missing_expected_fails():
    result = run_eval.score_tools(["query_orders"], ["query_orders", "query_inventory"])
    assert result["passed"] is False
    assert result["missing"] == ["query_inventory"]


def test_tools_extra_calls_not_penalized_but_recorded():
    result = run_eval.score_tools(
        ["query_orders", "query_logs"], ["query_orders"]
    )
    assert result["passed"] is True
    assert result["extra"] == ["query_logs"]


def test_tools_no_call_expected_empty_passes():
    # 无关问题期望不调工具，实际也没调，通过。
    result = run_eval.score_tools([], [])
    assert result["passed"] is True


# ---------------------------------------------------------------- 状态判分


def test_status_match_passes():
    assert run_eval.score_status("supported", "supported")["passed"] is True
    assert run_eval.score_status("insufficient", "insufficient")["passed"] is True


def test_status_mismatch_fails():
    assert run_eval.score_status("insufficient", "supported")["passed"] is False


def test_status_any_is_tolerant():
    # 查知识库用例依赖外部 RAG，期望 any 时什么状态都过。
    assert run_eval.score_status("insufficient", "any")["passed"] is True
    assert run_eval.score_status("supported", "any")["passed"] is True


# ---------------------------------------------------------------- 单例判分


def test_score_case_all_pass():
    case = {
        "id": "demo",
        "expected_tools": ["query_orders"],
        "expected_keywords": ["退款"],
        "expected_status": "supported",
    }
    result = {
        "actual_tools": ["query_orders"],
        "conclusion": "退款中已 9 天未处理完",
        "evidence_status": "supported",
    }
    score = run_eval.score_case(case, result)
    assert score["passed"] is True
    assert score["failures"] == []


def test_score_case_reports_each_failure_reason():
    case = {
        "id": "demo",
        "expected_tools": ["query_inventory"],
        "expected_keywords": ["库存"],
        "expected_status": "supported",
    }
    result = {
        "actual_tools": ["query_orders"],
        "conclusion": "证据不足，无法确认故障原因。",
        "evidence_status": "insufficient",
    }
    score = run_eval.score_case(case, result)
    assert score["passed"] is False
    assert len(score["failures"]) == 3


# ---------------------------------------------------------------- 汇总计算


def test_summarize_rates_and_averages():
    cases = [
        {"id": "a", "expected_status": "supported"},
        {"id": "b", "expected_status": "insufficient"},  # 负样本
        {"id": "c", "expected_status": "insufficient"},  # 负样本
        {"id": "d", "expected_status": "supported"},
    ]
    results = [
        {"total_tokens": 3000, "latency_seconds": 10.0},
        {"total_tokens": 1000, "latency_seconds": 4.0},
        {"total_tokens": 2000, "latency_seconds": 6.0},
        {"total_tokens": 4000, "latency_seconds": 12.0},
    ]
    scores = [
        {"passed": True, "tool_passed": True, "status_passed": True},
        {"passed": True, "tool_passed": True, "status_passed": True},
        {"passed": False, "tool_passed": True, "status_passed": False},
        {"passed": False, "tool_passed": False, "status_passed": False},
    ]
    summary = run_eval.summarize(cases, results, scores)
    assert summary["total"] == 4
    assert summary["task_success_rate"] == pytest.approx(0.5)
    assert summary["tool_accuracy"] == pytest.approx(0.75)
    # 负样本 2 个，状态判对 1 个，拒答正确率 50%
    assert summary["refusal_accuracy"] == pytest.approx(0.5)
    assert summary["avg_tokens"] == pytest.approx(2500)
    assert summary["avg_latency_seconds"] == pytest.approx(8.0)


def test_summarize_empty_cases():
    summary = run_eval.summarize([], [], [])
    assert summary["total"] == 0
    assert summary["task_success_rate"] == 0.0


# ---------------------------------------------------------------- 用例文件本身


def test_cases_file_is_valid():
    cases = json.loads(
        (REPO_ROOT / "eval" / "cases.json").read_text(encoding="utf-8")
    )
    assert len(cases) == 10
    ids = [c["id"] for c in cases]
    assert len(set(ids)) == len(ids), "用例 id 不能重复"
    for case in cases:
        assert case["input"].strip()
        assert isinstance(case["expected_tools"], list)
        assert isinstance(case["expected_keywords"], list)
        assert case["expected_status"] in {"supported", "insufficient", "any"}
    # 必须有负样本，否则拒答正确率无从测起
    negatives = [c for c in cases if c["expected_status"] == "insufficient"]
    assert len(negatives) >= 2
