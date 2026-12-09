# TASK-012-2A 第 6 轮设计修订报告

- 文档版本：round-6
- 日期：2026-11-13
- 状态：设计评审稿
- 适用范围：TASK-012-2A 设计评审
- 实施状态：未编码、未建库、未迁移、未执行测试

> **SUPERSEDED（final-rebuild-2）**：本文件是历史评审记录，不是当前 2A 规范。
> 其中关于 Skill Fingerprint、Sequence、Lease、Attempt 的旧规则可能已被后续轮次取代，
> 不得用于 2A 判定、实现或验收。
> 当前唯一有效规范为五份 `final-rebuild-2` 文档：
> `TASK-012-2A-FINAL-DESIGN.md`、`TASK-012-2A-SCHEMA-MANIFEST.md`、
> `TASK-012-2A-ALGORITHM-SPEC.md`、`TASK-012-2A-TEST-MATRIX.md`、
> `TASK-012-2A-DECISION-LOG.md`。

> 本轮仅修订设计报告。未修改任何 Python 项目文件；未创建、连接或修改数据库；未执行迁移；未读取 `.env`；未调用外部 API；未连接 LCJ；未修改或执行测试；未开始 TASK-012-2A、2B、2C 编码。
>
> 本报告不把未经验证的能力描述为已实现或已验证。

---

## 1. 本轮修复摘要

| 编号 | 问题 | 修订结果 |
|---|---|---|
| 1 | `parse_utc()` 使用普通字面量 `+00:00`，导致 naive datetime | 改用 `datetime.fromisoformat()`，严格校验时区、长度、ASCII 数字、6 位微秒 |
| 2 | `handler_started_at = authorized_at` 错误 | 废弃；D0 从 Transaction C 移出，成为独立事务；写入 Handler 激活时间 |
| 3 | Sequence 当前记录未完整绑定当前 Lease | 当前记录逐项比较 owner、fencing_token、lease_acquired_at、lease_expires_at |
| 4 | Request 替代关系不完整 | 明确 12 个问题；同 Task/Step/Call；唯一替代；循环检测；旧 Grant 不可再用 |
| 5 | Attempt 六种转换只有片段 Trigger | 给出六种转换的完整字段矩阵与完整 Trigger |
| 6 | DDL 零散增补 | 重新输出四张表的完整 DDL、索引、FK、CHECK、INSERT/UPDATE/DELETE Trigger |
| 7 | 时间关系错误 | `authorized_at <= handler_started_at <= completed_at` |
| 8 | 未明确 DB/Python 边界 | 单独列出 SQLite 不能证明的事项 |

---

## 2. 六个问题逐项修订结果

### 2.1 时间解析

已废弃：

```python
datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%f+00:00")
```

原因：`+00:00` 是普通字面量，不是 `%z`，返回 naive datetime。

改为：

```python
datetime.fromisoformat(value)
```

并增加：

- 固定长度 32；
- 只接受 ASCII 数字；
- 必须 6 位微秒；
- 必须带 `+00:00`；
- 必须 aware；
- 必须 `utcoffset() == 0`；
- 拒绝 `Z`、`+08:00`、无时区；
- 拒绝非法日期、月份、小时；
- `format_utc()` 拒绝 naive datetime；
- 往返解析保持相同时间值。

### 2.2 Attempt 生命周期时间

废弃：

```text
handler_started_at = authorized_at
```

新定义：

| 字段 | 含义 |
|---|---|
| `authorized_at` | Transaction C 内生成的授权时间 |
| `handler_started_at` | D0 激活执行许可、Handler 即将被调用时写入的时间 |
| `completed_at` | Handler 结束并得到明确结果的时间 |
| `abandoned_at` | Handler 未启动即被放弃的时间 |

时间关系：

```text
authorized_at <= handler_started_at
handler_started_at <= completed_at
authorized_at <= abandoned_at
```

Transaction C 不再执行 `pending -> running`。
Transaction C 只插入 `pending` Attempt。

D0 独立事务：

```text
BEGIN IMMEDIATE
读取 pending Attempt
校验当前 Lease
校验 Grant/Request 已消费
校验 Sequence
生成 now
now >= authorized_at
now 位于当前 Lease 有效区间
UPDATE pending -> running
  handler_started_at = now
  side_effect_state = unknown
  state_version = state_version + 1
rowcount 必须为 1
COMMIT
```

Handler 只能在 D0 提交后调用。

这样避免把授权时间伪装成 Handler 启动时间。

边界说明：

- `handler_started_at` 是 D0 提交时刻，紧接 Handler 调用之前；
- SQLite 不能证明 Handler 函数第一条指令的真实进入时间；
- 如果 D0 提交后、Handler 调用前进程崩溃，Attempt 为 `running`，恢复必须按“可能已启动”处理，进入 `manual_review`，禁止自动重放。

### 2.3 Sequence 当前 Lease 完整绑定

`validate_sequence_prefix()` 新增当前 Lease 参数：

```python
def validate_sequence_prefix(
    *,
    all_rows: list[SequenceRow],
    expected_prefix: tuple[ExpectedCall, ...],
    target_call_index: int,
    task_id: str,
    step_id: str,
    snapshot_id: str,
    current_lease: LeaseSnapshot,
    authorized_at: str,
) -> None:
    ...
```

当前 Sequence 必须同时满足：

1. `lease_owner == current_lease.owner_id`
2. `fencing_token == current_lease.fencing_token`
3. `lease_acquired_at == current_lease.acquired_at`
4. `lease_expires_at == current_lease.expires_at`
5. `created_at <= authorized_at`
6. `current_lease.acquired_at <= authorized_at < current_lease.expires_at`
7. `Sequence.lease_acquired_at <= created_at < Sequence.lease_expires_at`

历史 Sequence：

- 使用自身不可变租约快照；
- 不要求历史 `fencing_token` 等于当前 `fencing_token`；
- 要求 `fencing_token >= 1`；
- 要求历史 `fencing_token <= current_lease.fencing_token`；
- 要求 `lease_acquired_at <= created_at < lease_expires_at`；
- 如果历史 `fencing_token == current_lease.fencing_token`，要求历史 `lease_owner == current_lease.owner_id`；
- 如果历史 `fencing_token < current_lease.fencing_token`，允许 owner 不同。

前提：

- `LeaseManager` 不允许删除 Lease；
- fencing_token 单调递增；
- 新持有者接管时 fence 必须加 1；
- 当前 `task_leases` 行是唯一当前租约来源。

`all_rows` 输入范围：

```sql
SELECT
    task_id, step_id, call_index, logical_call_id,
    tool_name, args_digest, risk_level, skill_snapshot_id,
    lease_owner, fencing_token, lease_acquired_at,
    lease_expires_at, created_at
FROM tool_call_sequence
WHERE task_id = :task_id
  AND step_id = :step_id
ORDER BY call_index;
```

职责边界：

- SQL 负责按 Task/Step 过滤；
- Python 仍重新校验每条记录的 `task_id`、`step_id`；
- 不会把其他 Task/Step 的正常记录误判为异常；
- Python 不依赖 SQL 过滤结果的可信性。

### 2.4 Request 替代完整回答

| 问题 | 结论 |
|---|---|
| 1. `pending -> superseded` 是否允许 | 允许 |
| 2. `approved -> superseded` 是否允许 | 允许 |
| 3. `superseded_at` 是否只能写入一次 | 是 |
| 4. `superseded_by_request_id` 是否只能写入一次 | 是 |
| 5. `replaces_request_id` 是否不可修改 | 是，绑定字段不可变 |
| 6. 新 Request 是否强制 pending | 是，INSERT Trigger 强制 |
| 7. 新 Request 是否必须使用新 request_id | 是 |
| 8. 旧 Request 是否必须没有 active Grant | 是 |
| 9. 旧 Grant 撤销后是否还能被消费 | 不能；revoked 是终态，只有 active 可 consumed |
| 10. 一个旧 Request 是否只能被替代一次 | 是；`replaces_request_id` 唯一索引 |
| 11. 是否可能形成循环替代 | 应用层递归检查 + Trigger 递归 CTE；见边界说明 |
| 12. 直接 SQL 插入是否可能绕过循环检查 | 若 Trigger 的递归 CTE 在当前 SQLite 版本可用，则不能；否则应用层检查是唯一保证 |

参数、工具或风险等级变化时：

- 必须创建新的 Request；
- 必须重新审批；
- 旧 Grant 必须先 revoked；
- 旧 Request 必须 superseded；
- 新 Request 必须 pending；
- 三者必须在同一事务；
- 任一步失败全部回滚；
- 旧 Grant 永久不可再次用于执行。

数据库层不能证明：

- 替代链的业务合理性；
- 参数变化是否等价于同一个调用意图；
- 递归 CTE 在目标 SQLite 版本中的运行时支持。

这些必须由应用层和测试证明。

### 2.5 Attempt 六种转换

完整矩阵见第 5 节。
完整 Trigger 见第 7 节。

### 2.6 完整 DDL

见第 7 节。

---

## 3. 完整时间解析设计

```python
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

_UTC_TIME_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}"
    r"T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"\.[0-9]{6}\+00:00$",
    re.ASCII,
)


def parse_utc(value: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError("time must be str")

    if len(value) != 32:
        raise ValueError("time must be exactly 32 characters")

    if not _UTC_TIME_RE.fullmatch(value):
        raise ValueError(
            "time must match YYYY-MM-DDTHH:MM:SS.ffffff+00:00"
        )

    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"invalid UTC datetime: {value!r}") from exc

    if parsed.tzinfo is None:
        raise ValueError("naive datetime is forbidden")

    if parsed.utcoffset() != timedelta(0):
        raise ValueError("timezone must be UTC")

    # 统一为 timezone.utc，保证往返稳定。
    return parsed.astimezone(timezone.utc)


def format_utc(value: datetime) -> str:
    if not isinstance(value, datetime):
        raise TypeError("value must be datetime")

    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("naive datetime is forbidden")

    if value.utcoffset() != timedelta(0):
        raise ValueError("timezone must be UTC")

    return value.astimezone(timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.%f+00:00"
    )
```

