"""诊断记录存储：每次诊断落一份完整链路，可用 task_id 回查。

为什么单独一个库文件：
工单表（enterprise_agent.db）是业务数据，诊断记录是运行日志，
混在一起会让"哪些是业务数据"变模糊，也容易因为清理日志误删工单。

为什么 tool_calls / usage / evidence 存 JSON 而不是拆表：
它们是整体读取的（回看一次诊断的全部调用、全部证据），不按单个调用或
单条证据查询。不需要 JOIN 的数据不要拆表——拆了只会增加查询复杂度。
只存证据的编号（evidence_refs）不够：编号只能证明“采到了”，
存下证据本身（编号、类型、来源、摘要）才能复盘“采到了什么”。
"""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path("diagnosis_log.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS diagnosis_runs (
    task_id          TEXT PRIMARY KEY,
    created_at       TEXT NOT NULL,
    system_name      TEXT NOT NULL,
    question         TEXT NOT NULL,
    evidence_status  TEXT NOT NULL,
    execution_status TEXT NOT NULL,
    conclusion       TEXT NOT NULL,
    evidence_refs    TEXT NOT NULL,
    evidence         TEXT NOT NULL DEFAULT '[]',
    tool_calls       TEXT NOT NULL,
    usage            TEXT NOT NULL,
    termination_reason TEXT NOT NULL DEFAULT '',
    error            TEXT
);
"""


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def init_db(path: Path = DB_PATH) -> None:
    """建表 + 补齐旧库缺的列（幂等）。

    只写 CREATE TABLE IF NOT EXISTS 是不够的：
    表已经存在时它什么也不做，新加的列不会出现，插数据就会报错。
    所以要对老库做一次最小迁移。
    """
    with _connect(path) as connection:
        connection.executescript(SCHEMA)

        existing = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(diagnosis_runs)")
        }

        migrations = {
            "termination_reason": (
                "ALTER TABLE diagnosis_runs "
                "ADD COLUMN termination_reason TEXT NOT NULL DEFAULT ''"
            ),
            "error": "ALTER TABLE diagnosis_runs ADD COLUMN error TEXT",
            # 证据本身：只存编号（evidence_refs）复盘时看不到采到了什么，
            # 所以补一列存完整证据列表（JSON）。老库自动补列，已有数据不动。
            "evidence": (
                "ALTER TABLE diagnosis_runs "
                "ADD COLUMN evidence TEXT NOT NULL DEFAULT '[]'"
            ),
        }

        for column, ddl in migrations.items():
            if column not in existing:
                connection.execute(ddl)


def save(
    *,
    report: dict,
    usage: dict,
    system_name: str,
    path: Path = DB_PATH,
) -> str:
    """保存一次诊断，返回 task_id。"""
    task_id = str(report.get("task_id") or "")

    if not task_id:
        raise ValueError("报告缺少 task_id，无法记录")

    with _connect(path) as connection:
        connection.execute(
            """
            INSERT OR REPLACE INTO diagnosis_runs
                (task_id, created_at, system_name, question,
                 evidence_status, execution_status, conclusion,
                 evidence_refs, evidence, tool_calls, usage,
                 termination_reason, error)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                task_id,
                datetime.now(timezone.utc).isoformat(),
                system_name,
                str(report.get("question") or ""),
                str(report.get("evidence_status") or ""),
                str(report.get("execution_status") or ""),
                str(report.get("diagnosis_conclusion") or ""),
                json.dumps(report.get("diagnosis_evidence_refs") or [], ensure_ascii=False),
                # 存证据本身（编号、类型、来源、摘要……），不只存编号：
                # 编号只能证明“采到了”，证据内容才能复盘“采到了什么”。
                json.dumps(report.get("evidence") or [], ensure_ascii=False, default=str),
                json.dumps(report.get("tool_calls") or [], ensure_ascii=False, default=str),
                json.dumps(usage or {}, ensure_ascii=False),
                str(report.get("termination_reason") or ""),
                report.get("error"),
            ),
        )

    return task_id


def load(task_id: str, path: Path = DB_PATH) -> dict | None:
    """按 task_id 取出完整记录；没有则返回 None。"""
    with _connect(path) as connection:
        row = connection.execute(
            "SELECT * FROM diagnosis_runs WHERE task_id = ?", (task_id,)
        ).fetchone()

    if row is None:
        return None

    record = dict(row)
    for field in ("evidence_refs", "tool_calls", "usage"):
        record[field] = json.loads(record[field])

    # 证据列是后加的：老库迁移过来的旧行里它是 '[]'，
    # 没走过迁移的库里这一列可能是 NULL，都按“没有证据”处理，别报错。
    raw_evidence = record.get("evidence")
    record["evidence"] = json.loads(raw_evidence) if raw_evidence else []

    return record


def list_recent(limit: int = 20, path: Path = DB_PATH) -> list[dict]:
    """最近若干次诊断（不含大字段，便于列表展示）。

    证据原文不进列表，只给一个 evidence_count（这次采了几条证据），
    想看证据内容用 load(task_id) 查单条。
    """
    with _connect(path) as connection:
        rows = connection.execute(
            """
            SELECT task_id, created_at, system_name, evidence_status, conclusion,
                   evidence
            FROM diagnosis_runs
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    items = []
    for row in rows:
        item = dict(row)
        raw_evidence = item.pop("evidence")
        item["evidence_count"] = len(json.loads(raw_evidence)) if raw_evidence else 0
        items.append(item)

    return items
