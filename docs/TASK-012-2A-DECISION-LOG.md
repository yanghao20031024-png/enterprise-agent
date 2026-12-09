# TASK-012-2A 决策日志（设计冻结版）

- 版本：final-rebuild-2
- 日期：2026-11-13
- 最终状态：`NOT READY FOR HUMAN REVIEW`

> 状态：设计文档，不授予编码许可。
> 本文件只记录设计决策、冲突、取舍、未证明项和人工待决项。
> 本文件不是实施记录；本任务未修改任何 Python 项目文件，未创建/连接数据库，未执行迁移，未读取 `.env`，未调用外部 API，未连接 LCJ，未修改或执行测试。

---

## 0. 文档控制

### 0.1 五份最终文档

| 文件 | 作用 | 当前状态 |
|---|---|---|
| `docs/TASK-012-2A-FINAL-DESIGN.md` | 总纲、边界、阻塞项 | `final-rebuild-2 / NOT READY FOR HUMAN REVIEW` |
| `docs/TASK-012-2A-SCHEMA-MANIFEST.md` | 001/002/003 DDL、Trigger、SQLite 边界 | `final-rebuild-2 / Runtime verification: NOT PROVEN` |
| `docs/TASK-012-2A-ALGORITHM-SPEC.md` | 时间、Lease、Sequence、Snapshot、Fingerprint 算法 | `final-rebuild-2 / Runtime verification: NOT PROVEN` |
| `docs/TASK-012-2A-TEST-MATRIX.md` | 可逐项执行的测试矩阵 | `final-rebuild-2 / Execution: NOT RUN` |
| `docs/TASK-012-2A-DECISION-LOG.md` | 本文件：冲突与决策 | `final-rebuild-2 / Human decisions pending` |

### 0.2 决策状态标记

| 标记 | 含义 |
|---|---|
| `CONFIRMED` | 有历史文档或当前源码直接支持，设计与之一致 |
| `REVISED` | 历史设计存在冲突或漏洞，本文件明确修改并给出理由 |
| `CONFLICT` | 历史文档/源码互相矛盾，尚未由人工裁决；当前采用保守方案 |
| `MISSING` | 历史文档或源码没有提供必要内容 |
| `NOT PROVEN` | 无法通过只读材料证明；必须通过实施、原型或人工确认 |
| `DEFERRED` | 明确不属于 2A，移交 2B/2C |

### 0.3 本轮可读取材料

已实际读取并用于设计：

- `docs/TASK-012-2A-round6-design-report.md`
- `docs/TASK-012-2A-round7-design-report.md`
- `docs/TASK-012-2A-FINAL-DESIGN.md`
- `docs/TASK-012-2A-SCHEMA-MANIFEST.md`
- `docs/TASK-012-2A-ALGORITHM-SPEC.md`
- `docs/TASK-012-2A-TEST-MATRIX.md`
- `runtime/migrations/001_init.sql`
- `runtime/migrations.py`
- `runtime/sqlite_store.py`
- `runtime/uow.py`
- `core/registry.py`
- `core/skill_registry.py`
- `core/task_models.py`
- `core/task_executor.py`
- `core/executor.py`
- `core/task_checkpoint.py`
- `skills/lcj_diagnosis.py`
- `agent/graph.py`
- `agent/nodes.py`
- `tools/registry.py`

### 0.4 不可读取或不可确认的材料

| 材料 | 状态 | 影响 |
|---|---|---|
| TASK-012 第 1–5 轮设计报告 | `MISSING` | 早期 Sequence/Approval/Skill 设计无法逐字追溯 |
| TASK-012-2A 早期补充设计原文 | `MISSING` | 只能以 round6/round7/FINAL-DESIGN 的引用为准 |
| `main.py` | 未读取 | 默认分析器副作用只依据 `agent/nodes.py` 文档字符串，`NOT PROVEN` |
| `llm_service.py` | 未读取 | DeepSeek 调用细节 `NOT PROVEN` |
| `database.py` / `enterprise_agent.db` | 未读取/未连接 | 业务库状态 `NOT PROVEN` |
| `.env` | 未读取 | 密钥/生产配置 `NOT PROVEN` |
| 真实 LCJ 系统 | 未连接 | 真实副作用 `NOT PROVEN` |
| CPython 3.11.8 原型运行 | 未执行 | AST/opcode/指纹行为 `NOT PROVEN` |
| SQLite 3.43.1 实际 DDL 执行 | 未执行 | Trigger/FK/GLOB 行为 `NOT PROVEN` |
| 现有 263 个测试 | 未执行 | 回归状态 `NOT PROVEN` |

---

## 1. 最高优先级决策摘要