### 3.1 往返要求

```python
dt = datetime(2026, 1, 1, 0, 0, 0, 123456, tzinfo=timezone.utc)
text = format_utc(dt)

assert len(text) == 32
assert parse_utc(text) == dt
assert format_utc(parse_utc(text)) == text
```

### 3.2 时间测试

| 输入/用例 | 预期 |
|---|---|
| `2026-01-01T00:00:00.123456+00:00` | 合法 |
| `2028-02-29T00:00:00.000000+00:00` | 合法 |
| `2026-02-29T00:00:00.000000+00:00` | 非法，2026 不是闰年 |
| `2026-02-30T00:00:00.000000+00:00` | 非法 |
| `2026-13-01T00:00:00.000000+00:00` | 非法 |
| `2026-01-01T25:00:00.000000+00:00` | 非法 |
| `2026-01-01T00:00:00.000000+08:00` | 非法 |
| `2026-01-01T00:00:00.000000` | 非法，无时区 |
| `2026-01-01T00:00:00.000000Z` | 非法 |
| `2026-01-01T00:00:00.00000+00:00` | 非法，5 位微秒 |
| `2026-01-01T00:00:00.0000000+00:00` | 非法，7 位微秒 |
| 非 ASCII 数字 | 非法 |
| naive datetime 传给 `format_utc()` | 拒绝 |
| `+08:00` datetime 传给 `format_utc()` | 拒绝 |

`2026-02-29` 和 `2028-02-29` 的结果不同，由 `fromisoformat()` 的真实日期解析保证，不是字符串形状判断。

---

## 4. 完整 Sequence 算法

```python
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class LeaseSnapshot:
    task_id: str
    owner_id: str
    fencing_token: int
    acquired_at: str
    expires_at: str


@dataclass(frozen=True)
class ExpectedCall:
    logical_call_id: str
    tool_name: str
    args_digest: str
    risk_level: str


def validate_sequence_prefix(
    *,
    all_rows: list[SequenceRow],
    expected_prefix: tuple[ExpectedCall, ...],
    target_call_index: int,
    task_id: str,
    step_id: str,
    snapshot_id: str,
    current_lease: LeaseSnapshot,
    authorized_at: str,
) -> None:
    # 1. target 合法性
    if (
        isinstance(target_call_index, bool)
        or not isinstance(target_call_index, int)
        or target_call_index < 1
    ):
        raise ToolCallSequenceMismatchError(
            "target_call_index must be a positive int"
        )

    # 2. 当前 Lease 自身
    if current_lease.task_id != task_id:
        raise ToolCallSequenceMismatchError("current lease task mismatch")
    if not current_lease.owner_id:
        raise ToolCallSequenceMismatchError("current lease owner empty")
    if current_lease.fencing_token < 1:
        raise ToolCallSequenceMismatchError("current fencing token invalid")

    authorized_dt = parse_utc(authorized_at)
    current_acquired_dt = parse_utc(current_lease.acquired_at)
    current_expires_dt = parse_utc(current_lease.expires_at)

    if not (current_acquired_dt <= authorized_dt < current_expires_dt):
        raise ToolCallSequenceMismatchError(
            "authorized_at outside current lease"
        )

    # 3. expected 长度
    if len(expected_prefix) < target_call_index:
        raise ToolCallSequenceMismatchError("expected prefix too short")

    # 4. 排序与基础检查
    rows = sorted(all_rows, key=lambda row: row.call_index)

    seen: set[int] = set()

    for row in rows:
        if (
            isinstance(row.call_index, bool)
            or not isinstance(row.call_index, int)
        ):
            raise ToolCallSequenceMismatchError("invalid call_index type")
        if row.call_index < 1:
            raise ToolCallSequenceMismatchError("call_index below 1")
        if row.call_index in seen:
            raise ToolCallSequenceMismatchError("duplicate call_index")
        seen.add(row.call_index)

        if row.task_id != task_id:
            raise ToolCallSequenceMismatchError("foreign task_id")
        if row.step_id != step_id:
            raise ToolCallSequenceMismatchError("foreign step_id")

    # 5. 未来记录
    for row in rows:
        if row.call_index > target_call_index:
            raise ToolCallSequenceMismatchError("future sequence record")

    # 6. 严格连续
    current_exists = target_call_index in seen

    if current_exists:
        expected_indices = list(range(1, target_call_index + 1))
    else:
        expected_indices = list(range(1, target_call_index))

    actual_indices = [row.call_index for row in rows]

    if actual_indices != expected_indices:
        raise ToolCallSequenceMismatchError(
            f"sequence indices mismatch: "
            f"actual={actual_indices}, expected={expected_indices}"
        )

    # 7. 逐条完整校验
    for row in rows:
        expected = expected_prefix[row.call_index - 1]

        if row.logical_call_id != f"pos:{row.call_index}":
            raise ToolCallSequenceMismatchError(
                "logical_call_id format mismatch"
            )
        if row.logical_call_id != expected.logical_call_id:
            raise ToolCallSequenceMismatchError(
                "logical_call_id mismatch"
            )
        if row.tool_name != expected.tool_name:
            raise ToolCallSequenceMismatchError("tool_name mismatch")
        if row.args_digest != expected.args_digest:
            raise ToolCallSequenceMismatchError("args_digest mismatch")
        if row.risk_level != expected.risk_level:
            raise ToolCallSequenceMismatchError("risk_level mismatch")
        if row.skill_snapshot_id != snapshot_id:
            raise ToolCallSequenceMismatchError("snapshot mismatch")

        if not row.lease_owner:
            raise ToolCallSequenceMismatchError(
                "missing historical lease owner"
            )
        if row.fencing_token < 1:
            raise ToolCallSequenceMismatchError(
                "invalid historical fencing token"
            )
        if row.fencing_token > current_lease.fencing_token:
            raise ToolCallSequenceMismatchError(
                "historical fence exceeds current"
            )

        created_dt = parse_utc(row.created_at)
        acquired_dt = parse_utc(row.lease_acquired_at)
        expires_dt = parse_utc(row.lease_expires_at)

        if not (acquired_dt <= created_dt < expires_dt):
            raise ToolCallSequenceMismatchError(
                "historical lease evidence invalid"
            )

        if row.fencing_token == current_lease.fencing_token:
            if row.lease_owner != current_lease.owner_id:
                raise ToolCallSequenceMismatchError(
                    "same-fence historical owner mismatch"
                )

    # 8. 当前记录完整绑定
    if current_exists:
        current = next(
            row for row in rows
            if row.call_index == target_call_index
        )

        if current.lease_owner != current_lease.owner_id:
            raise ToolCallSequenceMismatchError(
                "current lease owner mismatch"
            )
        if current.fencing_token != current_lease.fencing_token:
            raise ToolCallSequenceMismatchError(
                "current fencing token mismatch"
            )
        if current.lease_acquired_at != current_lease.acquired_at:
            raise ToolCallSequenceMismatchError(
                "current lease acquired time mismatch"
            )
        if current.lease_expires_at != current_lease.expires_at:
            raise ToolCallSequenceMismatchError(
                "current lease expires time mismatch"
            )

        current_created_dt = parse_utc(current.created_at)

        if current_created_dt > authorized_dt:
            raise ToolCallSequenceMismatchError(
                "current sequence after authorization"
            )
        if not (current_acquired_dt <= current_created_dt
                < current_expires_dt):
            raise ToolCallSequenceMismatchError(
                "current sequence outside current lease"
            )

    # 9. 当前不存在时最大索引
    if not current_exists and rows:
        if max(row.call_index for row in rows) != target_call_index - 1:
            raise ToolCallSequenceMismatchError("max index mismatch")

    # 10. target=1 且数据库为空
    if target_call_index == 1 and not rows:
        return
```

### 4.1 连续性测试

| 场景 | 结果 |
|---|---|
| target=3，DB 只有 2 | 失败，缺 1 |
| target=3，DB 只有 1 | 失败，缺 2 |
| target=3，DB 有 1、2 | 允许创建 3 |
| target=3，DB 有 1、2、3 | 校验当前记录 |
| target=3，DB 有 1、2、4 | 失败，未来记录 |
| target=3，DB 有 1、2、3、4 | 失败，未来记录 |
| target=1，DB 空 | 允许创建 1 |
| target=1，DB 有 1 | 校验当前记录 |
| DB 有 1、1 | 失败，重复 |
| DB 有 0、1 | 失败，非正索引 |
| DB 有 2、3 | 失败，缺 1 |
| DB 有 1、3 | 失败，缺 2 |

### 4.2 Lease 绑定测试

| 场景 | 结果 |
|---|---|
| 当前记录 owner 不同 | 失败 |
| 当前记录 fence 不同 | 失败 |
| 当前记录 lease_acquired_at 不同 | 失败 |
| 当前记录 lease_expires_at 不同 | 失败 |
| 当前记录 created_at 晚于 authorized_at | 失败 |
| authorized_at 不在当前 Lease 内 | 失败 |
| 历史记录 fence 大于当前 fence | 失败 |
| 历史记录同 fence 但 owner 不同 | 失败 |
| 历史记录 created_at 不在自身租约内 | 失败 |
| 历史记录来自旧 fence、旧 owner | 允许，只要自身租约证据合法 |

---

## 5. 完整 Attempt 状态机

### 5.1 合法转换

```text
pending -> running
pending -> failed
pending -> abandoned
running -> succeeded
running -> failed
running -> unknown
```

其他全部拒绝。

### 5.2 字段矩阵

