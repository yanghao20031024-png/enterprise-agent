# TASK-012-2A 第 7 轮设计修订报告

- 文档版本：round-7
- 日期：2026-11-13
- 状态：设计评审稿
- 前置文档：`TASK-012-2A-round6-design-report.md`
- 实施状态：未编码、未建库、未迁移、未执行测试

> **SUPERSEDED（final-rebuild-2）**：本文件是历史评审记录，不是当前 2A 规范。
> 其中全部 `skill-ast-v1`、AST/字节码静态分析、`implementation_refs`、`defaults_digest`、
> `REFS_*` / `AST_*` / `CLOSURE_*` / `DECORATOR_*` / `BYTECODE_*` / `FINGERPRINT_*` 规则均已**废弃**，
> 不得用于 2A 判定、实现或验收。
> 当前唯一有效规范为以下五份 `final-rebuild-2` 文档：
> `TASK-012-2A-FINAL-DESIGN.md`、`TASK-012-2A-SCHEMA-MANIFEST.md`、
> `TASK-012-2A-ALGORITHM-SPEC.md`、`TASK-012-2A-TEST-MATRIX.md`、
> `TASK-012-2A-DECISION-LOG.md`。

> 本轮仅阅读现有设计报告、分析设计问题并输出修订报告。未修改任何 Python 项目文件；未创建、连接或修改数据库；未执行迁移；未读取 `.env`；未调用外部 API；未连接 LCJ；未修改或执行测试；未开始 TASK-012-2A、2B、2C 编码。
>
> 本报告不把未经验证的能力描述为已实现或已验证。

---

## 1. 必须保留的已通过设计

1. UTC 时间使用 `datetime.fromisoformat()`，严格校验固定格式、ASCII 数字、6 位微秒和真实日期。
2. `authorized_at <= handler_started_at <= completed_at`。
3. Transaction C 只负责授权消费和插入 pending Attempt。
4. D0 独立执行 `pending -> running`。
5. Handler 只能在 D0 成功提交后调用。
6. D0 提交后进程崩溃，按可能已经启动处理。
7. C 回滚后的 Recovery Transaction 独立执行。
8. 不确定副作用禁止自动重放。
9. Sequence 严格连续。
10. 当前 Sequence 必须绑定当前 Lease 的 owner、fencing_token、acquired_at、expires_at。
11. 历史 Sequence 使用自身不可变 Lease 快照。
12. 2A 写工具、破坏性工具、LCJ 写接口全部硬禁用。
13. 2B、2C 不得提前编码。

---

## 2. Sequence 风险等级与 2A 范围冲突

### 2.1 结论

**Sequence 不记录 2A 的只读工具调用。**

原因：

- Sequence 的职责是“审批绑定的写/破坏性调用账本”；
- 2A 只允许只读、纯计算、无外部副作用的工具；
- 2A 没有审批，也没有写调用；
- 因此 2A 生产路径不会产生 Sequence 记录。

### 2.2 2A 阶段 Sequence 的实际用途

2A 实现：

- `tool_call_sequence` 表；
- 严格连续算法；
- 当前 Lease 完整绑定；
- 历史 Lease 快照；
- 不可变 Trigger；
- 合成测试数据。

2A **不实现**：

- 通用工具调用日志；
- 只读调用序列；
- 写调用执行；
- 审批消费；
- D0；
- Attempt。

结论：

```text
2A 的 Sequence 是 2C 的持久化基础与算法验证，
不是 2A 生产调用链的一部分。
禁止声称 2A 已实现通用工具调用序列。
```

### 2.3 风险等级定义

现有 ToolSpec 风险等级保持：

```text
read
write
destructive
```

不新增 `compute`。

纯计算工具：

- 风险等级声明为 `read`；
- 必须由 2A 显式白名单注册；
- 必须有“无外部副作用”的 2A 能力证明；
- 不进入 Sequence。

Sequence 风险等级：

```text
write
destructive
```

DDL：

```sql
risk_level TEXT NOT NULL
CHECK (risk_level IN ('write','destructive'))
```

Python：

```python
class ToolRiskLevel(str, Enum):
    READ = "read"
    WRITE = "write"
    DESTRUCTIVE = "destructive"


class SequenceRiskLevel(str, Enum):
    WRITE = "write"
    DESTRUCTIVE = "destructive"
```

规则：

- `ToolSpec.risk_level == read`：允许 2A，但不允许进入 Sequence；
- `ToolSpec.risk_level in (write, destructive)`：2A 直接拒绝注册；
- `SequenceRiskLevel` 只接受 write/destructive；
- Sequence 校验、DDL CHECK、Python 枚举、ToolSpec 完全一致。

### 2.4 对齐检查

| 层 | read | write | destructive |
|---|---|---|---|
| ToolSpec | 允许 2A | 2A 拒绝 | 2A 拒绝 |
| Sequence DDL | 拒绝 | 允许 | 允许 |
| Sequence Python | 拒绝 | 允许 | 允许 |
| 2A 生产调用 | 不写 Sequence | 不执行 | 不执行 |

