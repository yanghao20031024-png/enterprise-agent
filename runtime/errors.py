"""TASK-012 持久化基础层异常。

异常层级刻意区分：
- 数据库/存储错误：PersistenceError；
- 租约冲突：LeaseConflictError；
- 租约丢失：LeaseLostError；
- 迁移错误：MigrationError；
- 版本冲突：StaleCheckpointError；
- UnitOfWork 状态错误：TransactionStateError。
"""


class PersistenceError(Exception):
    """数据库或运行时存储层错误的基类。"""


class LeaseLostError(PersistenceError):
    """租约已失效：owner / fencing_token 不匹配，或租约已过期。"""


class LeaseConflictError(PersistenceError):
    """有效租约已被其他 owner 持有，不能抢占。"""


class MigrationError(PersistenceError):
    """迁移失败、版本不连续或迁移校验和不一致。"""


class StaleCheckpointError(PersistenceError):
    """Task / Checkpoint 版本冲突。"""


class TransactionStateError(PersistenceError):
    """UnitOfWork 状态非法，例如重复提交或提交后继续操作。"""


__all__ = [
    "LeaseConflictError",
    "LeaseLostError",
    "MigrationError",
    "PersistenceError",
    "StaleCheckpointError",
    "TransactionStateError",
]
