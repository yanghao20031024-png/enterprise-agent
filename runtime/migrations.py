"""TASK-012 独立迁移系统。

约定：
- 迁移版本从 1 开始且必须连续；
- 迁移 SQL 不得包含 BEGIN / COMMIT / ROLLBACK，事务由执行器添加；
- 每条迁移与 schema_meta 记录在同一事务中提交；
- 已应用迁移通过校验和检测内容漂移；
- import 本模块不会打开数据库或执行迁移。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence

from runtime.errors import MigrationError, PersistenceError
from runtime.models import RuntimeMigration

_MIGRATION_DIR = Path(__file__).resolve().parent / "migrations"
_MIGRATION_FILE = _MIGRATION_DIR / "001_init.sql"
_META_KEY_RE = re.compile(r"^migration_(\d+)_(name|checksum|applied_at)$")

Clock = Callable[[], datetime]


@dataclass(frozen=True)
class MigrationSpec:
    """一条待应用迁移。"""

    version: int
    name: str
    sql: str

    def __post_init__(self) -> None:
        if (
            isinstance(self.version, bool)
            or not isinstance(self.version, int)
            or self.version <= 0
        ):
            raise ValueError("迁移 version 必须是正整数")

        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("迁移 name 必须是非空字符串")

        if not isinstance(self.sql, str) or not self.sql.strip():
            raise ValueError("迁移 sql 必须是非空字符串")


def load_default_migrations() -> tuple[MigrationSpec, ...]:
    """加载项目内置迁移；不触碰数据库。"""

    sql = _MIGRATION_FILE.read_text(encoding="utf-8")
    return (
        MigrationSpec(
            version=1,
            name="initial_runtime_schema",
            sql=sql,
        ),
    )


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_now(value: datetime) -> datetime:
    if not isinstance(value, datetime):
        raise ValueError("clock 必须返回 datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("clock 必须返回带时区的 UTC 时间")
    return value.astimezone(timezone.utc)


def _sql_literal(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


class MigrationRunner:
    """显式、事务性的迁移执行器。"""

    def __init__(
        self,
        store,
        *,
        clock: Clock | None = None,
        migrations: Sequence[MigrationSpec] | None = None,
    ) -> None:
        self._store = store
        self._clock = clock or _utc_now

        specs = (
            tuple(migrations)
            if migrations is not None
            else load_default_migrations()
        )
        if not specs:
            raise ValueError("至少需要一条迁移")

        versions = [spec.version for spec in specs]
        if len(set(versions)) != len(versions):
            raise ValueError("迁移版本不能重复")

        self._migrations = tuple(sorted(specs, key=lambda item: item.version))

    @property
    def migrations(self) -> tuple[MigrationSpec, ...]:
        return self._migrations

    def current_version(self) -> int:
        return self._store.schema_version()

    def list_applied(self) -> list[RuntimeMigration]:
        """查询已应用迁移记录；数据库或 schema_meta 不存在时返回空列表。"""

        db_path = Path(self._store.db_path)
        if not db_path.exists():
            return []

        try:
            with self._store.unit_of_work(immediate=False) as uow:
                table = uow.fetchone(
                    "SELECT name FROM sqlite_master "
                    "WHERE type = 'table' AND name = 'schema_meta'"
                )
                if table is None:
                    return []

                rows = uow.fetchall(
                    "SELECT key, value FROM schema_meta "
                    "WHERE key LIKE 'migration_%'"
                )
        except PersistenceError as exc:
            raise MigrationError(f"读取迁移记录失败：{exc}") from exc

        grouped: dict[int, dict[str, str]] = {}
        for row in rows:
            key = str(row[0])
            value = str(row[1])
            match = _META_KEY_RE.match(key)
            if match is None:
                continue
            version = int(match.group(1))
            field = match.group(2)
            grouped.setdefault(version, {})[field] = value

        applied: list[RuntimeMigration] = []
        for version in sorted(grouped):
            fields = grouped[version]
            name = fields.get("name", "")
            if not name:
                raise MigrationError(
                    f"迁移 {version} 的记录缺少 name 字段"
                )

            applied_raw = fields.get("applied_at")
            applied_at: datetime | None = None
            if applied_raw:
                try:
                    applied_at = datetime.fromisoformat(applied_raw)
                except ValueError as exc:
                    raise MigrationError(
                        f"迁移 {version} 的 applied_at 非法：{applied_raw}"
                    ) from exc
                if applied_at.tzinfo is None:
                    applied_at = applied_at.replace(tzinfo=timezone.utc)

            applied.append(
                RuntimeMigration(
                    version=version,
                    name=name,
                    checksum=fields.get("checksum", ""),
                    applied_at=applied_at,
                )
            )

        return applied

    def apply_all(self) -> list[RuntimeMigration]:
        """按版本顺序应用尚未执行的迁移，返回本次新应用的记录。"""

        current = self.current_version()
        newly_applied: list[RuntimeMigration] = []

        for spec in self._migrations:
            if spec.version <= current:
                self._verify_checksum(spec)
                continue

            if spec.version != current + 1:
                raise MigrationError(
                    f"迁移版本不连续：当前 {current}，下一条 {spec.version}"
                )

            record = self._apply(spec)
            current = spec.version
            newly_applied.append(record)

        return newly_applied

    # ------------------------------------------------------------ 内部

    def _verify_checksum(self, spec: MigrationSpec) -> None:
        records = {record.version: record for record in self.list_applied()}
        applied = records.get(spec.version)
        if applied is None or not applied.checksum:
            return

        current_checksum = self._checksum(spec.sql)
        if current_checksum != applied.checksum:
            raise MigrationError(
                f"迁移 {spec.version} 内容已变化："
                f"已应用 {applied.checksum}，当前 {current_checksum}"
            )

    def _apply(self, spec: MigrationSpec) -> RuntimeMigration:
        checksum = self._checksum(spec.sql)
        applied_at = _normalize_now(self._clock())
        applied_text = applied_at.isoformat()

        meta_values = (
            ("schema_version", str(spec.version)),
            (f"migration_{spec.version}_name", spec.name),
            (f"migration_{spec.version}_checksum", checksum),
            (f"migration_{spec.version}_applied_at", applied_text),
        )
        meta_sql = "\n".join(
            "INSERT OR REPLACE INTO schema_meta(key, value) "
            f"VALUES({_sql_literal(key)}, {_sql_literal(value)});"
            for key, value in meta_values
        )

        body = spec.sql.strip()
        if not body.endswith(";"):
            body += ";"

        script = f"{body}\n{meta_sql}\n"

        try:
            self._store.run_script_in_transaction(script)
        except PersistenceError as exc:
            raise MigrationError(
                f"迁移 {spec.version}（{spec.name}）失败：{exc}"
            ) from exc

        return RuntimeMigration(
            version=spec.version,
            name=spec.name,
            checksum=checksum,
            applied_at=applied_at,
        )

    @staticmethod
    def _checksum(sql: str) -> str:
        return hashlib.sha256(sql.encode("utf-8")).hexdigest()


__all__ = [
    "MigrationRunner",
    "MigrationSpec",
    "load_default_migrations",
]