| ID | 主题 | 决策 | 状态 |
|---|---|---|---|
| D-01 | Sequence 的 `risk_level` 与 2A 只读范围 | 保留 `write/destructive`；2A 不写生产 Sequence | `REVISED` |
| D-02 | Fingerprint 算法 | `skill-artifact-v1` 十字段；只证明制品内容 | `REVISED` |
| D-03 | `implementation_refs_json` | 已从 2A 删除 | `DEPRECATED` |
| D-04 | `required_tools` | 保留在 artifact payload；排序去重 | `REVISED` |
| D-05 | `defaults_digest` | 已从 2A 删除 | `DEPRECATED` |
| D-06 | `closure_digest` | 已从 2A 删除 | `DEPRECATED` |
| D-07 | `decorator_digest` | 已从 2A 删除 | `DEPRECATED` |
| D-08 | `globals_digest` | 已从 2A 删除 | `DEPRECATED` |
| D-09 | Sequence `authorized_at` | 新增列、CHECK、Trigger 绑定、逐行校验 | `REVISED` |
| D-10 | 历史行时间校验 | 每个前缀行都校验，不只当前行 | `CONFIRMED` |
| D-11 | 严格连续 | 允许一次只追加一行；禁止跳写 | `REVISED` |
| D-12 | 当前行判定 | 仅当目标数 == 已有行数时最后一行才是当前行 | `REVISED` |
| D-13 | Attempt NULL 绕过 | 所有条件字段显式 `IS NOT NULL` | `REVISED` |
| D-14 | fingerprint GLOB | 精确长度 + 前缀 + `NOT GLOB '*[^0-9a-f]*'` | `REVISED` |
| D-15 | 初始状态保护 | Trigger 强制 Task/Step pending、Lease fence=1 | `REVISED` |
| D-16 | Lease 同 owner 重获 | 允许新 `acquired_at` + fence+1 | `REVISED` |
| D-17 | 002/003 Trigger 顺序 | Sequence 相关删除保护放在 003 | `REVISED` |
| D-18 | 2A/2B/2C 边界 | 2A 不做 Approval/Grant/Attempt/Transaction C | `CONFIRMED` |
| D-19 | `TaskStatus.approved` | DDL 有、Python 枚举无；`CONFLICT` 待人工裁决 | `CONFLICT` |
| D-20 | 本地时间 | `TaskPlan`/`TaskExecutor` 的 `datetime.now()` 不得进入 2A 持久化 | `REVISED` |
| D-21 | LCJ 2A 可执行性 | 默认 runner 不可在 2A 执行 | `CONFIRMED` |
| D-22 | 迁移加载 | 默认仍只加载 001；2A 显式加载 001–003 | `CONFIRMED` |
| D-23 | D0 与 Transaction C | D0 独立事务，Handler 只能在 D0 提交后执行 | `CONFIRMED` |
| D-24 | 审计只追加 | 禁止 UPDATE/DELETE | `CONFIRMED` |
| D-25 | 未知副作用 | 不自动重放；授权至多一次 | `CONFIRMED` |
| D-26 | `skill-artifact-v1` | 取代 `skill-ast-v1`；只证明制品内容 | `REVISED` |
| D-27 | Lease 精确 fence | 接管/重获恰好 `OLD + 1`；续期不变 | `REVISED` |
| D-28 | Task/Step 终态 | 终态后禁止全部业务更新 | `REVISED` |
| D-29 | 删除策略 | Task/Step/Lease/Snapshot/Sequence/Audit 禁止删除 | `REVISED` |
| D-30 | 2A 范围 | 只做持久化基础设施，不执行生产 Skill | `CONFIRMED` |
| D-31 | 时间/时区 | 只接受 32 字符 UTC；不猜测本地时间 | `REVISED` |

---

## 2. 逐项决策

### D-01 Sequence `risk_level` 与 2A 只读范围

**问题**

`tool_call_sequence.risk_level` 的历史 DDL 只允许：

```sql
CHECK (risk_level IN ('write','destructive'))
```

但 TASK-012-2A 的范围是只读/纯工具，`core/registry.py` 的 `RiskLevel` 是：

```python
RiskLevel = Literal["read", "write", "destructive"]
```

若 2A 只允许 `read`，则 Sequence 表永远不能写入；若把 `read` 加入 Sequence，则 Sequence 的“获准写入”语义被破坏。

**历史依据**

- round6 §Sequence DDL：`risk_level IN ('write','destructive')`。
- FINAL-DESIGN §7.1：Sequence 只记录获准的 `write`/`destructive` 调用。
- FINAL-DESIGN §7.2：2A 生产路径不写 Sequence。

**决策**

1. 保持历史 DDL：`risk_level` 只允许 `write` / `destructive`。
2. 不新增 `compute` 风险等级。
3. 2A 的只读工具仍使用 `read`。
4. 2A 生产路径**不写** `tool_call_sequence`。
5. 2A 只建立表、索引、Trigger、校验算法和合成测试夹具。
6. 合成测试可以伪造 `write`/`destructive` 行，以验证表与算法；不得把测试夹具当成生产授权。
7. 2B/2C 才把 Approval/Grant/Attempt 与 Sequence 绑定。

