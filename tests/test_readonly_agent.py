"""P1-A 最小只读 Agent 的隔离测试。

只使用 Mock LLM 与本地模拟工具：
- 不读取 .env；
- 不导入 main / llm_service / database；
- 不连接数据库；
- 不调用外部 API；
- 不运行根目录其他测试。
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Mapping

from agent.llm_gateway import MockLLMGateway
from agent.readonly_agent import (
    ReadonlyAgent,
    ReadonlyEvidence,
    ReadonlyReport,
)
from tools.log_tool import query_logs
from tools.registry import build_default_registry

QUESTION = "跨天 日历 直播 数据 同步异常，请排查"
REPO_ROOT = Path(__file__).resolve().parents[1]

# 测试用的证据解释。candidate_root_cause 必须有值——
# 生产逻辑要求"模型说不出根因就不能确认"，所以能走到 supported 的场景，
# mock 必须给出根因，否则会被正确降级为证据不足。
_DEFAULT_EXPLANATION = {
    "reason": "测试用解释：三项证据一致。",
    "candidate_root_cause": "跨天汇总任务失败导致直播统计数据未生成",
    "supporting_evidence_ids": [],
    "contradicting_evidence_ids": [],
    "missing_information": [],
}


def _call(tool_name: str, arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return {
        "action": "call_tool",
        "tool_name": tool_name,
        "arguments": dict(arguments or {"question": QUESTION}),
        "reason": "测试决策",
    }


def _finish() -> dict[str, Any]:
    return {
        "action": "finish",
        "tool_name": "",
        "arguments": {},
        "reason": "测试结束",
    }


def _run(
    decisions: list[dict[str, Any]],
    *,
    registry: Any = None,
    executor: Any = None,
    timeout_seconds: float | None = 5.0,
) -> tuple[MockLLMGateway, ReadonlyAgent, ReadonlyReport]:
    gateway = MockLLMGateway(decisions, explanations=[_DEFAULT_EXPLANATION])
    agent = ReadonlyAgent(
        gateway,
        registry=registry,
        executor=executor,
        timeout_seconds=timeout_seconds,
    )
    report = agent.run({"system_name": "LCJ", "content": QUESTION})
    return gateway, agent, report


def _run_isolated(code: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    script = (
        "import sys\n"
        f"sys.path.insert(0, {json.dumps(str(REPO_ROOT))})\n"
        + code
    )
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"DEEPSEEK_API_KEY", "OPENAI_API_KEY"}
    }
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-E", "-c", script],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_query_logs_normal() -> None:
    _gateway, _agent, report = _run([_call("query_logs"), _finish()])

    assert len(report["tool_calls"]) == 1
    assert report["tool_calls"][0]["tool_name"] == "query_logs"
    assert report["tool_calls"][0]["status"] == "success"
    assert report["evidence"][0]["tool_name"] == "query_logs"
    assert report["evidence"][0]["facts"]["has_error"] is True
    assert report["evidence_status"] == "insufficient"
    assert report["confirmed"] is False


def test_query_live_data_normal() -> None:
    _gateway, _agent, report = _run([_call("query_live_data"), _finish()])

    assert report["tool_calls"][0]["tool_name"] == "query_live_data"
    assert report["evidence"][0]["facts"]["row_count"] == 3
    assert report["evidence"][0]["facts"]["zero_duration_count"] == 1
    assert report["evidence_status"] == "insufficient"


def test_query_sync_records_normal() -> None:
    _gateway, _agent, report = _run([_call("query_sync_records"), _finish()])

    assert report["tool_calls"][0]["tool_name"] == "query_sync_records"
    assert report["evidence"][0]["facts"]["latest_sync_status"] == "failed"
    assert report["evidence_status"] == "insufficient"


def test_unknown_tool_rejected() -> None:
    _gateway, _agent, report = _run(
        [_call("delete_ticket"), _finish()]
    )

    assert report["tool_calls"][0]["status"] == "rejected"
    assert report["tool_calls"][0]["success"] is False
    assert report["evidence"] == []
    assert report["query_results"][0]["result"] is None
    assert report["evidence_status"] == "tool_failure"
    assert report["confirmed"] is False


def test_wrong_argument_type_rejected() -> None:
    _gateway, _agent, report = _run(
        [_call("query_logs", {"question": 123}), _finish()]
    )

    record = report["tool_calls"][0]
    assert record["status"] == "rejected"
    assert "字符串" in record["error"]
    assert report["evidence"] == []


def test_overlong_argument_rejected() -> None:
    _gateway, _agent, report = _run(
        [_call("query_logs", {"question": "a" * 2001}), _finish()]
    )

    record = report["tool_calls"][0]
    assert record["status"] == "rejected"
    assert "2000" in record["error"]
    assert report["evidence"] == []


def test_tool_exception_records_failure() -> None:
    def raising_tool(question: str) -> dict[str, Any]:
        raise RuntimeError("boom")

    registry = build_default_registry(log_tool=raising_tool)
    _gateway, _agent, report = _run(
        [_call("query_logs"), _finish()],
        registry=registry,
    )

    assert report["tool_calls"][0]["status"] == "failed"
    assert report["tool_calls"][0]["success"] is False
    assert report["evidence"][0]["success"] is False
    assert "boom" in report["evidence"][0]["summary"]
    assert report["evidence_status"] == "tool_failure"
    assert report["execution_status"] == "stopped_tool_failure"


def test_three_call_budget() -> None:
    decisions = [_call("query_logs") for _ in range(4)] + [_finish()]
    gateway, _agent, report = _run(decisions)

    assert len(report["tool_calls"]) == 3
    assert all(item["success"] is True for item in report["tool_calls"])
    assert gateway.decision_calls == 3
    assert report["evidence_status"] == "budget_exhausted"
    assert report["execution_status"] == "stopped_budget_exhausted"


def test_insufficient_evidence() -> None:
    _gateway, _agent, report = _run([_call("query_logs"), _finish()])

    assert report["evidence_status"] == "insufficient"
    assert report["confirmed"] is False
    assert "证据不足" in report["diagnosis_conclusion"]


def test_conflicting_evidence() -> None:
    def successful_sync(question: str) -> dict[str, Any]:
        return {
            "success": True,
            "source": "data-sync-job（模拟）",
            "summary": "最近一次同步成功",
            "records": [
                {
                    "sync_time": "2026-11-12T02:00:00+08:00",
                    "job_name": "live_daily_summary",
                    "status": "success",
                    "failure_reason": None,
                }
            ],
            "error": None,
        }

    registry = build_default_registry(sync_tool=successful_sync)
    _gateway, _agent, report = _run(
        [
            _call("query_logs"),
            _call("query_live_data"),
            _call("query_sync_records"),
            _finish(),
        ],
        registry=registry,
    )

    assert report["evidence_status"] == "conflicting"
    assert report["confirmed"] is False
    assert "冲突" in report["diagnosis_conclusion"]
    assert len(report["diagnosis_evidence_refs"]) >= 2


def test_no_tool_needed() -> None:
    _gateway, _agent, report = _run([_finish()])

    assert report["tool_calls"] == []
    assert report["evidence"] == []
    assert report["evidence_status"] == "insufficient"
    assert report["execution_status"] == "completed_without_evidence"


def test_report_fields_complete() -> None:
    _gateway, _agent, report = _run(
        [
            _call("query_logs"),
            _call("query_live_data"),
            _call("query_sync_records"),
            _finish(),
        ]
    )

    required = {
        "task_id",
        "question",
        "analysis_goal",
        "tool_calls",
        "query_results",
        "evidence",
        "evidence_status",
        "diagnosis_conclusion",
        "diagnosis_evidence_refs",
        "recommendations",
        "unconfirmed_items",
        "confirmed",
        "execution_status",
        "generated_at",
    }
    assert required <= set(report.keys())
    assert report["evidence_status"] == "supported"
    assert report["confirmed"] is True
    assert report["execution_status"] == "completed"
    assert len(report["diagnosis_evidence_refs"]) == 3
    assert all(isinstance(item, str) for item in report["recommendations"])


def test_does_not_read_dotenv(tmp_path: Path) -> None:
    code = """