| 转换 | handler_started_at | completed_at | abandoned_at | result_json | error | unknown_reason | abandoned_reason | side_effect_state |
|---|---|---|---|---|---|---|---|---|
| pending→running | 写入一次，非空，>= authorized_at | NULL | NULL | NULL | NULL | NULL | NULL | unknown |
| pending→failed | NULL | 非空，>= authorized_at | NULL | NULL | 非空 | NULL | NULL | none |
| pending→abandoned | NULL | NULL | 非空，>= authorized_at | NULL | NULL | NULL | 非空 | none |
| running→succeeded | 必须等于旧值 | 非空，>= handler_started_at | NULL | 非空，JSON object | NULL | NULL | NULL | committed |
| running→failed | 必须等于旧值 | 非空，>= handler_started_at | NULL | NULL | 非空 | NULL | NULL | none |
| running→unknown | 必须等于旧值 | 非空，>= handler_started_at | NULL | NULL | NULL | 非空 | NULL | possible 或 unknown |

- 同状态更新拒绝；
- 终态更新拒绝；
- 身份字段更新拒绝；
- `state_version` 必须严格加 1；
- 删除拒绝。

### 5.3 Transaction C 与 D0 的新边界

#### Transaction C

```text
BEGIN IMMEDIATE

authorized_at = format_utc(clock.now())
parse_utc(authorized_at)

1. 校验 Task/Step
2. 校验 Lease owner/fencing/时间
3. 校验 Sequence 完整前缀
4. 校验 Skill Snapshot
5. 校验 Request 状态与绑定
6. 校验 Grant 状态与绑定
7. 校验 Grant: issued_at <= authorized_at < expires_at
8. 校验 Request: decided_at <= authorized_at < expires_at
9. 校验无重复 Attempt
10. Grant active -> consumed
11. Request approved -> consumed
12. 插入 pending Attempt
13. 写审计
14. 更新 Task/Step
15. COMMIT

任何失败：ROLLBACK；Handler 不调用。
```

C 不再执行 `pending -> running`。

#### D0

```text
BEGIN IMMEDIATE

1. 读取 pending Attempt
2. 校验 Attempt 身份与 state_version
3. 校验当前 Lease owner/fencing/有效期
4. 校验 Grant consumed 且 execution_id 一致
5. 校验 Request consumed 且 execution_id 一致
6. 校验 Sequence 当前记录与 Lease
7. now = format_utc(clock.now())
8. parse_utc(now)
9. now >= authorized_at
10. now 位于当前 Lease 有效区间
11. UPDATE pending -> running
      handler_started_at = now
      side_effect_state = unknown
      state_version = state_version + 1
12. rowcount 必须为 1
13. 审计
14. COMMIT

Handler 只能在 D0 提交后调用。
```

#### C 回滚后的 Recovery Transaction

```text
BEGIN IMMEDIATE

1. 重新读取 Task。
2. 重新读取 Lease。
3. 校验 owner / fencing_token / lease_expires_at。
4. 只有当前合法持有者才能更新 Task。
5. 写入 failure_reason 和审计。
6. Task -> manual_review。
7. COMMIT。

若 Lease 失效或 owner/fence 不匹配：
- 不更新 Task；
- 不声称 manual_review 已持久化；
- 由新持有者或人工恢复入口处理。
```

若 Recovery 失败：

- 不谎称 manual_review 已持久化；
- Task 可能停留在 C 之前状态；
- 进入启动恢复扫描或人工审查；
- 禁止自动重放不确定写操作。

---

## 6. 完整 Request 替代设计

### 6.1 状态转换

| 旧状态 | 新状态 | 允许 |
|---|---|---|
| pending | approved | 是 |
| pending | denied | 是 |
| pending | expired | 是 |
| pending | superseded | 是 |
| approved | consumed | 是 |
| approved | expired | 是 |
| approved | superseded | 是 |
| 其他 | 任意 | 否 |

终态：

```text
denied
expired
superseded
consumed
```

终态不可重新打开。

### 6.2 替代规则

- 相同 `task_id`；
- 相同 `step_id`；
- 相同 `logical_call_id`；
- 相同 `call_index`；
- 新 `request_id`；
- 新 Request 必须 `pending`；
- 旧 Request 必须是 `pending` 或 `approved`；
- 旧 Request 不得有 active Grant；
- 当前 call 不得已有 Sequence 记录；
- 一个旧 Request 只能被替代一次；
- 不允许循环替代；
- 旧 Grant 必须先 revoked；
- 旧 Grant revoked 后不可再次 consumed。

### 6.3 应用事务顺序

```text
BEGIN IMMEDIATE

1. 读取旧 Request，校验 pending/approved。
2. 若旧 Request 有 active Grant，执行 revoked。
3. 插入新 Request：
     status = pending
     replaces_request_id = 旧 Request
4. AFTER INSERT Trigger 将旧 Request 置为 superseded。
5. 写审计。
6. COMMIT。

任一步失败全部回滚。
```

### 6.4 数据库层不保证的部分

- 参数变化是否合理；
- 工具变化是否仍属同一调用意图；
- 风险变化是否需要额外审批策略；
- 递归 CTE 在目标 SQLite 版本中的运行时支持；
- 直接 SQL 修改数据且绕过应用事务顺序时，只能依赖 Trigger，不能依赖应用层检查。

---

## 7. 完整 DDL 与 Trigger

以下为设计稿，未在数据库中执行。

### 7.1 `tool_call_sequence`

```sql
CREATE TABLE tool_call_sequence (
    task_id           TEXT NOT NULL,
    step_id           TEXT NOT NULL,
    call_index        INTEGER NOT NULL CHECK (call_index >= 1),
    logical_call_id   TEXT NOT NULL,
    tool_name         TEXT NOT NULL CHECK (length(trim(tool_name)) > 0),
    args_digest       TEXT NOT NULL CHECK (length(args_digest) > 0),
    risk_level        TEXT NOT NULL
                      CHECK (risk_level IN ('write','destructive')),
    skill_snapshot_id TEXT NOT NULL,
    lease_owner       TEXT NOT NULL CHECK (length(trim(lease_owner)) > 0),
    fencing_token     INTEGER NOT NULL CHECK (fencing_token >= 1),
    lease_acquired_at TEXT NOT NULL
                      CHECK (length(lease_acquired_at) = 32),
    lease_expires_at  TEXT NOT NULL
                      CHECK (length(lease_expires_at) = 32),
    created_at        TEXT NOT NULL
                      CHECK (length(created_at) = 32),

    PRIMARY KEY (task_id, step_id, call_index),
    UNIQUE (task_id, step_id, logical_call_id),

    CHECK (logical_call_id = 'pos:' || call_index),
    CHECK (lease_acquired_at < lease_expires_at),
    CHECK (created_at >= lease_acquired_at),
    CHECK (created_at < lease_expires_at),

    FOREIGN KEY (task_id, step_id)
        REFERENCES task_steps(task_id, step_id),
    FOREIGN KEY (skill_snapshot_id)
        REFERENCES task_skill_snapshots(snapshot_id)
);

CREATE INDEX idx_sequence_snapshot
ON tool_call_sequence(skill_snapshot_id);

CREATE TRIGGER trg_sequence_insert_contiguous
BEFORE INSERT ON tool_call_sequence
WHEN NEW.logical_call_id <> ('pos:' || NEW.call_index)
  OR NEW.call_index <> (
      SELECT COALESCE(MAX(s.call_index), 0) + 1
        FROM tool_call_sequence s
       WHERE s.task_id = NEW.task_id
         AND s.step_id = NEW.step_id
  )
  OR EXISTS (
      SELECT 1
        FROM tool_call_sequence s
       WHERE s.task_id = NEW.task_id
         AND s.step_id = NEW.step_id
         AND s.skill_snapshot_id <> NEW.skill_snapshot_id
  )
  OR NOT EXISTS (
      SELECT 1
        FROM task_leases l
       WHERE l.task_id = NEW.task_id
         AND l.owner_id = NEW.lease_owner
         AND l.fencing_token = NEW.fencing_token
         AND l.acquired_at = NEW.lease_acquired_at
         AND l.lease_expires_at = NEW.lease_expires_at
         AND NEW.created_at COLLATE BINARY
             >= l.acquired_at COLLATE BINARY
         AND NEW.created_at COLLATE BINARY
             < l.lease_expires_at COLLATE BINARY
  )
BEGIN
    SELECT RAISE(ABORT, 'invalid sequence insert');
END;

CREATE TRIGGER trg_sequence_no_update
BEFORE UPDATE ON tool_call_sequence
BEGIN
    SELECT RAISE(ABORT, 'sequence append-only');
END;

CREATE TRIGGER trg_sequence_no_delete
BEFORE DELETE ON tool_call_sequence
BEGIN
    SELECT RAISE(ABORT, 'sequence deletion forbidden');
END;
```

数据库层只检查 32 字符长度和 GLOB 之外的字符串比较；真实日期由 Python `parse_utc()` 检查。

`task_skill_snapshots` 是 2A 支持表，包含：

```sql
snapshot_id, task_id, step_id, skill_name,
skill_version, implementation_refs_json,
fingerprint_algorithm, fingerprint, created_at
```

并带 `UNIQUE(snapshot_id)`、FK `(task_id, step_id)`。

### 7.2 `approval_requests`