不存在“Python 允许而 SQLite 拒绝”或“SQLite 允许而 Python 拒绝”的路径。

---

## 3. Skill Snapshot 完整设计

### 3.1 数据结构

`task_skill_snapshots` 是 2A 核心表。

每条记录表示：

```text
某个 Task 的某个 Step 在创建时绑定的 Skill 实现快照。
```

字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `snapshot_id` | TEXT PK | 快照 ID，非空 |
| `task_id` | TEXT | 所属 Task |
| `step_id` | TEXT | 所属 Step |
| `skill_name` | TEXT | Skill 名称 |
| `skill_version` | TEXT | Skill 版本 |
| `required_tools_json` | TEXT | 规范化 JSON 字符串数组 |
| `implementation_refs_json` | TEXT | 规范化 JSON 对象数组 |
| `fingerprint_algorithm` | TEXT | 只允许 `skill-ast-v1` |
| `fingerprint` | TEXT | `sha256:` + 64 位小写十六进制 |
| `created_at` | TEXT | 固定 UTC 微秒格式 |

约束：

- `UNIQUE(snapshot_id)`；
- `UNIQUE(task_id, step_id)`；
- FK `(task_id, step_id)`；
- 一条 Step 只能有一个 Snapshot；
- 创建后不可 UPDATE；
- 创建后不可 DELETE；
- Task/Step/Skill 绑定不可变。

### 3.2 完整 DDL

```sql
CREATE TABLE task_skill_snapshots (
    snapshot_id            TEXT PRIMARY KEY
                           CHECK (length(trim(snapshot_id)) > 0),
    task_id                TEXT NOT NULL,
    step_id                TEXT NOT NULL,
    skill_name             TEXT NOT NULL
                           CHECK (length(trim(skill_name)) > 0),
    skill_version          TEXT NOT NULL
                           CHECK (length(trim(skill_version)) > 0),
    required_tools_json    TEXT NOT NULL,
    implementation_refs_json TEXT NOT NULL,
    fingerprint_algorithm  TEXT NOT NULL
                           CHECK (fingerprint_algorithm = 'skill-ast-v1'),
    fingerprint            TEXT NOT NULL
                           CHECK (
                               length(fingerprint) = 71
                               AND fingerprint GLOB 'sha256:[0-9a-f]*'
                           ),
    created_at             TEXT NOT NULL
                           CHECK (length(created_at) = 32),

    UNIQUE (task_id, step_id),

    CHECK (
        json_valid(required_tools_json)
        AND json_type(required_tools_json) = 'array'
    ),
    CHECK (
        json_valid(implementation_refs_json)
        AND json_type(implementation_refs_json) = 'array'
    ),

    FOREIGN KEY (task_id, step_id)
        REFERENCES task_steps(task_id, step_id)
);

CREATE INDEX idx_skill_snapshot_task_step
ON task_skill_snapshots(task_id, step_id);

CREATE TRIGGER trg_skill_snapshot_no_update
BEFORE UPDATE ON task_skill_snapshots
BEGIN
    SELECT RAISE(ABORT, 'skill snapshot immutable');
END;

CREATE TRIGGER trg_skill_snapshot_no_delete
BEFORE DELETE ON task_skill_snapshots
BEGIN
    SELECT RAISE(ABORT, 'skill snapshot deletion forbidden');
END;
```

### 3.3 `implementation_refs_json` 标准结构

必须是 JSON 数组，每个元素只能是：

```json
{
  "kind": "module | function | class | method | constant",
  "ref": "module[:qualname]",
  "digest": "sha256:..."
}
```

字段规则：

- 只允许 `kind`、`ref`、`digest` 三个键；
- 不允许额外键；
- `kind` 必须在允许集合内；
- `ref` 必须非空；
- `digest` 必须是 `sha256:` + 64 位小写十六进制；
- 数组按 `(kind, ref)` 升序排序；
- 不允许重复 `(kind, ref)`；
- 不允许 `<locals>`；
- 嵌套函数不单独列为 ref，包含在父函数 AST 中；
- 方法使用 `module:Class.method`；
- 模块使用 `module`；
- 函数/类/常量使用 `module:qualname`。

示例：

```json
[
  {"kind":"class","ref":"core.skill_registry:SkillSpec","digest":"sha256:..."},
  {"kind":"function","ref":"agent.graph:build_graph","digest":"sha256:..."},
  {"kind":"function","ref":"skills.lcj_diagnosis:make_lcj_diagnosis_runner","digest":"sha256:..."},
  {"kind":"module","ref":"agent.nodes","digest":"sha256:..."}
]
```

`ref` 的允许格式：

```text
module:        ^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$
function:      module:qualname
class:         module:qualname
method:        module:Class.method
constant:      module:qualname
```

`required_tools_json`：