**理由**

- 不降低历史安全标准。
- 不把只读调用伪装成“获准写入”。
- 保持 2A 的安全边界：2A 没有写入型工具，因此没有生产 Sequence。
- 若未来给只读调用建立执行序列，必须另设 `read` 序列表或新算法，不能复用本表。

**风险**

- 2A 的 Sequence 只经过 synthetic 测试，生产路径 `NOT PROVEN`。
- 任何把 2A 只读工具写入 Sequence 的实现都违反本决策，必须拒绝。

**人工确认**

- 是否接受“2A 建立 Sequence 表但生产不写”。
- 是否要求 2A 完全不创建 Sequence 表，只做 002。

---

### D-02 Fingerprint 算法（`skill-artifact-v1`）

状态：`REVISED`（取代 final-rebuild-1 的 `skill-ast-v1` 十字段决策）

**问题**

旧方案试图用 Python AST/字节码静态分析证明“任意 Skill 代码没有副作用”。
该目标不可达，且会把“制品身份”误当成“安全证明”。

**决策**

采用 `skill-artifact-v1`，payload 恰好十字段：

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

**理由**

- 只声称可证明的事实：文件字节、锁文件字节、声明元数据；
- 避免把静态分析结论当作沙箱；
- 文件字节摘要可复算、可审计、跨机器确定；
- 依赖锁摘要绑定依赖集合；
- Python 实现/版本固定减少运行时漂移；
- `canonicalization` 显式版本化，防止语义悄悄变化。

**明确不声称**

- 不声称代码无副作用；
- 不声称无网络/文件/数据库/环境变量访问；
- 不声称无动态导入；
- 不声称已隔离；
- 不声称已授权。

**后果**

- 注释、空白、docstring 的字节变化都会改变 fingerprint（与旧 AST 方案不同）；
- 任何源文件字节变化都会触发 drift；
- 依赖锁变化会触发 drift；
- 算法升级必须新 Snapshot，不得原地重算；
- `skill-ast-v1` 相关字段与错误码全部废弃。

**人工确认**

- HD-04：`SkillSpec.version` 是由字段承载还是由 `SnapshotSkillSpec` 承载；
- HD-05：项目依赖锁文件选型与是否存在；
- HD-09：`source_files` 清单由谁维护、如何评审。

---

### D-03 `implementation_refs_json` 严格三键

> **DEPRECATED（final-rebuild-2）**：本节仅保留标题作为历史索引；原 AST/字节码规则已删除，不再属于 2A 规范。当前规则见 D-02、D-26。

### D-04 `required_tools`

**决策（final-rebuild-2）**

- `required_tools` 保留在 artifact payload；
- 必须是字符串数组；
- 不允许空字符串/纯空白；
- 不允许重复；
- 按 UTF-8 字节排序；
- 必须与 `SkillSpec.required_tools` 完全一致；
- 每个 Tool 必须已在 ToolRegistry 注册；
- 2A 只允许 read-only 工具；
- 与 AST/refs 无关。

### D-05 `defaults_digest`

> **DEPRECATED（final-rebuild-2）**：本节仅保留标题作为历史索引；原 AST/字节码规则已删除，不再属于 2A 规范。当前规则见 D-02、D-26。

### D-06 `closure_digest`

> **DEPRECATED（final-rebuild-2）**：本节仅保留标题作为历史索引；原 AST/字节码规则已删除，不再属于 2A 规范。当前规则见 D-02、D-26。

### D-07 `decorator_digest`

> **DEPRECATED（final-rebuild-2）**：本节仅保留标题作为历史索引；原 AST/字节码规则已删除，不再属于 2A 规范。当前规则见 D-02、D-26。

### D-08 `globals_digest`

> **DEPRECATED（final-rebuild-2）**：本节仅保留标题作为历史索引；原 AST/字节码规则已删除，不再属于 2A 规范。当前规则见 D-02、D-26。

### D-09 Sequence `authorized_at`

**问题**

round6 的 Sequence DDL 没有 `authorized_at`；FINAL-DESIGN §7.3 和 round7 要求绑定授权时间。

**决策**

新增列：

```sql
authorized_at TEXT NOT NULL
  CHECK (
    length(authorized_at) = 32
    AND authorized_at GLOB
      '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
  )
```

并增加：

```sql
CHECK (created_at <= authorized_at)
CHECK (authorized_at >= lease_acquired_at)
CHECK (authorized_at < lease_expires_at)
```

Trigger 同时要求：

```text
NEW.authorized_at >= l.acquired_at
NEW.authorized_at < l.lease_expires_at
```

Python：

