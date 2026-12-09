"""Agent Runtime 持久化基础层（TASK-012 第一阶段）。

本包仅提供独立 SQLite 运行时存储、迁移、UnitOfWork 与任务租约能力。

重要约束：
- import 本包不会打开数据库，也不会执行迁移；
- 只有 ``runtime.sqlite_store`` 允许导入 ``sqlite3``；
- 本包不导入 main / llm_service / database / tools / skills。
"""