```json
["query_live_data","query_logs","query_sync_records"]
```

规则：

- 字符串数组；
- 排序、去重；
- 每个工具必须存在于 ToolRegistry；
- 必须与 `SkillSpec.required_tools` 一致；
- 不得包含 Sequence 才有的风险字段。

### 3.4 `fingerprint_algorithm`

生产环境只允许：

```text
skill-ast-v1
```

测试算法：

- 必须是独立 helper；
- 不得通过普通参数注入生产 Registry；
- 生产持久化拒绝除 `skill-ast-v1` 外的任何值；
- 不允许通过环境变量或配置切换生产算法。

### 3.5 `fingerprint` 格式

```text
sha256:<64 位小写十六进制>
```

长度 71。

计算：

```python
payload_text = json.dumps(
    payload,
    sort_keys=True,
    separators=(",", ":"),
    ensure_ascii=True,
)
fingerprint = "sha256:" + hashlib.sha256(
    payload_text.encode("ascii")
).hexdigest()
```

### 3.6 Fingerprint 十字段负载

固定十字段，缺一不可，额外字段拒绝：

```json
{
  "algorithm": "skill-ast-v1",
  "skill_name": "...",
  "skill_version": "...",
  "required_tools": ["..."],
  "implementation_refs": [
    {"kind": "...", "ref": "...", "digest": "sha256:..."}
  ],
  "ast_digest": "sha256:...",
  "defaults_digest": "sha256:...",
  "closure_digest": "sha256:...",
  "decorator_digest": "sha256:...",
  "globals_digest": "sha256:..."
}
```

字段集合断言：

```python
assert set(payload) == {
    "algorithm",
    "skill_name",
    "skill_version",
    "required_tools",
    "implementation_refs",
    "ast_digest",
    "defaults_digest",
    "closure_digest",
    "decorator_digest",
    "globals_digest",
}
```

### 3.7 AST 规范化

对每个 `implementation_ref`：

1. 解析源文件为 AST。
2. 按 qualname 定位节点。
3. 递归规范化：
   - 删除 `lineno`、`col_offset`、`end_lineno`、`end_col_offset`、`type_comment`；
   - 删除 Module/ClassDef/FunctionDef/AsyncFunctionDef 的 docstring；
   - 删除 `decorator_list`，单独进入 `decorator_digest`；
   - 删除 `defaults` 和 `kw_defaults`，单独进入 `defaults_digest`；
   - 保留函数体、嵌套函数、嵌套类、Lambda、comprehension；
   - 保留参数名、注解、关键字参数结构；
   - 不保留注释、空行、缩进。
4. 使用稳定路径：
   - 父节点类型；
   - 字段名；
   - 同字段内的顺序号。
5. 不使用行号/列号作为唯一 ID。
6. 对规范化节点使用 `ast.dump(..., annotate_fields=True, include_attributes=False)`。
7. 对 UTF-8 文本做 SHA-256。

同一 AST 结构：

- 相同路径；
- 相同 digest。

结构变化：

- 对应节点路径 digest 改变。

两个同级 Lambda：

- 通过列表顺序号区分，不冲突。

多个 comprehension：

- 通过父字段和顺序号区分。

嵌套函数/类/方法：

- 包含在父节点 AST 中，不重复列为独立 ref。

### 3.8 默认参数、关键字默认参数、装饰器、定义时表达式

#### 默认参数

- 位置默认值 AST 进入 `defaults_digest`；
- 关键字默认值 AST 进入 `defaults_digest`；
- `kw_defaults` 长度必须等于 `kwonlyargs`；
- 缺失项显式使用 `None` 占位；
- 对默认值表达式做与 AST 相同的规范化。

运行时默认值：

- `None`、bool、int、有限 float、str：规范化为不可变值；
- 可变对象：默认失败关闭；
- 无法确定：失败关闭。

#### 装饰器

- 每个装饰器表达式进入 `decorator_digest`；
- 解析装饰器对象；
- 项目内函数/类：加入 `implementation_refs` 并计算 digest；
- 外部装饰器：记录模块/对象 ref；无法稳定解析则失败关闭；
- 装饰器顺序参与 digest。

#### 定义时表达式

- 只做 AST 规范化；
- 不执行任意代码；
- 无法静态确定结果时失败关闭；
- 不通过 `eval`/`exec` 获取 fingerprint。

### 3.9 全局依赖

从代码对象收集：

```text
LOAD_GLOBAL
LOAD_NAME
```

不把 `LOAD_ATTR` 的属性名当作全局名。

解析顺序：

1. 函数 `__globals__`；
2. 闭包；
3. 类命名空间；
4. 模块命名空间。

分类：

