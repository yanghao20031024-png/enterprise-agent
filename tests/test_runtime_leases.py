"""TASK-012 第一阶段：LeaseManager / fencing token 测试。

全部使用注入 FakeClock，不依赖真实 sleep。
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import threading

import pytest

from runtime.errors import (
    LeaseConflictError,
    LeaseLostError,
    PersistenceError,
)
from runtime.leases import LeaseManager
from runtime.migrations import MigrationRunner
from runtime.sqlite_store import SQLiteRuntimeStore

NOW = "2026-01-01T00:00:00+00:00"


class FakeClock:
    def __init__(self, now: datetime | None = None) -> None:
        self.now = now or datetime(2026, 1, 1, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now += timedelta(seconds=seconds)


def make_store(tmp_path: Path, name: str = "runtime.db") -> SQLiteRuntimeStore:
    store = SQLiteRuntimeStore(tmp_path / name)
    store.initialize()
    MigrationRunner(store).apply_all()
    return store


def add_task(store: SQLiteRuntimeStore, task_id: str = "T-1") -> None:
    with store.unit_of_work() as uow:
        uow.execute(
            "INSERT INTO tasks("
            "task_id, goal, plan_json, status, created_at, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?)",
            (task_id, "goal", "{}", "running", NOW, NOW),
        )


def test_first_acquire_creates_lease(tmp_path: Path) -> None:
    """1. 第一次获取租约。"""

    store = make_store(tmp_path)
    add_task(store, "T-1")
    clock = FakeClock()
    manager = LeaseManager(store, clock=clock)

    result = manager.acquire("T-1", "owner-a", 30)

    assert result.acquired is True
    assert result.took_over is False
    assert result.reason == "acquired"
    assert result.lease is not None
    assert result.lease.fencing_token == 1
    assert result.lease.owner_id == "owner-a"
    assert result.lease.status == "active"
    assert manager.validate("T-1", "owner-a", 1) is True


def test_same_owner_acquire_reports_already_held(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    add_task(store, "T-1")
    manager = LeaseManager(store, clock=FakeClock())
    manager.acquire("T-1", "owner-a", 30)

    result = manager.acquire("T-1", "owner-a", 30)

    assert result.acquired is False
    assert result.reason == "already_held"
    assert result.lease is not None
    assert result.lease.fencing_token == 1


def test_valid_lease_cannot_be_preempted(tmp_path: Path) -> None:
    """2. 有效租约不能被其他 owner 抢占。"""

    store = make_store(tmp_path)
    add_task(store, "T-1")
    manager = LeaseManager(store, clock=FakeClock())
    manager.acquire("T-1", "owner-a", 30)

    with pytest.raises(LeaseConflictError):
        manager.acquire("T-1", "owner-b", 30)

    assert manager.validate("T-1", "owner-a", 1) is True
    assert manager.validate("T-1", "owner-b", 1) is False


def test_owner_can_renew_and_token_is_unchanged(tmp_path: Path) -> None:
    """3. 原 owner 可以续租。"""

    store = make_store(tmp_path)
    add_task(store, "T-1")
    clock = FakeClock()
    manager = LeaseManager(store, clock=clock)
    manager.acquire("T-1", "owner-a", 30)

    clock.advance(10)
    lease = manager.renew("T-1", "owner-a", 1, 30)

    assert lease.fencing_token == 1
    assert lease.lease_expires_at == clock.now + timedelta(seconds=30)
    assert manager.validate("T-1", "owner-a", 1) is True


def test_renew_requires_matching_owner_and_token(tmp_path: Path) -> None:
    """4. fencing token / owner 不匹配时续租失败。"""

    store = make_store(tmp_path)
    add_task(store, "T-1")
    manager = LeaseManager(store, clock=FakeClock())
    manager.acquire("T-1", "owner-a", 30)

    with pytest.raises(LeaseLostError):
        manager.renew("T-1", "owner-b", 1, 30)

    with pytest.raises(LeaseLostError):
        manager.renew("T-1", "owner-a", 2, 30)


def test_expired_lease_can_be_taken_over(tmp_path: Path) -> None:
    """5/6. 过期后允许接管，fencing_token 递增。"""

    store = make_store(tmp_path)
    add_task(store, "T-1")
    clock = FakeClock()
    manager = LeaseManager(store, clock=clock)
    manager.acquire("T-1", "owner-a", 30)

    clock.advance(31)
    result = manager.acquire("T-1", "owner-b", 30)

    assert result.acquired is True
    assert result.took_over is True
    assert result.previous_owner_id == "owner-a"
    assert result.lease is not None
    assert result.lease.fencing_token == 2


def test_old_owner_cannot_touch_new_lease(tmp_path: Path) -> None:
    """7/8. 旧 owner 不能续租或释放新租约。"""

    store = make_store(tmp_path)
    add_task(store, "T-1")
    clock = FakeClock()
    manager = LeaseManager(store, clock=clock)
    manager.acquire("T-1", "owner-a", 30)
    clock.advance(31)
    manager.acquire("T-1", "owner-b", 30)

    with pytest.raises(LeaseLostError):
        manager.renew("T-1", "owner-a", 1, 30)

    with pytest.raises(LeaseLostError):
        manager.release("T-1", "owner-a", 1)

    # 新 owner 仍然有效
    renewed = manager.renew("T-1", "owner-b", 2, 30)
    assert renewed.fencing_token == 2


def test_expired_lease_cannot_be_renewed(tmp_path: Path) -> None:
    """9. 过期租约不能通过普通 renew 恢复。"""

    store = make_store(tmp_path)
    add_task(store, "T-2")
    clock = FakeClock()
    manager = LeaseManager(store, clock=clock)
    manager.acquire("T-2", "owner-a", 30)
    clock.advance(31)

    with pytest.raises(LeaseLostError):
        manager.renew("T-2", "owner-a", 1, 30)

    result = manager.acquire("T-2", "owner-b", 30)
    assert result.lease is not None
    assert result.lease.fencing_token == 2


def test_release_preserves_fencing_monotonicity(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    add_task(store, "T-3")
    manager = LeaseManager(store, clock=FakeClock())
    manager.acquire("T-3", "owner-a", 30)

    assert manager.release("T-3", "owner-a", 1) is True
    assert manager.validate("T-3", "owner-a", 1) is False

    result = manager.acquire("T-3", "owner-b", 30)
    assert result.lease is not None
    assert result.lease.fencing_token == 2

    with pytest.raises(LeaseLostError):
        manager.renew("T-3", "owner-a", 1, 30)
    with pytest.raises(LeaseLostError):
        manager.release("T-3", "owner-a", 1)


def test_release_missing_lease_returns_false(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    add_task(store, "T-4")
    manager = LeaseManager(store, clock=FakeClock())

    assert manager.release("T-4", "owner-a", 1) is False


def test_ttl_validation(tmp_path: Path) -> None:
    """11. TTL 非法输入被拒绝。"""

    store = make_store(tmp_path)
    add_task(store, "T-1")
    manager = LeaseManager(store, clock=FakeClock())

    for value in (0, -1, True, False, 1.5, "30", None):
        with pytest.raises(ValueError):
            manager.acquire("T-1", "owner-a", value)

    manager.acquire("T-1", "owner-a", 30)
    for value in (0, -1, True, False, 1.5, "30", None):
        with pytest.raises(ValueError):
            manager.renew("T-1", "owner-a", 1, value)


def test_fencing_token_validation(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    add_task(store, "T-1")
    manager = LeaseManager(store, clock=FakeClock())
    manager.acquire("T-1", "owner-a", 30)

    for value in (0, -1, True, 1.5, "1"):
        with pytest.raises(ValueError):
            manager.validate("T-1", "owner-a", value)
        with pytest.raises(ValueError):
            manager.renew("T-1", "owner-a", value, 30)
        with pytest.raises(ValueError):
            manager.release("T-1", "owner-a", value)


def test_two_connections_only_one_holder(tmp_path: Path) -> None:
    """10. 两个独立 SQLite 连接竞争时只有一个有效持有者。"""

    shared = tmp_path / "shared.db"
    store_a = SQLiteRuntimeStore(shared)
    store_a.initialize()
    MigrationRunner(store_a).apply_all()
    add_task(store_a, "T-1")

    store_b = SQLiteRuntimeStore(shared)
    store_b.initialize()

    clock = FakeClock()
    manager_a = LeaseManager(store_a, clock=clock)
    manager_b = LeaseManager(store_b, clock=clock)

    manager_a.acquire("T-1", "owner-a", 30)

    with pytest.raises(LeaseConflictError):
        manager_b.acquire("T-1", "owner-b", 30)

    clock.advance(31)
    result = manager_b.acquire("T-1", "owner-b", 30)
    assert result.lease is not None
    assert result.lease.fencing_token == 2

    with pytest.raises(LeaseLostError):
        manager_a.renew("T-1", "owner-a", 1, 30)


def test_concurrent_acquire_has_exactly_one_winner(tmp_path: Path) -> None:
    """并发竞争：两个线程同时 acquire，只有一个成功。"""

    shared = tmp_path / "race.db"
    store_a = SQLiteRuntimeStore(shared)
    store_a.initialize()
    MigrationRunner(store_a).apply_all()
    add_task(store_a, "T-RACE")

    store_b = SQLiteRuntimeStore(shared)
    store_b.initialize()

    fixed_clock = FakeClock()
    manager_a = LeaseManager(store_a, clock=fixed_clock)
    manager_b = LeaseManager(store_b, clock=fixed_clock)
    barrier = threading.Barrier(2)

    def attempt(manager: LeaseManager, owner: str):
        barrier.wait()
        try:
            return manager.acquire("T-RACE", owner, 30)
        except LeaseConflictError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(attempt, manager_a, "owner-a"),
            pool.submit(attempt, manager_b, "owner-b"),
        ]
        results = [future.result() for future in futures]

    winners = [result for result in results if result is not None]
    assert len(winners) == 1
    assert winners[0].lease is not None
    assert winners[0].lease.fencing_token == 1


def test_acquire_requires_existing_task(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    manager = LeaseManager(store, clock=FakeClock())

    with pytest.raises(PersistenceError):
        manager.acquire("missing-task", "owner-a", 30)


def test_clock_must_be_timezone_aware(tmp_path: Path) -> None:
    store = make_store(tmp_path)
    add_task(store, "T-1")
    manager = LeaseManager(store, clock=lambda: datetime(2026, 1, 1))

    with pytest.raises(ValueError):
        manager.acquire("T-1", "owner-a", 30)
