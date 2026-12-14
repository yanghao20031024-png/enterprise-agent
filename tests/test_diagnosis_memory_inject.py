"""诊断记忆注入 decide 的测试：不调真实 API、不访问网络。

覆盖：
1. find_similar 只返回已确认（supported）的相似历史诊断；
2. 历史参考进入 decide 上下文，并随报告持久化、能读回；
3. 无历史时上下文为空列表，诊断不崩；
4. 模型误引历史 task_id 作为证据时，review 仍降级；
5. 旧数据库迁移后旧行保留，similar_past_diagnoses 默认为 []。
"""

import sqlite3

from agent.llm_gateway import DeepSeekGateway, MockLLMGateway
from agent.readonly_agent import ReadonlyAgent
from core import diagnosis_store

QUESTION = "跨天 日历 直播 数据 同步异常，请排查"
HISTORY = {
    "task_id": "RO-HISTORY-001",
    "question": "跨天直播数据同步失败怎么办",
    "diagnosis_conclusion": "基于当前只读证据，候选原因为跨天汇总任务失败。",
    "evidence_status": "supported",
}


def _save(db_path, task_id, question, conclusion, status="supported"):
    report = {
        "task_id": task_id,
        "question": question,
        "evidence_status": status,
        "execution_status": "completed",
        "diagnosis_conclusion": conclusion,
        "diagnosis_evidence_refs": [],
        "tool_calls": [],
        "similar_past_diagnoses": [],
        "termination_reason": "",
        "error": None,
    }
    diagnosis_store.save(
        report=report,
        usage={},
        system_name="业务系统",
        path=db_path,
    )


def _call_tool(name: str) -> dict:
    return {
        "action": "call_tool",
        "tool_name": name,
        "arguments": {"question": QUESTION},
        "reason": "测试调用",
    }


def _finish_with_evidence(evidence_ids: list[str]) -> dict:
    return {
        "action": "finish",
        "tool_name": "",
        "arguments": {},
        "reason": "测试提交结论",
        "candidate_root_cause": "跨天汇总任务失败",
        "supporting_evidence_ids": evidence_ids,
    }


def test_find_similar_only_supported_and_excludes_current(tmp_path):
    db_path = tmp_path / "diagnosis_log.db"
    diagnosis_store.init_db(db_path)
    _save(
        db_path,
        "RO-CURRENT",
        "系统同步失败了怎么办",
        "当前诊断自己的旧记录，不应被找回。",
    )
    _save(
        db_path,
        "RO-UNCONFIRMED",
        "系统同步失败了怎么办",
        "证据不足，无法确认故障原因。",
        status="insufficient",
    )
    _save(
        db_path,
        HISTORY["task_id"],
        "系统同步失败了怎么办",
        "跨天汇总任务未生成直播统计数据。",
    )
    _save(
        db_path,
        "RO-LOGIN",
        "用户登录提示密码错误",
        "账号被锁定。",
    )

    similar = diagnosis_store.find_similar(
        "系统同步失败怎么办",
        limit=2,
        exclude_task_id="RO-CURRENT",
        path=db_path,
    )

    assert [item["task_id"] for item in similar] == [HISTORY["task_id"]]
    assert set(similar[0]) == {
        "task_id",
        "question",
        "diagnosis_conclusion",
        "evidence_status",
    }
    assert similar[0]["evidence_status"] == "supported"


def test_find_similar_empty_when_no_history_or_no_match(tmp_path):
    missing_db = tmp_path / "missing" / "diagnosis_log.db"
    assert diagnosis_store.find_similar(QUESTION, path=missing_db) == []

    db_path = tmp_path / "diagnosis_log.db"
    diagnosis_store.init_db(db_path)
    _save(db_path, "RO-LOGIN", "用户登录提示密码错误", "账号被锁定。")

    assert diagnosis_store.find_similar(QUESTION, path=db_path) == []
    assert diagnosis_store.find_similar("", path=db_path) == []
    assert diagnosis_store.find_similar(QUESTION, limit=0, path=db_path) == []


def test_history_is_in_decide_context_and_persisted_with_report(tmp_path):
    gateway = MockLLMGateway(
        decisions=[
            _call_tool("query_logs"),
            _finish_with_evidence([]),
        ]
    )
    agent = ReadonlyAgent(gateway)

    report = agent.run(
        {"system_name": "LCJ", "content": QUESTION},
        task_id="RO-CURRENT-001",
        similar_past_diagnoses=[HISTORY],
    )

    # 第一轮 decide 就能看到历史问题与结论，并被标为仅供参考；
    # 历史 task_id 不进 decide 上下文，避免被误当本轮证据 ID。
    first_context = gateway.contexts[0]
    assert first_context["similar_past_diagnoses"] == [
        {
            "question": HISTORY["question"],
            "diagnosis_conclusion": HISTORY["diagnosis_conclusion"],
            "evidence_status": "supported",
            "reference_only": True,
        }
    ]
    assert HISTORY["task_id"] not in str(
        first_context["similar_past_diagnoses"]
    )
    assert report["similar_past_diagnoses"] == [HISTORY]

    db_path = tmp_path / "diagnosis_log.db"
    diagnosis_store.init_db(db_path)
    diagnosis_store.save(
        report=report,
        usage={},
        system_name="LCJ",
        path=db_path,
    )

    loaded = diagnosis_store.load("RO-CURRENT-001", path=db_path)
    assert loaded is not None
    assert loaded["similar_past_diagnoses"] == [HISTORY]