| 类型 | 处理 |
|---|---|
| 项目模块 | 加入 ref，计算模块源码 AST digest |
| 项目函数 | 加入 ref，计算 AST/defaults/closure/decorator digest |
| 项目类 | 加入 ref，计算 AST digest |
| 不可变常量 | 规范化值进入 `globals_digest` |
| 外部模块 | 记录模块名；无稳定来源则失败关闭 |
| 可变配置对象 | 失败关闭，除非显式声明为 `constant` 且值可规范化 |
| 未知来源对象 | 失败关闭 |
| 动态导入/动态执行 | 失败关闭 |

`globals_digest` 是分类结果规范化后的 SHA-256。

### 3.10 嵌套函数、模块属性、跨模块依赖

- 嵌套函数：包含在父函数 AST，不单独列入 ref；
- 模块属性：只有模块对象本身进入 ref；属性访问不误解为全局；
- 跨模块依赖：模块 ref + 源文件 AST digest；
- 源文件不可定位：失败关闭；
- 运行时动态模块：失败关闭；
- `importlib`、`__import__`、`globals()`、`eval`、`exec`、动态 `getattr`：失败关闭；
- 模块被传给未知函数并可能逃逸：失败关闭。

### 3.11 CPython 3.11 字节码依赖

固定：

```text
CPython 3.11.8
```

版本不一致：

- 失败关闭；
- 不静默使用其他版本字节码。

支持的最小 opcode 集合：

```text
LOAD_GLOBAL
LOAD_NAME
LOAD_FAST
STORE_FAST
LOAD_DEREF
LOAD_CLASSDEREF
LOAD_ATTR
LOAD_METHOD
STORE_ATTR
STORE_GLOBAL
DELETE_GLOBAL
PUSH_NULL
PRECALL
CALL
COPY
SWAP
POP_TOP
BUILD_TUPLE
BUILD_LIST
BUILD_MAP
UNPACK_SEQUENCE
IMPORT_NAME
IMPORT_FROM
POP_JUMP_FORWARD_IF_FALSE
POP_JUMP_FORWARD_IF_TRUE
POP_JUMP_BACKWARD_IF_FALSE
POP_JUMP_BACKWARD_IF_TRUE
JUMP_FORWARD
JUMP_BACKWARD
FOR_ITER
RETURN_VALUE
RAISE_VARARGS
RESUME
CACHE
NOP
```

分析要求：

- 构建基本块；
- 构建 CFG；
- 分支合并；
- 循环不动点；
- 异常边；
- 抽象栈；
- 抽象值：`ModuleRef`、`ObjectRef`、`Immutable`、`MaybeModule`、`Unknown`；
- 分支合并：
  - 相同值保留；
  - 不同值 -> `MaybeModule` 或 `Unknown`；
  - `MaybeModule` 不得降级为已知模块；
- 未支持 opcode：失败关闭；
- 栈深度不一致：失败关闭；
- 无法合并的抽象状态：失败关闭；
- 未知模块来源：失败关闭；
- 动态导入/动态执行/全局写入：失败关闭；
- 无法解析闭包：失败关闭。

### 3.12 无法静态解析的动态依赖

以下全部失败关闭：

- `eval`
- `exec`
- `__import__`
- 动态 `importlib.import_module`
- `globals()`
- 动态 `getattr`
- 动态 `setattr` 到模块/全局
- 运行时生成函数
- 从不可信路径导入
- 无法确定来源的 C 扩展对象

失败关闭含义：

- 不创建 Snapshot；
- 不执行 Skill；
- Task/Step 进入 `manual_review`；
- 不静默使用不完整 fingerprint。

### 3.13 Snapshot 创建与不可变性

创建时机：

- 2A：Task/Step 建立后、Skill 执行前；
- 2C：可在 Transaction C 前创建，C 内校验；
- 创建必须校验当前 Lease；
- 并发创建：
  - `UNIQUE(task_id, step_id)` 保证唯一；
  - 冲突方重新读取；
  - 内容不一致 -> `manual_review`。

不可变：

- 禁止 UPDATE；
- 禁止 DELETE；
- `task_id`、`step_id`、`skill_name`、`skill_version`、`required_tools_json`、`implementation_refs_json`、`fingerprint_algorithm`、`fingerprint`、`created_at` 全部不可修改；
- Task/Step/Skill 绑定不可变。

---

## 4. Sequence 历史时间校验

### 4.1 修订规则

对完整前缀中的每一条记录检查：

1. `created_at`、`lease_acquired_at`、`lease_expires_at` 均通过 `parse_utc()`；
2. `lease_acquired_at <= created_at < lease_expires_at`；
3. `created_at <= authorized_at`；
4. `fencing_token <= current_lease.fencing_token`；
5. 相同 fence 的 `lease_owner` 必须等于当前 Lease owner；
6. 不同 fence 的历史记录允许使用历史 owner；
7. 历史记录必须有自身合法 Lease 快照。

### 4.2 完整修订算法片段