```sql
CREATE TABLE approval_requests (
    request_id               TEXT PRIMARY KEY,
    task_id                  TEXT NOT NULL,
    step_id                  TEXT NOT NULL,
    logical_call_id          TEXT NOT NULL,
    call_index               INTEGER NOT NULL CHECK (call_index >= 1),
    tool_name                TEXT NOT NULL CHECK (length(trim(tool_name)) > 0),
    args_digest              TEXT NOT NULL CHECK (length(args_digest) > 0),
    risk_level               TEXT NOT NULL
                             CHECK (risk_level IN ('write','destructive')),
    status                   TEXT NOT NULL
                             CHECK (status IN (
                                 'pending','approved','denied',
                                 'expired','superseded','consumed'
                             )),
    created_at               TEXT NOT NULL CHECK (length(created_at) = 32),
    expires_at               TEXT NOT NULL CHECK (length(expires_at) = 32),
    decided_at               TEXT CHECK (decided_at IS NULL OR length(decided_at) = 32),
    approver_id              TEXT NOT NULL DEFAULT '',
    decision_reason          TEXT NOT NULL DEFAULT '',
    consumed_at              TEXT CHECK (consumed_at IS NULL OR length(consumed_at) = 32),
    consumed_by_execution_id TEXT,
    expired_at               TEXT CHECK (expired_at IS NULL OR length(expired_at) = 32),
    superseded_at            TEXT CHECK (superseded_at IS NULL OR length(superseded_at) = 32),
    superseded_by_request_id TEXT NOT NULL DEFAULT '',
    replaces_request_id      TEXT NOT NULL DEFAULT '',
    version                  INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),

    CHECK (logical_call_id = 'pos:' || call_index),
    CHECK (expires_at COLLATE BINARY > created_at COLLATE BINARY),
    CHECK (consumed_by_execution_id IS NULL OR length(trim(consumed_by_execution_id)) > 0),
    CHECK (superseded_by_request_id = ''
           OR length(trim(superseded_by_request_id)) > 0),

    FOREIGN KEY (task_id, step_id)
        REFERENCES task_steps(task_id, step_id)
);

CREATE INDEX idx_request_task_step
ON approval_requests(task_id, step_id, call_index);

CREATE INDEX idx_request_status
ON approval_requests(status);

CREATE UNIQUE INDEX ux_request_replaces
ON approval_requests(replaces_request_id)
WHERE replaces_request_id <> '';

CREATE UNIQUE INDEX ux_request_superseded_by
ON approval_requests(superseded_by_request_id)
WHERE superseded_by_request_id <> '';
```

#### Request INSERT Trigger

```sql
CREATE TRIGGER trg_request_insert_pending_only
BEFORE INSERT ON approval_requests
WHEN NEW.status <> 'pending'
  OR NEW.decided_at IS NOT NULL
  OR NEW.approver_id <> ''
  OR NEW.decision_reason <> ''
  OR NEW.consumed_at IS NOT NULL
  OR NEW.consumed_by_execution_id IS NOT NULL
  OR NEW.expired_at IS NOT NULL
  OR NEW.superseded_at IS NOT NULL
  OR NEW.superseded_by_request_id <> ''
  OR NEW.version <> 1
BEGIN
    SELECT RAISE(ABORT, 'new request must be pending and undecided');
END;

CREATE TRIGGER trg_request_insert_no_active_duplicate
BEFORE INSERT ON approval_requests
WHEN NEW.replaces_request_id = ''
 AND EXISTS (
     SELECT 1
       FROM approval_requests r
      WHERE r.task_id = NEW.task_id
        AND r.step_id = NEW.step_id
        AND r.logical_call_id = NEW.logical_call_id
        AND r.call_index = NEW.call_index
        AND r.status IN ('pending','approved')
 )
BEGIN
    SELECT RAISE(ABORT, 'active request already exists for call');
END;
```

#### Request 替代 Trigger

```sql
CREATE TRIGGER trg_request_replacement_validate
BEFORE INSERT ON approval_requests
WHEN NEW.replaces_request_id <> ''
 AND (
     NEW.replaces_request_id = NEW.request_id
     OR NOT EXISTS (
         SELECT 1
           FROM approval_requests old
          WHERE old.request_id = NEW.replaces_request_id
            AND old.task_id = NEW.task_id
            AND old.step_id = NEW.step_id
            AND old.logical_call_id = NEW.logical_call_id
            AND old.call_index = NEW.call_index
            AND old.status IN ('pending','approved')
     )
     OR EXISTS (
         SELECT 1
           FROM grants g
          WHERE g.request_id = NEW.replaces_request_id
            AND g.status = 'active'
     )
     OR EXISTS (
         SELECT 1
           FROM tool_call_sequence s
          WHERE s.task_id = NEW.task_id
            AND s.step_id = NEW.step_id
            AND s.call_index = NEW.call_index
     )
     OR NEW.created_at COLLATE BINARY <= (
         SELECT old.created_at
           FROM approval_requests old
          WHERE old.request_id = NEW.replaces_request_id
     ) COLLATE BINARY
 )
BEGIN
    SELECT RAISE(ABORT, 'invalid request replacement');
END;

CREATE TRIGGER trg_request_replacement_no_cycle
BEFORE INSERT ON approval_requests
WHEN NEW.replaces_request_id <> ''
BEGIN
    SELECT RAISE(ABORT, 'request replacement cycle')
    WHERE EXISTS (
        WITH RECURSIVE chain(id) AS (
            SELECT NEW.replaces_request_id
            UNION ALL
            SELECT r.replaces_request_id
              FROM approval_requests r
              JOIN chain c ON r.request_id = c.id
             WHERE r.replaces_request_id <> ''
        )
        SELECT 1 FROM chain WHERE id = NEW.request_id
    );
END;

CREATE TRIGGER trg_request_replacement_apply
AFTER INSERT ON approval_requests
WHEN NEW.replaces_request_id <> ''
BEGIN
    UPDATE approval_requests
       SET status = 'superseded',
           superseded_at = NEW.created_at,
           superseded_by_request_id = NEW.request_id,
           version = version + 1
     WHERE request_id = NEW.replaces_request_id
       AND status IN ('pending','approved');
END;
```

边界：

- `WITH RECURSIVE` 在 Trigger 中的支持必须在实施阶段用目标 SQLite 版本验证；
- 若目标版本不支持该写法，应用层递归检查是唯一循环保护；
- 不能声称 Trigger 已完全保护循环。

#### Request UPDATE Trigger

```sql
CREATE TRIGGER trg_request_status_transition
BEFORE UPDATE OF status ON approval_requests
WHEN NOT (
    (OLD.status = 'pending'
     AND NEW.status IN ('approved','denied','expired','superseded'))
    OR
    (OLD.status = 'approved'
     AND NEW.status IN ('consumed','expired','superseded'))
)
BEGIN
    SELECT RAISE(ABORT, 'illegal request status transition');
END;

CREATE TRIGGER trg_request_no_same_status
BEFORE UPDATE ON approval_requests
WHEN NEW.status = OLD.status
BEGIN
    SELECT RAISE(ABORT, 'same-status request update forbidden');
END;

CREATE TRIGGER trg_request_terminal_immutable
BEFORE UPDATE ON approval_requests
WHEN OLD.status IN ('denied','expired','superseded','consumed')
BEGIN
    SELECT RAISE(ABORT, 'terminal request immutable');
END;

CREATE TRIGGER trg_request_version
BEFORE UPDATE ON approval_requests
WHEN NEW.version <> OLD.version + 1
BEGIN
    SELECT RAISE(ABORT, 'request version must increase by 1');
END;

CREATE TRIGGER trg_request_binding_immutable
BEFORE UPDATE ON approval_requests
WHEN
    NEW.request_id IS NOT OLD.request_id
 OR NEW.task_id IS NOT OLD.task_id
 OR NEW.step_id IS NOT OLD.step_id
 OR NEW.logical_call_id IS NOT OLD.logical_call_id
 OR NEW.call_index IS NOT OLD.call_index
 OR NEW.tool_name IS NOT OLD.tool_name
 OR NEW.args_digest IS NOT OLD.args_digest
 OR NEW.risk_level IS NOT OLD.risk_level
 OR NEW.created_at IS NOT OLD.created_at
 OR NEW.expires_at IS NOT OLD.expires_at
 OR NEW.replaces_request_id IS NOT OLD.replaces_request_id
BEGIN
    SELECT RAISE(ABORT, 'request binding immutable');
END;

CREATE TRIGGER trg_request_decision_fields
BEFORE UPDATE ON approval_requests
WHEN
    (
        OLD.status = 'pending'
        AND NEW.status = 'approved'
        AND (
            NEW.decided_at IS NULL
            OR length(trim(NEW.approver_id)) = 0
            OR NEW.decided_at COLLATE BINARY < NEW.created_at COLLATE BINARY
            OR NEW.decided_at COLLATE BINARY >= NEW.expires_at COLLATE BINARY
        )
    )
 OR (
        OLD.status = 'pending'
        AND NEW.status = 'denied'
        AND (
            NEW.decided_at IS NULL
            OR length(trim(NEW.approver_id)) = 0
            OR length(trim(NEW.decision_reason)) = 0
        )
    )
 OR (
        OLD.status = 'pending'
        AND NEW.status IN ('expired','superseded')
        AND (
            NEW.decided_at IS NOT NULL
            OR NEW.approver_id <> ''
            OR NEW.decision_reason <> ''
        )
    )
 OR (
        OLD.status = 'approved'
        AND NEW.status IN ('consumed','expired','superseded')
        AND (
            NEW.decided_at IS NOT OLD.decided_at
            OR NEW.approver_id IS NOT OLD.approver_id
            OR NEW.decision_reason IS NOT OLD.decision_reason
        )
    )
BEGIN
    SELECT RAISE(ABORT, 'request decision fields invalid');
END;
```

#### Request 过期、消费、替代一致性

