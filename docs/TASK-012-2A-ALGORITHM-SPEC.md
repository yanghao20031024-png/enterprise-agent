# TASK-012-2A ALGORITHM SPEC

- 版本：final-rebuild-2
- 最终状态：`NOT READY FOR HUMAN REVIEW`
- 状态：设计稿，未执行
- 目标：CPython 3.11.8 + SQLite 3.43.1
- 规范优先级：低于 `TASK-012-2A-FINAL-DESIGN.md`，与 `TASK-012-2A-SCHEMA-MANIFEST.md` 联合使用

> 本文件只定义算法与判定规则。未修改任何 Python 文件，未创建/连接数据库，未执行迁移、测试或外部调用。
>
> 所有“已验证”“已覆盖”表述均不成立；未实际运行的项目标记 `NOT PROVEN`。

---

## 0. 符号与不变量

### 0.1 标识

| 符号 | 含义 |
|---|---|
| `T` | `task_id` |
| `S` | `step_id` |
| `L` | 当前 `task_leases` 行 |
| `L.owner` | `owner_id` |
| `L.fence` | `fencing_token` |
| `L.acquired` | `acquired_at` |
| `L.expires` | `lease_expires_at` |
| `now` | 本次操作开始时生成的 UTC 时间 |
| `ttl_us` | 租约时长，整数微秒 |
| `snap` | `task_skill_snapshots` 行 |
| `seq` | `tool_call_sequence` 行 |
| `pos:n` | 第 n 个逻辑调用，n 从 1 开始 |

### 0.2 全局不变量

1. 一个 Task 同时最多一个有效 Lease 行。
2. Lease 行只更新，不删除；释放 = 把 `expires` 设为当前时间。
3. Fencing token 在每次新租约（接管/重新获取）时恰好 `OLD + 1`，不得跳号；续期不变。
4. Sequence 行只追加，不更新，不删除。
5. Sequence 的 `call_index` 从 1 开始连续，不允许缺口。
6. Sequence 的 `logical_call_id` 只能是 `pos:<call_index>`。
7. Sequence 只记录 `write` / `destructive`，2A 生产路径不写入。
8. Snapshot 一旦写入不可更新、不可删除。
9. 同一 `(task_id, step_id)` 最多一个 Snapshot。
10. 同一 Step 的所有 Sequence 行必须绑定同一个 Snapshot。
11. 2A 不执行任何 write/destructive Tool，不连接真实 LCJ，不读取 `.env`。
12. 任何不确定状态必须失败关闭，不得“继续尝试”。
13. Task/Step 一旦进入终态，任何业务字段不得再更新；数据库 Trigger 必须拒绝。
14. Task/Step/Lease/Snapshot/Sequence/Audit 不允许删除；历史永久保留。
15. `skill-artifact-v1` 只证明制品内容，不证明运行期无副作用，不是沙箱。

---

## 1. UTC 时间算法

### 1.1 规范格式

```text
YYYY-MM-DDTHH:MM:SS.ffffff+00:00
```

- 固定 32 个字符；
- 年份 4 位，月/日/时/分/秒各 2 位；
- 微秒固定 6 位；
- 时区固定 `+00:00`；
- 仅 ASCII 数字；
- 使用 `COLLATE BINARY` 比较；
- 不接受 `Z`、`+0000`、`+01:00`、无微秒、毫秒、纳秒、空格分隔。

### 1.2 `format_utc`

```python
from datetime import datetime, timedelta, timezone


def format_utc(dt: datetime) -> str:
    if not isinstance(dt, datetime):
        raise ValueError("UTC_TIME_TYPE")
    if dt.tzinfo is None:
        raise ValueError("UTC_TIME_NAIVE")
    if dt.utcoffset() is None:
        raise ValueError("UTC_TIME_NO_OFFSET")

    utc = dt.astimezone(timezone.utc)
    if utc.year < 1 or utc.year > 9999:
        raise ValueError("UTC_TIME_YEAR_RANGE")

    return (
        f"{utc.year:04d}-{utc.month:02d}-{utc.day:02d}"
        f"T{utc.hour:02d}:{utc.minute:02d}:{utc.second:02d}"
        f".{utc.microsecond:06d}+00:00"
    )
```

禁止使用：

```python
dt.isoformat()          # 不保证 +00:00 和 6 位微秒
strftime("%Y")          # Windows 下小于 1000 年的补零不可靠
```

### 1.3 `parse_utc`

```python
import re
from datetime import datetime, timedelta, timezone

_UTC_RE = re.compile(
    r"\A[0-9]{4}-[0-9]{2}-[0-9]{2}"
    r"T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"\.[0-9]{6}\+00:00\Z",
    re.ASCII,
)

_UTC_GLOB = (
    "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"
    "T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]"
    ".[0-9][0-9][0-9][0-9][0-9][0-9]+00:00"
)


def parse_utc(value: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError("UTC_TIME_TYPE")
    if len(value) != 32:
        raise ValueError("UTC_TIME_LENGTH")
    if not _UTC_RE.fullmatch(value):
        raise ValueError("UTC_TIME_SHAPE")

    try:
        dt = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("UTC_TIME_CALENDAR") from exc

    if dt.tzinfo is None:
        raise ValueError("UTC_TIME_NAIVE")
    if dt.utcoffset() != timedelta(0):
        raise ValueError("UTC_TIME_OFFSET")

    # 必须重新格式化完全一致，拒绝非规范但可解析的输入。
    if format_utc(dt) != value:
        raise ValueError("UTC_TIME_NON_CANONICAL")

    return dt
```

说明：

- `datetime.fromisoformat()` 负责真实日历校验（2 月 30 日、闰年、24 时、60 秒等）；
- 正则负责形状；
- `format_utc(dt) == value` 负责规范形式；
- `parse_utc()` 不得用于 SQLite 已存的未知文本而不捕获异常；
- SQLite 的 `datetime()` 会做归一化，禁止用 SQLite 时间函数做业务校验。

### 1.4 `now_utc`

```python
def now_utc() -> str:
    return format_utc(datetime.now(timezone.utc))
```

要求：

- 每次操作只调用一次；
- 同一次事务内不得多次取 `now`；
- 不允许把本地时间写入数据库；
- 不允许把 `datetime.now().isoformat()` 直接写入 2A 表。

### 1.5 时间比较

```python
def add_us(dt: datetime, ttl_us: int) -> datetime:
    if not isinstance(ttl_us, int) or isinstance(ttl_us, bool):
        raise ValueError("LEASE_TTL_TYPE")
    if ttl_us <= 0:
        raise ValueError("LEASE_TTL_RANGE")
    if ttl_us > 86_400_000_000:
        raise ValueError("LEASE_TTL_RANGE")
    try:
        return dt + timedelta(microseconds=ttl_us)
    except OverflowError as exc:
        raise ValueError("LEASE_TTL_OVERFLOW") from exc
```

比较规则：

```text
now <  L.expires      租约有效
now >= L.expires      租约过期
now >= L.acquired     时钟不得倒退到租约开始之前
now >= L.acquired 且 now < L.expires 才允许读取/写入
```

时间精度为微秒；不做四舍五入，不截断到秒。

### 1.6 边界测试向量

| 输入 | 结果 |
|---|---|
| `2026-01-01T00:00:00.000000+00:00` | 合法 |
| `0001-01-01T00:00:00.000000+00:00` | 合法 |
| `9999-12-31T23:59:59.999999+00:00` | 合法 |
| `2024-02-29T00:00:00.000000+00:00` | 合法 |
| `2023-02-29T00:00:00.000000+00:00` | 非法 |
| `2026-02-30T00:00:00.000000+00:00` | 非法 |
| `2026-01-01T24:00:00.000000+00:00` | 非法 |
| `2026-01-01T23:59:60.000000+00:00` | 非法 |
| `2026-01-01T00:00:00+00:00` | 非法（长度 25） |
| `2026-01-01T00:00:00.00000+00:00` | 非法（5 位微秒） |
| `2026-01-01T00:00:00.0000000+00:00` | 非法（7 位微秒） |
| `2026-01-01T00:00:00.000000Z` | 非法 |
| `2026-01-01T00:00:00.000000+0000` | 非法 |
| `2026-01-01T00:00:00.000000+01:00` | 非法 |
| `２０２６-01-01T00:00:00.000000+00:00` | 非法（非 ASCII） |
| `None` | 非法 |
| `2026-1-01T00:00:00.000000+00:00` | 非法 |

`format_utc(datetime(2026, 1, 1, 0, 0, 0, 0, timezone.utc))`：

```text
2026-01-01T00:00:00.000000+00:00
```

### 1.7 SQLite 形状检查

SQLite 只用：

```sql
length(col) = 32
AND col GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
```

不得用 SQLite 判断：

- 闰年；
- 月份天数；
- 时区偏移；
- 非规范但可解析的字符串。

`2026-02-30T00:00:00.000000+00:00` 在 SQLite GLOB 中通过，但 `parse_utc()` 必须拒绝。这是已知边界，SQLite 不能单独证明时间合法。

---

## 2. Canonical JSON 与摘要

### 2.1 `canonical_json`

```python
import json


def _reject_float(value) -> None:
    if isinstance(value, float):
        raise ValueError("CANONICAL_JSON_FLOAT")
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str):
                raise ValueError("CANONICAL_JSON_KEY")
            _reject_float(v)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_float(item)


def canonical_json(value) -> str:
    _reject_float(value)
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
```