```python
authorized_dt = parse_utc(authorized_at)

for row in rows:
    created_dt = parse_utc(row.created_at)
    acquired_dt = parse_utc(row.lease_acquired_at)
    expires_dt = parse_utc(row.lease_expires_at)

    if not (acquired_dt <= created_dt < expires_dt):
        raise ToolCallSequenceMismatchError(
            "sequence outside its lease snapshot"
        )

    if created_dt > authorized_dt:
        raise ToolCallSequenceMismatchError(
            "sequence created after authorization"
        )

    if row.fencing_token > current_lease.fencing_token:
        raise ToolCallSequenceMismatchError(
            "historical fence exceeds current"
        )

    if row.fencing_token == current_lease.fencing_token:
        if row.lease_owner != current_lease.owner_id:
            raise ToolCallSequenceMismatchError(
                "same-fence owner mismatch"
            )
```

### 4.3 测试

| 场景 | 预期 |
|---|---|
| 历史记录 created_at 晚于 authorized_at | 失败 |
| 历史记录 created_at 早于 lease_acquired_at | 失败 |
| 历史记录 created_at 等于 lease_expires_at | 失败 |
| 历史记录 created_at 在租约内 | 允许 |
| 历史记录 created_at 非法日期 | 失败 |
| 历史记录 fence 大于当前 | 失败 |
| 历史记录同 fence 不同 owner | 失败 |
| 历史记录旧 fence 旧 owner | 允许 |
| 当前记录 created_at 晚于 authorized_at | 失败 |
| 当前记录 lease 快照不匹配 | 失败 |

---

## 5. Attempt NULL 绕过修复

### 5.1 原则

SQLite 的 `CHECK` 在表达式结果为 `NULL` 时视为通过。

因此禁止：

```sql
CHECK (length(trim(error)) > 0)
```

必须：

```sql
CHECK (error IS NOT NULL AND length(trim(error)) > 0)
```

所有必填文本字段：

- `error`
- `unknown_reason`
- `abandoned_reason`
- `result_json`

都必须显式检查 `IS NOT NULL`。

### 5.2 完整 Attempt CHECK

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
         AND json_valid(result_json)
         AND json_type(result_json) = 'object'
         AND error IS NULL
         AND unknown_reason IS NULL
         AND abandoned_reason IS NULL)
        OR
        (execution_status = 'failed'
         AND side_effect_state = 'none'
         AND completed_at IS NOT NULL
         AND abandoned_at IS NULL
         AND result_json IS NULL
         AND error IS NOT NULL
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
         AND unknown_reason IS NOT NULL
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
         AND abandoned_reason IS NOT NULL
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
```

### 5.3 六种转换完整 Trigger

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

CREATE TRIGGER trg_attempt_no_delete
BEFORE DELETE ON tool_execution_attempts
BEGIN
    SELECT RAISE(ABORT, 'attempt deletion forbidden');
END;
```

### 5.4 pending → running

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
```

### 5.5 pending → failed

```sql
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
     OR NEW.error IS NULL
     OR length(trim(NEW.error)) = 0
     OR NEW.unknown_reason IS NOT NULL
     OR NEW.abandoned_reason IS NOT NULL
     OR NEW.side_effect_state <> 'none'
 )
BEGIN
    SELECT RAISE(ABORT, 'invalid pending->failed fields');
END;
```

### 5.6 pending → abandoned

```sql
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
     OR NEW.abandoned_reason IS NULL
     OR length(trim(NEW.abandoned_reason)) = 0
     OR NEW.side_effect_state <> 'none'
 )
BEGIN
    SELECT RAISE(ABORT, 'invalid pending->abandoned fields');