```sql
CREATE TRIGGER trg_request_expired_consistency
BEFORE UPDATE OF status ON approval_requests
WHEN NEW.status = 'expired'
 AND NOT (
     NEW.expired_at IS NOT NULL
     AND NEW.expired_at COLLATE BINARY
         >= NEW.expires_at COLLATE BINARY
     AND NOT EXISTS (
         SELECT 1 FROM grants g
          WHERE g.request_id = NEW.request_id
            AND g.status = 'active'
     )
 )
BEGIN
    SELECT RAISE(ABORT, 'request expiry invalid');
END;

CREATE TRIGGER trg_request_consumed_consistency
BEFORE UPDATE OF status ON approval_requests
WHEN NEW.status = 'consumed'
 AND NOT (
     NEW.consumed_at IS NOT NULL
     AND NEW.consumed_by_execution_id IS NOT NULL
     AND NEW.decided_at IS NOT NULL
     AND NEW.consumed_at COLLATE BINARY
         >= NEW.decided_at COLLATE BINARY
     AND NEW.consumed_at COLLATE BINARY
         < NEW.expires_at COLLATE BINARY
     AND EXISTS (
         SELECT 1 FROM grants g
          WHERE g.request_id = NEW.request_id
            AND g.status = 'consumed'
            AND g.consumed_at = NEW.consumed_at
            AND g.consumed_by_execution_id = NEW.consumed_by_execution_id
     )
 )
BEGIN
    SELECT RAISE(ABORT, 'request consumption mismatch');
END;

CREATE TRIGGER trg_request_superseded_consistency
BEFORE UPDATE OF status ON approval_requests
WHEN NEW.status = 'superseded'
 AND NOT (
     NEW.superseded_at IS NOT NULL
     AND NEW.superseded_by_request_id <> ''
     AND EXISTS (
         SELECT 1
           FROM approval_requests new
          WHERE new.request_id = NEW.superseded_by_request_id
            AND new.status = 'pending'
            AND new.replaces_request_id = NEW.request_id
            AND new.task_id = NEW.task_id
            AND new.step_id = NEW.step_id
            AND new.logical_call_id = NEW.logical_call_id
            AND new.call_index = NEW.call_index
            AND new.created_at = NEW.superseded_at
     )
     AND NOT EXISTS (
         SELECT 1 FROM grants g
          WHERE g.request_id = NEW.request_id
            AND g.status = 'active'
     )
 )
BEGIN
    SELECT RAISE(ABORT, 'request supersession mismatch');
END;

CREATE TRIGGER trg_request_no_delete
BEFORE DELETE ON approval_requests
BEGIN
    SELECT RAISE(ABORT, 'request deletion forbidden');
END;
```

### 7.3 `grants`

```sql
CREATE TABLE grants (
    grant_id                 TEXT PRIMARY KEY,
    request_id               TEXT NOT NULL UNIQUE,
    task_id                  TEXT NOT NULL,
    step_id                  TEXT NOT NULL,
    logical_call_id          TEXT NOT NULL,
    call_index               INTEGER NOT NULL CHECK (call_index >= 1),
    tool_name                TEXT NOT NULL CHECK (length(trim(tool_name)) > 0),
    args_digest              TEXT NOT NULL CHECK (length(args_digest) > 0),
    risk_level               TEXT NOT NULL
                             CHECK (risk_level IN ('write','destructive')),
    approver_id              TEXT NOT NULL CHECK (length(trim(approver_id)) > 0),
    issued_at                TEXT NOT NULL CHECK (length(issued_at) = 32),
    expires_at               TEXT NOT NULL CHECK (length(expires_at) = 32),
    status                   TEXT NOT NULL
                             CHECK (status IN ('active','consumed','revoked','expired')),
    consumed_at              TEXT CHECK (consumed_at IS NULL OR length(consumed_at) = 32),
    consumed_by_execution_id TEXT,
    revoked_at               TEXT CHECK (revoked_at IS NULL OR length(revoked_at) = 32),
    expired_at               TEXT CHECK (expired_at IS NULL OR length(expired_at) = 32),
    version                  INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),

    CHECK (logical_call_id = 'pos:' || call_index),
    CHECK (expires_at COLLATE BINARY > issued_at COLLATE BINARY),
    CHECK (consumed_by_execution_id IS NULL
           OR length(trim(consumed_by_execution_id)) > 0),

    FOREIGN KEY (request_id) REFERENCES approval_requests(request_id),
    FOREIGN KEY (task_id, step_id)
        REFERENCES task_steps(task_id, step_id)
);

CREATE INDEX idx_grant_status ON grants(status);
CREATE INDEX idx_grant_request ON grants(request_id);
```

#### Grant INSERT Trigger

```sql
CREATE TRIGGER trg_grant_insert_active_only
BEFORE INSERT ON grants
WHEN NEW.status <> 'active'
  OR NEW.consumed_at IS NOT NULL
  OR NEW.consumed_by_execution_id IS NOT NULL
  OR NEW.revoked_at IS NOT NULL
  OR NEW.expired_at IS NOT NULL
  OR NEW.version <> 1
BEGIN
    SELECT RAISE(ABORT, 'new grant must be active');
END;

CREATE TRIGGER trg_grant_insert_binding
BEFORE INSERT ON grants
WHEN NOT EXISTS (
    SELECT 1
      FROM approval_requests r
     WHERE r.request_id = NEW.request_id
       AND r.status = 'approved'
       AND r.task_id = NEW.task_id
       AND r.step_id = NEW.step_id
       AND r.logical_call_id = NEW.logical_call_id
       AND r.call_index = NEW.call_index
       AND r.tool_name = NEW.tool_name
       AND r.args_digest = NEW.args_digest
       AND r.risk_level = NEW.risk_level
       AND r.approver_id = NEW.approver_id
       AND NEW.issued_at COLLATE BINARY
           >= r.decided_at COLLATE BINARY
       AND NEW.issued_at COLLATE BINARY
           < r.expires_at COLLATE BINARY
       AND NEW.expires_at COLLATE BINARY
           <= r.expires_at COLLATE BINARY
)
BEGIN
    SELECT RAISE(ABORT, 'grant binding mismatch');
END;
```

#### Grant UPDATE Trigger

```sql
CREATE TRIGGER trg_grant_status_transition
BEFORE UPDATE OF status ON grants
WHEN NOT (
    OLD.status = 'active'
    AND NEW.status IN ('consumed','revoked','expired')
)
BEGIN
    SELECT RAISE(ABORT, 'illegal grant status transition');
END;

CREATE TRIGGER trg_grant_no_same_status
BEFORE UPDATE ON grants
WHEN NEW.status = OLD.status
BEGIN
    SELECT RAISE(ABORT, 'same-status grant update forbidden');
END;

CREATE TRIGGER trg_grant_terminal_immutable
BEFORE UPDATE ON grants
WHEN OLD.status IN ('consumed','revoked','expired')
BEGIN
    SELECT RAISE(ABORT, 'terminal grant immutable');
END;

CREATE TRIGGER trg_grant_version
BEFORE UPDATE ON grants
WHEN NEW.version <> OLD.version + 1
BEGIN
    SELECT RAISE(ABORT, 'grant version must increase by 1');
END;

CREATE TRIGGER trg_grant_binding_immutable
BEFORE UPDATE ON grants
WHEN
    NEW.grant_id IS NOT OLD.grant_id
 OR NEW.request_id IS NOT OLD.request_id
 OR NEW.task_id IS NOT OLD.task_id
 OR NEW.step_id IS NOT OLD.step_id
 OR NEW.logical_call_id IS NOT OLD.logical_call_id
 OR NEW.call_index IS NOT OLD.call_index
 OR NEW.tool_name IS NOT OLD.tool_name
 OR NEW.args_digest IS NOT OLD.args_digest
 OR NEW.risk_level IS NOT OLD.risk_level
 OR NEW.approver_id IS NOT OLD.approver_id
 OR NEW.issued_at IS NOT OLD.issued_at
 OR NEW.expires_at IS NOT OLD.expires_at
BEGIN
    SELECT RAISE(ABORT, 'grant binding immutable');
END;

CREATE TRIGGER trg_grant_consumed_consistency
BEFORE UPDATE OF status ON grants
WHEN NEW.status = 'consumed'
 AND NOT (
     NEW.consumed_at IS NOT NULL
     AND NEW.consumed_by_execution_id IS NOT NULL
     AND NEW.consumed_at COLLATE BINARY
         >= NEW.issued_at COLLATE BINARY
     AND NEW.consumed_at COLLATE BINARY
         < NEW.expires_at COLLATE BINARY
     AND EXISTS (
         SELECT 1 FROM approval_requests r
          WHERE r.request_id = NEW.request_id
            AND r.status = 'approved'
     )
 )
BEGIN
    SELECT RAISE(ABORT, 'grant consumption invalid');
END;

CREATE TRIGGER trg_grant_revoked_consistency
BEFORE UPDATE OF status ON grants
WHEN NEW.status = 'revoked'
 AND NOT (
     NEW.revoked_at IS NOT NULL
     AND NEW.revoked_at COLLATE BINARY
         >= NEW.issued_at COLLATE BINARY
 )
BEGIN
    SELECT RAISE(ABORT, 'grant revocation invalid');
END;

CREATE TRIGGER trg_grant_expired_consistency
BEFORE UPDATE OF status ON grants
WHEN NEW.status = 'expired'
 AND NOT (
     NEW.expired_at IS NOT NULL
     AND NEW.expired_at COLLATE BINARY
         >= NEW.expires_at COLLATE BINARY
 )
BEGIN
    SELECT RAISE(ABORT, 'grant expiry invalid');
END;

CREATE TRIGGER trg_grant_no_delete
BEFORE DELETE ON grants
BEGIN
    SELECT RAISE(ABORT, 'grant deletion forbidden');
END;
```

### 7.4 `tool_execution_attempts`