前缀要求：

- `dict` 的 key 必须是 `str`；
- 不允许 `float`（避免 `-0.0`、NaN、精度差异）；
- 不允许 `Decimal`、`set`、`bytes` 直接进入通用 JSON；
- 需要字节时使用小写十六进制字符串；
- 输出编码为 UTF-8；
- `_reject_float` 必须递归执行，不能只检查顶层。

### 2.2 `sha256_text`

```python
import hashlib


def sha256_text(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()
```

### 2.3 摘要格式

```python
import re

_SHA256_TEXT_RE = re.compile(r"\Asha256:[0-9a-f]{64}\Z", re.ASCII)


def is_sha256_text(value: str) -> bool:
    return isinstance(value, str) and _SHA256_TEXT_RE.fullmatch(value) is not None
```

SQLite 精确检查：

```sql
length(value) = 71
AND substr(value, 1, 7) = 'sha256:'
AND substr(value, 8) NOT GLOB '*[^0-9a-f]*'
```

禁止：

```sql
value GLOB 'sha256:[0-9a-f]*'
```

原因：`*` 可以匹配任意字符，`sha256:zzzz`、`sha256:aaaa!` 都可能通过。

### 2.4 `args_digest`

2A 的 `args_digest` 只用于设计/synthetic 测试；2A 不产生生产 write/destructive 调用。

允许的 args 类型：

- `None`
- `bool`
- `int`
- `str`
- `list`
- `dict`（key 必须 `str`）

不接受：

- `float`
- `bytes`
- `set`
- 自定义对象
- 循环引用

算法：

```python
def args_digest(args: dict) -> str:
    if not isinstance(args, dict):
        raise ValueError("ARGS_TYPE")
    return sha256_text(canonical_json(args))
```

要求：

- `args` 必须是实际传给 ToolExecutor 的 args；
- 只对 args 做摘要，不包含 tool_name；
- tool_name 在 Sequence 中单独绑定；
- 同一 args 的 key 顺序不影响摘要；
- `None` 与缺失 key 不同；
- 空 dict 的摘要是合法的。

---

## 3. Lease / Fencing 算法

### 3.1 数据读取

```sql
SELECT task_id, owner_id, fencing_token, acquired_at, lease_expires_at
  FROM task_leases
 WHERE task_id = ?;
```

```sql
SELECT task_id, status, version
  FROM tasks
 WHERE task_id = ?;
```

### 3.2 获取租约 `acquire_lease`

输入：

- `task_id`
- `owner_id`
- `now`（已格式化 UTC）
- `ttl_us`

前置：

- `owner_id` 非空，长度 1..128，只允许 `[A-Za-z0-9._:-]`；
- `ttl_us` 1..86_400_000_000；
- Task 存在；
- Task 状态属于 `pending` / `running`；
- `now` 可解析。

伪代码：

```text
BEGIN IMMEDIATE
try:
    task = SELECT task_id, status FROM tasks WHERE task_id=?
    if task is None:
        fail TASK_NOT_FOUND

    if task.status not in ("pending", "running"):
        fail TASK_NOT_LEASABLE

    lease = SELECT ... FROM task_leases WHERE task_id=?
    now_dt = parse_utc(now)
    expires = format_utc(add_us(now_dt, ttl_us))

    if lease is None:
        INSERT INTO task_leases(
            task_id, owner_id, fencing_token,
            acquired_at, lease_expires_at
        ) VALUES (?, ?, 1, ?, ?)
        if rowcount != 1:
            fail LEASE_INSERT_FAILED

    else:
        old_expires = parse_utc(lease.lease_expires_at)
        old_acquired = parse_utc(lease.acquired_at)

        if now_dt < old_acquired:
            fail LEASE_CLOCK_BACKWARDS

        if now_dt < old_expires:
            if lease.owner_id != owner_id:
                fail LEASE_HELD

            # 同一持有者续期：fence 不变，acquired 不变
            UPDATE task_leases
               SET lease_expires_at = ?
             WHERE task_id = ?
               AND owner_id = ?
               AND fencing_token = ?
               AND acquired_at = ?
               AND lease_expires_at = ?
               AND ? < lease_expires_at
            if rowcount != 1:
                fail LEASE_RENEW_RACE

        else:
            # 已过期：接管，fence 严格增加，acquired = now
            UPDATE task_leases
               SET owner_id = ?,
                   fencing_token = fencing_token + 1,
                   acquired_at = ?,
                   lease_expires_at = ?
             WHERE task_id = ?
               AND owner_id = ?
               AND fencing_token = ?
               AND acquired_at = ?
               AND lease_expires_at = ?
            if rowcount != 1:
                fail LEASE_TAKEOVER_RACE

    COMMIT
    return Lease(owner_id, fence, now, expires)

except:
    ROLLBACK
    raise
```

注意：

- 同一 owner 在租约过期后重新获取，也必须 fence 恰好 +1；不能只续期；
- 不同 owner 不能在未过期时获取；
- `BEGIN IMMEDIATE` 是必须的，不能先读后写；
- 条件 UPDATE 的 `rowcount` 必须为 1；
- 不允许 `UPDATE ... WHERE task_id=?` 后不检查 rowcount；
- 不允许删除旧 Lease 行。

数据库级强制（`trg_task_leases_update_monotonic`，见 SCHEMA-MANIFEST）：

- 续期分支：`owner_id`、`acquired_at`、`fencing_token` 全部不变；
  新 `lease_expires_at` 必须严格大于旧值，且严格大于 `julianday('now')`；
- 新租约/接管分支：新 `fencing_token` 必须恰好等于 `OLD.fencing_token + 1`；
  新 `acquired_at` 不得早于 `OLD.lease_expires_at`；
  新 `lease_expires_at` 必须严格大于新 `acquired_at`，且严格大于 `julianday('now')`；
- 两个分支都要求 `owner_id` 非空；
- 两个时间字段必须是固定 32 字符 UTC 形状；
- `date(field)` 必须等于字段前 10 字符，拒绝非法日历日期；
- `task_id` 不允许变更；
- 任何不满足 -> `RAISE(ABORT)`，不得只依赖 Python。

对应错误码：

```text
LEASE_FENCE_NOT_EXACT
LEASE_EXPIRY_NOT_EXTENDED
LEASE_ACQUIRED_BEFORE_OLD_EXPIRY
LEASE_ACQUIRED_AFTER_NOW
LEASE_EXPIRY_NOT_FUTURE
LEASE_TIME_FORMAT
LEASE_TIME_NOT_UTC
LEASE_TIME_CALENDAR
LEASE_TIME_INTERVAL
LEASE_OWNER_EMPTY
```

### 3.3 续期 `renew_lease`

```text
BEGIN IMMEDIATE
lease = SELECT ...
if lease is None: fail LEASE_NOT_FOUND
if lease.owner != owner_id: fail LEASE_OWNER_MISMATCH
if lease.fence != expected_fence: fail LEASE_FENCE_MISMATCH
if parse_utc(now) < parse_utc(lease.acquired): fail LEASE_CLOCK_BACKWARDS
if parse_utc(now) >= parse_utc(lease.expires): fail LEASE_EXPIRED

new_expires = format_utc(add_us(parse_utc(now), ttl_us))
UPDATE task_leases
   SET lease_expires_at = ?
 WHERE task_id = ?
   AND owner_id = ?
   AND fencing_token = ?
   AND acquired_at = ?
   AND lease_expires_at = ?
   AND ? < lease_expires_at
if rowcount != 1: fail LEASE_RENEW_RACE
COMMIT
```

- 续期不能修改 `acquired_at`；
- 续期不能修改 `fencing_token`；
- 续期后 `expires` 必须仍大于 `acquired`；
- 租约已过期时不允许续期，只能重新获取/接管。

### 3.4 释放 `release_lease`

```text
BEGIN IMMEDIATE
lease = SELECT ...
if lease missing: fail LEASE_NOT_FOUND
if owner/fence mismatch: fail
if now >= lease.expires: fail LEASE_EXPIRED
if now < lease.acquired: fail LEASE_CLOCK_BACKWARDS
if now == lease.acquired: fail LEASE_TIME_INTERVAL

release_at = now
UPDATE task_leases
   SET lease_expires_at = ?
 WHERE task_id = ?
   AND owner_id = ?
   AND fencing_token = ?
   AND acquired_at = ?
   AND lease_expires_at = ?
if rowcount != 1: fail LEASE_RELEASE_RACE
COMMIT
```

- 释放不删除行；
- 释放不改变 fence；
- 释放不改变 `acquired_at`；
- 释放后 `now >= expires`，其他 owner 可以接管；
- `release_at` 必须严格大于 `acquired_at`，否则数据库 Trigger 会拒绝；
- `now == acquired_at` 时不允许释放（`LEASE_TIME_INTERVAL`），避免零时长租约；
- 释放是唯一允许同一 owner 缩短 `lease_expires_at` 的路径；
- 释放要求 `release_at < OLD.lease_expires_at`，且 `release_at <= now`；由于 `release_at = now`，即 `now < OLD.lease_expires_at`；
- 若 `release_at > now`，Trigger 会按“续期”处理并要求严格延长，因此释放不会误通过；
- 已过期租约不能“释放”，只能由新 owner 以 fence + 1 接管。