def test_no_history_decide_context_is_empty_and_agent_completes():
    gateway = MockLLMGateway(decisions=[_finish_with_evidence([])])
    agent = ReadonlyAgent(gateway)

    report = agent.run({"system_name": "LCJ", "content": QUESTION})

    assert gateway.contexts[0]["similar_past_diagnoses"] == []
    assert report["similar_past_diagnoses"] == []
    assert report["evidence_status"] == "insufficient"


def test_historical_task_id_citation_is_downgraded_by_review():
    gateway = MockLLMGateway(
        decisions=[
            _call_tool("query_logs"),
            _call_tool("query_live_data"),
            _call_tool("query_sync_records"),
            # 模型误把历史诊断 task_id 当成本轮证据引用。
            _finish_with_evidence([HISTORY["task_id"]]),
        ]
    )
    agent = ReadonlyAgent(gateway)

    report = agent.run(
        {"system_name": "LCJ", "content": QUESTION},
        similar_past_diagnoses=[HISTORY],
    )

    # 三项本轮证据本来足以进入 supported，但引用不属于本轮 State，
    # review 校验失败后必须降级，历史参考不能替代当前证据。
    assert report["evidence_status"] == "insufficient"
    assert report["confirmed"] is False
    assert report["diagnosis_evidence_refs"] == []
    assert report["similar_past_diagnoses"] == [HISTORY]


def test_gateway_prompt_labels_history_as_reference_only():
    captured = {}

    class StubLLM:
        calls = []

        def chat_tools(self, system_prompt, user_prompt, tools, **_kwargs):
            captured["system_prompt"] = system_prompt
            captured["user_prompt"] = user_prompt
            return {
                "content": None,
                "tool_calls": [
                    {
                        "name": "query_logs",
                        "arguments": {
                            "question": QUESTION,
                            "reason": "先查本轮日志",
                        },
                    }
                ],
            }

    gateway = DeepSeekGateway()
    gateway._llm = StubLLM()

    decision = gateway.decide(
        {
            "user_input": {"system_name": "LCJ", "content": QUESTION},
            "analysis_goal": "基于只读证据判断问题原因，不执行修复",
            "similar_past_diagnoses": [
                {
                    "question": HISTORY["question"],
                    "diagnosis_conclusion": HISTORY[
                        "diagnosis_conclusion"
                    ],
                    "evidence_status": "supported",
                    "reference_only": True,
                }
            ],
            "allowed_tools": [
                {
                    "name": "query_logs",
                    "description": "查询日志",
                    "required_args": ["question"],
                }
            ],
            "previous_calls": [],
            "previous_results": [],
            "evidence": [],
            "remaining_calls": 4,
        }
    )

    assert decision["action"] == "call_tool"
    assert "历史相似诊断仅供参考" in captured["system_prompt"]
    assert "不能引用历史诊断的 task_id" in captured["system_prompt"]
    assert "历史相似诊断（仅供参考，不是当前证据" in captured["user_prompt"]
    assert HISTORY["question"] in captured["user_prompt"]
    assert HISTORY["diagnosis_conclusion"] in captured["user_prompt"]


def test_old_database_migration_preserves_rows_and_defaults_similar(tmp_path):
    db_path = tmp_path / "diagnosis_log.db"
    with sqlite3.connect(db_path) as connection:
        connection.executescript(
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
                usage            TEXT NOT NULL,
                termination_reason TEXT NOT NULL DEFAULT '',
                error            TEXT
            );
            INSERT INTO diagnosis_runs VALUES (
                'RO-OLD-001', '2026-12-01T00:00:00+00:00', '业务系统',
                '旧的同步失败问题', 'supported', 'completed',
                '旧结论', '[]', '[]', '{}', '', NULL
            );
            """
        )

    diagnosis_store.init_db(db_path)

    loaded = diagnosis_store.load("RO-OLD-001", path=db_path)
    assert loaded is not None
    assert loaded["conclusion"] == "旧结论"
    assert loaded["similar_past_diagnoses"] == []

    # 迁移后新记录也能保存并读回历史参考。
    _save(
        db_path,
        "RO-NEW-001",
        QUESTION,
        "新结论",
    )
    assert diagnosis_store.load("RO-NEW-001", path=db_path)[
        "similar_past_diagnoses"
    ] == []