import sys
from agent.llm_gateway import MockLLMGateway
from agent.readonly_agent import ReadonlyAgent
gateway = MockLLMGateway([
    {"action": "call_tool", "tool_name": "query_logs",
     "arguments": {"question": "跨天 日历 直播 数据 同步"}, "reason": "test"},
    {"action": "finish", "tool_name": "", "arguments": {}, "reason": "done"},
])
agent = ReadonlyAgent(gateway)
report = agent.run({"system_name": "LCJ", "content": "跨天 日历 直播 数据 同步"})
assert report["task_id"]
assert "dotenv" not in sys.modules
print("OK")
"""
    result = _run_isolated(code, tmp_path)
    assert result.returncode == 0, result.stderr
    assert "OK" in result.stdout


def test_does_not_import_main(tmp_path: Path) -> None:
    code = """
import sys
from agent.llm_gateway import MockLLMGateway
from agent.readonly_agent import ReadonlyAgent
gateway = MockLLMGateway([
    {"action": "finish", "tool_name": "", "arguments": {}, "reason": "done"},
])
agent = ReadonlyAgent(gateway)
agent.run({"system_name": "LCJ", "content": "只读检查"})
assert "main" not in sys.modules
assert "llm_service" not in sys.modules
assert "database" not in sys.modules
print("OK")
"""
    result = _run_isolated(code, tmp_path)
    assert result.returncode == 0, result.stderr
    assert "OK" in result.stdout


def test_does_not_connect_database(tmp_path: Path) -> None:
    code = """