### 3.5 校验 `validate_lease`

```text
BEGIN DEFERRED
lease = SELECT ...
task = SELECT ...
if task missing: fail TASK_NOT_FOUND
if lease missing: fail LEASE_NOT_FOUND
if lease.owner != expected.owner: fail LEASE_OWNER_MISMATCH
if lease.fence != expected.fence: fail LEASE_FENCE_MISMATCH
if lease.acquired != expected.acquired: fail LEASE_ACQUIRED_MISMATCH
if lease.expires != expected.expires: fail LEASE_EXPIRES_MISMATCH
if parse_utc(now) < parse_utc(lease.acquired): fail LEASE_CLOCK_BACKWARDS
if parse_utc(now) >= parse_utc(lease.expires): fail LEASE_EXPIRED
COMMIT
```

任何写事务必须在 `BEGIN IMMEDIATE` 内重复这一步；不能依赖进入事务前的校验结果。

### 3.6 Fencing 规则

1. `fencing_token` 只在新建租约（首次插入/接管）时增加；
2. 同一租约续期不增加；
3. 释放不增加；
4. 旧 fence 的写入必须失败；应用层通过条件 `UPDATE ... WHERE owner_id=? AND fencing_token=?` 使 `rowcount=0`；数据库 Trigger 拒绝任何改变 owner/fence 的陈旧写入；
5. **数据库无法识别“纯续期形状”写入的调用者身份**：若攻击者只延长 `lease_expires_at` 且保持 owner/acquired/fence 不变，Trigger 会将其视为合法续期。这不是 Trigger 缺陷，而是“拥有直接写库权限”已超出应用信任边界；2A 不得声称数据库能拒绝此类写入；
6. Sequence 行必须绑定写入时的 `owner/fence/acquired/expires`；
7. 历史 Sequence 行不回写当前 lease；
8. 当前 Sequence 行必须绑定当前 lease；
9. 租约过期后，旧持有者不得继续写入；
10. 租约丢失后，已发生的外部副作用不得自动重放；
11. 2A 无外部副作用，但算法仍按此规则。

### 3.7 微秒边界

| 场景 | 判定 |
|---|---|
| `now == acquired` | 有效 |
| `now == expires` | 已过期 |
| `now == expires - 1us` | 有效 |
| `now == acquired - 1us` | 时钟倒退，失败 |
| 续期后 `expires == acquired` | 非法，Trigger 拒绝 |
| 释放时 `now == acquired` | 失败：`LEASE_TIME_INTERVAL`（不得伪造 `acquired + 1us`） |
| 释放时 `now < acquired` | 失败：`LEASE_CLOCK_BACKWARDS` |

---

## 4. Sequence 算法

### 4.1 输入

```python
@dataclass(frozen=True)
class ExpectedCall:
    index: int                  # 1..N
    tool_name: str
    args_digest: str            # sha256:<64 hex>
    risk_level: str             # write | destructive
```

```python
@dataclass(frozen=True)
class LeaseSnapshot:
    owner_id: str
    fencing_token: int
    acquired_at: str
    lease_expires_at: str
```

### 4.2 目标列表校验

```python
def validate_expected_calls(calls: list[ExpectedCall]) -> None:
    if len(calls) > 1000:
        raise ValueError("SEQUENCE_TOO_LONG")

    for i, call in enumerate(calls, start=1):
        if call.index != i:
            raise ValueError("SEQUENCE_INDEX_GAP")
        if call.risk_level not in ("write", "destructive"):
            raise ValueError("SEQUENCE_RISK_NOT_BOUND")
        if not is_sha256_text(call.args_digest):
            raise ValueError("SEQUENCE_ARGS_DIGEST_FORMAT")
        if not call.tool_name or not call.tool_name.strip():
            raise ValueError("SEQUENCE_TOOL_NAME")
        if f"pos:{i}" != f"pos:{call.index}":
            raise ValueError("SEQUENCE_LOGICAL_ID")
```

2A 不得把 `read` 调用放进 `calls`。

### 4.3 读取现有行

```sql
SELECT task_id, step_id, call_index, logical_call_id,
       tool_name, args_digest, risk_level, skill_snapshot_id,
       lease_owner, fencing_token,
       lease_acquired_at, lease_expires_at, created_at, authorized_at
  FROM tool_call_sequence
 WHERE task_id = ?
   AND step_id = ?
 ORDER BY call_index ASC;
```

### 4.4 单行校验

```python
def validate_sequence_row(
    row,
    expected: ExpectedCall,
    snapshot_id: str,
    task_id: str,
    step_id: str,
) -> None:
    if row.task_id != task_id or row.step_id != step_id:
        raise ValueError("SEQUENCE_BINDING")
    if row.call_index != expected.index:
        raise ValueError("SEQUENCE_CONTINUITY")
    if row.logical_call_id != f"pos:{row.call_index}":
        raise ValueError("SEQUENCE_LOGICAL_ID")
    if row.logical_call_id != f"pos:{expected.index}":
        raise ValueError("SEQUENCE_LOGICAL_ID")

    if row.tool_name != expected.tool_name:
        raise ValueError("SEQUENCE_TOOL_MISMATCH")
    if row.args_digest != expected.args_digest:
        raise ValueError("SEQUENCE_ARGS_MISMATCH")
    if row.risk_level != expected.risk_level:
        raise ValueError("SEQUENCE_RISK_MISMATCH")
    if row.risk_level not in ("write", "destructive"):
        raise ValueError("SEQUENCE_RISK_NOT_BOUND")

    if row.skill_snapshot_id != snapshot_id:
        raise ValueError("SEQUENCE_SNAPSHOT_MISMATCH")

    if not is_sha256_text(row.args_digest):
        raise ValueError("SEQUENCE_ARGS_DIGEST_FORMAT")
    if not row.lease_owner or not row.lease_owner.strip():
        raise ValueError("SEQUENCE_LEASE_OWNER")
    if not isinstance(row.fencing_token, int) or row.fencing_token < 1:
        raise ValueError("SEQUENCE_FENCE")

    acquired = parse_utc(row.lease_acquired_at)
    expires = parse_utc(row.lease_expires_at)
    created = parse_utc(row.created_at)
    authorized = parse_utc(row.authorized_at)

    if not acquired < expires:
        raise ValueError("SEQUENCE_LEASE_INTERVAL")
    if not (acquired <= created < expires):
        raise ValueError("SEQUENCE_CREATED_OUTSIDE_LEASE")
    if created > authorized:
        raise ValueError("SEQUENCE_CREATED_AFTER_AUTHORIZED")
    if not (acquired <= authorized < expires):
        raise ValueError("SEQUENCE_AUTHORIZED_OUTSIDE_LEASE")
```

### 4.5 历史链校验

对 `i >= 2`：

```python
def validate_sequence_history(prev, row) -> None:
    same_lease = (
        prev.lease_owner == row.lease_owner
        and prev.lease_acquired_at == row.lease_acquired_at
    )

    if same_lease:
        if prev.fencing_token != row.fencing_token:
            raise ValueError("SEQUENCE_FENCE_CHANGED_WITHIN_LEASE")
        # 续期只能延长 expires_at；历史不能回退租约窗口。
        if parse_utc(row.lease_expires_at) < parse_utc(prev.lease_expires_at):
            raise ValueError("SEQUENCE_LEASE_EXPIRES_REWIND")
        # 逻辑调用顺序必须与 created_at 顺序一致。
        if parse_utc(row.created_at) < parse_utc(prev.created_at):
            raise ValueError("SEQUENCE_CREATED_ORDER")
        return

    # 新租约：fence 必须严格增加，且新租约开始不得早于旧租约结束
    if row.fencing_token <= prev.fencing_token:
        raise ValueError("SEQUENCE_FENCE_NOT_INCREASING")
    if parse_utc(row.lease_acquired_at) < parse_utc(prev.lease_expires_at):
        raise ValueError("SEQUENCE_LEASE_OVERLAP")
```

说明：

- `same_lease` 由 `owner + acquired_at` 判定；
- 同一租约内续期可以改变 `lease_expires_at`；
- 不同租约必须 fence 严格增加；
- 不同租约的 `acquired_at` 不得早于上一行的 `lease_expires_at`；
- 该规则要求历史行本身自洽，不要求历史行匹配当前 lease。

### 4.6 当前行校验

```python
def validate_current_row(row, current: LeaseSnapshot) -> None:
    if row.lease_owner != current.owner_id:
        raise ValueError("CURRENT_LEASE_OWNER")
    if row.fencing_token != current.fencing_token:
        raise ValueError("CURRENT_LEASE_FENCE")
    if row.lease_acquired_at != current.acquired_at:
        raise ValueError("CURRENT_LEASE_ACQUIRED")
    if row.lease_expires_at != current.lease_expires_at:
        raise ValueError("CURRENT_LEASE_EXPIRES")
```

并对当前 lease 做：

