"""TASK-003：调查工具与 investigate 节点测试。

测试只使用内置模拟数据和 Mock：
- 不调用真实 DeepSeek API；
- 不连接或修改真实 SQLite 业务数据库；
- 不读取 .env。
"""

import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from agent.graph import build_graph
from agent.nodes import make_investigate_node
from tools.database_tool import query_live_data
from tools.log_tool import query_logs
from tools.sync_tool import query_sync_records

PROJECT_ROOT = Path(__file__).resolve().parents[1]

ISSUE = {
    "ticket_id": "ISSUE-1A2B3C4D",
    "system_name": "LCJ",
    "content": "日历跨天后直播数据不显示",
    "submitted_at": "2026-11-12T10:00:00+08:00",
}

RULE_RESULT = {
    "module": "日历模块",
    "issue_type": "数据异常",
    "priority": "普通",
    "priority_reason": "暂未命中高优先级或低优先级规则。",
    "suggestion": "检查数据查询条件、日期范围和数据同步状态。",
    "troubleshooting_steps": ["确认相关数据是否已成功同步"],
    "source": "系统问题分析 Agent",
}

LLM_RESULT = {
    "problem_summary": "跨天后直播数据不显示",
    "possible_modules": ["日历", "直播数据"],
    "possible_causes": ["跨天查询条件异常"],
    "troubleshooting_steps": ["检查日期范围和查询条件"],
    "confirmed": False,
}

EXISTING_EVIDENCE = {
    "evidence_id": "E-EXISTING",
    "kind": "manual",
    "source": "人工补充",
    "summary": "已有证据",
    "success": True,
    "collected_at": "2026-11-12T09:00:00+08:00",
}


def assert_tool_result_shape(result: dict) -> None:
    """断言工具返回值具备通用结构。"""

    assert isinstance(result, dict)
    assert isinstance(result["success"], bool)
    assert isinstance(result["source"], str) and result["source"]
    assert isinstance(result["summary"], str) and result["summary"]
    assert "error" in result


def make_tool_mocks() -> tuple[Mock, Mock, Mock]:
    """构造三个调用真实模拟工具的 Mock。"""

    return (
        Mock(side_effect=query_logs),
        Mock(side_effect=query_live_data),
        Mock(side_effect=query_sync_records),
    )


def test_log_tool_returns_structured_result():
    """1. 日志工具可独立调用，返回结构符合预期。"""

    result = query_logs(ISSUE["content"])

    assert_tool_result_shape(result)
    assert result["success"] is True
    assert result["error"] is None
    assert isinstance(result["records"], list)
    assert len(result["records"]) >= 1
    assert any(record["level"] == "ERROR" for record in result["records"])


def test_database_tool_returns_structured_result():
    """2. 业务数据库工具可独立调用，返回模拟直播数据。"""

    result = query_live_data(ISSUE["content"])

    assert_tool_result_shape(result)
    assert result["success"] is True
    assert result["error"] is None
    assert result["row_count"] == len(result["rows"])
    assert any(row["duration_minutes"] == 0 for row in result["rows"])


def test_sync_tool_returns_structured_result():
    """3. 同步记录工具可独立调用，返回同步状态与失败原因。"""

    result = query_sync_records(ISSUE["content"])

    assert_tool_result_shape(result)
    assert result["success"] is True
    assert result["error"] is None
    assert len(result["records"]) >= 1
    assert any(record["status"] == "failed" for record in result["records"])
    assert any(record["failure_reason"] for record in result["records"])


def test_investigate_node_calls_three_tools():
    """4. investigate_node 会调用三个工具，且只返回新增证据。"""

    log_mock, db_mock, sync_mock = make_tool_mocks()
    investigate = make_investigate_node(
        log_tool=log_mock,
        database_tool=db_mock,
        sync_tool=sync_mock,
    )

    update = investigate({"issue": ISSUE})

    log_mock.assert_called_once_with(ISSUE["content"])
    db_mock.assert_called_once_with(ISSUE["content"])
    sync_mock.assert_called_once_with(ISSUE["content"])

    assert set(update) == {"evidence", "workflow"}
    assert update["workflow"]["stage"] == "investigated"
    assert update["workflow"]["current_node"] == "investigate"


def test_investigate_creates_evidence_for_each_tool():
    """5. 三条证据均写入 State，字段与编号符合要求。"""

    log_mock, db_mock, sync_mock = make_tool_mocks()
    investigate = make_investigate_node(
        log_tool=log_mock,
        database_tool=db_mock,
        sync_tool=sync_mock,
    )

    evidence = investigate({"issue": ISSUE})["evidence"]

    assert len(evidence) == 3
    assert {item["kind"] for item in evidence} == {"log", "db_query", "metric"}
    assert len({item["evidence_id"] for item in evidence}) == 3

    for item in evidence:
        assert item["success"] is True
        assert item["source"]
        assert item["summary"]
        datetime.fromisoformat(item["collected_at"])