- 历史行：`created_at <= authorized_at < lease_expires_at`；
- 当前行/新行：`authorized_at` 位于当前 Lease，且 `authorized_at <= now`；
- 当前行还要求 `created_at <= authorized_at`。

**状态**

`REVISED`：补齐 round6 缺失字段。

**理由**

- 授权时间必须与创建时间、Lease 窗口分离。
- 不能把 `authorized_at` 等同于 `created_at`。
- D0 的 `handler_started_at` 是另一个时间，不能复用。

**测试**

SEQ-127..133、SEQ-219A..219E。

---

### D-10 历史行时间校验

**决策**

`validate_sequence_prefix()` 读取全部行后，对每个前缀行执行：

```python
created = parse_utc(row.created_at)
acquired = parse_utc(row.lease_acquired_at)
expires = parse_utc(row.lease_expires_at)
authorized = parse_utc(row.authorized_at)
if not (acquired <= created < expires): fail
if created > authorized: fail
if not (acquired <= authorized < expires): fail
if created > parse_utc(now): fail  # 不允许未来记录
```

同一 Lease 内还要求：

```python
if next.lease_expires_at < prev.lease_expires_at: fail  # 续期不能回退
if next.created_at < prev.created_at: fail              # 调用顺序不能倒序
```

不只校验最后一行。

**状态**

`CONFIRMED`：round7 明确要求逐行。

**反例**

- 只校验最后一行 -> 可篡改历史行 2 的参数/时间。
- 只校验最大索引 -> 可跳号插入。

---

### D-11 严格连续与一次一行

**问题**

早期规则允许 `target=3`、DB 只有 index 1 时“补齐 2、3”；这与“严格连续”和“一次事务最多新增一个逻辑调用”冲突。

**决策**

- `call_index` 从 1 开始，严格连续；
- 缺少任何中间索引 -> `SEQUENCE_TARGET_GAP`；
- 一次事务最多追加一个逻辑调用；
- `target=3`、DB 只有 1 -> 失败；
- `target=3`、DB 为空 -> 失败；
- `target=3`、DB 有 1、2 -> 允许追加 3；
- `target=2`、DB 有 1、2、3 -> `SEQUENCE_TARGET_SHORTER`；
- 未来记录 -> 失败。

**状态**

`REVISED`：采用 round6/round7 的严格版本，废弃早期“补齐”版本。

**SQLite 边界**

Trigger 只能保证“新行是当前 MAX+1”；无法保证“一次事务只一行”。后者由 Python 的 `validate_sequence_prefix()` 保证。

**测试**

SEQ-101..104、SEQ-202/202A。

---

### D-12 当前行判定

**问题**

如果目标列表比已有行多，已有最后一行只是历史行，不应要求它绑定当前 Lease；否则正常追加会被误拒。

**决策**

```python
existing_count = len(rows)
if rows and existing_count == len(calls):
    validate_current_row(rows[-1], current)
    validate_current_lease(current, now)
    validate_current_authorized(rows[-1], current, now)
```

仅当 `existing_count == len(calls)` 时最后一行是当前行。

**状态**

`REVISED`：修复“追加时误把历史行当当前行”的漏洞。

---

### D-13 Attempt NULL 绕过

**问题**

SQLite 三值逻辑下：

```sql
CHECK (length(trim(error)) > 0)
```

当 `error IS NULL` 时结果为 `NULL`，CHECK 通过，造成绕过。

**决策**

所有“必须有内容”的字段使用：

```sql
CHECK (column IS NOT NULL AND length(trim(column)) > 0)
```

至少包括：

- `error`
- `unknown_reason`
- `abandoned_reason`
- `result_json`（成功时 `IS NOT NULL`）
- `handler_started_at` / `finished_at`（按状态）

**状态**

`REVISED`：round7 已指出，本设计统一为显式 `IS NOT NULL`。

**范围**

Attempt 属于 2C；2A 只冻结规则，不创建 Attempt 表。

---

### D-14 Fingerprint GLOB

**问题**

```sql
fingerprint GLOB 'sha256:[0-9a-f]*'
```

中的 `*` 匹配任意字符，包括 `!`、空格、非 hex，导致格式绕过。

**决策**

使用：

```sql
length(fingerprint) = 71
AND substr(fingerprint, 1, 7) = 'sha256:'
AND substr(fingerprint, 8) NOT GLOB '*[^0-9a-f]*'
```

**状态**

`REVISED`：FINAL-DESIGN §9.2 已冻结。

**SQLite 证明**

- 65 字符 hex 通过该 CHECK；
- 64 字符 hex + `!` 被 `NOT GLOB` 拒绝；
- 大写 hex 被拒绝；
- 长度 72 被拒绝；
- 非 `sha256:` 前缀被拒绝。

**限制**

SQLite 不能证明 digest 与源码一致；Python 重算。

