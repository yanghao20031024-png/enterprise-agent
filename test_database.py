
import sqlite3

import database


def test_save_ticket(tmp_path):
    db_file = tmp_path / "test_tickets.db"
    database.DB_PATH = str(db_file)

    database.init_db()

    ticket = {
        "ticket_id": "ISSUE-TEST0001",
        "system_name": "LCJ",
        "original_issue": "日历跨天直播数据不显示",
        "module": "日历模块",
        "issue_type": "数据异常",
        "priority": "普通",
        "status": "待处理",
        "source": "系统问题分析 Agent",
    }

    database.save_ticket(ticket)

    conn = sqlite3.connect(db_file)
    row = conn.execute(
        "SELECT ticket_id, system_name, priority FROM tickets "
        "WHERE ticket_id = ?",
        ("ISSUE-TEST0001",)
    ).fetchone()
    conn.close()

    assert row == ("ISSUE-TEST0001", "LCJ", "普通")