def test_evidence_reducer_appends_to_existing_evidence():
    """6. Evidence Reducer 将新证据追加到历史证据之后。"""

    graph = build_graph(
        rule_analyzer=Mock(return_value=dict(RULE_RESULT)),
        llm_analyzer=Mock(return_value=dict(LLM_RESULT)),
        log_tool=Mock(side_effect=query_logs),
        database_tool=Mock(side_effect=query_live_data),
        sync_tool=Mock(side_effect=query_sync_records),
    )

    result = graph.invoke(
        {"issue": ISSUE, "evidence": [EXISTING_EVIDENCE]}
    )

    ids = [item["evidence_id"] for item in result["evidence"]]
    assert ids[0] == "E-EXISTING"
    assert len(ids) == 4


def test_failed_tool_keeps_other_evidence():
    """7. 一个工具抛异常时，其他成功证据仍然保留。"""

    investigate = make_investigate_node(
        log_tool=Mock(side_effect=RuntimeError("日志服务不可用")),
        database_tool=Mock(side_effect=query_live_data),
        sync_tool=Mock(side_effect=query_sync_records),
    )

    evidence = investigate({"issue": ISSUE})["evidence"]
    by_kind = {item["kind"]: item for item in evidence}

    assert len(by_kind) == 3
    assert by_kind["log"]["success"] is False
    assert "日志服务不可用" in by_kind["log"]["summary"]
    assert by_kind["db_query"]["success"] is True
    assert by_kind["metric"]["success"] is True


def test_tool_reported_failure_is_preserved():
    """8. 工具返回 success=False 时，不得伪装成成功。"""

    failure_result = {
        "success": False,
        "source": "lcj_business.live_stat（模拟）",
        "summary": "业务数据库查询失败：模拟连接超时",
        "rows": [],
        "row_count": 0,
        "error": "TimeoutError: 模拟连接超时",
    }

    investigate = make_investigate_node(
        log_tool=Mock(side_effect=query_logs),
        database_tool=Mock(return_value=failure_result),
        sync_tool=Mock(side_effect=query_sync_records),
    )

    evidence = investigate({"issue": ISSUE})["evidence"]
    by_kind = {item["kind"]: item for item in evidence}

    assert by_kind["db_query"]["success"] is False
    assert "模拟连接超时" in by_kind["db_query"]["summary"]
    assert by_kind["log"]["success"] is True
    assert by_kind["metric"]["success"] is True


def test_graph_runs_investigation_to_end():
    """9. 完整 Graph 从 START 执行到 END，证据与两类分析同时存在。"""

    rule_mock = Mock(return_value=dict(RULE_RESULT))
    llm_mock = Mock(return_value=dict(LLM_RESULT))
    log_mock, db_mock, sync_mock = make_tool_mocks()

    graph = build_graph(
        rule_analyzer=rule_mock,
        llm_analyzer=llm_mock,
        log_tool=log_mock,
        database_tool=db_mock,
        sync_tool=sync_mock,
    )

    result = graph.invoke({"issue": ISSUE})

    assert result["workflow"]["stage"] == "evidence_reviewed"
    assert result["workflow"]["current_node"] == "evidence_review"
    assert len(result["evidence"]) == 3
    assert "rule_analysis" in result
    assert "llm_analysis" in result

    llm_mock.assert_called_once()
    log_mock.assert_called_once()
    db_mock.assert_called_once()
    sync_mock.assert_called_once()


def test_graph_build_does_not_execute_tools():
    """10. 图创建阶段不执行任何调查操作。"""

    log_mock, db_mock, sync_mock = make_tool_mocks()

    build_graph(
        rule_analyzer=Mock(),
        llm_analyzer=Mock(),
        log_tool=log_mock,
        database_tool=db_mock,
        sync_tool=sync_mock,
    )

    log_mock.assert_not_called()
    db_mock.assert_not_called()
    sync_mock.assert_not_called()


def test_no_real_services_are_imported():
    """11. 导入图并调用数据库工具，不会导入旧数据库、LLM 服务或 sqlite3。"""

    code = (
        "import sys; "
        "import agent.graph; "
        "from tools.database_tool import query_live_data; "
        "query_live_data('直播数据'); "
        "assert 'main' not in sys.modules; "
        "assert 'llm_service' not in sys.modules; "
        "assert 'database' not in sys.modules; "
        "assert 'sqlite3' not in sys.modules"
    )

    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    subprocess.run(
        [sys.executable, "-c", code],
        cwd=PROJECT_ROOT,
        env=env,
        check=True,
    )


def test_database_tool_does_not_modify_real_db():
    """12. 调用业务数据库工具不会修改原有 SQLite 文件。"""

    db_path = PROJECT_ROOT / "enterprise_agent.db"
    if not db_path.exists():
        pytest.skip("项目根目录不存在 enterprise_agent.db，跳过文件校验")

    before = db_path.stat().st_mtime_ns

    result = query_live_data(ISSUE["content"])

    assert result["success"] is True
    assert db_path.stat().st_mtime_ns == before