import sys
from agent.llm_gateway import MockLLMGateway
from agent.readonly_agent import ReadonlyAgent
gateway = MockLLMGateway([
    {"action": "call_tool", "tool_name": "query_sync_records",
     "arguments": {"question": "跨天 同步"}, "reason": "test"},
    {"action": "finish", "tool_name": "", "arguments": {}, "reason": "done"},
])
agent = ReadonlyAgent(gateway)
agent.run({"system_name": "LCJ", "content": "跨天 同步"})
assert "sqlite3" not in sys.modules
print("OK")
"""
    result = _run_isolated(code, tmp_path)
    assert result.returncode == 0, result.stderr
    assert "OK" in result.stdout
    assert list(tmp_path.glob("*.db")) == []


def test_does_not_call_external_api(tmp_path: Path) -> None:
    code = """
import sys
from agent.llm_gateway import MockLLMGateway
from agent.readonly_agent import ReadonlyAgent
gateway = MockLLMGateway([
    {"action": "finish", "tool_name": "", "arguments": {}, "reason": "done"},
])
agent = ReadonlyAgent(gateway)
agent.run({"system_name": "LCJ", "content": "不调用外部 API"})
assert "openai" not in sys.modules
print("OK")
"""
    result = _run_isolated(code, tmp_path)
    assert result.returncode == 0, result.stderr
    assert "OK" in result.stdout


class _SlowExecutor:
    def __init__(self, summary: str = "LATE_RESULT") -> None:
        self.summary = summary

    def execute(
        self,
        tool_name: str,
        args: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        time.sleep(0.2)
        return {
            "success": True,
            "tool_name": tool_name,
            "risk_level": "read",
            "result": {
                "success": True,
                "source": "slow-test",
                "summary": self.summary,
                "records": [],
                "error": None,
            },
            "error": None,
            "failure_kind": None,
        }


def test_wait_timeout_is_unknown() -> None:
    _gateway, _agent, report = _run(
        [_call("query_logs"), _finish()],
        executor=_SlowExecutor(),
        timeout_seconds=0.02,
    )

    record = report["tool_calls"][0]
    assert record["status"] == "unknown"
    assert record["success"] is False
    assert record["result_known"] is False
    assert record["error"] == "wait_timeout"
    assert report["evidence"][0]["success"] is False
    assert report["execution_status"] == "stopped_tool_timeout"
    assert report["confirmed"] is False

    time.sleep(0.25)


def test_late_result_not_backfilled() -> None:
    marker = "LATE_RESULT_SHOULD_NOT_APPEAR"
    _gateway, agent, report = _run(
        [_call("query_logs"), _finish()],
        executor=_SlowExecutor(marker),
        timeout_seconds=0.02,
    )

    time.sleep(0.3)

    assert marker not in json.dumps(report, ensure_ascii=False)
    record = agent.get_execution(report["task_id"])
    assert record is not None
    assert marker not in json.dumps(record, ensure_ascii=False)
    assert report["tool_calls"][0]["status"] == "unknown"


def test_import_isolation_in_clean_process() -> None:
    """在干净子进程里验证导入隔离。

    原来的写法直接断言 sys.modules，但 pytest 共用同一个进程，
    别的测试早就 import 过 main 了，所以这条会随执行顺序时红时绿。
    断言进程全局状态的测试，必须自己开一个干净进程。
    """
    code = (
        "import sys\n"
        "import agent.readonly_agent\n"
        "banned = [name for name in ('main', 'llm_service', 'database') if name in sys.modules]\n"
        "assert not banned, f'这些模块被意外导入：{banned}'\n"
        "print('ok')\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode == 0, result.stderr
    assert "ok" in result.stdout


def test_tool_result_not_mutating_mock_data() -> None:
    baseline = copy.deepcopy(query_logs(QUESTION))
    _gateway, _agent, report = _run([_call("query_logs"), _finish()])

    result = report["query_results"][0]["result"]
    assert isinstance(result, dict)
    result["records"][0]["message"] = "MUTATED_BY_TEST"

    assert query_logs(QUESTION) == baseline


def test_decide_context_only_summaries() -> None:
    """decide 发给模型的上下文只有摘要，没有完整 result 原文。

    造一个返回大结果的工具：result 里塞一段 500 字的原文，
    summary 只留一句话。跑完图之后检查第二次 decide 收到的上下文：
    - 拼出来的上下文里找不到那段原文（瘦身生效）；
    - 但能找到 summary（一句话结果还在，模型够做决策）；
    - 完整结果还留在报告的 query_results 里（review / report 不受影响）。
    """
    big_payload = "BIG_RESULT_PAYLOAD_" + "x" * 500
    summary_text = "命中 1 条大结果摘要"

    def big_tool(question: str) -> dict[str, Any]:
        return {
            "success": True,
            "source": "big-tool（模拟）",
            "summary": summary_text,
            "records": [{"blob": big_payload}],
            "error": None,
        }

    registry = build_default_registry(log_tool=big_tool)
    gateway, _agent, report = _run(
        [_call("query_logs"), _finish()],
        registry=registry,
    )

    # 第二次 decide（工具执行完之后）收到的上下文。
    assert len(gateway.contexts) == 2
    second_context = gateway.contexts[1]
    dumped = json.dumps(second_context, ensure_ascii=False, default=str)
    assert big_payload not in dumped
    assert summary_text in dumped

    slim = second_context["previous_results"][0]
    assert slim["tool_name"] == "query_logs"
    assert slim["success"] is True
    assert slim["summary"] == summary_text
    assert "result" not in slim  # 完整原文连字段都不该出现

    # 完整结果还在报告里：瘦身只动“发给模型看的”，不动 State。
    assert big_payload in json.dumps(
        report["query_results"], ensure_ascii=False, default=str
    )