---

### D-15 初始状态保护

**决策**

Trigger 强制：

- Task 初始 `status='pending' AND version=1`；
- Step 初始 `status='pending'`；
- Lease 初始 `fencing_token=1`；
- Snapshot 创建后不可更新/删除；
- Audit 只追加。

**状态**

`REVISED`：防止直接 SQL 插入 `running`/`success` 绕过状态机。

**测试**

TASK-001..025、STEP-001..016、LEASE-S-001..015、AUD-001..006。

---

### D-16 Lease 同 owner 重获

**问题**

旧 Trigger 只允许“续期”或“不同 owner 接管”，不允许同一 owner 在租约过期后重新获取并增加 fence，导致 owner 无法在崩溃后恢复。

**决策**

更新 Trigger 允许：

1. 续期：同 owner、同 `acquired_at`、同 fence，只延长 `lease_expires_at`；
2. 同 owner 重获：新 `acquired_at`，fence 严格 +1；
3. 不同 owner 接管：`now >= old.lease_expires_at`，fence 严格 +1，新 `acquired_at >= old.lease_expires_at`。

**状态**

`REVISED`：修复 Trigger 过严。

**风险**

- Trigger 不能读取 `now`；`now` 由 Python 传入并校验。
- 直接 SQL 可以伪造未来 `acquired_at`；Python 必须校验 `now >= acquired_at`。

---

### D-17 002/003 Trigger 顺序

**问题**

002 创建 Snapshot 时还不能引用 `tool_call_sequence`，因为 003 才创建它。

**决策**

- 002：Snapshot/Task/Step/Lease/Audit 的 Trigger；
- 003：Sequence 表、Trigger，以及依赖 Sequence 的 Task/Step/Lease 删除保护。

**状态**

`REVISED`：修复迁移顺序导致的未定义表引用。

**测试**

MIG 相关；在 002 单独执行时不引用 003 对象。

---

### D-18 2A/2B/2C 边界

**2A**

- SQLite 独立运行时库；
- 迁移 002/003；
- Task/Step 持久化；
- Lease/fencing；
- Sequence 表/算法；
- Skill Snapshot/指纹；
- 只读/纯工具；
- 不执行 write/destructive；
- 不创建生产 Sequence；
- 不实现 Approval/Grant/Attempt/ExecutionLedger/Transaction C。

**2B**

- `approval_requests`；
- `grants`；
- ApprovalManager；
- 一次性 Grant；
- Request/Grant 生命周期；
- ToolExecutor 最终门禁。

**2C**

- `tool_execution_attempts`；
- ExecutionLedger；
- Transaction C；
- D0；
- 恢复事务；
- 未知副作用处理；
- 迟到结果。

**状态**

`CONFIRMED`：FINAL-DESIGN §3。

**禁止**

- 2A 不得提前实现 Approval/Grant/Attempt。
- 2B 不得绕过 ToolExecutor。
- 2C 不得自动重放未知副作用。

---

### D-19 `TaskStatus.approved` 冲突

**问题**

`001_init.sql` 的 `tasks.status` CHECK 允许 `approved`，但 `core/task_models.py` 的 `TaskStatus` 枚举不包含 `approved`。

**当前决策**

- DDL 保留 `approved`，因为 2B 需要。
- 2A `TaskRepository` 只写其子集，不写 `approved`。
- 2A 读取到 `approved` 时必须保留原值，不得映射成未知状态。
- Python 枚举是否补齐 `approved`，由人工裁决。

**状态**

`CONFLICT`：源码与 DDL 不一致。

**人工确认**

- 选择 A：在 `TaskStatus` 增加 `approved`，并补测试。
- 选择 B：2A 只用字符串状态，不依赖枚举；但类型安全下降。
- 选择 C：修改 DDL 移除 `approved`；这会破坏 2B 设计，不推荐。

---

### D-20 本地时间冲突

**问题**

- `TaskPlan.created_at` 使用 `datetime.now().isoformat()`；
- `TaskExecutor._now_iso()` 使用 `datetime.now().isoformat()`。

这些是本地时间，不带时区，不满足 32 字符 UTC 格式。

**决策**

- 2A 持久化不得直接使用这两个值。
- 所有 2A 写入使用 `format_utc(datetime.now(timezone.utc))`。
- 读取旧本地时间字符串必须失败 `UTC_TIME_*`，不得猜测时区。
- 不修改现有 `TaskPlan`/`TaskExecutor` 的时间函数，除非另立任务。

**状态**

`REVISED`。

**风险**

- 现有内存路径与持久化路径时间格式不同；迁移/适配需要单独设计。

---

### D-21 LCJ 2A 可执行性

**事实**