```sql
CREATE TABLE tool_execution_attempts (
    attempt_id       TEXT PRIMARY KEY,
    execution_id     TEXT NOT NULL UNIQUE,
    task_id          TEXT NOT NULL,
    step_id          TEXT NOT NULL,
    logical_call_id  TEXT NOT NULL,
    call_index       INTEGER NOT NULL CHECK (call_index >= 1),
    grant_id         TEXT NOT NULL,
    request_id       TEXT NOT NULL,
    tool_name        TEXT NOT NULL CHECK (length(trim(tool_name)) > 0),
    args_digest      TEXT NOT NULL CHECK (length(args_digest) > 0),
    risk_level       TEXT NOT NULL
                     CHECK (risk_level IN ('write','destructive')),
    skill_snapshot_id TEXT NOT NULL,
    authorized_at    TEXT NOT NULL CHECK (length(authorized_at) = 32),
    lease_owner      TEXT NOT NULL CHECK (length(trim(lease_owner)) > 0),
    fencing_token    INTEGER NOT NULL CHECK (fencing_token >= 1),
    attempt_index    INTEGER NOT NULL DEFAULT 1 CHECK (attempt_index = 1),

    execution_status TEXT NOT NULL
                     CHECK (execution_status IN (
                         'pending','running','succeeded',
                         'failed','unknown','abandoned'
                     )),
    side_effect_state TEXT NOT NULL
                     CHECK (side_effect_state IN (
                         'none','unknown','possible','committed'
                     )),

    handler_started_at TEXT CHECK (
        handler_started_at IS NULL OR length(handler_started_at) = 32
    ),
    completed_at TEXT CHECK (
        completed_at IS NULL OR length(completed_at) = 32
    ),
    abandoned_at TEXT CHECK (
        abandoned_at IS NULL OR length(abandoned_at) = 32
    ),
    result_json TEXT,
    error TEXT,
    unknown_reason TEXT,
    abandoned_reason TEXT,
    state_version INTEGER NOT NULL DEFAULT 1 CHECK (state_version >= 1),

    CHECK (logical_call_id = 'pos:' || call_index),
    CHECK (attempt_index = 1),

    CHECK (handler_started_at IS NULL
           OR handler_started_at COLLATE BINARY
              >= authorized_at COLLATE BINARY),

    CHECK (completed_at IS NULL
           OR completed_at COLLATE BINARY
              >= authorized_at COLLATE BINARY),

    CHECK (completed_at IS NULL
           OR handler_started_at IS NULL
           OR completed_at COLLATE BINARY
              >= handler_started_at COLLATE BINARY),

    CHECK (abandoned_at IS NULL
           OR abandoned_at COLLATE BINARY
              >= authorized_at COLLATE BINARY),

    CHECK (result_json IS NULL
           OR (json_valid(result_json)
               AND json_type(result_json) = 'object')),

    CHECK (
        (execution_status = 'pending'
         AND side_effect_state = 'none'
         AND handler_started_at IS NULL
         AND completed_at IS NULL
         AND abandoned_at IS NULL
         AND result_json IS NULL
         AND error IS NULL
         AND unknown_reason IS NULL
         AND abandoned_reason IS NULL)
        OR
        (execution_status = 'running'
         AND side_effect_state = 'unknown'
         AND handler_started_at IS NOT NULL
         AND completed_at IS NULL
         AND abandoned_at IS NULL
         AND result_json IS NULL
         AND error IS NULL
         AND unknown_reason IS NULL
         AND abandoned_reason IS NULL)
        OR
        (execution_status = 'succeeded'
         AND side_effect_state = 'committed'
         AND handler_started_at IS NOT NULL
         AND completed_at IS NOT NULL
         AND abandoned_at IS NULL
         AND result_json IS NOT NULL
         AND error IS NULL
         AND unknown_reason IS NULL
         AND abandoned_reason IS NULL)
        OR
        (execution_status = 'failed'
         AND side_effect_state = 'none'
         AND completed_at IS NOT NULL
         AND abandoned_at IS NULL
         AND result_json IS NULL
         AND length(trim(error)) > 0
         AND unknown_reason IS NULL
         AND abandoned_reason IS NULL)
        OR
        (execution_status = 'unknown'
         AND side_effect_state IN ('possible','unknown')
         AND handler_started_at IS NOT NULL
         AND completed_at IS NOT NULL
         AND abandoned_at IS NULL
         AND result_json IS NULL
         AND error IS NULL
         AND length(trim(unknown_reason)) > 0
         AND abandoned_reason IS NULL)
        OR
        (execution_status = 'abandoned'
         AND side_effect_state = 'none'
         AND handler_started_at IS NULL
         AND completed_at IS NULL
         AND abandoned_at IS NOT NULL
         AND result_json IS NULL
         AND error IS NULL
         AND unknown_reason IS NULL
         AND length(trim(abandoned_reason)) > 0)
    ),

    UNIQUE (task_id, step_id, logical_call_id),

    FOREIGN KEY (task_id, step_id)
        REFERENCES task_steps(task_id, step_id),
    FOREIGN KEY (grant_id) REFERENCES grants(grant_id),
    FOREIGN KEY (request_id) REFERENCES approval_requests(request_id),
    FOREIGN KEY (skill_snapshot_id)
        REFERENCES task_skill_snapshots(snapshot_id)
);

CREATE INDEX idx_attempt_task_step
ON tool_execution_attempts(task_id, step_id, call_index);

CREATE INDEX idx_attempt_status
ON tool_execution_attempts(execution_status);
```

#### Attempt INSERT Trigger

```sql
CREATE TRIGGER trg_attempt_insert_pending_only
BEFORE INSERT ON tool_execution_attempts
WHEN NEW.execution_status <> 'pending'
  OR NEW.side_effect_state <> 'none'
  OR NEW.handler_started_at IS NOT NULL
  OR NEW.completed_at IS NOT NULL
  OR NEW.abandoned_at IS NOT NULL
  OR NEW.result_json IS NOT NULL
  OR NEW.error IS NOT NULL
  OR NEW.unknown_reason IS NOT NULL
  OR NEW.abandoned_reason IS NOT NULL
  OR NEW.state_version <> 1
BEGIN
    SELECT RAISE(ABORT, 'new attempt must be pending');
END;

CREATE TRIGGER trg_attempt_insert_binding
BEFORE INSERT ON tool_execution_attempts
WHEN NOT EXISTS (
    SELECT 1
      FROM grants g
      JOIN approval_requests r ON r.request_id = g.request_id
     WHERE g.grant_id = NEW.grant_id
       AND g.status = 'consumed'
       AND g.consumed_by_execution_id = NEW.execution_id
       AND g.consumed_at = NEW.authorized_at
       AND g.request_id = NEW.request_id
       AND g.task_id = NEW.task_id
       AND g.step_id = NEW.step_id
       AND g.logical_call_id = NEW.logical_call_id
       AND g.call_index = NEW.call_index
       AND g.tool_name = NEW.tool_name
       AND g.args_digest = NEW.args_digest
       AND g.risk_level = NEW.risk_level
       AND r.status = 'consumed'
       AND r.consumed_by_execution_id = NEW.execution_id
       AND r.consumed_at = NEW.authorized_at
       AND r.task_id = NEW.task_id
       AND r.step_id = NEW.step_id
       AND r.logical_call_id = NEW.logical_call_id
       AND r.call_index = NEW.call_index
       AND r.tool_name = NEW.tool_name
       AND r.args_digest = NEW.args_digest
       AND r.risk_level = NEW.risk_level
       AND NEW.authorized_at COLLATE BINARY
           >= g.issued_at COLLATE BINARY
       AND NEW.authorized_at COLLATE BINARY
           < g.expires_at COLLATE BINARY
       AND NEW.authorized_at COLLATE BINARY
           >= r.decided_at COLLATE BINARY
       AND NEW.authorized_at COLLATE BINARY
           < r.expires_at COLLATE BINARY
)
BEGIN
    SELECT RAISE(ABORT, 'attempt authorization binding mismatch');
END;
```

#### Attempt UPDATE Trigger

```sql
CREATE TRIGGER trg_attempt_status_whitelist
BEFORE UPDATE OF execution_status ON tool_execution_attempts
WHEN NOT (
    (OLD.execution_status = 'pending'
     AND NEW.execution_status IN ('running','failed','abandoned'))
    OR
    (OLD.execution_status = 'running'
     AND NEW.execution_status IN ('succeeded','failed','unknown'))
)
BEGIN
    SELECT RAISE(ABORT, 'illegal attempt status transition');
END;

CREATE TRIGGER trg_attempt_no_same_status
BEFORE UPDATE ON tool_execution_attempts
WHEN NEW.execution_status = OLD.execution_status
BEGIN
    SELECT RAISE(ABORT, 'same-status attempt update forbidden');
END;

CREATE TRIGGER trg_attempt_terminal_immutable
BEFORE UPDATE ON tool_execution_attempts
WHEN OLD.execution_status IN (
    'succeeded','failed','unknown','abandoned'
)
BEGIN
    SELECT RAISE(ABORT, 'terminal attempt immutable');
END;

CREATE TRIGGER trg_attempt_identity_immutable
BEFORE UPDATE ON tool_execution_attempts
WHEN
    NEW.attempt_id IS NOT OLD.attempt_id
 OR NEW.execution_id IS NOT OLD.execution_id
 OR NEW.task_id IS NOT OLD.task_id
 OR NEW.step_id IS NOT OLD.step_id
 OR NEW.logical_call_id IS NOT OLD.logical_call_id
 OR NEW.call_index IS NOT OLD.call_index
 OR NEW.grant_id IS NOT OLD.grant_id
 OR NEW.request_id IS NOT OLD.request_id
 OR NEW.tool_name IS NOT OLD.tool_name
 OR NEW.args_digest IS NOT OLD.args_digest
 OR NEW.risk_level IS NOT OLD.risk_level
 OR NEW.skill_snapshot_id IS NOT OLD.skill_snapshot_id
 OR NEW.authorized_at IS NOT OLD.authorized_at
 OR NEW.lease_owner IS NOT OLD.lease_owner
 OR NEW.fencing_token IS NOT OLD.fencing_token
 OR NEW.attempt_index IS NOT OLD.attempt_index
BEGIN
    SELECT RAISE(ABORT, 'attempt identity immutable');
END;

CREATE TRIGGER trg_attempt_state_version
BEFORE UPDATE ON tool_execution_attempts
WHEN NEW.state_version <> OLD.state_version + 1
BEGIN
    SELECT RAISE(ABORT, 'state_version must increase by 1');
END;
```

#### 六种转换专用 Trigger