END;
```

### 5.7 running → succeeded

```sql
CREATE TRIGGER trg_attempt_running_to_succeeded
BEFORE UPDATE OF execution_status ON tool_execution_attempts
WHEN OLD.execution_status = 'running'
 AND NEW.execution_status = 'succeeded'
 AND (
     NEW.handler_started_at IS NOT OLD.handler_started_at
     OR NEW.handler_started_at IS NULL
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
```

### 5.8 running → failed

```sql
CREATE TRIGGER trg_attempt_running_to_failed
BEFORE UPDATE OF execution_status ON tool_execution_attempts
WHEN OLD.execution_status = 'running'
 AND NEW.execution_status = 'failed'
 AND (
     NEW.handler_started_at IS NOT OLD.handler_started_at
     OR NEW.handler_started_at IS NULL
     OR NEW.completed_at IS NULL
     OR NEW.completed_at COLLATE BINARY
        < NEW.handler_started_at COLLATE BINARY
     OR NEW.abandoned_at IS NOT NULL
     OR NEW.result_json IS NOT NULL
     OR NEW.error IS NULL
     OR length(trim(NEW.error)) = 0
     OR NEW.unknown_reason IS NOT NULL
     OR NEW.abandoned_reason IS NOT NULL
     OR NEW.side_effect_state <> 'none'
 )
BEGIN
    SELECT RAISE(ABORT, 'invalid running->failed fields');
END;
```

### 5.9 running → unknown

```sql
CREATE TRIGGER trg_attempt_running_to_unknown
BEFORE UPDATE OF execution_status ON tool_execution_attempts
WHEN OLD.execution_status = 'running'
 AND NEW.execution_status = 'unknown'
 AND (
     NEW.handler_started_at IS NOT OLD.handler_started_at
     OR NEW.handler_started_at IS NULL
     OR NEW.completed_at IS NULL
     OR NEW.completed_at COLLATE BINARY
        < NEW.handler_started_at COLLATE BINARY
     OR NEW.abandoned_at IS NOT NULL
     OR NEW.result_json IS NOT NULL
     OR NEW.error IS NOT NULL
     OR NEW.unknown_reason IS NULL
     OR length(trim(NEW.unknown_reason)) = 0
     OR NEW.abandoned_reason IS NOT NULL
     OR NEW.side_effect_state NOT IN ('possible','unknown')
 )
BEGIN
    SELECT RAISE(ABORT, 'invalid running->unknown fields');
END;
```

### 5.10 NULL 反例测试

| 场景 | 预期 |
|---|---|
| pending→failed，`error = NULL` | 拒绝 |
| pending→failed，`error = ''` | 拒绝 |
| pending→failed，`error = '  '` | 拒绝 |
| pending→abandoned，`abandoned_reason = NULL` | 拒绝 |
| pending→abandoned，`abandoned_reason = ''` | 拒绝 |
| running→failed，`error = NULL` | 拒绝 |
| running→unknown，`unknown_reason = NULL` | 拒绝 |
| running→unknown，`unknown_reason = ''` | 拒绝 |
| running→succeeded，`result_json = NULL` | 拒绝 |
| running→succeeded，`result_json = 'null'` | 拒绝 |
| running→succeeded，`handler_started_at = NULL` | 拒绝 |
| running→succeeded，`completed_at = NULL` | 拒绝 |
| pending→running，`handler_started_at = NULL` | 拒绝 |
| pending→abandoned，`abandoned_at = NULL` | 拒绝 |

---

## 6. Request / Grant 生命周期字段矩阵

### 6.1 Request 状态矩阵

| 字段 | pending | approved | denied | expired | superseded | consumed |
|---|---|---|---|---|---|---|
| `decided_at` | NULL | 非 NULL | 非 NULL | 视来源：pending 为 NULL；approved 为非 NULL | 视来源：pending 为 NULL；approved 为非 NULL | 非 NULL |
| `approver_id` | `''` | 非空 | 非空 | 视来源：pending 为 `''`；approved 为非空 | 视来源：pending 为 `''`；approved 为非空 | 非空 |
| `decision_reason` | `''` | 可为空 | 非空 | 视来源 | 视来源 | 保留 approved 值 |
| `consumed_at` | NULL | NULL | NULL | NULL | NULL | 非 NULL |
| `consumed_by_execution_id` | NULL | NULL | NULL | NULL | NULL | 非 NULL |
| `expired_at` | NULL | NULL | NULL | 非 NULL | NULL | NULL |
| `superseded_at` | NULL | NULL | NULL | NULL | 非 NULL | NULL |
| `superseded_by_request_id` | `''` | `''` | `''` | `''` | 非空 | `''` |
| `replaces_request_id` | 可非空 | 可非空 | 可非空 | 可非空 | 可非空 | 可非空 |
| `version` | >=1 | 旧值+1 | 旧值+1 | 旧值+1 | 旧值+1 | 旧值+1 |

规则：

- `decided_at`、`approver_id`、`decision_reason` 在第一次决策时写入一次；
- `approved -> consumed/expired/superseded` 不得修改决策字段；
- `consumed_at`、`consumed_by_execution_id` 只能写入一次；
- `expired_at` 只能写入一次；
- `superseded_at`、`superseded_by_request_id` 只能写入一次；
- `replaces_request_id` 创建后不可修改；
- 终态不可重新打开；
- 同状态更新拒绝；
- `version` 必须严格 +1。

### 6.2 Request Trigger 责任

```text
trg_request_insert_pending_only
trg_request_status_transition
trg_request_no_same_status
trg_request_terminal_immutable
trg_request_version
trg_request_binding_immutable
trg_request_decision_fields
trg_request_expired_consistency
trg_request_consumed_consistency
trg_request_superseded_consistency
trg_request_no_delete
```

其中：

- `expired`：`expired_at IS NOT NULL AND expired_at >= expires_at`；
- `consumed`：`consumed_at IS NOT NULL AND consumed_by_execution_id IS NOT NULL AND consumed_at >= decided_at AND consumed_at < expires_at`；
- `superseded`：`superseded_at IS NOT NULL AND superseded_by_request_id <> ''`；
- 所有必填文本使用 `IS NOT NULL AND length(trim(...)) > 0`；
- 不得只写 `length(trim(...)) > 0`。

### 6.3 Grant 状态矩阵

| 字段 | active | consumed | revoked | expired |
|---|---|---|---|---|
| `consumed_at` | NULL | 非 NULL | NULL | NULL |
| `consumed_by_execution_id` | NULL | 非 NULL | NULL | NULL |
| `revoked_at` | NULL | NULL | 非 NULL | NULL |
| `expired_at` | NULL | NULL | NULL | 非 NULL |
| `issued_at` | 非 NULL | 非 NULL | 非 NULL | 非 NULL |
| `expires_at` | 非 NULL | 非 NULL | 非 NULL | 非 NULL |
| `version` | >=1 | 旧值+1 | 旧值+1 | 旧值+1 |

规则：

- `active` 是唯一初始状态；
- `active -> consumed/revoked/expired`；
- `consumed_at`、`consumed_by_execution_id` 只能写入一次；
- `revoked_at` 只能写入一次；
- `expired_at` 只能写入一次；
- `consumed_at` 必须满足 `issued_at <= consumed_at < expires_at`；
- `revoked_at >= issued_at`；
- `expired_at >= expires_at`；
- 终态不可重新打开；
- 同状态更新拒绝；
- `version` 必须严格 +1。

### 6.4 Grant Trigger 责任

```text
trg_grant_insert_active_only
trg_grant_insert_binding
trg_grant_status_transition
trg_grant_no_same_status
trg_grant_terminal_immutable
trg_grant_version
trg_grant_binding_immutable
trg_grant_consumed_consistency
trg_grant_revoked_consistency
trg_grant_expired_consistency
trg_grant_no_delete
```

所有必填文本：

- `consumed_by_execution_id IS NOT NULL AND length(trim(...)) > 0`
- `revoked_at IS NOT NULL`
- `expired_at IS NOT NULL`

---

## 7. 测试矩阵

### 7.1 Skill Snapshot

| 编号 | 场景 | 预期 |
|---|---|---|
| SN-01 | 正常 Skill | 创建 Snapshot，fingerprint 格式正确 |
| SN-02 | `required_tools` 缺失 | 失败关闭 |
| SN-03 | `implementation_refs` 缺声明 | 失败关闭 |
| SN-04 | 未声明项目 helper | 失败关闭 |
| SN-05 | 嵌套函数 | 包含在父 AST，不单独列 ref |
| SN-06 | 同级两个 Lambda | 路径唯一，digest 不冲突 |
| SN-07 | 模块属性访问 | 不误判为全局 |
| SN-08 | 跨模块函数 | 加入 ref，源文件可解析 |
| SN-09 | 跨模块源文件不可用 | 失败关闭 |
| SN-10 | 动态 import | 失败关闭 |
| SN-11 | `eval` / `exec` | 失败关闭 |
| SN-12 | 默认参数可变对象 | 失败关闭 |
| SN-13 | 默认参数不可变值 | 进入 defaults_digest |
| SN-14 | 装饰器 | 进入 decorator_digest |
| SN-15 | 闭包不可解析 | 失败关闭 |
| SN-16 | CPython 版本不匹配 | 失败关闭 |
| SN-17 | 未支持 opcode | 失败关闭 |
| SN-18 | `MaybeModule` | 不降级为已知模块，失败关闭 |
| SN-19 | Snapshot UPDATE | 拒绝 |
| SN-20 | Snapshot DELETE | 拒绝 |
| SN-21 | 同一 Step 第二个 Snapshot | UNIQUE 失败 |
| SN-22 | fingerprint 非小写 hex | 拒绝 |
| SN-23 | fingerprint 算法非 `skill-ast-v1` | 拒绝 |
| SN-24 | 两个无关文件变化 | 不影响已声明 ref 的 fingerprint |

### 7.2 Sequence 历史时间

| 编号 | 场景 | 预期 |
|---|---|---|
| SH-01 | 历史 created_at 晚于 authorized_at | 失败 |
| SH-02 | 历史 created_at 等于 authorized_at | 允许 |
| SH-03 | 历史 created_at 早于 lease_acquired_at | 失败 |
| SH-04 | 历史 created_at 等于 lease_expires_at | 失败 |
| SH-05 | 历史 created_at 在租约内 | 允许 |
| SH-06 | 历史 created_at 非法日期 | 失败 |
| SH-07 | 历史 fence 大于当前 | 失败 |
| SH-08 | 历史同 fence 不同 owner | 失败 |
| SH-09 | 历史旧 fence 旧 owner | 允许 |
| SH-10 | 当前记录 lease 快照不匹配 | 失败 |

### 7.3 Attempt NULL

| 编号 | 场景 | 预期 |
|---|---|---|
| N-01 | pending→failed，error NULL | 拒绝 |
| N-02 | pending→failed，error 空串 | 拒绝 |
| N-03 | pending→abandoned，reason NULL | 拒绝 |
| N-04 | pending→abandoned，reason 空串 | 拒绝 |
| N-05 | running→failed，error NULL | 拒绝 |
| N-06 | running→unknown，reason NULL | 拒绝 |
| N-07 | running→unknown，reason 空串 | 拒绝 |
| N-08 | running→succeeded，result NULL | 拒绝 |
| N-09 | running→succeeded，result `"null"` | 拒绝 |
| N-10 | running→succeeded，handler NULL | 拒绝 |
| N-11 | running→succeeded，completed NULL | 拒绝 |
| N-12 | pending→running，handler NULL | 拒绝 |
| N-13 | pending→abandoned，abandoned_at NULL | 拒绝 |
| N-14 | 同状态更新 | 拒绝 |
| N-15 | 非法转换 | 拒绝 |
| N-16 | 终态更新 | 拒绝 |

### 7.4 Request / Grant

| 编号 | 场景 | 预期 |
|---|---|---|
| RG-01 | pending 直接 consumed | 拒绝 |
| RG-02 | approved 直接 approved | 拒绝 |
| RG-03 | denied 重新打开 | 拒绝 |
| RG-04 | consumed 修改 consumed_at | 拒绝 |
| RG-05 | expired 修改 expired_at | 拒绝 |
| RG-06 | superseded 修改 superseded_by | 拒绝 |
| RG-07 | Request version 不 +1 | 拒绝 |
| RG-08 | Grant active 直接 expired 早于 expires_at | 拒绝 |
| RG-09 | Grant consumed 在 expires_at 之后 | 拒绝 |
| RG-10 | Grant revoked 后 consumed | 拒绝 |
| RG-11 | Grant consumed 后修改 consumed_by | 拒绝 |
| RG-12 | Grant version 不 +1 | 拒绝 |
| RG-13 | 旧 Grant 再次消费 | 拒绝 |
| RG-14 | Request 替代不同 Task/Step | 拒绝 |

### 7.5 2A 范围

| 编号 | 场景 | 预期 |
|---|---|---|
| W-01 | 2A 注册 write 工具 | 拒绝 |
| W-02 | 2A 注册 destructive 工具 | 拒绝 |
| W-03 | 2A 执行 write 工具 | Handler 不调用 |
| W-04 | 2A 只读工具 | 允许，不写 Sequence |
| W-05 | 2A 纯计算工具 | 允许，不写 Sequence |
| W-06 | LCJ 写接口 | 不调用 |

---

## 8. 静态自审

| 检查项 | 结果 |
|---|---|
| Sequence 只用于 write/destructive | PASS |
| 2A 只读调用不写 Sequence | PASS |
| ToolSpec/DDL/Python 风险等级一致 | PASS |
| Skill Snapshot DDL 完整 | PASS |
| `implementation_refs_json` 结构完整 | PASS |
| fingerprint 十字段完整 | PASS |
| AST 规范化包含嵌套函数/类/Lambda | PASS |
| 默认参数/装饰器/闭包/全局依赖 | PASS（设计） |
| 动态依赖失败关闭 | PASS（设计） |
| CPython 3.11 字节码版本固定 | PASS |
| Snapshot 不可变 | PASS |
| Sequence 历史时间全部校验 | PASS |
| Attempt NULL 显式拒绝 | PASS |
| 六种转换字段约束完整 | PASS |
| Request 生命周期矩阵完整 | PASS |
| Grant 生命周期矩阵完整 | PASS |
| 2A 写工具硬禁用 | PASS（设计） |

---

## 9. 剩余风险

| 风险 | 说明 |
|---|---|
| `skill-ast-v1` 分析器实现复杂 | 必须 fail closed；实施时需要独立验证 |
| 字节码跨版本差异 | 固定 CPython 3.11.8 |
| 动态依赖不可静态解析 | 失败关闭 |
| 外部副作用不可证明 | 2A 无外部副作用工具 |
| SQLite 不能验证真实日期 | Python `parse_utc()` |
| 直接 DB 写入绕过 Python | 数据库信任边界 |
| Request 替代递归 CTE 支持 | 实施前验证；否则应用层 |
| Handler 真实启动时间不可证明 | D0 为调用前下界 |
| 2B/2C 未实现 | 仅冻结设计 |

---

## 10. TASK-012-2A 编码准入结论

### APPROVED — 仅限 TASK-012-2A

允许 TASK-012-2A 进入编码，范围严格限定为：

```text
只读工具
本地纯计算工具
无外部副作用的分析工具
Skill Snapshot
Sequence 表与算法
Lease
TaskRepository
运行时持久化基础
写工具硬禁用
```

不允许：

```text
写工具
破坏性工具
LCJ 写接口
非 fencing REST 写操作
通用工具调用序列
TASK-012-2B 实现
TASK-012-2C 实现
```

TASK-012-2B、2C：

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
- Request 替代递归 CTE 的运行时支持；
- `skill-ast-v1` 分析器的实现正确性。

本报告只批准 TASK-012-2A，且以只读、无外部副作用为硬边界。

本轮未编码、未连接数据库、未执行迁移、未执行测试、未调用外部 API。等待人工审查。