- `skills/lcj_diagnosis.py` 的 runner 闭包 `cached_graph` 是可变 dict；
- `agent/nodes.py` 默认分析器 `import main` / `import llm_service`；
- 文档字符串说明 `main` 可能 `init_db()`、读取 `.env`；
- `llm_service` 可能调用 DeepSeek；
- `_default_evidence_reviewer` 抛 `NotImplementedError`。

**决策**

- LCJ 默认 runner 不得在 2A 执行。
- 允许静态 Snapshot 分析，但默认 runner 会因 `MUTABLE_CLOSURE` 或 `FORBIDDEN_MODULE` 失败。
- 2A 不调用外部 API、不连接真实 LCJ、不读取 `.env`。
- 若未来需要 LCJ 2A 执行，必须提供显式纯函数适配器、移除可变缓存、隔离外部依赖。

**状态**

`CONFIRMED`（基于已读源码）；`NOT PROVEN`（`main.py`/`llm_service.py` 未读）。

---

### D-22 迁移加载

**决策**

- `load_default_migrations()` 保持只返回 001；
- 新增 `load_2a_migrations()` 返回 001、002、003；
- 2A 测试/运行时显式使用 2A loader；
- 不修改 001 已发布内容；
- 不改变现有 263 个测试的默认 schema_version。

**状态**

`CONFIRMED`：`runtime/migrations.py` 当前 `_MIGRATION_FILE` 只指向 001。

**风险**

- 若实施时把 002/003 加入默认 loader，会改变现有测试预期；必须拒绝。

---

### D-23 D0 与 Transaction C

**决策**

Transaction C（2C）：

1. 消费授权；
2. 消费 Grant/Request；
3. 插入 `pending` Attempt；
4. 写审计；
5. 更新 Task/Step；
6. 一次 `BEGIN IMMEDIATE`；
7. 任一失败全部回滚。

D0（2C）：

1. 独立 `BEGIN IMMEDIATE`；
2. `pending -> running`；
3. 写 `handler_started_at`；
4. `side_effect_state='unknown'`；
5. `state_version+1`；
6. `rowcount == 1`；
7. COMMIT 后才允许 Handler。

**状态**

`CONFIRMED`：round7/FINAL-DESIGN。

**禁止**

- 不得把 `handler_started_at` 设为 `authorized_at`。
- 不得在 C 中调用 Handler。
- 不得在 D0 失败后执行 Handler。
- 不得自动重放未知副作用。

---

### D-24 审计只追加

**决策**

- `audit_events` 只允许 INSERT；
- 禁止 UPDATE；
- 禁止 DELETE；
- 2A 写入的审计事件必须使用 UTC 时间；
- 审计失败是否阻断主操作：当前设计为同一事务内阻断；人工需确认。

**状态**

`CONFIRMED`（不可变性）；审计失败策略 `CONFLICT`/待确认。

**人工确认**

- 审计写入失败时，主操作应回滚还是继续？当前选择回滚（fail-closed）。

---

### D-25 未知副作用与授权语义

**决策**

- 未知副作用永不自动重放；
- 外部副作用不是 exactly-once；
- 授权是 at-most-once；
- 已消费授权 + 结果不明 -> `manual_review`；
- 不把 Grant 放入普通 `input_data` 或 Checkpoint；
- 只有 ApprovalManager 签发 Grant；
- ToolExecutor 是最终权限检查点。

**状态**

`CONFIRMED`：TASK-011 确认要求。

**范围**

2C 实现；2A 只冻结原则。

### D-26 `skill-artifact-v1` 取代 `skill-ast-v1`

**决策**

- 2A 唯一 Fingerprint 为 `skill-artifact-v1`；
- 十字段：`algorithm`、`skill_name`、`skill_version`、`required_tools`、`source_files`、`dependency_lock`、`declared_dependencies`、`python_implementation`、`python_version`、`canonicalization`；
- 文件摘要来自真实字节；
- 路径必须相对 POSIX、拒绝绝对/盘符/反斜杠/`..`/空段/NUL/符号链接逃逸；
- 排序按路径 UTF-8 字节；
- `canonical_json` 后 SHA-256；
- 只证明制品内容，不证明无副作用。

**状态**

`REVISED`；`skill-ast-v1` 全部标记为 `DEPRECATED`。

### D-27 Lease Trigger 精确 fence + 1

**决策**

- 新租约/接管：`NEW.fencing_token = OLD.fencing_token + 1`，不允许跳号；
- 续期：fence、`acquired_at` 不变，`lease_expires_at` 严格增加且晚于 `now`；
- 释放：fence、`acquired_at` 不变，`lease_expires_at` 严格缩短且不晚于 `now`；
- 已过期 Lease 不允许原地续期；
- 数据库 Trigger 直接拒绝，不依赖 Python。

**状态**

`REVISED`。

### D-28 Task/Step 终态不可变

**决策**