```python
def validate_current_lease(current: LeaseSnapshot, now: str) -> None:
    now_dt = parse_utc(now)
    acquired = parse_utc(current.acquired_at)
    expires = parse_utc(current.lease_expires_at)
    if not acquired < expires:
        raise ValueError("CURRENT_LEASE_INTERVAL")
    if now_dt < acquired:
        raise ValueError("LEASE_CLOCK_BACKWARDS")
    if now_dt >= expires:
        raise ValueError("LEASE_EXPIRED")


def validate_new_authorized(
    current: LeaseSnapshot,
    now: str,
    authorized_at: str,
) -> None:
    authorized = parse_utc(authorized_at)
    now_dt = parse_utc(now)
    acquired = parse_utc(current.acquired_at)
    expires = parse_utc(current.lease_expires_at)
    if not (acquired <= authorized < expires):
        raise ValueError("CURRENT_AUTHORIZED_OUTSIDE_LEASE")
    if authorized > now_dt:
        raise ValueError("CURRENT_AUTHORIZED_AFTER_NOW")


def validate_current_authorized(row, current: LeaseSnapshot, now: str) -> None:
    authorized = parse_utc(row.authorized_at)
    acquired = parse_utc(current.acquired_at)
    expires = parse_utc(current.lease_expires_at)
    now_dt = parse_utc(now)
    if not (acquired <= authorized < expires):
        raise ValueError("CURRENT_AUTHORIZED_OUTSIDE_LEASE")
    if authorized > now_dt:
        raise ValueError("CURRENT_AUTHORIZED_AFTER_NOW")
    if parse_utc(row.created_at) > authorized:
        raise ValueError("CURRENT_CREATED_AFTER_AUTHORIZED")
```

### 4.7 完整 `validate_sequence_prefix`

```python
def validate_sequence_prefix(
    conn,
    task_id: str,
    step_id: str,
    snapshot_id: str,
    current: LeaseSnapshot,
    calls: list[ExpectedCall],
    now: str,
    authorized_at: str,
) -> int:
    """
    返回已存在的行数 M。
    不插入；插入由 append_sequence 完成。
    任何异常都必须导致调用方 rollback。
    """
    validate_expected_calls(calls)

    # 1. Task / Step / Snapshot 存在性
    if not exists_task(conn, task_id):
        raise ValueError("TASK_NOT_FOUND")
    if not exists_step(conn, task_id, step_id):
        raise ValueError("STEP_NOT_FOUND")
    if not exists_snapshot(conn, snapshot_id, task_id, step_id):
        raise ValueError("SNAPSHOT_NOT_FOUND")

    # 2. 读取全部现有行，不能只读当前行
    rows = conn.execute(
        """
        SELECT task_id, step_id, call_index, logical_call_id,
               tool_name, args_digest, risk_level, skill_snapshot_id,
               lease_owner, fencing_token,
               lease_acquired_at, lease_expires_at, created_at, authorized_at
          FROM tool_call_sequence
         WHERE task_id = ? AND step_id = ?
         ORDER BY call_index ASC
        """,
        (task_id, step_id),
    ).fetchall()

    # 3. 目标不能比已有记录短
    if len(rows) > len(calls):
        raise ValueError("SEQUENCE_TARGET_SHORTER")

    # 4. 第一条必须是 index 1；空列表只能没有行
    if rows and rows[0].call_index != 1:
        raise ValueError("SEQUENCE_CONTINUITY")

    # 5. 逐行校验所有历史前缀
    for i, row in enumerate(rows, start=1):
        validate_sequence_row(
            row=row,
            expected=calls[i - 1],
            snapshot_id=snapshot_id,
            task_id=task_id,
            step_id=step_id,
        )
        if i >= 2:
            validate_sequence_history(rows[i - 2], row)

    # 6. 目标恰好等于已有行时，最后一行就是“当前行”
    #    如果还需要追加新调用，已有最后一行只是历史行，不要求绑定当前 lease。
    existing_count = len(rows)
    if rows and existing_count == len(calls):
        validate_current_row(rows[-1], current)
        validate_current_lease(current, now)
        validate_current_authorized(rows[-1], current, now)

    # 7. 需要追加吗？
    if existing_count < len(calls):
        # 严格规则：一次事务最多追加一个逻辑调用。
        # target=3 且 DB 只有 index=1 -> 缺少 index=2，失败。
        if len(calls) - existing_count > 1:
            raise ValueError("SEQUENCE_TARGET_GAP")

        # 新调用从 existing_count+1 开始，必须连续
        for i in range(existing_count + 1, len(calls) + 1):
            expected = calls[i - 1]
            if expected.index != i:
                raise ValueError("SEQUENCE_INDEX_GAP")
            if f"pos:{expected.index}" != f"pos:{i}":
                raise ValueError("SEQUENCE_LOGICAL_ID")

        # 新调用只能由当前有效 lease 写入
        validate_current_lease(current, now)
        validate_new_authorized(current, now, authorized_at)

        # 若已有历史行，新 lease 必须晚于最后历史 lease
        if rows:
            last = rows[-1]
            same_lease = (
                last.lease_owner == current.owner_id
                and last.lease_acquired_at == current.acquired_at
            )
            if same_lease:
                if last.fencing_token != current.fencing_token:
                    raise ValueError("CURRENT_LEASE_FENCE")
            else:
                if current.fencing_token <= last.fencing_token:
                    raise ValueError("CURRENT_LEASE_FENCE_NOT_INCREASING")
                if parse_utc(current.acquired_at) < parse_utc(last.lease_expires_at):
                    raise ValueError("CURRENT_LEASE_OVERLAP")

    # 8. 没有行但有调用：所有新调用都绑定当前 lease
    if not rows and calls:
        validate_current_lease(current, now)
        validate_new_authorized(current, now, authorized_at)

    return existing_count
```

### 4.8 `append_sequence`

```python
def append_sequence(
    conn,
    task_id: str,
    step_id: str,
    snapshot_id: str,
    current: LeaseSnapshot,
    calls: list[ExpectedCall],
    now: str,
    authorized_at: str,
) -> int:
    conn.execute("BEGIN IMMEDIATE")
    try:
        existing_count = validate_sequence_prefix(
            conn=conn,
            task_id=task_id,
            step_id=step_id,
            snapshot_id=snapshot_id,
            current=current,
            calls=calls,
            now=now,
            authorized_at=authorized_at,
        )

        inserted = 0
        for i in range(existing_count + 1, len(calls) + 1):
            call = calls[i - 1]
            conn.execute(
                """
                INSERT INTO tool_call_sequence(
                    task_id, step_id, call_index, logical_call_id,
                    tool_name, args_digest, risk_level,
                    skill_snapshot_id, lease_owner, fencing_token,
                    lease_acquired_at, lease_expires_at, created_at,
                    authorized_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    step_id,
                    i,
                    f"pos:{i}",
                    call.tool_name,
                    call.args_digest,
                    call.risk_level,
                    snapshot_id,
                    current.owner_id,
                    current.fencing_token,
                    current.acquired_at,
                    current.lease_expires_at,
                    now,
                    authorized_at,
                ),
            )
            if conn.execute("SELECT changes()").fetchone()[0] != 1:
                raise ValueError("SEQUENCE_INSERT_FAILED")
            inserted += 1

        conn.execute("COMMIT")
        return inserted
    except Exception:
        conn.execute("ROLLBACK")
        raise
```

要求：

- `validate_sequence_prefix()` 在 `BEGIN IMMEDIATE` 内执行；
- 不能先 `validate` 再另开事务插入；
- 插入的每一行都必须通过 Trigger；
- 任何一行失败，全部回滚；
- 不允许 `INSERT OR REPLACE`；
- 不允许 `UPDATE` 已有行；
- 不允许删除已有行；
- 2A 不提供生产调用路径。

### 4.9 关键反例

| 场景 | 结果 |
|---|---|
| 目标 3 行，DB 只有 index 1 | 失败：`SEQUENCE_TARGET_GAP`，缺 index 2 |
| 目标 3 行，DB 为空 | 失败：`SEQUENCE_TARGET_GAP`，不能一次跳写 3 行 |
| 目标 3 行，DB 有 1、3 | 失败：不连续 |
| 目标 3 行，DB 有 1、2、3 | 通过（当前行绑定当前 lease） |
| 目标 2 行，DB 有 1 | 通过：追加 index 2 |
| 目标 2 行，DB 有 1、2、3 | 失败：目标比历史短 |
| DB index 1 的 tool_name 不同 | 失败 |
| DB index 1 的 args_digest 不同 | 失败 |
| DB index 1 的 skill_snapshot_id 不同 | 失败 |
| 历史行 lease 区间非法 | 失败 |
| 历史行同一 lease 但 fence 改变 | 失败 |
| 历史行同一 lease 但 `lease_expires_at` 回退 | 失败 |
| 历史行同一 lease 但 `created_at` 倒序 | 失败 |
| 历史行新 lease 但 fence 未增加 | 失败 |
| 历史行新 lease 与旧 lease 重叠 | 失败 |
| 当前行 lease owner 不同 | 失败 |
| 当前行 lease fence 不同 | 失败 |
| 当前 lease 已过期 | 失败 |
| 当前行 created_at 不在当前 lease | 失败 |
| 当前行 authorized_at 不在当前 lease | 失败 |
| 当前行 authorized_at > now | 失败 |
| 当前行 created_at > authorized_at | 失败 |
| 目标含 `read` | 失败 |
| `logical_call_id` 不是 `pos:n` | 失败 |
| 用 `INSERT OR REPLACE` | Trigger/主键/唯一约束失败 |

### 4.10 2A 边界

