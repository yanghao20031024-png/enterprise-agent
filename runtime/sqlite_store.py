"""TASK-012 独立 SQLite 运行时存储。

本模块是整个 runtime 包中**唯一**允许导入 ``sqlite3`` 的模块。

设计约束：
- 不在 import 时打开数据库或执行迁移；
- 每个新连接都设置 foreign_keys / busy_timeout / synchronous；
- WAL 在 initialize() 时设置；
- UnitOfWork 使用独立连接，不把连接暴露给 Skill 或业务层；
- 所有迁移脚本在显式 BEGIN IMMEDIATE / COMMIT 中执行，失败回滚。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from runtime.errors import PersistenceError, TransactionStateError
from runtime.uow import SQLiteUnitOfWork

_TRANSACTION_CONTROL_KEYWORDS = frozenset(
    {"BEGIN", "COMMIT", "END", "ROLLBACK", "SAVEPOINT", "RELEASE"}
)


def _split_complete_statements(script: str) -> list[str]:
    """按 SQLite 自身的语句边界切分脚本。

    使用 ``sqlite3.complete_statement()``，它会跳过字符串、注释和
    CREATE TRIGGER 的 BEGIN/END 主体内部的分号，因此不会把触发器
    内部的分号误认为语句结束。

    这不是完整的 SQL 解析器，只负责可靠的语句边界切分。
    """

    statements: list[str] = []
    buffer: list[str] = []

    for char in script:
        buffer.append(char)
        if char != ";":
            continue
        candidate = "".join(buffer)
        if sqlite3.complete_statement(candidate):
            statements.append(candidate)
            buffer = []

    remainder = "".join(buffer)
    if remainder.strip():
        statements.append(remainder)

    return statements


def _first_sql_keyword(statement: str) -> str:
    """返回语句中第一个未被引号/注释包裹的关键字（大写）。

    跳过空白、-- 行注释、/* */ 块注释、单引号字符串、双引号/
    反引号/方括号标识符。事务控制语句是独立语句，因此只需检查
    每条语句的第一个关键字。
    """

    i = 0
    length = len(statement)

    while i < length:
        char = statement[i]

        if char.isspace():
            i += 1
            continue

        if char == "-" and i + 1 < length and statement[i + 1] == "-":
            newline = statement.find("\n", i + 2)
            if newline == -1:
                return ""
            i = newline + 1
            continue

        if char == "/" and i + 1 < length and statement[i + 1] == "*":
            end = statement.find("*/", i + 2)
            if end == -1:
                return ""
            i = end + 2
            continue

        if char in ("'", '"', "`"):
            quote = char
            i += 1
            while i < length:
                if statement[i] == quote:
                    if i + 1 < length and statement[i + 1] == quote:
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue

        if char == "[":
            end = statement.find("]", i + 1)
            if end == -1:
                return ""
            i = end + 1
            continue

        if char.isalpha() or char == "_":
            start = i
            while i < length and (
                statement[i].isalnum() or statement[i] == "_"
            ):
                i += 1
            return statement[start:i].upper()

        i += 1

    return ""


class SQLiteRuntimeStore:
    """独立的 agent_runtime.db 存储门面。

    ``initialize()`` 只负责创建数据库文件与设置 PRAGMA，不自动执行
    迁移；迁移必须由 ``MigrationRunner`` 显式调用。
    """

    def __init__(
        self,
        db_path: str | Path,
        *,
        busy_timeout_ms: int = 5000,
    ) -> None:
        if isinstance(db_path, bool) or not isinstance(db_path, (str, Path)):
            raise TypeError("db_path 必须是 str 或 Path")

        path_text = str(db_path).strip()
        if not path_text:
            raise ValueError("db_path 不能为空")
        if path_text == ":memory:":
            raise ValueError(
                "RuntimeStore 必须使用文件数据库，不支持 :memory:"
            )

        if (
            isinstance(busy_timeout_ms, bool)
            or not isinstance(busy_timeout_ms, int)
            or busy_timeout_ms <= 0
        ):
            raise ValueError("busy_timeout_ms 必须是正整数")

        self._db_path = Path(path_text)
        self._busy_timeout_ms = busy_timeout_ms
        self._closed = False

    # ------------------------------------------------------------ 基本信息

    @property
    def db_path(self) -> str:
        return str(self._db_path)

    @property
    def closed(self) -> bool:
        return self._closed

    def _ensure_open(self) -> None:
        if self._closed:
            raise PersistenceError("RuntimeStore 已关闭")

    # ------------------------------------------------------------ 连接

    def _new_connection(self) -> sqlite3.Connection:
        """创建一个配置完整的独立连接。

        该方法仅供 UnitOfWork 与迁移执行器内部使用。
        """

        self._ensure_open()

        try:
            connection = sqlite3.connect(
                str(self._db_path),
                timeout=self._busy_timeout_ms / 1000.0,
                isolation_level=None,
            )
        except sqlite3.Error as exc:
            raise PersistenceError(f"打开数据库失败：{exc}") from exc

        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute(
                f"PRAGMA busy_timeout = {self._busy_timeout_ms}"
            )
            connection.execute("PRAGMA synchronous = FULL")
            return connection
        except sqlite3.Error as exc:
            try:
                connection.close()
            except sqlite3.Error:
                pass
            raise PersistenceError(f"配置数据库连接失败：{exc}") from exc

    # ------------------------------------------------------------ 初始化

    def initialize(self) -> None:
        """创建数据库文件并设置 WAL / 连接级 PRAGMA。

        幂等；不会执行迁移。
        """

        self._ensure_open()

        try:
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise PersistenceError(f"创建数据库目录失败：{exc}") from exc

        connection = self._new_connection()
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = FULL")
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute(
                f"PRAGMA busy_timeout = {self._busy_timeout_ms}"
            )
        except sqlite3.Error as exc:
            raise PersistenceError(f"初始化数据库失败：{exc}") from exc
        finally:
            connection.close()

    # ------------------------------------------------------------ 事务

    def unit_of_work(self, *, immediate: bool = True) -> SQLiteUnitOfWork:
        self._ensure_open()
        return SQLiteUnitOfWork(self, immediate=immediate)

    # ------------------------------------------------------------ 迁移支持

    def ensure_no_transaction_control(self, sql: str) -> None:
        """拒绝包含显式事务控制语句的 SQL。

        使用 SQLite 自身的 ``complete_statement()`` 切分语句，再检查
        每条语句的第一个关键字。这样可以正确处理注释、字符串字面量
        和 CREATE TRIGGER 的 BEGIN/END 主体，不会用简单字符串搜索
        造成误判。

        限制：这是语句级词法防护，不是完整 SQL 解析器。SQLite 的事务
        控制必须是独立语句，因此检查第一个关键字足以阻止 BEGIN /
        COMMIT / END / ROLLBACK / SAVEPOINT / RELEASE。
        """

        if not isinstance(sql, str):
            raise TypeError("SQL 必须是字符串")

        for statement in _split_complete_statements(sql):
            keyword = _first_sql_keyword(statement)
            if keyword in _TRANSACTION_CONTROL_KEYWORDS:
                raise TransactionStateError(
                    f"不允许执行事务控制语句：{keyword}"
                )

    def run_script_in_transaction(self, script: str) -> None:
        """在一个显式事务中执行多语句脚本。

        脚本本身不得包含 BEGIN / COMMIT / ROLLBACK；迁移系统会在外层
        添加 ``BEGIN IMMEDIATE`` 与 ``COMMIT``。失败时执行 ROLLBACK。

        如果脚本包含显式事务控制语句，会在打开连接之前抛出
        ``TransactionStateError``，不会执行任何 SQL。
        """

        self._ensure_open()

        if not isinstance(script, str) or not script.strip():
            raise ValueError("script 必须是非空字符串")

        self.ensure_no_transaction_control(script)

        connection = self._new_connection()
        wrapped = (
            "BEGIN IMMEDIATE;\n"
            f"{script.strip()}\n"
            "COMMIT;"
        )

        # 重要：不要在调用 executescript() 之前执行 BEGIN。
        # Python 3.11 的 sqlite3.Connection.executescript() 会在执行脚本前
        # 隐式提交连接上已有的活动事务。事务必须由传入脚本自身的
        # BEGIN IMMEDIATE 开启，COMMIT 也必须位于同一脚本内；这样调用
        # executescript() 的瞬间没有待提交事务，隐式提交不会生效。
        try:
            connection.executescript(wrapped)
        except Exception as exc:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise PersistenceError(f"脚本事务执行失败：{exc}") from exc
        finally:
            connection.close()

    def schema_version(self) -> int:
        """读取 schema_meta 中的 schema_version；不存在时返回 0。"""

        self._ensure_open()

        if not self._db_path.exists():
            return 0

        connection = self._new_connection()
        try:
            table = connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name = 'schema_meta'"
            ).fetchone()
            if table is None:
                return 0

            row = connection.execute(
                "SELECT value FROM schema_meta WHERE key = 'schema_version'"
            ).fetchone()
            if row is None:
                return 0

            try:
                return int(row[0])
            except (TypeError, ValueError) as exc:
                raise PersistenceError(
                    f"schema_version 不是合法整数：{row[0]!r}"
                ) from exc
        except sqlite3.Error as exc:
            raise PersistenceError(f"读取迁移版本失败：{exc}") from exc
        finally:
            connection.close()

    # ------------------------------------------------------------ 关闭

    def close(self) -> None:
        """关闭存储门面。

        本实现不持有长连接，close() 只阻止后续创建新 UnitOfWork；
        幂等。
        """

        self._closed = True


__all__ = ["SQLiteRuntimeStore"]
