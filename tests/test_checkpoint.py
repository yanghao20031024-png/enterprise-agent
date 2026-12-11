"""Checkpoint 持久化测试。

只测三件事，不导入 main / llm_service / database，不联网，不调真实模型：
1. 带 checkpointer 跑一次诊断，报告正常生成，状态落盘了；
2. 换一个 Saver（模拟进程重启）打开同一个文件，第一次留下的状态还在；
3. 不带 checkpointer 时诊断照常跑，但读状态返回 None。

用的全是 Mock LLM 与本地模拟工具，跟 tests/test_readonly_agent.py 同一套路。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from agent.checkpoint import build_checkpointer, load_saved_state
from agent.llm_gateway import MockLLMGateway
from agent.readonly_agent import ReadonlyAgent, ReadonlyReport

QUESTION = "跨天 日历 直播 数据 同步异常，请排查"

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


def _gateway() -> MockLLMGateway:
    return MockLLMGateway(
        [_call("query_logs"), _finish()],
        explanations=[_DEFAULT_EXPLANATION],
    )


def _run(agent: ReadonlyAgent, task_id: str) -> ReadonlyReport:
    return agent.run({"system_name": "LCJ", "content": QUESTION}, task_id=task_id)


def test_checkpoint_saves_state(tmp_path: Path) -> None:
    """带 checkpointer 跑一次，状态落盘，同一个 Saver 能读回来。"""
    path = tmp_path / "checkpoints.sqlite"
    with build_checkpointer(path) as saver:
        agent = ReadonlyAgent(_gateway(), checkpointer=saver)
        report = _run(agent, "RO-CKPT-1")
        saved = load_saved_state(saver, "RO-CKPT-1")

    assert path.exists()
    assert report["task_id"] == "RO-CKPT-1"
    assert saved is not None
    assert saved["task_id"] == "RO-CKPT-1"
    assert saved["final_report"]["task_id"] == "RO-CKPT-1"
    assert saved["step_count"] >= 1
    assert saved["final_report"]["evidence_status"] == report["evidence_status"]


def test_checkpoint_survives_reopen(tmp_path: Path) -> None:
    """换一个 Saver 打开同一个文件（模拟进程重启），第一次的状态还在。"""
    path = tmp_path / "checkpoints.sqlite"
    with build_checkpointer(path) as saver:
        agent = ReadonlyAgent(_gateway(), checkpointer=saver)
        _run(agent, "RO-CKPT-2")

    # 全新的 Saver、同一个文件：第一次留下的状态必须还在
    with build_checkpointer(path) as saver2:
        saved = load_saved_state(saver2, "RO-CKPT-2")
        missing = load_saved_state(saver2, "RO-NOPE")

    assert saved is not None
    assert saved["final_report"]["task_id"] == "RO-CKPT-2"
    assert saved["final_report"]["evidence_status"] in {
        "supported",
        "insufficient",
        "conflicting",
        "tool_failure",
        "budget_exhausted",
    }
    # 没跑过的 thread_id 读不到，返回 None 而不是报错
    assert missing is None


def test_without_checkpointer_runs_and_reads_none() -> None:
    """不带 checkpointer 时诊断照常跑，但读状态返回 None。"""
    agent = ReadonlyAgent(_gateway())
    report = _run(agent, "RO-CKPT-3")

    assert report["task_id"] == "RO-CKPT-3"
    assert load_saved_state(None, "RO-CKPT-3") is None