- 2A 不执行 write/destructive；
- 2A 不产生生产 Sequence 行；
- 2A 只实现表、Trigger、算法和 synthetic 测试；
- 2A 不得声称已实现完整调用序列；
- 2B/2C 才把 Approval、Grant、Attempt 与 Sequence 绑定。

---

## 5. Skill Snapshot 与 `skill-artifact-v1`

### 5.1 定位与能力边界

本节取代 final-rebuild-1 中全部 `skill-ast-v1` 静态分析设计。

`skill-artifact-v1` 只回答一个问题：

> 本次 Snapshot 记录的 Skill 制品内容，是否与当前磁盘上的同一组文件逐字节一致？

它**不回答**、也**不得被解释为**以下任何结论：

1. Skill 代码没有副作用；
2. Skill 不会读写文件、网络、数据库或环境变量；
3. Skill 不会动态导入、反射调用或执行外部进程；
4. Skill 在运行期不会改变行为；
5. Skill 已被沙箱隔离；
6. Skill 已被授权执行。

因此：

- Fingerprint 是**制品身份**，不是安全证明；
- Fingerprint 不能替代权限检查；
- Fingerprint 不能替代运行时隔离；
- Fingerprint 不能替代人工审批；
- 未通过 2A 准入的 Skill 一律不得执行。

历史 `skill-ast-v1`（AST/字节码静态闭包分析）的处置见 5.20。

### 5.2 代码事实与实施前提

当前 `core/skill_registry.py` 的 `SkillSpec` 为：

```python
@dataclass(frozen=True)
class SkillSpec:
    name: str
    description: str
    when_to_use: str
    required_tools: tuple[str, ...]
    runner: SkillRunner
    category: str = "general"
```

它没有 `version`、`source_files`、`fingerprint`、`snapshot_id`。

2A 实施前必须增加独立结构，不得用 `runner` 对象或 `repr()` 推导版本：

```python
@dataclass(frozen=True)
class ArtifactSource:
    path: str          # 项目根相对 POSIX 路径
    sha256: str        # sha256:<64 lowercase hex>


@dataclass(frozen=True)
class DeclaredDependency:
    name: str
    version: str
    artifact_digest: str   # sha256:<64 lowercase hex>


@dataclass(frozen=True)
class SnapshotSkillSpec:
    skill: SkillSpec
    version: str                     # 显式、不可变、非空
    source_files: tuple[ArtifactSource, ...]
    dependency_lock_path: str
    dependency_lock_digest: str
    declared_dependencies: tuple[DeclaredDependency, ...]
```

`SkillSpec.version` 是否直接增加、还是由 `SnapshotSkillSpec.version` 承载，属于人工决策 HD-04；在决策前按 `NOT PROVEN` 处理，不得假设任一方案已确认。

### 5.3 `skill-artifact-v1` Payload

顶层必须恰好十个 key：

```json
{
  "algorithm": "skill-artifact-v1",
  "skill_name": "<name>",
  "skill_version": "<version>",
  "required_tools": ["<tool>"],
  "source_files": [
    {"path": "skills/example.py", "sha256": "sha256:<64 hex>"}
  ],
  "dependency_lock": {
    "path": "requirements.lock",
    "sha256": "sha256:<64 hex>"
  },
  "declared_dependencies": [
    {"name": "<name>", "version": "<version>", "artifact_digest": "sha256:<64 hex>"}
  ],
  "python_implementation": "CPython",
  "python_version": "3.11.8",
  "canonicalization": "skill-artifact-v1-canonical"
}
```

精确 key 集合：

```python
{
    "algorithm",
    "skill_name",
    "skill_version",
    "required_tools",
    "source_files",
    "dependency_lock",
    "declared_dependencies",
    "python_implementation",
    "python_version",
    "canonicalization",
}
```

规则：

- 恰好十个顶层 key，缺一拒绝，多余拒绝（`ARTIFACT_PAYLOAD_KEYS`）；
- `algorithm` 固定 `skill-artifact-v1`（`ARTIFACT_ALGORITHM`）；
- `skill_name` 非空，必须等于注册名；
- `skill_version` 非空，必须来自显式声明，不得从文件内容猜测；
- `required_tools` 必须是字符串数组，排序去重后与 `SkillSpec.required_tools` 完全一致；
- `source_files` 见 5.5；
- `dependency_lock` 见 5.7；
- `declared_dependencies` 见 5.8；
- `python_implementation` 固定 `CPython`；
- `python_version` 固定 `3.11.8`；
- `canonicalization` 固定 `skill-artifact-v1-canonical`；
- 不包含 `fingerprint` 自身；
- 不包含 `task_id`、`step_id`、`snapshot_id`、`created_at`；
- 不包含源码文本；
- 不包含绝对路径；
- 不包含 mtime、文件大小、inode、owner；
- 不包含 `repr()`、对象地址、内存地址。

### 5.4 路径规范

所有路径（`source_files[].path`、`dependency_lock.path`）必须满足：

1. 使用 POSIX 分隔符 `/`；
2. 相对项目根；
3. 不以 `/` 开头；
4. 不匹配 Windows 盘符（`^[A-Za-z]:`）；
5. 不以 `\\` 开头；
6. 不含反斜杠 `\`；
7. 按 `/` 分段后，任何一段都不得为空、`.` 或 `..`；
8. 不含 NUL 字符；
9. 不含 URL 编码的 `%2e`、`%2f`、`%5c` 变体用于绕过（路径本身不接受百分号解码）；
10. 真实路径（`os.path.realpath`）必须仍位于项目根内；
11. 不得通过符号链接逃逸项目根；
12. 必须是已存在的普通文件，不接受目录、设备、FIFO、socket；
13. 排序键是路径 UTF-8 字节，升序；
14. 不允许重复路径（精确字符串重复，或 realpath 重复）。

Python 校验错误码：

```text
ARTIFACT_PATH_ABSOLUTE
ARTIFACT_PATH_DRIVE
ARTIFACT_PATH_BACKSLASH
ARTIFACT_PATH_EMPTY_SEGMENT
ARTIFACT_PATH_DOT_SEGMENT
ARTIFACT_PATH_TRAVERSAL
ARTIFACT_PATH_NUL
ARTIFACT_PATH_OUTSIDE_ROOT
ARTIFACT_PATH_SYMLINK_ESCAPE
ARTIFACT_PATH_NOT_FILE
ARTIFACT_PATH_DUPLICATE
ARTIFACT_PATH_ORDER
```

SQLite 只做形状级检查（见 SCHEMA-MANIFEST）：

```sql
length(trim(path)) > 0
AND path NOT LIKE '/%'
AND instr(path, char(92)) = 0
AND path NOT LIKE '%..%'
```

`NOT LIKE '%..%'` 过严但安全；精确分段、realpath、symlink 判定只能由 Python 完成，且必须在读取字节前完成。

### 5.5 `source_files`

`source_files` 是**显式、封闭的清单**：

- 不允许目录扫描；
- 不允许 glob 自动扩展；
- 不允许隐式包含同目录其他文件；
- 清单由 `SnapshotSkillSpec.source_files` 提供；
- 每个元素恰好两个 key：`path`、`sha256`；
- 额外 key 拒绝（`ARTIFACT_SOURCE_KEYS`）；
- `sha256` 必须是 `sha256:` + 64 位小写十六进制（`ARTIFACT_DIGEST_FORMAT`）；
- 数组按 `path` 的 UTF-8 字节升序；
- 不允许重复 `path`；
- 清单不得为空（`ARTIFACT_SOURCE_EMPTY`）。

`sha256` 的计算：

```python
def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()
```

约束：

- 必须读取真实文件字节；
- 不得读取解码后的文本再编码；
- 不得使用 `repr()`、`str()`、`pickle`、`marshal`；
- 不得使用 mtime、ctime、文件大小、inode 作为摘要输入；
- 读取后必须再次确认路径仍是同一 realpath，且未变成符号链接（TOCTOU 缩小窗口，但不能完全消除；见 5.16）。

### 5.6 文件集合与 Python 模块的关系

`source_files` 是“制品内容清单”，不声称等于 Python 导入闭包。

- 不得声称“清单外代码不可能被执行”；
- 不得声称“清单覆盖全部动态导入”；
- 若 Skill 运行期导入清单外模块，fingerprint 不会变化；
- 该风险由 5.16 的运行时隔离和 2A 准入处理，不由 fingerprint 处理。

### 5.7 `dependency_lock`

`dependency_lock` 恰好两个 key：`path`、`sha256`。

规则：

- 项目必须存在一个显式依赖锁文件；
- 路径规则同 5.4；
- 摘要按 5.5 的原始字节算法计算；
- 锁文件缺失 -> `ARTIFACT_LOCK_MISSING`；
- 锁文件不是普通文件 -> `ARTIFACT_LOCK_NOT_FILE`；
- 摘要格式非法 -> `ARTIFACT_LOCK_DIGEST_FORMAT`；
- 锁文件内容变化 -> fingerprint 变化；
- 不解析锁文件语义来“证明依赖安全”；
- 锁文件摘要只证明该文件字节未变。

当前项目是否存在可用的锁文件：`NOT PROVEN`。若不存在，2A Snapshot 创建必须失败关闭，不得退化为“无锁通过”。

### 5.8 `declared_dependencies`

`declared_dependencies` 是显式声明的依赖清单：

- 必须是数组；
- 每个元素恰好三个 key：`name`、`version`、`artifact_digest`；
- 额外 key 拒绝（`ARTIFACT_DEP_KEYS`）；
- `name` 非空，只允许 `[A-Za-z0-9._-]`，长度 1..128；
- `version` 非空，长度 1..128，不做 semver 解释；
- `artifact_digest` 必须是 `sha256:` + 64 位小写十六进制；
- 按 `(name, version)` 的 UTF-8 字节升序；
- 不允许重复 `(name, version)`；
- `artifact_digest` 必须来自锁文件解析出的实际制品字节，不得使用 `repr()`、包对象属性或安装时间；
- 无法从锁文件解析出某依赖制品摘要 -> `ARTIFACT_DEP_UNRESOLVED`；
- 数组可以为空，但空数组表示“显式声明无第三方依赖”，不是“跳过检查”。

2A 不安装、不升级、不解析依赖，只记录声明。

### 5.9 Python 实现与版本

- `python_implementation` 固定 `CPython`；
- `python_version` 固定 `3.11.8`；
- 构建时必须校验：

```python
if sys.implementation.name != "cpython":
    raise ValueError("ARTIFACT_PYTHON_IMPLEMENTATION")
