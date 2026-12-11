"""审计补 evidence 字段：存一次诊断再查回来，证据要在里面。

只测 diagnosis_store 一个模块，不导入 main / LLM，不访问网络。
用 tmp_path 建隔离数据库，不碰真实的 diagnosis_log.db。
"""

import json
import sqlite3
from pathlib import Path

from core import diagnosis_store


def _make_report(task_id="RO-TEST0001"):
    """一份最小的诊断报告，带两条证据。"""

    return {
        "task_id": task_id,
        "question": "系统同步失败怎么办",
        "evidence_status": "supported",
        "execution_status": "completed",
        "diagnosis_conclusion": "跨天汇总任务未生成直播统计数据。",
        "diagnosis_evidence_refs": ["E-0001", "E-0002"],
        "evidence": [
            {
                "evidence_id": "E-0001",
                "kind": "metric",
                "source": "data-sync-job（模拟）",
                "summary": "最近一次同步失败。",
                "success": True,
                "collected_at": "2026-12-11T01:57:43+00:00",
                "tool_name": "query_sync_records",
                "facts": {"latest_sync_status": "failed"},
            },
            {
                "evidence_id": "E-0002",
                "kind": "db_query",
                "source": "lcj_business.live_stat（模拟）",
                "summary": "查询到 3 条统计，其中 1 条时长为 0。",
                "success": True,
                "collected_at": "2026-12-11T01:57:44+00:00",
                "tool_name": "query_live_data",
                "facts": {"row_count": 3, "zero_duration_count": 1},
            },
        ],
        "tool_calls": [],
        "termination_reason": "",
        "error": None,
    }


def test_save_and_load_returns_evidence(tmp_path):
    """1. 存一次诊断再查回来，evidence 两条都在，内容没丢。"""

    db_path = tmp_path / "diagnosis_log.db"
    diagnosis_store.init_db(db_path)
    diagnosis_store.save(
        report=_make_report(), usage={"total_tokens": 100}, system_name="业务系统", path=db_path
    )

    record = diagnosis_store.load("RO-TEST0001", db_path)

    assert record is not None
    assert [e["evidence_id"] for e in record["evidence"]] == ["E-0001", "E-0002"]
    assert record["evidence"][0]["kind"] == "metric"
    assert record["evidence"][0]["source"] == "data-sync-job（模拟）"
    assert record["evidence"][1]["summary"] == "查询到 3 条统计，其中 1 条时长为 0。"
    # 编号列表还在，不受新字段影响（库里列名叫 evidence_refs）
    assert record["evidence_refs"] == ["E-0001", "E-0002"]


def test_old_db_without_evidence_column_migrates(tmp_path):
    """2. 老库没有 evidence 列：init_db 自动补列，旧数据不丢，旧行查回来 evidence 是空列表。"""

    db_path = tmp_path / "diagnosis_log.db"

    # 先按老表结构建库、插一行（模拟升级前就存在的数据）
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE diagnosis_runs (
                task_id          TEXT PRIMARY KEY,
                created_at       TEXT NOT NULL,
                system_name      TEXT NOT NULL,
                question         TEXT NOT NULL,
                evidence_status  TEXT NOT NULL,
                execution_status TEXT NOT NULL,
                conclusion       TEXT NOT NULL,
                evidence_refs    TEXT NOT NULL,
                tool_calls       TEXT NOT NULL,
                usage            TEXT NOT NULL
            )
            """
        )
        connection.execute(
            "INSERT INTO diagnosis_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "RO-OLD0001",
                "2026-12-10T00:00:00+00:00",
                "业务系统",
                "老问题",
                "supported",
                "completed",
                "老结论",
                json.dumps(["E-0001"], ensure_ascii=False),
                json.dumps([], ensure_ascii=False),
                json.dumps({}, ensure_ascii=False),
            ),
        )

    # 升级：只调 init_db，不手动改库
    diagnosis_store.init_db(db_path)

    # PRAGMA 返回的是元组（cid, name, type, ...），名字在第 2 位
    columns = {
        row[1]
        for row in sqlite3.connect(db_path).execute("PRAGMA table_info(diagnosis_runs)")
    }
    assert "evidence" in columns

    # 旧行还在，查回来 evidence 是空列表而不是报错
    old_record = diagnosis_store.load("RO-OLD0001", db_path)
    assert old_record is not None
    assert old_record["evidence"] == []
    assert old_record["conclusion"] == "老结论"

    # 升级后新存的诊断，证据能正常存取
    diagnosis_store.save(
        report=_make_report(), usage={}, system_name="业务系统", path=db_path
    )
    assert len(diagnosis_store.load("RO-TEST0001", db_path)["evidence"]) == 2


def test_list_recent_returns_evidence_count(tmp_path):
    """3. 列表不返回证据原文，只给 evidence_count（这次采了几条）。"""

    db_path = tmp_path / "diagnosis_log.db"
    diagnosis_store.init_db(db_path)
    diagnosis_store.save(
        report=_make_report(), usage={}, system_name="业务系统", path=db_path
    )

    items = diagnosis_store.list_recent(10, db_path)

    assert len(items) == 1
    assert items[0]["task_id"] == "RO-TEST0001"
    assert items[0]["evidence_count"] == 2
    assert "evidence" not in items[0]
