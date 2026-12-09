"""任务级 Checkpoint（TASK-011）。

设计要点：
1. Checkpoint 只保存“执行进度”，**不保存 Grant**，也不保存任何授权结论；
   恢复时必须由调用方提供 ApprovalManager 签发的真实 Grant，并由
   ToolExecutor 重新校验，因此篡改 Checkpoint 无法获得权限；
2. TaskCheckpoint 为不可变快照，更新只能通过 replace 生成新对象；
3. 每个 task_id 有独立 RLock，保证同一任务的状态转换与恢复互斥；
4. 进程内存储，不接数据库，不要求重启后持久化。

状态说明：
- waiting_approval：等待人工审批；
- approved：已批准，但尚未恢复执行（Grant 不在 Checkpoint 中）；
- running：正在执行，禁止再次恢复；
- manual_review：Grant 已消费但执行结果不明确，必须人工核查，禁止自动重放；
- success / partial / failed / denied：任务终态。
"""

import uuid
from dataclasses import dataclass, replace
from datetime import datetime
from threading import Lock, RLock
from typing import Literal

from core.task_models import TaskPlan, TaskStepResult

CheckpointStatus = Literal[
    "waiting_approval",
    "approved",
    "running",
    "manual_review",
    "success",
    "partial",
    "failed",
    "denied",
]

_ALLOWED_CHECKPOINT_STATUSES = {
    "waiting_approval",
    "approved",
    "running",
    "manual_review",
    "success",
    "partial",
    "failed",
    "denied",
}

# 这些状态必须绑定一个审批请求与暂停步骤
_APPROVAL_BOUND_STATUSES = {"waiting_approval", "approved"}


class CheckpointError(Exception):
    """Checkpoint 相关错误的基类。"""


class CheckpointNotFoundError(CheckpointError, LookupError):
    """按 task_id 找不到 Checkpoint。"""


class InvalidCheckpointError(CheckpointError, ValueError):
    """Checkpoint 内容或状态转换不合法。"""


def new_checkpoint_id() -> str:
    """生成 Checkpoint ID，例如 CKP-1A2B3C4D。"""

    return f"CKP-{uuid.uuid4().hex[:8].upper()}"


@dataclass(frozen=True)
class TaskCheckpoint:
    """一个任务的执行进度快照。"""

    checkpoint_id: str
    task_id: str
    plan: TaskPlan
    status: str
    step_results: tuple[TaskStepResult, ...] = ()
    next_step_index: int = 0
    paused_step_id: str = ""
    approval_request_id: str = ""
    created_at: str = ""
    updated_at: str = ""
    error: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.checkpoint_id, str) or not self.checkpoint_id:
            raise InvalidCheckpointError("checkpoint_id 不能为空")

        if not isinstance(self.task_id, str) or not self.task_id:
            raise InvalidCheckpointError("task_id 不能为空")

        if not isinstance(self.plan, TaskPlan):
            raise InvalidCheckpointError("plan 必须是 TaskPlan")

        if self.status not in _ALLOWED_CHECKPOINT_STATUSES:
            raise InvalidCheckpointError(f"非法的 Checkpoint 状态：{self.status}")

        if isinstance(self.step_results, list):
            object.__setattr__(self, "step_results", tuple(self.step_results))

        if not isinstance(self.step_results, tuple) or not all(
            isinstance(item, TaskStepResult) for item in self.step_results
        ):
            raise InvalidCheckpointError("step_results 必须是 TaskStepResult 元组")

        if len(self.step_results) != len(self.plan.steps):
            raise InvalidCheckpointError(
                "step_results 数量必须与计划步骤数量一致"
            )

        if isinstance(self.next_step_index, bool) or not isinstance(
            self.next_step_index, int
        ):
            raise InvalidCheckpointError("next_step_index 必须是整数")

        if not 0 <= self.next_step_index <= len(self.plan.steps):
            raise InvalidCheckpointError(
                f"next_step_index 越界：{self.next_step_index}"
            )

        if not isinstance(self.paused_step_id, str):
            raise InvalidCheckpointError("paused_step_id 必须是字符串")

        if not isinstance(self.approval_request_id, str):
            raise InvalidCheckpointError("approval_request_id 必须是字符串")

        for label, value in (
            ("created_at", self.created_at),
            ("updated_at", self.updated_at),
        ):
            if value:
                try:
                    datetime.fromisoformat(value)
                except (TypeError, ValueError) as exc:
                    raise InvalidCheckpointError(
                        f"{label} 不是合法的 ISO 8601 时间：{value}"
                    ) from exc

        if self.status in _APPROVAL_BOUND_STATUSES:
            if not self.approval_request_id:
                raise InvalidCheckpointError(
                    "等待/已批准状态必须绑定 approval_request_id"
                )

            if self.next_step_index >= len(self.plan.steps):
                raise InvalidCheckpointError(
                    "等待/已批准状态必须指向一个未完成的步骤"
                )

            expected_step = self.plan.steps[self.next_step_index].step_id
            if self.paused_step_id != expected_step:
                raise InvalidCheckpointError(
                    "paused_step_id 与 next_step_index 指向的步骤不一致"
                )

    def evolve(self, **changes: object) -> "TaskCheckpoint":
        """生成更新后的不可变副本。"""

        return replace(self, **changes)