if platform.python_version() != "3.11.8":
    raise ValueError("ARTIFACT_PYTHON_VERSION")
```

- 实际运行环境不匹配时，不得创建 Snapshot；
- 不得把 `python_version` 写成 `3.11`、`3.11.8+`、`3.11.8-final` 等变体；
- 升级 Python 必须产生新 Snapshot，不得在原 Snapshot 上改字段。

### 5.10 规范化算法版本

`canonicalization` 固定 `skill-artifact-v1-canonical`，其定义是：

1. 按 5.3 构造 payload；
2. 使用 §2.1 的 `canonical_json`；
3. 对 ASCII 字节做 SHA-256；
4. 输出 `sha256:` + 64 位小写十六进制。

任何改变以下任一项的修改都必须提升 `canonicalization` 版本：

- payload key 集合；
- 字段类型；
- 路径规则；
- 排序规则；
- JSON 序列化参数；
- 摘要算法；
- 文件读取方式。

不得在 `canonicalization` 不变的情况下改变语义。

### 5.11 `canonical_json` 与 `compute_artifact_fingerprint`

复用 §2.1：

```python
def canonical_json(value) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )
```

完整计算：

```python
ARTIFACT_KEYS = {
    "algorithm", "skill_name", "skill_version", "required_tools",
    "source_files", "dependency_lock", "declared_dependencies",
    "python_implementation", "python_version", "canonicalization",
}


def validate_artifact_payload(payload: dict) -> None:
    if set(payload) != ARTIFACT_KEYS:
        raise ValueError("ARTIFACT_PAYLOAD_KEYS")
    if payload["algorithm"] != "skill-artifact-v1":
        raise ValueError("ARTIFACT_ALGORITHM")
    if payload["canonicalization"] != "skill-artifact-v1-canonical":
        raise ValueError("ARTIFACT_CANONICALIZATION")
    if payload["python_implementation"] != "CPython":
        raise ValueError("ARTIFACT_PYTHON_IMPLEMENTATION")
    if payload["python_version"] != "3.11.8":
        raise ValueError("ARTIFACT_PYTHON_VERSION")
    # 其余结构校验见 5.4–5.8


def artifact_payload_text(payload: dict) -> str:
    validate_artifact_payload(payload)
    return canonical_json(payload)


def compute_artifact_fingerprint(payload: dict) -> str:
    text = artifact_payload_text(payload)
    return "sha256:" + hashlib.sha256(text.encode("ascii")).hexdigest()
```

要求：

- `text` 必须是 ASCII；
- `text` 不得包含换行；
- `text` 不得包含 BOM；
- `text` 不得依赖字典插入顺序；
- 同一 payload 在任何机器上必须得到同一字符串；
- 摘要结果长度 71；
- 不允许对 `repr(payload)` 做摘要。

### 5.12 构建输入

构建函数只接受显式输入：

```python
def build_artifact_payload(
    *,
    skill_name: str,
    skill_version: str,
    required_tools: tuple[str, ...],
    source_files: tuple[ArtifactSource, ...],
    dependency_lock_path: str,
    dependency_lock_digest: str,
    declared_dependencies: tuple[DeclaredDependency, ...],
    project_root: Path,
) -> dict:
    ...
```

构建顺序：

1. 校验 `skill_name`、`skill_version`；
2. 校验 `required_tools` 类型、排序、去重；
3. 校验全部路径（5.4）；
4. 重新计算每个源文件摘要，与声明值比较；
5. 重新计算锁文件摘要，与声明值比较；
6. 校验 `declared_dependencies` 结构、排序、去重；
7. 校验 Python 实现与版本；
8. 组装 payload；
9. 调用 `validate_artifact_payload`；
10. 调用 `compute_artifact_fingerprint`。

任一步失败必须抛错并终止，不得“尽力生成”。

### 5.13 Snapshot 创建事务

```text
BEGIN IMMEDIATE
try:
    task = SELECT task_id, status FROM tasks WHERE task_id=?
    if task is None: fail TASK_NOT_FOUND
    if task.status NOT IN ('pending','approved','running'): fail TASK_NOT_SNAPSHOTABLE

    payload = build_artifact_payload(...)
    fingerprint = compute_artifact_fingerprint(payload)

    INSERT INTO task_skill_snapshots(
        snapshot_id, task_id, step_id, skill_name, skill_version,
        required_tools_json, artifact_manifest_json,
        dependency_lock_path, dependency_lock_digest,
        declared_dependencies_json, python_implementation, python_version,
        canonicalization, fingerprint_algorithm, fingerprint, created_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'skill-artifact-v1', ?, ?)
    if rowcount != 1: fail SNAPSHOT_INSERT_FAILED

    COMMIT
except:
    ROLLBACK
    raise
```

约束：

- 文件读取发生在事务内，但数据库不持有文件锁；
- 读取后、插入前必须重新计算并比较摘要；
- 同一 `snapshot_id` 不允许重复插入；
- 不允许 UPDATE 已有 Snapshot；
- 不允许 DELETE 已有 Snapshot（见 SCHEMA-MANIFEST 的 `trg_skill_snapshot_no_delete`）；
- `created_at` 使用 `format_utc(now_utc())`；
- `fingerprint_algorithm` 与 payload 的 `algorithm` 必须一致。

### 5.14 读取与重算校验

读取 Snapshot 时必须：

1. 读取 `fingerprint_algorithm`；
2. 读取 `canonicalization`；
3. 读取 `python_implementation`、`python_version`；
4. 读取 `fingerprint` 并检查格式；
5. 用对应算法重新组装 payload；
6. 重新计算 fingerprint；
7. 与数据库值比较；
8. 任一不一致 -> `ARTIFACT_FINGERPRINT_MISMATCH`；
9. 不允许“只比较长度和前缀”；
10. 不允许用新算法解释旧算法的 Snapshot。

`payload_from_row` 的定义（读取路径唯一组装方式）：

```python
def payload_from_row(row) -> dict:
    manifest = json.loads(row.artifact_manifest_json)
    declared = json.loads(row.declared_dependencies_json)
    required = json.loads(row.required_tools_json)
    return {
        "algorithm": "skill-artifact-v1",
        "skill_name": row.skill_name,
        "skill_version": row.skill_version,
        "required_tools": required,
        "source_files": manifest,
        "dependency_lock": {
            "path": row.dependency_lock_path,
            "sha256": row.dependency_lock_digest,
        },
        "declared_dependencies": declared,
        "python_implementation": row.python_implementation,
        "python_version": row.python_version,
        "canonicalization": row.canonicalization,
    }
```

约束：

- `payload_from_row` 只从列值重建，**不得**读取或回填已存储的 `fingerprint`；
- 必须先用 `validate_artifact_payload` 校验结构、键集合、排序、唯一性、类型，再计算；
- `artifact_manifest_json` 必须是 `[{path, sha256}, ...]`，不得混入其他键；
- `declared_dependencies_json` 必须是 `[{name, version, artifact_digest}, ...]`；
- `required_tools_json` 必须是字符串数组，元素非空、唯一、排序固定；
- 任一结构不合法 -> `ARTIFACT_PAYLOAD_INVALID`，不得继续比较。

算法分派：

```python
if row.fingerprint_algorithm == "skill-artifact-v1":
    payload = payload_from_row(row)
    validate_artifact_payload(payload)
    expected = compute_artifact_fingerprint(payload)
elif row.fingerprint_algorithm in DEPRECATED_ALGORITHMS:
    raise ValueError("ARTIFACT_ALGORITHM_DEPRECATED")
else:
    raise ValueError("ARTIFACT_ALGORITHM_UNKNOWN")