- Task 终态：`success`、`partial`、`failed`、`denied`；
- Step 终态：`success`、`failed`、`skipped`；
- 终态后禁止所有业务字段更新；
- 不设纯审计更新例外；
- 字段组合由 Trigger 强制；
- 直接 SQL 绕过必须被拒绝。

**状态**

`REVISED`。

### D-29 禁止删除历史

**决策**

- Task/Step/Lease/Snapshot/Sequence/Audit 永久保留；
- 001 `ON DELETE CASCADE` 因父表 Trigger 无条件 ABORT 而失效；
- 测试清理只删除临时数据库文件；
- 不提供删 Task 留历史的路径。

**状态**

`REVISED`。

### D-30 2A 仅持久化基础设施

**决策**

- 2A 不执行生产 Skill；
- 2A 不提供沙箱；
- 2A 只允许设计/合成数据；
- 生产 Skill 执行必须另行评审运行时隔离。

**状态**

`CONFIRMED`（对齐最新人工要求）。

### D-31 时间与时区

**决策**

- 2A 持久化只接受 `format_utc()` 生成的 32 字符 UTC；
- 不猜测本地时间；
- 无法转换或拒绝的旧字段不得写入；
- `TaskPlan.created_at` / `TaskExecutor._now_iso()` 的本地时间不得直接进入 2A。

**状态**

`REVISED`；实现修复未执行，`NOT PROVEN`。

---

## 3. 新设计与历史设计的差异清单

| 项目 | 历史/旧草案 | 本设计 | 状态 |
|---|---|---|---|
| Sequence `risk_level` | 仅 write/destructive | 保持；2A 不写生产 Sequence | `REVISED` |
| Sequence `authorized_at` | round6 无 | 新增列/CHECK/Trigger | `REVISED` |
| 历史行时间 | 可能只校验当前行 | 所有前缀行逐行校验 | `CONFIRMED` |
| 连续插入 | 可一次补齐多行 | 一次事务最多一行 | `REVISED` |
| 当前行 | 总是最后一行 | 仅目标数==已有数时 | `REVISED` |
| Fingerprint payload | `skill-ast-v1` AST/字节码十字段 | `skill-artifact-v1` 制品十字段 | `REVISED` |
| 静态副作用推断 | 声称可证明无副作用 | 明确不可证明，不是沙箱 | `DEPRECATED` |
| `implementation_refs` | 三键 JSON + AST digest | 已删除 | `DEPRECATED` |
| `defaults_digest` | AST + 运行时值 | 已删除 | `DEPRECATED` |
| `closure_digest` | 闭包分析 | 已删除 | `DEPRECATED` |
| `decorator_digest` | 装饰器分析 | 已删除 | `DEPRECATED` |
| `globals_digest` | 全局依赖分析 | 已删除 | `DEPRECATED` |
| `required_tools` | 排序 | 排序+去重+registry 校验 | `REVISED` |
| 文件摘要 | 可选/未定义 | 原始字节 SHA-256，强制 | `REVISED` |
| 依赖锁 | 未定义 | 路径+原始字节摘要，强制 | `REVISED` |
| 声明依赖 | 未定义 | `{name, version, artifact_digest}` | `REVISED` |
| 路径安全 | 仅源码读取 | 相对 POSIX/realpath/symlink/排序/去重 | `REVISED` |
| 算法迁移 | 可原地重算风险 | 新 Snapshot，按算法分派 | `REVISED` |
| Lease fence | 可能只要求递增 | 精确 `OLD + 1` | `REVISED` |
| Lease 时间 | Python 校验为主 | Trigger + Python 双重 | `REVISED` |
| Task/Step 终态 | 可能允许更新 | 全部业务字段禁止 | `REVISED` |
| 删除策略 | 001 CASCADE / 条件删除 | 全部禁止删除 | `REVISED` |
| 2A 范围 | 可能含 Skill 执行 | 只做持久化基础设施 | `REVISED` |
| Attempt 空值 | `length(trim(x))>0` | `x IS NOT NULL AND ...` | `REVISED` |
| fingerprint GLOB | `sha256:[0-9a-f]*` | 精确长度/前缀/反字符类 | `REVISED` |
| Lease 同 owner 重获 | 可能被 Trigger 拒绝 | 允许 fence+1 | `REVISED` |
| 002 Trigger | 可能引用 003 表 | 移至 003 | `REVISED` |
| Task 初始状态 | 未强制 | Trigger 强制 pending/version=1 | `REVISED` |
| Step 初始状态 | 未强制 | Trigger 强制 pending | `REVISED` |
| TaskStatus `approved` | DDL 有/Python 无 | 保留冲突，人工裁决 | `CONFLICT` |
| 本地时间 | `datetime.now().isoformat()` | 2A 持久化禁用 | `REVISED` |
| LCJ 2A 执行 | 可能被误认为可执行 | 明确禁止 | `CONFIRMED` |
| 默认迁移 | 仅 001 | 保持；新增 2A loader | `CONFIRMED` |

