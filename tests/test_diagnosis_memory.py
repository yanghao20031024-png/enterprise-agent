"""诊断记忆：以前的诊断能按问题相似度找回来。

只测 diagnosis_store.find_similar，不导入 main / LLM，不访问网络。
用 tmp_path 建隔离数据库，不碰真实的 diagnosis_log.db。
"""

from core import diagnosis_store


def _save(db_path, task_id, question, conclusion, status="supported"):
    """往库里存一条最小的诊断记录。"""
    report = {
        "task_id": task_id,
        "question": question,
        "evidence_status": status,
        "execution_status": "completed",
        "diagnosis_conclusion": conclusion,
        "diagnosis_evidence_refs": [],
        "tool_calls": [],
        "termination_reason": "",
        "error": None,
    }
    diagnosis_store.save(
        report=report, usage={}, system_name="业务系统", path=db_path
    )


def test_find_similar_returns_most_similar_first(tmp_path):
    """1. 存三条诊断：两条讲同步失败，一条讲登录；查同步问题时，
    回来的就是那两条同步的，最像的排第一，每条只有约定的四个字段。"""
    db_path = tmp_path / "diagnosis_log.db"
    diagnosis_store.init_db(db_path)
    _save(db_path, "RO-SIM-01", "系统同步失败了怎么办", "跨天汇总任务未生成直播统计数据。")
    _save(db_path, "RO-SIM-02", "数据同步任务失败", "同步任务调度配置错误。")
    _save(db_path, "RO-SIM-03", "用户登录提示密码错误", "账号被锁定。")

    similar = diagnosis_store.find_similar(question="系统同步失败怎么办", path=db_path)

    assert [item["task_id"] for item in similar] == ["RO-SIM-01", "RO-SIM-02"]
    # 每条只带四个字段，不多不少
    assert set(similar[0].keys()) == {
        "task_id",
        "question",
        "diagnosis_conclusion",
        "evidence_status",
    }
    assert similar[0]["diagnosis_conclusion"] == "跨天汇总任务未生成直播统计数据。"
    assert similar[0]["evidence_status"] == "supported"


def test_find_similar_returns_empty_when_nothing_matches(tmp_path):
    """2. 库里只有登录问题，查同步问题：一个都找不到，返回空列表，不报错。"""
    db_path = tmp_path / "diagnosis_log.db"
    diagnosis_store.init_db(db_path)
    _save(db_path, "RO-SIM-03", "用户登录提示密码错误", "账号被锁定。")

    assert diagnosis_store.find_similar(question="系统同步失败怎么办", path=db_path) == []


def test_find_similar_skips_unconfirmed_and_excluded(tmp_path):
    """3. 没确认的结论不值得参考：同一问题，一条 insufficient、一条 supported，
    只回来 supported 那条；exclude_task_id 能把指定的一条排除掉。"""
    db_path = tmp_path / "diagnosis_log.db"
    diagnosis_store.init_db(db_path)
    _save(
        db_path,
        "RO-SIM-04",
        "系统同步失败了怎么办",
        "证据不足，无法确认故障原因。",
        status="insufficient",
    )
    _save(db_path, "RO-SIM-01", "系统同步失败了怎么办", "跨天汇总任务未生成直播统计数据。")

    similar = diagnosis_store.find_similar(question="系统同步失败怎么办", path=db_path)
    assert [item["task_id"] for item in similar] == ["RO-SIM-01"]

    excluded = diagnosis_store.find_similar(
        question="系统同步失败怎么办",
        exclude_task_id="RO-SIM-01",
        path=db_path,
    )
    assert excluded == []


def test_find_similar_on_missing_table_returns_empty(tmp_path):
    """4. 库文件还没建表（第一次诊断前）：没有记忆可找，返回空列表，不报错。"""
    db_path = tmp_path / "diagnosis_log.db"
    assert diagnosis_store.find_similar(question="系统同步失败怎么办", path=db_path) == []