```sql
CREATE TRIGGER trg_attempt_pending_to_running
BEFORE UPDATE OF execution_status ON tool_execution_attempts
WHEN OLD.execution_status = 'pending'
 AND NEW.execution_status = 'running'
 AND (
     NEW.handler_started_at IS NULL
     OR NEW.handler_started_at COLLATE BINARY
        < NEW.authorized_at COLLATE BINARY
     OR NEW.completed_at IS NOT NULL
     OR NEW.abandoned_at IS NOT NULL
     OR NEW.result_json IS NOT NULL
     OR NEW.error IS NOT NULL
     OR NEW.unknown_reason IS NOT NULL
     OR NEW.abandoned_reason IS NOT NULL
     OR NEW.side_effect_state <> 'unknown'
 )
BEGIN
    SELECT RAISE(ABORT, 'invalid pending->running fields');
END;

CREATE TRIGGER trg_attempt_pending_to_failed
BEFORE UPDATE OF execution_status ON tool_execution_attempts
WHEN OLD.execution_status = 'pending'
 AND NEW.execution_status = 'failed'
 AND (
     OLD.handler_started_at IS NOT NULL
     OR NEW.handler_started_at IS NOT NULL
     OR NEW.completed_at IS NULL
     OR NEW.completed_at COLLATE BINARY
        < NEW.authorized_at COLLATE BINARY
     OR NEW.abandoned_at IS NOT NULL
     OR NEW.result_json IS NOT NULL
     OR length(trim(NEW.error)) = 0
     OR NEW.unknown_reason IS NOT NULL
     OR NEW.abandoned_reason IS NOT NULL
     OR NEW.side_effect_state <> 'none'
 )
BEGIN
    SELECT RAISE(ABORT, 'invalid pending->failed fields');
END;

CREATE TRIGGER trg_attempt_pending_to_abandoned
BEFORE UPDATE OF execution_status ON tool_execution_attempts
WHEN OLD.execution_status = 'pending'
 AND NEW.execution_status = 'abandoned'
 AND (
     OLD.handler_started_at IS NOT NULL
     OR NEW.handler_started_at IS NOT NULL
     OR NEW.completed_at IS NOT NULL
     OR NEW.abandoned_at IS NULL
     OR NEW.abandoned_at COLLATE BINARY
        < NEW.authorized_at COLLATE BINARY
     OR NEW.result_json IS NOT NULL
     OR NEW.error IS NOT NULL
     OR NEW.unknown_reason IS NOT NULL
     OR length(trim(NEW.abandoned_reason)) = 0
     OR NEW.side_effect_state <> 'none'
 )
BEGIN
    SELECT RAISE(ABORT, 'invalid pending->abandoned fields');
END;

CREATE TRIGGER trg_attempt_running_to_succeeded
BEFORE UPDATE OF execution_status ON tool_execution_attempts
WHEN OLD.execution_status = 'running'
 AND NEW.execution_status = 'succeeded'
 AND (
     NEW.handler_started_at IS NOT OLD.handler_started_at
     OR NEW.completed_at IS NULL
     OR NEW.completed_at COLLATE BINARY
        < NEW.handler_started_at COLLATE BINARY
     OR NEW.abandoned_at IS NOT NULL
     OR NEW.result_json IS NULL
     OR NOT json_valid(NEW.result_json)
     OR json_type(NEW.result_json) <> 'object'
     OR NEW.error IS NOT NULL
     OR NEW.unknown_reason IS NOT NULL
     OR NEW.abandoned_reason IS NOT NULL
     OR NEW.side_effect_state <> 'committed'
 )
BEGIN
    SELECT RAISE(ABORT, 'invalid running->succeeded fields');
END;

CREATE TRIGGER trg_attempt_running_to_failed
BEFORE UPDATE OF execution_status ON tool_execution_attempts
WHEN OLD.execution_status = 'running'
 AND NEW.execution_status = 'failed'
 AND (
     NEW.handler_started_at IS NOT OLD.handler_started_at
     OR NEW.completed_at IS NULL
     OR NEW.completed_at COLLATE BINARY
        < NEW.handler_started_at COLLATE BINARY
     OR NEW.abandoned_at IS NOT NULL
     OR NEW.result_json IS NOT NULL
     OR length(trim(NEW.error)) = 0
     OR NEW.unknown_reason IS NOT NULL
     OR NEW.abandoned_reason IS NOT NULL
     OR NEW.side_effect_state <> 'none'
 )
BEGIN
    SELECT RAISE(ABORT, 'invalid running->failed fields');
END;

CREATE TRIGGER trg_attempt_running_to_unknown
BEFORE UPDATE OF execution_status ON tool_execution_attempts
WHEN OLD.execution_status = 'running'
 AND NEW.execution_status = 'unknown'
 AND (
     NEW.handler_started_at IS NOT OLD.handler_started_at
     OR NEW.completed_at IS NULL
     OR NEW.completed_at COLLATE BINARY
        < NEW.handler_started_at COLLATE BINARY
     OR NEW.abandoned_at IS NOT NULL
     OR NEW.result_json IS NOT NULL
     OR NEW.error IS NOT NULL
     OR length(trim(NEW.unknown_reason)) = 0
     OR NEW.abandoned_reason IS NOT NULL
     OR NEW.side_effect_state NOT IN ('possible','unknown')
 )
BEGIN
    SELECT RAISE(ABORT, 'invalid running->unknown fields');
END;

CREATE TRIGGER trg_attempt_no_delete
BEFORE DELETE ON tool_execution_attempts
BEGIN
    SELECT RAISE(ABORT, 'attempt deletion forbidden');
END;
```

#### D0 SQL 设计

```sql
UPDATE tool_execution_attempts
   SET execution_status = 'running',
       handler_started_at = :now,
       side_effect_state = 'unknown',
       state_version = state_version + 1
 WHERE attempt_id = :attempt_id
   AND execution_status = 'pending'
   AND state_version = :expected_version
   AND EXISTS (
       SELECT 1
         FROM task_leases l
        WHERE l.task_id = tool_execution_attempts.task_id
          AND l.owner_id = :lease_owner
          AND l.fencing_token = :fencing_token
          AND :now COLLATE BINARY >= l.acquired_at COLLATE BINARY
          AND :now COLLATE BINARY < l.lease_expires_at COLLATE BINARY
   )
   AND EXISTS (
       SELECT 1
         FROM grants g
        WHERE g.grant_id = tool_execution_attempts.grant_id
          AND g.status = 'consumed'
          AND g.consumed_by_execution_id =
              tool_execution_attempts.execution_id
          AND g.consumed_at = tool_execution_attempts.authorized_at
   )
   AND EXISTS (
       SELECT 1
         FROM approval_requests r
        WHERE r.request_id = tool_execution_attempts.request_id
          AND r.status = 'consumed'
          AND r.consumed_by_execution_id =
              tool_execution_attempts.execution_id
          AND r.consumed_at = tool_execution_attempts.authorized_at
   )
   AND EXISTS (
       SELECT 1
         FROM tool_call_sequence s
        WHERE s.task_id = tool_execution_attempts.task_id
          AND s.step_id = tool_execution_attempts.step_id
          AND s.call_index = tool_execution_attempts.call_index
          AND s.lease_owner = :lease_owner
          AND s.fencing_token = :fencing_token
          AND s.lease_acquired_at = (
              SELECT l.acquired_at FROM task_leases l
               WHERE l.task_id = tool_execution_attempts.task_id
          )
          AND s.lease_expires_at = (
              SELECT l.lease_expires_at FROM task_leases l
               WHERE l.task_id = tool_execution_attempts.task_id
          )
   );
```

要求：

- `rowcount == 1`；
- 否则不调用 Handler；
- D0 失败后 Attempt 保持 pending；
- Grant/Request 已消费但未执行，恢复时进入 `manual_review`；
- 不自动重放。

---

## 8. 完整测试矩阵