---

## 4. 明确未证明项

以下全部为 `NOT PROVEN`：

1. `skill-artifact-v1` 未实现、未执行；golden hash 未生成。
2. 项目是否存在显式依赖锁文件，未确认。
3. 锁文件能否解析出 `name/version/artifact_digest`，未确认。
4. `source_files` 清单尚未对任何真实 Skill 定义。
5. Windows 上 `realpath`、符号链接、junction 行为未逐项验证。
6. 文件读取到摘要计算之间的 TOCTOU 窗口未消除。
7. SQLite 3.43.1 的 `date()`、`julianday('now')`、`NOT GLOB`、`json_type`、Trigger 行为未实际执行。
8. 非法日历日期、非 UTC 字符串在 SQLite 中的实际处理未验证。
9. 现有 263 个测试未执行，回归状态未知。
10. 002/003 迁移未在真实 SQLite 上执行。
11. `load_2a_migrations()` 尚未实现。
12. `SkillSpec.version` / `SnapshotSkillSpec` 尚未实现或裁决。
13. `TaskStatus.approved` 冲突未裁决。
14. 审计写入失败策略未裁决。
15. 锁/并发行为未在多进程下验证。
16. 没有生产 Skill 被证明满足 2A 只读/本地/无副作用。
17. 操作系统级隔离未设计。
18. 历史第 1–5 轮设计报告缺失，早期规则无法逐字追溯。
19. SQLite Trigger 无调用者身份：旧 owner/旧 fence 的纯续期形状写入无法在数据库层拒绝，只能由应用层条件 UPDATE 拦截（FINAL B-17）。

---

## 5. 人工待决项

以下均为**待人工裁决**，不得表述为已确认。

| ID | 问题 | 选项 | 推荐 |
|---|---|---|---|
| HD-01 | `TaskStatus.approved` | A 增加枚举值；B 只改 DDL；C 保留字符串 | A（与 DDL 对齐） |
| HD-02 | 审计写入失败策略 | A 回滚主事务；B 继续并告警 | A（fail-closed） |
| HD-03 | 2A 是否只做持久化基础设施 | A 只做基础设施，不执行生产 Skill；B 允许执行只读 Skill | A（当前安全结论） |
| HD-04 | `SkillSpec.version` 承载方式 | A 直接加字段；B 由 `SnapshotSkillSpec` 承载 | A（单一来源，便于校验） |
| HD-05 | 依赖锁文件 | A 固定 `requirements.lock`；B 固定 `uv.lock`；C 其他 | 需先确认项目现状，不能猜 |
| HD-06 | 遗留本地时间字段 | A 写入前转换；B 拒绝写入 | A（无法确认时区则 B） |
| HD-07 | 2A 是否创建 Sequence 表 | A 创建但生产不写；B 完全不创建 | A（保留结构，合成测试） |
| HD-08 | 历史第 1–5 轮缺失是否阻断 | A 阻断最终批准；B 以 round6/7 为准 | A（当前结论） |
| HD-09 | `source_files` 清单责任 | A 由 Skill 作者显式声明并评审；B 由构建脚本生成 | A（可审计） |

说明：HD-05/HD-06 在确认前均为 `NOT PROVEN`，不得假设默认值已生效。

---

## 6. 结论

### 6.1 设计完整性

- DDL、算法、测试矩阵已形成文本闭环，但未执行。
- Sequence/Lease/Snapshot/Fingerprint 的职责边界已明确。
- 2A 只做持久化基础设施，不执行生产 Skill。
- `skill-ast-v1` 已废弃，`skill-artifact-v1` 为唯一算法。
- Lease fence 精确 +1，续期/释放/接管规则已区分。
- Task/Step 终态不可变，字段矩阵已定义。
- Task/Step/Lease/Snapshot/Sequence/Audit 禁止删除。
- 所有 NULL 绕过点已改为显式 `IS NOT NULL`。
- fingerprint GLOB 已改为精确长度/前缀/反字符类。
- `authorized_at` 已进入 DDL、Trigger、算法和测试。

### 6.2 最终状态

```text
Design reconstruction: TEXT COMPLETE
Runtime proof: NOT PROVEN
Test execution: NOT RUN
Human decisions: PENDING (HD-01..HD-09)
Coding permission: NOT GRANTED
Final status: NOT READY FOR HUMAN REVIEW
```

### 6.3 不授予编码许可

本文件不构成实施许可。即使人工接受设计，也必须先完成：

1. HD-01..HD-09 裁决；
2. BLOCKER B-01..B-17 关闭；
3. 获得新的、明确的实施任务指令；
4. 在隔离环境执行迁移和测试。

在此之前，不得开始 TASK-012-2A、2B、2C 编码。