```

### 5.15 Drift 与算法迁移

Drift：

- 执行前重新计算当前文件摘要；
- 与 Snapshot 记录比较；
- 任一变化 -> `ARTIFACT_DRIFT`；
- Drift 时不得继续执行；
- 必须创建新 Snapshot；
- 新 Snapshot 是否需要新审批，由 2B/2C 的授权规则决定；
- 不允许“自动更新 Snapshot 后继续使用旧授权”。

算法迁移：

- 002 尚未发布，因此直接把 DDL 定为 `skill-artifact-v1`，不建立 `skill-ast-v1` 兼容层；
- 若未来发布 `skill-artifact-v2`：
  - 新 Snapshot 写新算法；
  - 旧 Snapshot 保留旧算法与旧字段；
  - 读取时按 `fingerprint_algorithm` 分派；
  - 不得原地重算；
  - 不得用新算法覆盖旧值；
  - 迁移必须新增列或新表，不得改写历史行。

### 5.16 权限与运行时边界

Fingerprint 不授予任何权限。

权限层级：

1. **Skill 白名单**：只有显式注册、显式准入的 Skill 才能进入执行路径；
2. **ToolExecutor**：最终执行闸门，决定工具是否可调用；
3. **Approval/Grant**：对具体一次 write/destructive 调用的授权；
4. **2A 准入**：只允许只读、纯计算、无外部副作用的 Skill；
5. **操作系统隔离**：需要独立进程/容器、文件系统隔离、网络隔离、资源限制；2A 不提供；
6. **未证明 Skill**：不得执行。

明确声明：

- `skill-artifact-v1` 不是沙箱；
- 文件摘要不阻止代码在运行期读取任意文件；
- 依赖摘要不阻止动态导入；
- Python 版本固定不阻止调用外部进程；
- 2A 不执行生产 Skill；
- 任何“fingerprint 通过即可执行”的解释都是错误的。

### 5.17 失败关闭清单

以下情况必须拒绝创建或使用 Snapshot：

```text
ARTIFACT_PAYLOAD_KEYS
ARTIFACT_ALGORITHM
ARTIFACT_CANONICALIZATION
ARTIFACT_SOURCE_KEYS
ARTIFACT_SOURCE_EMPTY
ARTIFACT_SOURCE_DUPLICATE
ARTIFACT_SOURCE_ORDER
ARTIFACT_DIGEST_FORMAT
ARTIFACT_FILE_MISSING
ARTIFACT_FILE_NOT_REGULAR
ARTIFACT_FILE_DIGEST_MISMATCH
ARTIFACT_LOCK_MISSING
ARTIFACT_LOCK_NOT_FILE
ARTIFACT_LOCK_DIGEST_FORMAT
ARTIFACT_LOCK_DIGEST_MISMATCH
ARTIFACT_DEP_KEYS
ARTIFACT_DEP_NAME
ARTIFACT_DEP_VERSION
ARTIFACT_DEP_DIGEST_FORMAT
ARTIFACT_DEP_DUPLICATE
ARTIFACT_DEP_ORDER
ARTIFACT_DEP_UNRESOLVED
ARTIFACT_PYTHON_IMPLEMENTATION
ARTIFACT_PYTHON_VERSION
ARTIFACT_PATH_ABSOLUTE
ARTIFACT_PATH_DRIVE
ARTIFACT_PATH_BACKSLASH
ARTIFACT_PATH_EMPTY_SEGMENT
ARTIFACT_PATH_DOT_SEGMENT
ARTIFACT_PATH_TRAVERSAL
ARTIFACT_PATH_NUL
ARTIFACT_PATH_OUTSIDE_ROOT
ARTIFACT_PATH_SYMLINK_ESCAPE
ARTIFACT_PATH_NOT_FILE
ARTIFACT_PATH_DUPLICATE
ARTIFACT_PATH_ORDER
ARTIFACT_FINGERPRINT_MISMATCH
ARTIFACT_FINGERPRINT_FORMAT
ARTIFACT_DRIFT
ARTIFACT_ALGORITHM_DEPRECATED
ARTIFACT_ALGORITHM_UNKNOWN
SNAPSHOT_INSERT_FAILED
TASK_NOT_SNAPSHOTABLE
```

### 5.18 当前 LCJ 判定

`skills/lcj_diagnosis.py` 当前包含：

- 可变闭包 `cached_graph`；
- 默认适配器访问外部服务；
- 运行时可能导入 `main`、`llm_service`。

因此：

- LCJ 不满足 2A “只读、纯计算、无外部副作用”的准入；
- LCJ 不得在 2A 中作为可执行 Skill；
- 只能作为注册/快照设计的样例；
- 若未来以纯函数适配器重写，必须重新评审；
- 在此之前，LCJ 执行状态为 `NOT PROVEN`，不得声称已隔离。

### 5.19 设计级测试向量

以下仅定义预期差异，不给出未执行的 golden hash。

| 编号 | 变更 | 预期 |
|---|---|---|
| ART-V01 | 源文件字节不变 | fingerprint 相同 |
| ART-V02 | 源文件单个字节变化 | fingerprint 不同 |
| ART-V03 | 文件 mtime 变化、字节不变 | fingerprint 相同 |
| ART-V04 | 文件大小相同但内容不同 | fingerprint 不同 |
| ART-V05 | `skill_version` 变化 | fingerprint 不同 |
| ART-V06 | `required_tools` 顺序变化 | 排序后相同；fingerprint 相同 |
| ART-V07 | `required_tools` 增加一项 | fingerprint 不同 |
| ART-V08 | 源文件清单增加一项 | fingerprint 不同 |
| ART-V09 | 源文件清单顺序交换 | 排序后相同；fingerprint 相同 |
| ART-V10 | 重复源文件路径 | `ARTIFACT_SOURCE_DUPLICATE` |
| ART-V11 | 绝对路径 | `ARTIFACT_PATH_ABSOLUTE` |
| ART-V12 | `../` 路径 | `ARTIFACT_PATH_TRAVERSAL` |
| ART-V13 | 反斜杠路径 | `ARTIFACT_PATH_BACKSLASH` |
| ART-V14 | 符号链接逃逸 | `ARTIFACT_PATH_SYMLINK_ESCAPE` |
| ART-V15 | 锁文件字节变化 | fingerprint 不同 |
| ART-V16 | 声明的依赖版本变化 | fingerprint 不同 |
| ART-V17 | 依赖 artifact_digest 变化 | fingerprint 不同 |
| ART-V18 | Python 版本字段变化 | `ARTIFACT_PYTHON_VERSION` 或 fingerprint 不同 |
| ART-V19 | `canonicalization` 变化 | `ARTIFACT_CANONICALIZATION` |
| ART-V20 | 额外顶层 key | `ARTIFACT_PAYLOAD_KEYS` |
| ART-V21 | 缺少顶层 key | `ARTIFACT_PAYLOAD_KEYS` |
| ART-V22 | `source_files[].path` 额外 key | `ARTIFACT_SOURCE_KEYS` |
| ART-V23 | `dependency_lock` 额外 key | `ARTIFACT_LOCK_KEYS` |
| ART-V24 | 依赖项额外 key | `ARTIFACT_DEP_KEYS` |
| ART-V25 | 依赖项未排序 | `ARTIFACT_DEP_ORDER` |
| ART-V26 | 空 `source_files` | `ARTIFACT_SOURCE_EMPTY` |
| ART-V27 | 文件不存在 | `ARTIFACT_FILE_MISSING` |
| ART-V28 | 路径指向目录 | `ARTIFACT_PATH_NOT_FILE` |
| ART-V29 | 声明摘要与真实字节不符 | `ARTIFACT_FILE_DIGEST_MISMATCH` |
| ART-V30 | 执行前文件被修改 | `ARTIFACT_DRIFT` |

固定 golden hash 必须在实施后由真实执行生成并冻结；本设计阶段不得声称任何向量已通过。

### 5.20 历史 `skill-ast-v1` 的处置

`skill-ast-v1` 的以下内容全部标记为**废弃设计**：

- AST 规范化；
- 字节码扫描；
- 闭包/全局/装饰器分析；
- `ast_digest`、`defaults_digest`、`closure_digest`、`decorator_digest`、`globals_digest`；
- `implementation_refs` 三键结构；
- 基于静态分析的“无副作用”推断。

处置规则：

1. 不得继续作为 2A 安全证明；
2. 不得写入新 Snapshot；
3. 不得在文档中描述为“已证明”；
4. 可作为未来独立研究任务（`RESEARCH-SKILL-STATIC-ANALYSIS`）；
5. 若未来恢复，必须独立评审、独立版本、独立安全边界；
6. 历史 `skill-ast-v1` 文档内容保留仅用于追溯，不参与 2A 判定。

### 5.21 2A / 2B / 2C 边界

| 能力 | 2A | 2B | 2C |
|---|---|---|---|
| 注册 Skill | 设计 | 实施 | 使用 |
| 创建 Snapshot | 设计 | 实施 | 使用 |
| 重算 fingerprint | 设计 | 实施 | 执行前 |
| 执行只读 Skill | 否 | 受控 | 受控 |
| 执行 write/destructive | 否 | 否 | 受审批 |
| 消费 Grant | 否 | 否 | 是 |
| 操作系统隔离 | 否 | 否 | 必须另行设计 |

2A 只交付持久化基础设施与规范；不交付生产 Skill 执行能力。

---

## 6. SQLite / Python 边界

| 检查 | SQLite | Python |
|---|---|---|
| `fingerprint` 长度/前缀/hex | 是 | 是 |
| `fingerprint` 重算 | 否 | 是 |
| `args_digest` 格式 | 是 | 是 |
| `args_digest` 重算 | 否 | 是 |
| `artifact_manifest_json` JSON array | 是 | 是 |
| `artifact_manifest_json` 精确 key | 否 | 是 |
| `artifact_manifest_json` 排序/去重 | 否 | 是 |
| `declared_dependencies_json` 精确 key/排序/去重 | 否 | 是 |
| `dependency_lock_path` 形状 | 部分（LIKE/instr） | 是（分段/realpath） |
| `dependency_lock_digest` 格式 | 是 | 是 |
| `dependency_lock_digest` 与磁盘一致 | 否 | 是 |
| 源文件摘要与磁盘一致 | 否 | 是 |
| `python_implementation` / `python_version` | 是（CHECK） | 是 |
| `canonicalization` | 是（CHECK） | 是 |
| `fingerprint` 重算 | 否 | 是 |
| 路径 realpath / symlink 逃逸 | 否 | 是 |
| Sequence 连续性 | 是（Trigger） | 是 |
| Sequence 历史行时间 | 部分（GLOB） | 是（真实日历） |
| Sequence 当前 lease | 是（Trigger） | 是 |
| Lease 单调/fence | 是（Trigger） | 是 |
| Lease 真实时间 | 否 | 是 |
| Task version +1 | 是（Trigger） | 是 |
| Task/Step 状态机 | 是（Trigger） | 是 |
| Snapshot 不可变 | 是（Trigger） | 不写 |
| Audit 不可变 | 是（Trigger） | 只追加 |
| 直接 SQL 绕过 | 不能完全阻止 | 信任边界 |

---

## 7. 错误码

### 7.1 时间

```text
UTC_TIME_TYPE
UTC_TIME_LENGTH
UTC_TIME_SHAPE
UTC_TIME_CALENDAR
UTC_TIME_NAIVE
UTC_TIME_OFFSET
UTC_TIME_NON_CANONICAL
UTC_TIME_YEAR_RANGE
```

### 7.2 Lease

```text
TASK_NOT_FOUND
TASK_NOT_LEASABLE
LEASE_NOT_FOUND
LEASE_HELD
LEASE_EXPIRED
LEASE_CLOCK_BACKWARDS
LEASE_OWNER_MISMATCH
LEASE_FENCE_MISMATCH
LEASE_ACQUIRED_MISMATCH
LEASE_EXPIRES_MISMATCH
LEASE_INSERT_FAILED
LEASE_RENEW_RACE
LEASE_TAKEOVER_RACE
LEASE_RELEASE_RACE
LEASE_TTL_TYPE
LEASE_TTL_RANGE
LEASE_TTL_OVERFLOW
LEASE_FENCE_NOT_EXACT
LEASE_EXPIRY_NOT_EXTENDED
LEASE_ACQUIRED_BEFORE_OLD_EXPIRY
LEASE_ACQUIRED_AFTER_NOW
LEASE_EXPIRY_NOT_FUTURE
LEASE_TIME_FORMAT
LEASE_TIME_NOT_UTC
LEASE_TIME_CALENDAR
LEASE_TIME_INTERVAL
LEASE_OWNER_EMPTY
```

### 7.3 Sequence

```text
SEQUENCE_TOO_LONG
SEQUENCE_INDEX_GAP
SEQUENCE_RISK_NOT_BOUND
SEQUENCE_ARGS_DIGEST_FORMAT
SEQUENCE_TOOL_NAME
SEQUENCE_LOGICAL_ID
SEQUENCE_BINDING
SEQUENCE_CONTINUITY
SEQUENCE_TOOL_MISMATCH
SEQUENCE_ARGS_MISMATCH
SEQUENCE_RISK_MISMATCH
SEQUENCE_SNAPSHOT_MISMATCH
SEQUENCE_LEASE_OWNER
SEQUENCE_FENCE
SEQUENCE_LEASE_INTERVAL
SEQUENCE_CREATED_OUTSIDE_LEASE
SEQUENCE_CREATED_AFTER_AUTHORIZED
SEQUENCE_AUTHORIZED_OUTSIDE_LEASE
SEQUENCE_FENCE_CHANGED_WITHIN_LEASE
SEQUENCE_LEASE_EXPIRES_REWIND
SEQUENCE_CREATED_ORDER
SEQUENCE_FENCE_NOT_INCREASING
SEQUENCE_LEASE_OVERLAP
SEQUENCE_TARGET_SHORTER
SEQUENCE_TARGET_GAP
SEQUENCE_INSERT_FAILED
CURRENT_LEASE_OWNER
CURRENT_LEASE_FENCE
CURRENT_LEASE_ACQUIRED
CURRENT_LEASE_EXPIRES
CURRENT_LEASE_INTERVAL
CURRENT_LEASE_FENCE_NOT_INCREASING
CURRENT_LEASE_OVERLAP
CURRENT_AUTHORIZED_OUTSIDE_LEASE
CURRENT_AUTHORIZED_AFTER_NOW
CURRENT_CREATED_AFTER_AUTHORIZED
```

### 7.4 Snapshot / `skill-artifact-v1`

```text
SKILL_NOT_2A_ELIGIBLE
SNAPSHOT_NOT_FOUND
SNAPSHOT_INSERT_FAILED
SNAPSHOT_ALGORITHM
TASK_NOT_SNAPSHOTABLE
ARTIFACT_PAYLOAD_KEYS
ARTIFACT_ALGORITHM
ARTIFACT_CANONICALIZATION
ARTIFACT_SOURCE_KEYS
ARTIFACT_SOURCE_EMPTY
ARTIFACT_SOURCE_DUPLICATE
ARTIFACT_SOURCE_ORDER
ARTIFACT_DIGEST_FORMAT
ARTIFACT_FILE_MISSING
ARTIFACT_FILE_NOT_REGULAR
ARTIFACT_FILE_DIGEST_MISMATCH
ARTIFACT_LOCK_MISSING
ARTIFACT_LOCK_NOT_FILE
ARTIFACT_LOCK_KEYS
ARTIFACT_LOCK_DIGEST_FORMAT
ARTIFACT_LOCK_DIGEST_MISMATCH
ARTIFACT_DEP_KEYS
ARTIFACT_DEP_NAME
ARTIFACT_DEP_VERSION
ARTIFACT_DEP_DIGEST_FORMAT
ARTIFACT_DEP_DUPLICATE
ARTIFACT_DEP_ORDER
ARTIFACT_DEP_UNRESOLVED
ARTIFACT_PYTHON_IMPLEMENTATION
ARTIFACT_PYTHON_VERSION
ARTIFACT_PATH_ABSOLUTE
ARTIFACT_PATH_DRIVE
ARTIFACT_PATH_BACKSLASH
ARTIFACT_PATH_EMPTY_SEGMENT
ARTIFACT_PATH_DOT_SEGMENT
ARTIFACT_PATH_TRAVERSAL
ARTIFACT_PATH_NUL
ARTIFACT_PATH_OUTSIDE_ROOT
ARTIFACT_PATH_SYMLINK_ESCAPE
ARTIFACT_PATH_NOT_FILE
ARTIFACT_PATH_DUPLICATE
ARTIFACT_PATH_ORDER
ARTIFACT_FINGERPRINT_MISMATCH
ARTIFACT_FINGERPRINT_FORMAT
ARTIFACT_DRIFT
ARTIFACT_ALGORITHM_DEPRECATED
ARTIFACT_ALGORITHM_UNKNOWN
```

历史 `skill-ast-v1` 错误码（`REFS_*`、`AST_*`、`CLOSURE_*`、`DECORATOR_*`、`BYTECODE_*`、`FINGERPRINT_*`）全部标记为**废弃**，不属于 2A。

---

## 8. 未证明项

以下全部为 `NOT PROVEN`：

1. SQLite Trigger 中的 `date()`、`julianday('now')`、`NOT GLOB`、`json_type` 未在 3.43.1 上执行验证；
2. SQLite 对非法日历日期、非 UTC 偏移字符串的处理未逐项验证；
3. `MigrationRunner` 对 002/003 的加载未执行；
4. `skill-artifact-v1` golden hash 未生成；
5. 项目当前是否存在显式依赖锁文件，未确认；
6. 依赖锁文件能否解析出 `name/version/artifact_digest`，未确认；
7. `SkillSpec.version` 的承载方式（字段或 `SnapshotSkillSpec`）未决策；
8. `source_files` 清单对现有 Skill 的实际覆盖，未确认；
9. Windows 上 `realpath`、符号链接、junction 的行为未逐项验证；
10. 文件读取到摘要计算之间的 TOCTOU 窗口未消除；
11. `skill-artifact-v1` 只能证明制品内容变化，不能证明运行期无副作用；
12. LCJ 是否能通过纯函数适配器进入 2A，未证明；
13. LCJ 当前不满足 2A 只读/纯计算准入；
14. 现有 263 个测试是否全部保持通过，未执行；
15. Python `TaskStatus` 缺少 `approved`，未修复；
16. `task_plan.created_at` / `TaskExecutor._now_iso()` 本地时间问题未修复；
17. 操作系统级隔离（进程/容器/文件系统/网络/资源）未设计；
18. 2A 不执行生产 Skill，因此不存在“已隔离执行”的证据。

---

## 9. 结论

```text
Algorithm Spec：DESIGN COMPLETE
Runtime verification：NOT PROVEN
2A production eligibility：BLOCKED
```

本文件不授予编码许可。
