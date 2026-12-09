
import sqlite3

# 数据库文件名
DB_PATH = "enterprise_agent.db"


def init_db():
    """初始化数据库，创建工单表。"""

    conn = sqlite3.connect(DB_PATH)

    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tickets (
                ticket_id TEXT PRIMARY KEY,
                system_name TEXT NOT NULL,
                original_issue TEXT NOT NULL,
                module TEXT NOT NULL,
                issue_type TEXT NOT NULL,
                priority TEXT NOT NULL,
                status TEXT NOT NULL,
                source TEXT NOT NULL
            )
        """)

        conn.commit()
        print("工单数据库初始化完成")

    finally:
        conn.close()


def save_ticket(ticket: dict):
    """将一条工单记录保存到数据库。"""

    conn = sqlite3.connect(DB_PATH)

    try:
        conn.execute(
            """
            INSERT INTO tickets (
                ticket_id,
                system_name,
                original_issue,
                module,
                issue_type,
                priority,
                status,
                source
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ticket["ticket_id"],
                ticket["system_name"],
                ticket["original_issue"],
                ticket["module"],
                ticket["issue_type"],
                ticket["priority"],
                ticket["status"],
                ticket["source"],
            )
        )

        conn.commit()

    finally:
        conn.close()


def get_ticket(ticket_id: str):
    """根据工单编号查询工单。"""

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    try:
        row = conn.execute(
            """
            SELECT *
            FROM tickets
            WHERE ticket_id = ?
            """,
            (ticket_id,)
        ).fetchone()

        if row is None:
            return None

        return dict(row)

    finally:
        conn.close()


if __name__ == "__main__":
    init_db()
