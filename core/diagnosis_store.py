"""诊断记录存储：每次诊断落一份完整链路，可用 task_id 回查。

为什么单独一个库文件：
工单表（enterprise_agent.db）是业务数据，诊断记录是运行日志，
混在一起会让"哪些是业务数据"变模糊，也容易因为清理日志误删工单。

为什么 tool_calls / usage 存 JSON 而不是拆表：
它们是整体读取的（回看一次诊断的全部调用），不按单个调用查询。
不需要 JOIN 的数据不要拆表——拆了只会增加查询复杂度。
"""

import json
import re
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
    tool_calls       TEXT NOT NULL,
    usage            TEXT NOT NULL,
    similar_past_diagnoses TEXT NOT NULL DEFAULT '[]',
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
            "similar_past_diagnoses": (
                "ALTER TABLE diagnosis_runs "
                "ADD COLUMN similar_past_diagnoses "
                "TEXT NOT NULL DEFAULT '[]'"
            ),
            "termination_reason": (
                "ALTER TABLE diagnosis_runs "
                "ADD COLUMN termination_reason TEXT NOT NULL DEFAULT ''"
            ),
            "error": "ALTER TABLE diagnosis_runs ADD COLUMN error TEXT",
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

    # 保存前先做幂等迁移：旧库缺 similar_past_diagnoses 列时补上，
    # 已有历史行保留，新增列对旧行取默认值 '[]'。
    init_db(path)

    similar = report.get("similar_past_diagnoses")
    if not isinstance(similar, list):
        similar = []

    with _connect(path) as connection:
        connection.execute(
            """
            INSERT OR REPLACE INTO diagnosis_runs
                (task_id, created_at, system_name, question,
                 evidence_status, execution_status, conclusion,
                 evidence_refs, tool_calls, usage,
                 similar_past_diagnoses, termination_reason, error)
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
                json.dumps(report.get("tool_calls") or [], ensure_ascii=False, default=str),
                json.dumps(usage or {}, ensure_ascii=False),
                json.dumps(similar, ensure_ascii=False, default=str),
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

    # 旧库在迁移前没有这一列；读到时统一补成空列表，
    # 调用方（GET /diagnose/{task_id}）不用区分新旧记录。
    similar = record.get("similar_past_diagnoses", "[]")
    if isinstance(similar, str):
        try:
            similar = json.loads(similar)
        except json.JSONDecodeError:
            similar = []
    record["similar_past_diagnoses"] = (
        similar if isinstance(similar, list) else []
    )

    return record


def list_recent(limit: int = 20, path: Path = DB_PATH) -> list[dict]:
    """最近若干次诊断（不含大字段，便于列表展示）。"""
    with _connect(path) as connection:
        rows = connection.execute(
            """
            SELECT task_id, created_at, system_name, evidence_status, conclusion
            FROM diagnosis_runs
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    return [dict(row) for row in rows]


def _keywords(text: str) -> set[str]:
    """把问题切成“字二元组”集合，用来算相似度。

    中文没有空格，没法按空格分词；又不想引入 jieba 这种新依赖，
    所以用最简单的做法：相邻两个字算一个词。
    比如“同步失败”切出来是 {同步, 步失, 失败}。
    标点、空格先去掉，英文字母统一小写。
    """
    cleaned = re.sub(r"[^\w]+", "", text.lower())
    if len(cleaned) < 2:
        return {cleaned} if cleaned else set()
    return {cleaned[i : i + 2] for i in range(len(cleaned) - 1)}


def _jaccard(a: set[str], b: set[str]) -> float:
    """Jaccard 相似度：交集 / 并集，0 到 1 之间，越大越像。

    选它不选向量相似度，是因为数字能解释：
    0.5 就是一半的词组重合了，不像 embedding 分数是个黑盒。
    """
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def find_similar(
    question: str,
    limit: int = 2,
    *,
    exclude_task_id: str | None = None,
    path: Path = DB_PATH,
) -> list[dict]:
    """找以前最相似的已确认诊断，供本轮 decide 作为历史参考。

    做法：先取最近 100 条 evidence_status=supported 的诊断，
    再按中文二元组 Jaccard 相似度排序，取最像的前 limit 条。
    每条只返回 task_id、question、diagnosis_conclusion、
    evidence_status 四项，避免把整份历史报告塞进上下文。

    只参考已确认结论：insufficient 等状态的结论本身没有被证据支持，
    拿来参考只会把旧的不确定性带进新诊断。无历史、无相似、
    数据库尚未建表时都返回空列表，不抛错、不阻断本轮诊断。

    exclude_task_id 用于排除当前诊断。正常流程在保存当前诊断之前
    检索，天然不会找到自己；显式排除是第二道保险。
    """
    if not isinstance(question, str) or limit <= 0:
        return []

    target = _keywords(question)
    if not target:
        return []

    try:
        with _connect(path) as connection:
            rows = connection.execute(
                """
                SELECT task_id, question, conclusion, evidence_status
                FROM diagnosis_runs
                WHERE evidence_status = 'supported'
                ORDER BY created_at DESC
                LIMIT 100
                """
            ).fetchall()
    except sqlite3.OperationalError:
        # 库还没建（第一次诊断前）或路径不可用：没有记忆可找，
        # 这不是本轮诊断的错误，降级为无历史参考。
        return []

    scored: list[tuple[float, int, sqlite3.Row]] = []
    for index, row in enumerate(rows):
        if exclude_task_id and row["task_id"] == exclude_task_id:
            continue
        score = _jaccard(target, _keywords(row["question"]))
        if score > 0:
            scored.append((score, index, row))

    # rows 已按创建时间倒序；同分时保持这个顺序，即新的在前。
    scored.sort(key=lambda item: (-item[0], item[1]))

    return [
        {
            "task_id": row["task_id"],
            "question": row["question"],
            "diagnosis_conclusion": row["conclusion"],
            "evidence_status": row["evidence_status"],
        }
        for _, _, row in scored[:limit]
    ]