| 编号 | 初始状态 | 操作 | 预期 | DB 最终状态 | Handler | manual_review | 自动重放 |
|---|---|---|---|---|---|---|---|
| U-01 | 合法 UTC | `parse_utc` | 成功 | 不变 | 否 | 否 | 否 |
| U-02 | 2026-02-29 | `parse_utc` | 失败 | 不变 | 否 | 是 | 否 |
| U-03 | 2028-02-29 | `parse_utc` | 成功 | 不变 | 否 | 否 | 否 |
| U-04 | 2026-02-30 | `parse_utc` | 失败 | 不变 | 否 | 是 | 否 |
| U-05 | 2026-13-01 | `parse_utc` | 失败 | 不变 | 否 | 是 | 否 |
| U-06 | +08:00 | `parse_utc` | 失败 | 不变 | 否 | 是 | 否 |
| U-07 | 无时区 | `parse_utc` | 失败 | 不变 | 否 | 是 | 否 |
| U-08 | 7 位微秒 | `parse_utc` | 失败 | 不变 | 否 | 是 | 否 |
| U-09 | 合法时间 | 格式化再解析 | 值相同 | 不变 | 否 | 否 | 否 |
| U-10 | naive datetime | `format_utc` | 拒绝 | 不变 | 否 | 否 | 否 |
| S-01 | target=3，DB 2 | validate | 失败缺 1 | 不变 | 否 | 是 | 否 |
| S-02 | target=3，DB 1 | validate | 失败缺 2 | 不变 | 否 | 是 | 否 |
| S-03 | target=3，DB 1、2 | validate | 允许 | 插入 3 | 否 | 否 | 否 |
| S-04 | target=3，DB 1、2、3 | validate | 校验当前 | 不变 | 否 | 否 | 否 |
| S-05 | target=3，DB 1、2、4 | validate | 失败未来 | 不变 | 否 | 是 | 否 |
| S-06 | target=3，DB 1、2、3、4 | validate | 失败未来 | 不变 | 否 | 是 | 否 |
| S-07 | target=1，空 | validate | 允许 | 插入 1 | 否 | 否 | 否 |
| S-08 | 当前 owner 不同 | validate | 失败 | 不变 | 否 | 是 | 否 |
| S-09 | 当前 fence 不同 | validate | 失败 | 不变 | 否 | 是 | 否 |
| S-10 | 当前 acquired_at 不同 | validate | 失败 | 不变 | 否 | 是 | 否 |
| S-11 | 当前 expires_at 不同 | validate | 失败 | 不变 | 否 | 是 | 否 |
| S-12 | 当前 created_at 晚于授权 | validate | 失败 | 不变 | 否 | 是 | 否 |
| S-13 | 授权时间不在当前 Lease | validate | 失败 | 不变 | 否 | 是 | 否 |
| S-14 | 历史 fence 大于当前 | validate | 失败 | 不变 | 否 | 是 | 否 |
| S-15 | 历史同 fence 不同 owner | validate | 失败 | 不变 | 否 | 是 | 否 |
| S-16 | 历史旧 fence 旧 owner | validate | 允许 | 不变 | 否 | 否 | 否 |
| A-01 | pending | pending→running | 成功 | running | 否 | 否 | 否 |
| A-02 | pending | pending→failed | 成功 | failed | 否 | 是 | 否 |
| A-03 | pending | pending→abandoned | 成功 | abandoned | 否 | 是 | 否 |
| A-04 | running | running→succeeded | 成功 | succeeded | 已执行 | 否 | 否 |
| A-05 | running | running→failed | 成功 | failed | 已执行 | 是 | 否 |
| A-06 | running | running→unknown | 成功 | unknown | 已执行 | 是 | 否 |
| A-07 | pending | pending→succeeded | 白名单拒绝 | pending | 否 | 是 | 否 |
| A-08 | pending | pending→unknown | 白名单拒绝 | pending | 否 | 是 | 否 |
| A-09 | running | running→abandoned | 白名单拒绝 | running | 否 | 是 | 否 |
| A-10 | running | running→running | 同状态拒绝 | running | 否 | 是 | 否 |
| A-11 | succeeded | 任意更新 | 终态拒绝 | succeeded | 否 | 是 | 否 |
| A-12 | running | succeeded 改 handler | 专用 Trigger 拒绝 | running | 否 | 是 | 否 |
| A-13 | running | succeeded 改身份 | 身份 Trigger 拒绝 | running | 否 | 是 | 否 |
| A-14 | running | version 不 +1 | 拒绝 | running | 否 | 是 | 否 |
| A-15 | running | version +2 | 拒绝 | running | 否 | 是 | 否 |
| A-16 | pending→running | handler < authorized | 拒绝 | pending | 否 | 是 | 否 |
| A-17 | running→succeeded | completed < handler | 拒绝 | running | 否 | 是 | 否 |
| R-01 | pending 旧 Request | 正常替代 | 成功 | 旧 superseded，新 pending | 否 | 否 | 否 |
| R-02 | approved 旧 Request | 正常替代 | 成功 | 旧 superseded，新 pending | 否 | 否 | 否 |
| R-03 | 参数变化 | 替代 | 成功 | 旧 Grant revoked，新 pending | 否 | 否 | 否 |
| R-04 | 风险变化 | 替代 | 成功 | 旧 Grant revoked，新 pending | 否 | 否 | 否 |
| R-05 | 重复替代 | INSERT | 唯一索引失败 | 不变 | 否 | 是 | 否 |
| R-06 | 循环替代 | INSERT | Trigger/应用拒绝 | 不变 | 否 | 是 | 否 |
| R-07 | 旧 Request 有 active Grant | INSERT | 拒绝 | 不变 | 否 | 是 | 否 |
| R-08 | 当前 call 已有 Sequence | INSERT | 拒绝 | 不变 | 否 | 是 | 否 |
| R-09 | 替代事务中途失败 | 任意步骤 | 全部回滚 | 替代前 | 否 | 是 | 否 |
| C-01 | C 失败 | 插入 pending 前 | 全部回滚 | C 前 | 否 | Recovery 尝试 | 否 |
| C-02 | C 失败且 Lease 失效 | 回滚 | 不更新 Task | C 前 | 否 | 否 | 否 |
| C-03 | C 失败 Recovery 成功 | 回滚 | Task manual_review | manual_review | 否 | 是 | 否 |
| C-04 | C 失败 Recovery 失败 | 回滚 | 不声称已持久化 | 不确定 | 否 | 否 | 否 |
| C-05 | C 提交、D0 前崩溃 | 恢复 | Attempt pending | pending | 否 | 是 | 否 |
| C-06 | D0 提交、Handler 前崩溃 | 恢复 | Attempt running | running | 未证明 | 是 | 否 |
| C-07 | Handler 启动结果未知 | 恢复 | Attempt unknown | unknown | 已执行 | 是 | 否 |
| G-01 | 旧 Grant revoked | 再次 consume | 拒绝 | revoked | 否 | 是 | 否 |
| G-02 | Grant authorized=expires | consume | 拒绝 | active | 否 | 是 | 否 |
| G-03 | Request 未到期 | expired | 拒绝 | approved | 否 | 是 | 否 |
| G-04 | Request decided 晚于 authorized | consume | 拒绝 | approved | 否 | 是 | 否 |
| W-01 | 2A 写工具注册 | register | 拒绝 | 无记录 | 否 | 否 | 否 |
| W-02 | 2A 写工具执行 | execute | 拒绝 | 无记录 | 否 | 是 | 否 |
| W-03 | LCJ 写调用 | 2A | 不调用 | 无记录 | 否 | 是 | 否 |

---

## 9. 静态自审

| 检查项 | 结果 |
|---|---|
| 合法 UTC 时间能正常解析 | PASS（设计） |
| 非法日期会被拒绝 | PASS（Python）；DB-only NOT PROVEN |
| `handler_started_at` 晚于授权时间可以通过 | PASS |
| `handler_started_at` 早于授权时间会被拒绝 | PASS |
| `completed_at` 早于 `handler_started_at` 会被拒绝 | PASS |
| 当前 Sequence 完整绑定 Lease | PASS |
| 历史 Sequence 不错误绑定当前 Lease | PASS |
| Sequence 严格连续 | PASS |
| 六种 Attempt 转换均可正确执行 | PASS（设计） |
| 其他 Attempt 转换全部拒绝 | PASS |
| Attempt 生命周期字段不可篡改 | PASS |
| Request 替代关系完整 | PASS（循环 CTE 运行时支持 NOT PROVEN） |
| 旧 Grant 不可再次消费 | PASS |
| Request 与 Grant 绑定完整 | PASS |
| Attempt 与 Request/Grant 绑定完整 | PASS |
| NULL 无法绕过关键约束 | PASS（设计） |
| 终态不可重新打开 | PASS |
| 不确定副作用禁止重放 | PASS（2C 设计） |
| 2A 写工具硬禁用 | PASS（设计） |

---

## 10. SQLite 与 Python 职责边界

| 约束 | SQLite 能证明 | Python 必须证明 |
|---|---|---|
| 时间字符串形状 | 是 | 是 |
| 真实日期存在 | 否 | 是 |
| 闰年 | 否 | 是 |
| 非 UTC 时区 | GLOB 可拒绝常见格式 | 是 |
| 微秒 6 位 | GLOB 可检查 | 是 |
| `authorized_at <= handler_started_at` | 字符串比较可检查 | 生成时检查 |
| `completed_at >= handler_started_at` | 字符串比较可检查 | 生成时检查 |
| Handler 真正开始执行 | 否 | 否，只能保守处理 |
| 外部副作用是否发生 | 否 | 否，进入 unknown/manual_review |
| 旧 Worker 是否继续执行 | 否 | 否，依赖 fencing/进程控制 |
| 非 fencing 外部 API 安全 | 否 | 否，2A 禁用 |
| Sequence 连续性 | Trigger 可检查插入连续 | Python 完整前缀逐项检查 |
| 历史 Lease 是否真实 | 否，依赖不可变快照 | 插入时校验 |
| Request 替代循环 | 若递归 CTE 可用，可检查 | 必须同时检查 |
| Grant 是否被再次消费 | Trigger 可拒绝 revoked→consumed | 应用层也必须检查 |
| Attempt 身份是否被改 | Trigger 可拒绝 | 应用层不可提供修改接口 |
| `running->failed` 是否真的无副作用 | 否 | 只能由执行器证明；不能证明则 unknown |
| `running->succeeded` 结果是否真实 | 否 | 只能由执行器证明 |

---

## 11. 剩余风险

| 风险 | 说明 |
|---|---|
| SQLite 不能验证真实日期 | 依赖 Python `parse_utc()` |
| 直接 DB 写入可绕过 Python 语义 | 数据库信任边界 |
| Handler 真实启动时间不可证明 | D0 时间为调用前下界；崩溃后按可能已启动处理 |
| 外部副作用不可证明 | 2C unknown/manual_review |
| 非 fencing 下游 | 2A 写工具禁用 |
| 递归 CTE Trigger 支持 | 实施前必须验证；否则应用层检查 |
| 旧 Worker 继续执行 | 仅靠 DB 无法完全阻止 |
| Recovery 失败 | manual_review 可能未持久化 |
| 2B/2C 未实现 | 只有冻结设计 |

---

## 12. TASK-012-2A 编码准入结论

### APPROVED — 仅限 TASK-012-2A

允许 TASK-012-2A 进入编码，范围严格限定为：

```text
只读工具
本地纯计算工具
无外部副作用的分析工具
运行时持久化基础
TaskRepository
Lease
Sequence
Skill Snapshot
写工具硬禁用
```

不允许：

```text
写工具
破坏性工具
LCJ 写接口
非 fencing REST 写操作
TASK-012-2B 实现
TASK-012-2C 实现
```

TASK-012-2B、TASK-012-2C：

- 仍只保留冻结设计；
- 不批准编码；
- 2C 的 Attempt、Transaction C、D0、Recovery Transaction 不得在 2A 中提前实现。

明确不能由 SQLite 单独证明：

- 真实日期、闰年、非法月份；
- Handler 真实进入时间；
- 外部副作用是否发生；
- 旧 Worker 是否仍执行；
- 非 fencing 下游是否安全；
- `running->failed` 是否真的无副作用；
- Request 替代递归 CTE 的运行时支持。

如果评审要求 2B/2C 也同时获得编码准入，则整体结论为 `NOT APPROVED`。本报告只批准 TASK-012-2A，且以只读、无外部副作用为硬边界。

本轮未编码、未连接数据库、未执行迁移、未执行测试、未调用外部 API。等待人工审查。