class TaskCheckpointStore:
    """进程内、按 task_id 隔离的 Checkpoint 存储。"""

    def __init__(self) -> None:
        self._checkpoints: dict[str, TaskCheckpoint] = {}
        self._task_locks: dict[str, RLock] = {}
        self._guard = Lock()

    # ------------------------------------------------------------ 锁

    def lock_for(self, task_id: str) -> RLock:
        """取得某个 task_id 的专属可重入锁。"""

        if not isinstance(task_id, str) or not task_id:
            raise InvalidCheckpointError("task_id 必须是非空字符串")

        with self._guard:
            lock = self._task_locks.get(task_id)
            if lock is None:
                lock = RLock()
                self._task_locks[task_id] = lock
            return lock

    # ------------------------------------------------------------ 读写

    def save(self, checkpoint: TaskCheckpoint) -> TaskCheckpoint:
        """保存快照；同一 task_id 后写入覆盖前写入。"""

        if not isinstance(checkpoint, TaskCheckpoint):
            raise InvalidCheckpointError("只能保存 TaskCheckpoint 实例")

        with self._guard:
            self._checkpoints[checkpoint.task_id] = checkpoint

        return checkpoint

    def get(self, task_id: str) -> TaskCheckpoint | None:
        """按 task_id 查询；不存在返回 None。"""

        if not isinstance(task_id, str) or not task_id:
            return None

        with self._guard:
            return self._checkpoints.get(task_id)

    def require(self, task_id: str) -> TaskCheckpoint:
        """按 task_id 查询；不存在抛 CheckpointNotFoundError。"""

        checkpoint = self.get(task_id)
        if checkpoint is None:
            raise CheckpointNotFoundError(f"Checkpoint 不存在：{task_id}")
        return checkpoint

    def list_all(self) -> list[TaskCheckpoint]:
        """返回全部 Checkpoint（按创建时间排序）。"""

        with self._guard:
            items = list(self._checkpoints.values())

        return sorted(items, key=lambda item: item.created_at)

    def list_waiting(self) -> list[TaskCheckpoint]:
        """返回仍等待人工审批的任务。"""

        return [
            checkpoint
            for checkpoint in self.list_all()
            if checkpoint.status == "waiting_approval"
        ]

    def __len__(self) -> int:
        with self._guard:
            return len(self._checkpoints)


__all__ = [
    "CheckpointError",
    "CheckpointNotFoundError",
    "CheckpointStatus",
    "InvalidCheckpointError",
    "TaskCheckpoint",
    "TaskCheckpointStore",
    "new_checkpoint_id",
]
