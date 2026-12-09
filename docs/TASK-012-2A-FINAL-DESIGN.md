# TASK-012-2A FINAL DESIGN

- 文档版本：final-rebuild-2
- 日期：2026-11-13
- 状态：工程规范重建稿
- 实施状态：未编码、未建库、未迁移、未执行测试
- 规范优先级：本文件为总纲；`SCHEMA-MANIFEST`、`ALGORITHM-SPEC`、`TEST-MATRIX`、`DECISION-LOG` 为规范性附件；冲突时采用更严格且更接近 fail-closed 的规则。

> 本轮只读取、分析和输出设计文档。未修改任何 Python 项目文件；未创建、连接或修改数据库；未执行迁移；未读取 `.env`、密钥或生产配置；未调用外部 API；未连接 LCJ；未修改或执行测试；未开始 2A/2B/2C 编码。
>
> 本文件不把未经验证的能力描述为已实现或已验证。

---

## 1. 实际读取的文件

### 1.1 本轮实际读取

| 文件 | 读取范围 | SHA-256 / 说明 |
|---|---|---|
| `docs/TASK-012-2A-round6-design-report.md` | 全文 1-2045 行 | `B86EFA00C0361E96C047063D5017242DD38499399D7D5A6E7AB8944667D158D9` |
| `docs/TASK-012-2A-round7-design-report.md` | 全文 | `4CB9F36AD25DC412AF48F02449ECDA930702581D9EF8F90BC0F9CB13BB0C9B46` |
| `runtime/migrations/001_init.sql` | 全文 | `38D70325E2F66662ADCFD89B9E30F7BA27B4749596600A1EBE6CA5226D9D6F4C` |
| `runtime/migrations.py` | 全文 | 迁移版本、校验和、默认加载器 |
| `runtime/sqlite_store.py` | 全文 | 连接、PRAGMA、脚本事务、事务控制防护 |
| `runtime/uow.py` | 全文 | UnitOfWork 状态机 |
| `core/registry.py` | 全文 | `ToolSpec`、`RiskLevel`、`ToolRegistry` |
| `core/skill_registry.py` | 全文 | `SkillSpec` 当前字段 |
| `core/task_models.py` | 全文 | `TaskPlan`、`TaskStatus`、步骤状态 |
| `core/task_executor.py` | 全文 | 当前内存执行器、Checkpoint 流程 |
| `core/executor.py` | 全文 | ToolExecutor 最终门禁 |
| `core/task_checkpoint.py` | 全文 | Checkpoint 状态 |
| `skills/lcj_diagnosis.py` | 全文 | LCJ Skill 构造与依赖 |
| `agent/graph.py` | 全文 | `build_graph` |
| `agent/nodes.py` | 全文 | 默认适配器、延迟导入、工具调用 |
| `tools/registry.py` | 全文 | 三个只读工具与 handler |

### 1.2 未能读取 / 不存在

| 资料 | 状态 |
|---|---|
| 第 1 轮至第 5 轮设计报告 | 项目中未找到；NOT PROVEN |
| `core/tools.py` | 不存在；实际文件是 `core/registry.py` |
| `main.py` | 未读取 |
| `llm_service.py` | 未读取 |
| `agent/state.py` | 未读取 |
| `tools/log_tool.py`、`tools/database_tool.py`、`tools/sync_tool.py` | 未读取具体实现 |
| `runtime/models.py`、`runtime/errors.py` | 未读取 |
| 任何 `002` 以上迁移 | 不存在 |
| 目标 SQLite 运行时版本验证 | 未执行 |
| CPython 3.11.8 字节码原型 | 未执行 |

### 1.3 证据等级

- `CONFIRMED`：有明确文件依据，且未发现冲突。
- `CONFLICT`：两个可读取来源互相矛盾。
- `MISSING`：必要定义缺失。
- `NOT PROVEN`：没有足够证据，或无法读取。
- `REVISED`：本轮重新定义。

---

## 2. 历史设计审查矩阵

| 编号 | 设计主题 | 历史规定 | 当前最终规定 | 来源轮次 | 冲突情况 | 处理结论 |
|---|---|---|---|---|---|---|
| H-01 | Task 数据模型 | 001 有 `tasks`，状态含 `approved` | 保留 001 字段；2A 只写 `pending/running/manual_review/success/partial/failed` | 001、round6、round7 | `tasks.status` 含 `approved`，`core/task_models.TaskStatus` 不含 | CONFLICT：保留 DDL；2A 不主动写入 2B 状态；Python 枚举是否补齐 `approved` 待人工裁决（HD-01） |
| H-02 | Step 数据模型 | 001 `task_steps`，状态 6 种 | 保留 001；2A 只写 `pending/running/success/failed/skipped` | 001、round6 | 无 | CONFIRMED |
| H-03 | Lease 生命周期 | 001 只有一行 Lease 字段；round6 有 owner/fence/时间 | 增加获取、续期、释放、过期、接管、校验规则 | 001、round6、round7 | 001 无 release/renew 定义 | MISSING；REVISED |
| H-04 | Fencing Token | round6：单调递增，接管 +1 | 接管/重获精确 `OLD + 1`；续期不变；DB Trigger 强制 | round6、round7 | 001 无 Trigger | CONFIRMED；REVISED（DB 约束） |
| H-05 | Sequence | round6：严格连续；round7：只记录 write/destructive | 2A 只建表和算法，不进入生产调用路径 | round6、round7 | round6/round7 与 2A 只读范围表面冲突 | CONFLICT；REVISED：2A 生产 Sequence 为空 |
| H-06 | Skill Snapshot | round6 只有字段片段；round7 有表结构 | 完整 DDL、`required_tools_json`、不可变 Trigger | round6、round7 | round6 缺完整定义 | MISSING；REVISED |
| H-07 | Skill Fingerprint | round7 十字段与 AST/字节码概念 | `skill-artifact-v1` 制品十字段；AST 方案废弃 | round7 | AST 不能证明无副作用 | REVISED；`skill-ast-v1` DEPRECATED |
| H-08 | 时间格式 | round6 `parse_utc`/`format_utc` | 固定 32 字符、ASCII、6 位微秒、UTC、真实日期 | round6、round7 | 无 | CONFIRMED |
| H-09 | SQLite 事务 | `BEGIN IMMEDIATE`、UoW、迁移事务 | 保留；2A 迁移独立加载 | round6、round7、runtime | 默认迁移仍是 001 | CONFIRMED；REVISED（2A loader） |
| H-10 | 索引与外键 | round6 部分索引 | 只保留必要索引，避免冗余 | round6、round7 | round6 未审计冗余索引 | MISSING；REVISED |
| H-11 | Trigger | round6/7 多个 Trigger | 保留并补齐 NULL/时间/删除/版本 | round6、round7 | round7 已修 Attempt NULL；2A 需 Task/Lease/Snapshot | REVISED |
| H-12 | Python 校验 | round6/7 有伪代码 | 明确每个字段的 Python 责任 | round6、round7 | 部分规则只有概念 | MISSING；REVISED |
| H-13 | 数据恢复 | round6 有 Recovery Transaction | 2C 负责；2A 只保留基础能力 | round6 | 2A 不得实现 C/D0 | OUT OF SCOPE（2C） |
| H-14 | 并发控制 | round6 有 Lease/fencing；RLock 本机 | 明确 RLock 不是 DB 锁；所有写事务校验 Lease | round6、round7 | 无 | CONFIRMED；REVISED（算法化） |
| H-15 | 2A/2B/2C 边界 | round6/7 已划分 | 2A 不实现 Approval/Grant/Attempt/C/D0 | round6、round7 | 无 | CONFIRMED |

### 2.1 不能悄悄删除的历史安全要求

以下要求全部保留：

- 不承诺外部副作用 exactly-once；
- 只保证授权层面的 at-most-once；
- 不确定副作用禁止自动重放；
- Handler 必须在 D0 提交后执行；
- ToolExecutor 是最终权限门禁；
- ExecutionLedger 是持久化写入的唯一应用入口（2C）；
- Grant 不进入普通 input_data/Checkpoint；
- ApprovalManager 之外不得签发 Grant；
- 不得为了让方案通过而降低安全标准。

---

## 3. 2A / 2B / 2C 边界

### 3.1 TASK-012-2A

只负责：

- 独立 SQLite `agent_runtime.db`；
- 迁移 001/002/003；
- `TaskRepository`；
- Task/Step 状态持久化；
- Lease 获取、续期、释放、过期、接管、fencing 校验；
- Sequence 表、索引、Trigger、校验算法；
- Skill Snapshot 表、索引、Trigger；
- `skill-artifact-v1` Fingerprint 规范；
- 只读、本地纯计算、无外部副作用工具；
- 恢复基础能力（读取持久化状态、重建 Checkpoint 读模型）；
- write/destructive 工具硬禁用；
- 2A 只交付持久化基础设施与规范，不交付生产 Skill 执行；
- 2A 不提供沙箱、进程隔离、容器隔离、文件系统隔离、网络隔离或资源限制。

2A 不负责：

- ApprovalRequest 持久化；
- Grant 持久化；
- ApprovalManager 持久化；
- Request 替代；
- Grant 消费/撤销；
- Attempt；
- ExecutionLedger；
- Transaction C；
- D0；
- D1/D2；
- 未知副作用恢复；
- 自动重放；
- 外部副作用 exactly-once。

### 3.2 TASK-012-2B

负责：

- ApprovalRequest 持久化；
- Grant 持久化；
- 审批生命周期；
- Grant 消耗、撤销、过期；
- 审批替换；
- Request/Grant Trigger；
- 2B 测试。

2A 不得提前创建 `approval_requests` / `grants` 表，也不得提前实现其 Trigger。

### 3.3 TASK-012-2C

负责：

- Attempt；
- ExecutionLedger；
- Transaction C；
- D0；
- ToolExecutor 持久化接入；
- D1/D2；
- 未知副作用恢复；
- 执行结果持久化；
- 2C 测试。

2A 不得提前实现 Attempt、C、D0。

### 3.4 安全原则

```text
ExecutionLedger = 持久化写入的唯一应用入口
ToolExecutor = 最终工具执行和权限门禁
Handler = 只能在 D0 成功 COMMIT 后调用
未知副作用 = 不自动重放
外部副作用 = 不承诺 exactly-once
授权 = 只能 at-most-once
```

---

## 4. 2A 最终数据模型

### 4.1 表清单

| 表 | 2A 责任 | 变更 |
|---|---|---|
| `schema_meta` | 迁移版本 | 001 已有 |
| `tasks` | Task 持久化 | 001 已有；002 增加 Trigger |
| `task_steps` | Step 持久化 | 001 已有；002 增加 Trigger |
| `task_leases` | Lease/fencing | 001 已有；002 增加 Trigger |
| `task_skill_snapshots` | Skill 快照 | 002 新增 |
| `tool_call_sequence` | Sequence 算法基础 | 003 新增 |
| `audit_events` | 审计 | 001 已有；2A 只追加 |

### 4.2 创建顺序

```text
001_init.sql
  schema_meta
  tasks
  task_steps
  task_leases
  audit_events

002_2a_skill_snapshot.sql
  task_skill_snapshots
  snapshot indexes
  snapshot triggers
  task/step/lease guard triggers

003_2a_tool_call_sequence.sql
  tool_call_sequence
  sequence indexes
  sequence triggers
```

`tool_call_sequence` 必须在 `task_skill_snapshots` 之后创建，因为存在 FK。

### 4.3 迁移加载

- `load_default_migrations()` 保持只返回 001，避免改变现有 263 个测试的默认 schema_version。
- 新增 `load_2a_migrations()` 返回 001、002、003。
- 2A 测试和 2A 运行时显式使用 `load_2a_migrations()`。
- 不得修改 001 的已发布内容。
- 不得让 `load_default_migrations()` 自动返回 002/003。

---

## 5. Task / Step 状态机

### 5.1 Task 状态

DDL 允许：

```text
pending
running
waiting_approval
approved
manual_review
success
partial
failed
denied
```

2A 主动写入：

```text
pending
running
manual_review
success
partial
failed
```

2A 不主动写入：

```text
waiting_approval
approved
denied
```

这些是 2B 的审批状态；2A 只能读取，不能伪造。

### 5.2 Task 合法转换

```text
pending -> running
pending -> denied
pending -> failed

running -> waiting_approval
running -> manual_review
running -> success
running -> partial
running -> failed
running -> denied

waiting_approval -> approved
waiting_approval -> denied
waiting_approval -> failed

approved -> running
approved -> waiting_approval
approved -> manual_review
approved -> failed
approved -> denied

manual_review -> success
manual_review -> partial
manual_review -> failed
manual_review -> denied

success / partial / failed / denied -> 终态
```

其他转换拒绝。

2A 的 `TaskRepository` 只实现其子集；Trigger 允许 2B 未来状态。

### 5.3 Step 状态

DDL 允许：

```text
pending
running
waiting_approval
success
failed
skipped
```

2A 主动写入：

```text
pending
running
success
failed
skipped
```

合法转换：

```text
pending -> running
pending -> failed
pending -> skipped

running -> waiting_approval
running -> success
running -> failed

waiting_approval -> running
waiting_approval -> success
waiting_approval -> failed

success / failed / skipped -> 终态
```

### 5.3A 终态不可变

Task 终态：

```text
success
partial
failed
denied
```

Step 终态：

```text
success
failed
skipped
```

规则：

- 进入终态后，禁止所有业务字段更新；
- 不允许“纯审计更新”例外；审计写入 `audit_events`，不得更新 Task/Step；
- `trg_tasks_terminal_immutable` 与 `trg_task_steps_terminal_immutable` 必须以 `BEFORE UPDATE ... WHEN OLD.status IN (...)` 拒绝；
- 终态字段组合必须由数据库 Trigger 拒绝非法组合，不能只靠 Python；
- 直接 SQL 修改状态字段、结果字段、错误字段、版本字段都必须失败。

### 5.3B Task 字段矩阵

| 状态 | goal | plan_json | next_step_index | paused_step_id | paused_logical_call_id | approval_request_id | error | version | updated_at |
|---|---|---|---|---|---|---|---|---|---|
| pending | 非空 | 非空 object（可为 `{}`） | 0 | `''` | `''` | `''` | NULL | 1 | UTC |
| running | 非空 | 非空 object | `>= 0` | `''` | `''` | `''` | NULL | `>= 2` | UTC |
| waiting_approval | 非空 | 非空 object | `>= 0` | 非空 | `pos:n` | 非空 | NULL | `>= 2` | UTC |
| approved | 非空 | 非空 object | `>= 0` | 非空 | `pos:n` | 非空 | NULL | `>= 2` | UTC |
| manual_review | 非空 | 非空 object | `>= 0` | 空或非空 | 空或 `pos:n` | 空或非空 | NULL 或非空 | `>= 2` | UTC |
| success | 非空 | 非空 object | `>= 0` | `''` | `''` | `''` | NULL | `>= 2` | UTC |
| partial | 非空 | 非空 object | `>= 0` | `''` | `''` | `''` | 非空 | `>= 2` | UTC |
| failed | 非空 | 非空 object | `>= 0` | `''` | `''` | `''` | 非空 | `>= 2` | UTC |
| denied | 非空 | 非空 object | `>= 0` | `''` | `''` | `''` | 非空 | `>= 2` | UTC |

补充规则：

- 所有状态 `plan_json` 必须是非空 JSON object；`pending` 允许 `{}`，但不得为 NULL（001 列 NOT NULL）；
- `paused_step_id` 与 `paused_logical_call_id` 必须同时为空或同时非空（`manual_review` 允许两者都为空）；
- `waiting_approval` / `approved` 必须同时有 paused 定位和 `approval_request_id`；
- `success` 不允许 error；
- `partial` / `failed` / `denied` 必须有非空 error；
- `version` 每次更新必须 `OLD + 1`；
- `updated_at` 必须使用 UTC 规范格式，且不得回退。

### 5.3C Step 字段矩阵

| 状态 | result_json | error | updated_at |
|---|---|---|---|
| pending | NULL | NULL | UTC |
| running | NULL | NULL | UTC |
| waiting_approval | NULL | NULL | UTC |
| success | 非空 object | NULL | UTC |
| failed | NULL | 非空 | UTC |
| skipped | NULL | NULL | UTC |

规则：

- 除 `success` 外，任何状态不得有 `result_json`；
- 除 `failed` 外，任何状态不得有 `error`；
- `success` 的 `result_json` 必须是 JSON object；
- `failed` 的 `error` 必须非空；
- 终态后禁止更新；
- 直接 SQL 插入/更新非法组合必须被 Trigger 拒绝。

### 5.4 Task version

- `tasks.version` 从 1 开始；
- 每次更新必须 `NEW.version = OLD.version + 1`；
- 2A `TaskRepository` 使用 `WHERE task_id=? AND version=?`；
- `rowcount == 1`；
- 失败不重试，重新读取；
- `version` 不可回退、不可跳号；
- 2A Trigger 强制 +1。

### 5.5 Step 无 version

`task_steps` 没有 version 字段。2A 用 `(task_id, step_index)` 定位，并在同一事务中读取当前状态；必要时用 `status` 条件更新。不得声称 Step 有乐观锁。

### 5.6 删除策略

统一规则：

- Task 不允许删除；
- Step 不允许删除；
- Lease 不允许删除；
- Snapshot 不允许删除；
- Sequence 不允许删除；
- Audit 不允许删除、不允许更新；
- 历史永久保留；
- 001 中的 `ON DELETE CASCADE` 保留为历史 DDL，但因父表 `BEFORE DELETE` Trigger 无条件 `ABORT`，级联永远不会执行，属于惰性约束；
- 测试清理只能删除临时数据库文件，不得在库内删除历史行；
- 不提供“删 Task 不留历史”的合法路径。

---

## 6. Lease 与 Fencing 最终规则

### 6.1 数据

`task_leases` 一行一个 Task：

```text
task_id
owner_id
fencing_token
acquired_at
lease_expires_at
```

### 6.2 获取

在 `BEGIN IMMEDIATE` 中：

1. 读取 Task；
2. 读取 Lease；
3. 无 Lease：插入 `fencing_token=1`；
4. 有 Lease 且 `now >= lease_expires_at`：接管，`fencing_token` 必须恰好 `OLD + 1`；
5. 有 Lease 且 `now < lease_expires_at` 且 owner 相同：续期；
6. 有 Lease 且 `now < lease_expires_at` 且 owner 不同：拒绝；
7. `now` 必须合法 UTC；
8. `ttl` 必须正数；
9. 不得删除 Lease；
10. 接管时 `acquired_at` 不得早于旧 `lease_expires_at`；
11. 接管时 `lease_expires_at` 必须严格大于新 `acquired_at`，且严格大于 `now`。

### 6.3 续期

- 必须 owner + fence 匹配；
- 必须 `now < lease_expires_at`；
- `acquired_at` 不变；
- `fencing_token` 不变；
- 只延长 `lease_expires_at`；
- 新 `lease_expires_at` 必须严格大于旧值；
- 新 `lease_expires_at` 必须严格大于 `now`；
- 不得把 Lease 续到过去；
- 已过期 Lease 不允许原地续期，必须走接管（fence + 1，更新 `acquired_at`）。

### 6.4 释放

- 必须 owner + fence 匹配；
- 必须 `now < lease_expires_at`；
- 必须 `now > acquired_at`（`now == acquired_at` 时拒绝，避免零时长租约）；
- 把 `lease_expires_at` 设为 `now`；
- 新值必须严格小于旧值，且不晚于 `now`；
- 不删除行；
- 不改变 fence；
- 释放后旧 owner 立即不能写入；
- 释放是唯一允许同一 owner 缩短 `lease_expires_at` 的路径；
- 已过期 Lease 不能释放，只能由新 owner 接管。

### 6.5 过期

- `now >= lease_expires_at` 即过期；
- 过期不自动删除；
- 新 owner 接管时 fence 恰好 +1；
- 旧 owner / 旧 fence 的身份变更写入必须被拒绝；纯续期形状写入只能由条件 UPDATE 的 `WHERE owner_id AND fencing_token` 拦截（见 §6.6 已知边界）。

### 6.6 数据库强制

`trg_task_leases_insert_valid` 与 `trg_task_leases_update_monotonic` 必须：

- 校验 owner 非空；
- 校验固定 32 字符 UTC 形状；
- 校验真实日历日期；
- 校验 `expires > acquired`；
- 校验 `acquired <= now`；
- 续期校验 `fence` 不变、`acquired` 不变、`expires` 严格增加；
- 接管校验 `fence = OLD + 1`、`acquired >= OLD.expires`；
- 释放校验缩短到不晚于 `now`；
- 任何不满足 `RAISE(ABORT)`。

不得只依赖 Python 校验；凡**可由行状态判定**的非法写入（fence 跳号/回退、续期不延长、释放不缩短、时间格式/日历/区间错误、接管时间重叠）必须被数据库拒绝。

**已知边界（不得掩盖）**：SQLite Trigger 没有调用者身份。若直接 SQL 只延长 `lease_expires_at` 并保持 owner/acquired/fence 不变，Trigger 会把它当作合法续期而放行；数据库无法区分“当前 owner 续期”与“旧 owner/旧 fence 的纯续期形状写入”。这类陈旧写入必须由应用层条件 `UPDATE ... WHERE owner_id=? AND fencing_token=?` + `rowcount=1` 拦截。攻击者若已拥有任意直接写库权限，2A 不声称数据库能拒绝全部此类写入。对应残留项见 §11 B-17。

### 6.6A 并发

- RLock 仅是本地优化；
- 不能代替 SQLite 事务；
- 不能代替 fencing；
- 所有持久化修改都在 `BEGIN IMMEDIATE` 中重新读取并校验 Lease；
- 跨进程冲突由 SQLite 写锁 + fencing 处理；
- 改变 owner/fence 的旧 fencing 写入由 Trigger 拒绝；
- 纯续期形状的旧 owner/旧 fence 写入无法由 Trigger 识别，必须由条件 UPDATE 的 `WHERE owner_id AND fencing_token` 使 `rowcount=0`（见 §6.6 已知边界）；
- 事务中途 Lease 失效：回滚，不提交。

### 6.7 校验时机

每个持久化写操作：

1. `BEGIN IMMEDIATE`；
2. 读取当前 Lease；
3. 校验 owner、fence、`acquired_at <= now < lease_expires_at`；
4. 执行写；
5. `COMMIT`。

不得只在进入函数时校验一次，然后在事务外写入。

---

## 7. Sequence 最终规则

### 7.1 2A 用途

- Sequence 只记录获准的 `write` / `destructive` 调用。
- 2A 只允许 read-only / pure 工具。
- 2A 生产路径**不写 Sequence**。
- 2A 只建立表、索引、Trigger 和校验算法。
- 合成测试数据可以使用测试夹具直接插入。
- 2A 不得声称已经实现通用工具调用序列。
- 2A 不得把 read-only 调用写入 Sequence。

### 7.2 风险等级

| 层 | read | write | destructive |
|---|---|---|---|
| ToolSpec | 允许 2A | 2A 拒绝 | 2A 拒绝 |
| Sequence DDL | 拒绝 | 允许 | 允许 |
| Sequence Python | 拒绝 | 允许 | 允许 |
| 2A 生产 | 不写 Sequence | 不执行 | 不执行 |

不新增 `compute` 风险等级。纯计算工具按 `read` 处理，并由 2A 白名单证明无外部副作用。

### 7.3 必校验字段

1. `task_id`
2. `step_id`
3. `logical_call_id`
4. `call_index`
5. `tool_name`
6. `args_digest`
7. `risk_level`
8. `skill_snapshot_id`
9. 历史连续性
10. 历史 `created_at`
11. 每条历史记录自己的 Lease 时间窗口
12. `lease_owner`
13. `fencing_token`
14. 当前 Lease 有效窗口
15. `authorized_at`

### 7.4 关键不变量

```text
call_index 从 1 开始，严格连续，不得跳号、重复、倒序
logical_call_id = 'pos:' || call_index
所有记录属于同一 task_id / step_id
所有记录绑定同一 skill_snapshot_id
历史 created_at <= authorized_at
每条历史 created_at 位于自己的 [lease_acquired_at, lease_expires_at)
历史 fence <= 当前 fence
同 fence 历史 owner == 当前 owner
当前记录 owner/fence/acquired_at/expires_at 与当前 Lease 完全一致
authorized_at 位于当前 [acquired_at, lease_expires_at)
不允许未来记录
```

### 7.5 严格连续

`target=3`：

- DB 只有 1：失败，缺 2；
- DB 只有 2：失败，缺 1；
- DB 有 1、2：允许插入 3；
- DB 有 1、2、3：校验当前记录；
- DB 有 1、2、4：失败，未来记录；
- DB 有 1、2、3、4：失败，未来记录。

不得使用“只校验最大索引”替代完整前缀。

---

## 8. Skill Snapshot 最终规则

### 8.1 字段

```text
snapshot_id
task_id
step_id
skill_name
skill_version
required_tools_json
artifact_manifest_json
dependency_lock_path
dependency_lock_digest
declared_dependencies_json
python_implementation
python_version
canonicalization
fingerprint_algorithm
fingerprint
created_at
```

### 8.2 绑定

- 一个 `(task_id, step_id)` 只能有一个 Snapshot；
- Snapshot 必须绑定 Task/Step；
- `skill_name`、`skill_version` 必须与创建时显式声明一致；
- 创建后不可 UPDATE；
- 创建后不可 DELETE；
- 不允许多个版本覆盖同一个 Step；
- 新 Skill 版本必须产生新 Task/Step 或新 Snapshot 设计，不得原地替换。

### 8.3 制品字段

`artifact_manifest_json`：

- 根节点必须是数组；
- 每个元素恰好 `{path, sha256}` 两个 key；
- `path` 是项目根相对的 POSIX 路径；
- 不允许绝对路径、盘符、反斜杠、`.`、`..`、空段、NUL；
- realpath 不得逃逸项目根；
- 不允许符号链接逃逸；
- 必须是普通文件；
- 按路径 UTF-8 字节升序；
- 不允许重复路径；
- `sha256` 必须由真实文件字节计算。

`dependency_lock_path` / `dependency_lock_digest`：

- 路径规则同上；
- 摘要由锁文件真实字节计算；
- 缺失或不可读必须失败关闭。

`declared_dependencies_json`：

- 根节点必须是数组；
- 每个元素恰好 `{name, version, artifact_digest}`；
- 不允许额外 key；
- 按 `(name, version)` 升序；
- 不允许重复；
- `artifact_digest` 必须来自锁文件解析出的实际制品摘要；
- 无法解析必须失败关闭。

`python_implementation` / `python_version` / `canonicalization`：

- 分别固定为 `CPython`、`3.11.8`、`skill-artifact-v1-canonical`；
- 不匹配不得创建 Snapshot。

SQLite 的 `json_valid()` 只证明 JSON 语法；精确 key、路径、排序、去重、字节摘要由 Python 证明。

### 8.4 2A 生产适用性

- Snapshot 创建读取文件字节，不执行 Skill。
- Fingerprint 只证明制品内容身份，不证明无副作用。
- LCJ Skill 包含可变闭包和外部依赖，不得在 2A 执行。
- 2A 可执行 Skill 必须由显式白名单准入：
  - 只读；
  - 本地；
  - 无外部 API；
  - 无数据库写入；
  - 无 `.env` 读取；
  - 无动态导入；
  - 无未知副作用。
- 当前代码中没有任何已证明满足全部条件的生产 Skill。
- 2A 只交付 Snapshot 基础设施，不交付生产 Skill 执行。
- 操作系统级隔离（进程/容器/文件系统/网络/资源）不属于 2A，必须另行设计。

### 8.5 不可变

- 禁止 UPDATE；
- 禁止 DELETE；
- 禁止替换；
- 禁止同一 Step 第二个 Snapshot；
- 旧 Snapshot 永久保留；
- 历史 Task 只能用原始 Snapshot 验证；
- 不得用“当前代码重新计算”覆盖历史 Snapshot 结论；
- 算法升级必须新 Snapshot，不得原地重算。

---

## 9. Fingerprint 最终规则

### 9.1 算法标识

生产只允许：

```text
skill-artifact-v1
```

`skill-ast-v1` 已废弃，不得写入新 Snapshot，不得作为 2A 安全证明。

### 9.2 格式

```text
sha256:<64 位小写十六进制>
```

总长度 71。

SQLite 校验：

```sql
length(fingerprint) = 71
AND substr(fingerprint, 1, 7) = 'sha256:'
AND substr(fingerprint, 8) NOT GLOB '*[^0-9a-f]*'
```

禁止使用：

```sql
fingerprint GLOB 'sha256:[0-9a-f]*'
```

因为 `*` 可以匹配任意字符。

### 9.3 十字段

```text
algorithm
skill_name
skill_version
required_tools
source_files
dependency_lock
declared_dependencies
python_implementation
python_version
canonicalization
```

缺一不可，额外字段拒绝。

### 9.4 能力边界

Fingerprint 只回答：

> 本次 Snapshot 记录的文件字节、依赖锁和元数据，是否与重新计算的结果一致？

Fingerprint 不回答：

- 代码是否无副作用；
- 是否访问网络/文件/数据库/环境变量；
- 是否能动态导入；
- 是否被沙箱隔离；
- 是否已获授权。

因此：

- Fingerprint 不是沙箱；
- Fingerprint 不是权限；
- Fingerprint 不能替代 ToolExecutor；
- Fingerprint 不能替代审批；
- 未证明 Skill 不得执行。

### 9.5 失败关闭

以下任一情况不得创建 Snapshot：

- 源文件缺失或不是普通文件；
- 源文件真实字节摘要与声明不符；
- 路径绝对、含盘符、含反斜杠、含 `..`、空段、NUL；
- realpath 逃逸项目根或符号链接逃逸；
- 源文件清单为空、重复或未排序；
- 锁文件缺失、不可读或摘要不符；
- 依赖项无法解析 `artifact_digest`；
- Python 实现不是 `CPython`；
- Python 版本不是 `3.11.8`；
- `canonicalization` 不匹配；
- payload key 集合不匹配；
- 指纹格式非法；
- 指纹重算不一致。

---

## 10. SQLite 与 Python 责任边界

| 约束 | SQLite | Python |
|---|---|---|
| NOT NULL | 强制 | 生成前校验 |
| 字符串非空 | `IS NOT NULL AND length(trim(...)) > 0` | 同义校验 |
| UTC 形状 | 32 字符 + GLOB 数字 | `parse_utc()` |
| 真实日期/闰年 | 不能证明 | `datetime.fromisoformat()` |
| JSON 语法 | `json_valid()` | 解析后结构校验 |
| JSON 业务结构 | 不能证明 | 精确键、类型、排序、唯一 |
| fingerprint 格式 | 长度 + 前缀 + 字符集 | 同义校验 |
| 外键 | 强制 | 先查再写 |
| Sequence 连续性 | INSERT Trigger | 完整前缀算法 |
| Lease 当前性 | Trigger/事务内比较 | `parse_utc()` + 事务内读取 |
| 旧 owner/fence | Trigger 可拒绝部分路径 | 应用层事务内校验 |
| Handler 真实启动 | 不能证明 | 2C 保守处理 |
| 外部副作用 | 不能证明 | 2C unknown/manual_review |
| 直接 SQL 绕过 | 不能完全阻止 | 信任边界 |

---

## 11. 阻塞问题

| 编号 | 阻塞问题 | 影响 | 结论 |
|---|---|---|---|
| B-01 | 第 1-5 轮报告不存在 | 历史规则无法逐条追溯 | NOT PROVEN；阻塞最终审查 |
| B-02 | LCJ Skill 默认路径会导入 `main`/`llm_service`，可能读 `.env`、初始化 DB、调用 DeepSeek | 2A 不得执行该 Skill | 2A 生产 Skill 覆盖 NOT PROVEN |
| B-03 | 当前没有任何已证明满足 2A 只读/本地/无外部副作用的 Skill | 2A 端到端执行无生产目标 | 阻塞 2A 运行时验收 |
| B-04 | `skill-artifact-v1` 未实现、未执行 | 文件摘要/路径/规范化未验证 | NOT PROVEN；`skill-ast-v1` 已废弃，不再作为 2A 依据 |
| B-05 | `main.py`、`llm_service.py`、`agent/state.py`、`tools/*` 未读取 | 无法确认运行期外部依赖 | NOT PROVEN；但该风险不由 fingerprint 解决 |
| B-06 | `SkillSpec` 没有 `version` 字段 | Snapshot 需要 `skill_version` | 2A 实施前必须补字段 |
| B-07 | `tasks.status` DDL 有 `approved`，Python `TaskStatus` 没有 | 状态枚举不一致 | CONFLICT；待人工裁决（HD-01）；2A 不写 `approved`，不得声称已补齐 |
| B-08 | `TaskPlan.created_at` 默认使用本地 `datetime.now().isoformat()` | 非 UTC、非固定 32 字符 | 2A 持久化不得直接使用该值 |
| B-09 | `TaskExecutor._now_iso()` 使用本地 `datetime.now().isoformat()` | 非 UTC | 2A 持久化不得直接使用 |
| B-10 | 直接 SQL 可绕过 Python 语义 | 不能证明所有写入路径安全 | 信任边界 |
| B-11 | 未执行目标 SQLite 版本验证 | Trigger/递归 CTE/索引行为未证明 | NOT PROVEN |
| B-12 | 未执行任何测试 | 不能声明已验证 | NOT PROVEN |
| B-13 | SQLite `date()` / `julianday()` / `NOT GLOB` 在 3.43.1 上未执行 | 时间与日历 Trigger 行为未证明 | NOT PROVEN；Python 必须重复校验 |
| B-14 | 项目是否存在显式依赖锁文件未确认 | `dependency_lock` 无法保证可用 | NOT PROVEN；缺失时必须失败关闭 |
| B-15 | `source_files` 清单尚未对现有 Skill 定义 | Snapshot 无法构建 | 2A 实施前必须补齐 |
| B-16 | 操作系统级隔离未设计 | 无沙箱、无资源隔离证据 | NOT PROVEN；2A 不执行生产 Skill |
| B-17 | SQLite Trigger 无调用者身份 | 纯续期形状的旧 owner/旧 fence 写入无法在数据库层拒绝 | 设计边界；应用层条件 UPDATE + `rowcount=1`；直接写库权限不在防御范围 |

### 11.1 非阻塞问题

- 001 中 `tasks`/`task_steps` 的部分字段缺少 Python 侧规范化。
- `audit_events.grant_ref` 与 `core.audit.AuditEvent.grant_id` 命名不一致（2B 处理）。
- `TaskCheckpoint` 的 `approved` 与 `TaskStatus` 不一致（2B 处理）。
- `TaskExecutor` 仍是内存实现，2A 不要求接入。
- `task_steps` 无 version；Step 更新使用条件状态更新。
- `task_leases` 无 `released_at`；释放通过设置 `lease_expires_at` 表达。

---

## 12. 最终结论

```text
NOT READY FOR HUMAN REVIEW
```

原因：

1. 第 1-5 轮设计资料不可获得，历史来源不可完整追溯；
2. 2A 没有已证明可执行的只读/本地/无外部副作用 Skill；
3. `skill-artifact-v1` 未实现、未执行，golden hash 未生成；
4. 项目是否存在依赖锁文件、能否解析依赖制品摘要，未确认；
5. `SkillSpec.version` 的承载方式未决策；
6. 未执行任何目标 SQLite/Trigger/算法验证；
7. 操作系统级隔离未设计，Fingerprint 不构成沙箱；
8. 测试矩阵中的全部用例均未执行，不能写成通过。

本任务不授予编码许可。即使后续完成上述缺口，也必须经过人工最终审查。

---

## 13. 2B/2C 冻结生命周期矩阵（不进入 2A 实现）

> 本节只为冻结边界和接口，不授予 2B/2C 编码许可。
> 2A 不得创建 `approval_requests`、`grants`、`tool_execution_attempts`，不得实现本节 Trigger。

### 13.1 ApprovalRequest 字段矩阵

固定字段（所有状态均存在）：

```text
request_id
task_id
step_id
logical_call_id
call_index
tool_name
args_digest
risk_level
created_at
expires_at
replaces_request_id
version
```

状态相关字段：

| 字段 | pending | approved | denied | expired | superseded | consumed |
|---|---|---|---|---|---|---|
| `decided_at` | NULL | 非 NULL | 非 NULL | 视来源 | 视来源 | 非 NULL |
| `approver_id` | `''` | 非空 | 非空 | 视来源 | 视来源 | 非空 |
| `decision_reason` | `''` | 可为空 | 非空 | 视来源 | 视来源 | 保留 approved 值 |
| `consumed_at` | NULL | NULL | NULL | NULL | NULL | 非 NULL |
| `consumed_by_execution_id` | NULL | NULL | NULL | NULL | NULL | 非 NULL |
| `expired_at` | NULL | NULL | NULL | 非 NULL | NULL | NULL |
| `superseded_at` | NULL | NULL | NULL | NULL | 非 NULL | NULL |
| `superseded_by_request_id` | `''` | `''` | `''` | `''` | 非空 | `''` |
| `replaces_request_id` | 可非空 | 可非空 | 可非空 | 可非空 | 可非空 | 可非空 |
| `version` | 1 | 旧值+1 | 旧值+1 | 旧值+1 | 旧值+1 | 旧值+1 |

状态转换：

```text
pending -> approved | denied | expired | superseded
approved -> consumed | expired | superseded
denied / expired / superseded / consumed -> 终态
```

规则：

- `created_at`、`expires_at` 创建后不可变；
- `decided_at`、`approver_id`、`decision_reason` 在首次决策时写入一次；
- `approved -> consumed/expired/superseded` 不得修改决策字段；
- `consumed_at`、`consumed_by_execution_id` 只能写入一次；
- `expired_at` 只能写入一次；
- `superseded_at`、`superseded_by_request_id` 只能写入一次；
- `replaces_request_id` 创建后不可修改；
- 终态不可重新打开；
- 同状态更新拒绝；
- `version` 必须严格 +1；
- 所有必填文本 `IS NOT NULL AND length(trim(...)) > 0`；
- `consumed` 时 `consumed_at >= decided_at` 且 `consumed_at < expires_at`；
- `expired` 时 `expired_at >= expires_at`；
- `superseded` 时 `superseded_by_request_id <> ''`；
- 替代链必须无环；旧 Request 必须为 `pending/approved`；旧 Grant 必须被撤销；新 Request 必须是 `pending`；同一逻辑调用不得同时有两个 `pending/approved` Request。

2B Trigger 责任：

```text
trg_request_insert_pending_only
trg_request_insert_no_active_duplicate
trg_request_replacement_validate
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

### 13.2 ApprovalGrant 字段矩阵

固定字段（所有状态均存在）：

```text
grant_id
request_id
task_id
step_id
logical_call_id
call_index
tool_name
args_digest
risk_level
approver_id
issued_at
expires_at
version
```

状态相关字段：

| 字段 | active | consumed | revoked | expired |
|---|---|---|---|---|
| `consumed_at` | NULL | 非 NULL | NULL | NULL |
| `consumed_by_execution_id` | NULL | 非 NULL | NULL | NULL |
| `revoked_at` | NULL | NULL | 非 NULL | NULL |
| `expired_at` | NULL | NULL | NULL | 非 NULL |
| `issued_at` | 非 NULL | 非 NULL | 非 NULL | 非 NULL |
| `expires_at` | 非 NULL | 非 NULL | 非 NULL | 非 NULL |
| `version` | 1 | 旧值+1 | 旧值+1 | 旧值+1 |

状态转换：

```text
active -> consumed | revoked | expired
consumed / revoked / expired -> 终态
```

规则：

- `active` 是唯一初始状态；
- `request_id` 唯一；
- Grant 必须绑定 approved Request 的 task/step/logical call/call index/tool/args/risk/approver；
- `issued_at >= request.decided_at` 且 `issued_at < request.expires_at`；
- `expires_at <= request.expires_at`；
- `consumed_at` 必须满足 `issued_at <= consumed_at < expires_at`；
- `revoked_at >= issued_at`；
- `expired_at >= expires_at`；
- `consumed_at`、`consumed_by_execution_id` 只能写入一次；
- `revoked_at`、`expired_at` 只能写入一次；
- 终态不可重新打开；
- 同状态更新拒绝；
- `version` 必须严格 +1；
- 所有必填文本 `IS NOT NULL AND length(trim(...)) > 0`。

2B Trigger 责任：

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

**Token 规则**

- 对外只暴露 `grant_id`；
- 原始 token 只在签发时返回一次；
- 数据库只保存 `token_hash`；
- `token_hash` 不得出现在日志、审计、Checkpoint、普通 `input_data`；
- 当前可读取的 round6/round7 DDL 未给出 `token_hash` 列定义，标记 `MISSING`/`NOT PROVEN`；2B 实施前必须补齐列、哈希算法、比较方式和测试，不得由 2A 猜测。

### 13.3 Attempt 状态矩阵（2C）

```text
execution_status: pending | running | succeeded | failed | unknown | abandoned
side_effect_state: none | unknown | possible | committed
```

| 状态 | side_effect_state | handler_started_at | completed_at | abandoned_at | result_json | error | unknown_reason | abandoned_reason |
|---|---|---|---|---|---|---|---|---|
| `pending` | `none` | NULL | NULL | NULL | NULL | NULL | NULL | NULL |
| `running` | `unknown` | 非 NULL | NULL | NULL | NULL | NULL | NULL | NULL |
| `succeeded` | `committed` | 非 NULL | 非 NULL | NULL | 非 NULL object | NULL | NULL | NULL |
| `failed` | `none` | 可 NULL | 非 NULL | NULL | NULL | 非空 | NULL | NULL |
| `unknown` | `possible/unknown` | 非 NULL | 非 NULL | NULL | NULL | NULL | 非空 | NULL |
| `abandoned` | `none` | NULL | NULL | 非 NULL | NULL | NULL | NULL | 非空 |

转换：

```text
pending -> running | failed | abandoned
running -> succeeded | failed | unknown
succeeded / failed / unknown / abandoned -> 终态
```

- `attempt_index = 1`；
- `(task_id, step_id, logical_call_id)` 唯一；
- `state_version` 严格 +1；
- 所有“必须非空”的文本使用 `IS NOT NULL AND length(trim(...)) > 0`；
- `succeeded` 的 `result_json` 必须是 JSON object；
- 未知副作用不自动重放；
- 2C 才实现。

---

## 14. 附件

- `TASK-012-2A-SCHEMA-MANIFEST.md`
- `TASK-012-2A-ALGORITHM-SPEC.md`
- `TASK-012-2A-TEST-MATRIX.md`
- `TASK-012-2A-DECISION-LOG.md`

---

## 15. 独立反向审计（final-rebuild-2）

> 本节为文本审计，不是运行时验证。
> `PASS` 只表示规则、DDL、测试项和文档之间存在可引用的一致性，不表示已执行。
> 所有未执行项一律 `NOT PROVEN`。

### 15.1 A：SQLite Trigger / 直接 SQL 绕过

| 编号 | 检查 | 结论 | 证据 |
|---|---|---|---|
| A-01 | Lease fence 5 -> 100 | PASS（规则存在） | SCHEMA §5.6 `NEW.fencing_token <> OLD.fencing_token + 1`；LEASE-S-020 / LEASE-031 |
| A-02 | Lease fence 5 -> 4 | PASS（规则存在） | 同上；LEASE-S-021 / LEASE-032 |
| A-03 | 同 owner 续期缩短 expires | PASS（规则存在） | SCHEMA §5.6 续期分支；LEASE-S-016 / LEASE-033 |
| A-04 | 非法 `acquired_at` 日期 | PASS（规则存在） | `date(...) <> substr(...)`；LEASE-S-024 / LEASE-034 |
| A-05 | 非 UTC `expires_at` | PASS（规则存在） | 32 字符 UTC GLOB；LEASE-S-025 / LEASE-035 |
| A-06 | 新租约时间重叠 | PASS（规则存在） | `julianday(NEW.acquired_at) < julianday(OLD.lease_expires_at)`；LEASE-S-022 / LEASE-036 |
| A-07 | 旧 owner 修改新租约（改身份） | PASS（规则存在） | 接管需精确 fence + 1；LEASE-037/037A |
| A-07A | 旧 owner 纯续期形状写入 | NOT PROVEN / 数据库层不闭合 | 无调用者身份；依赖条件 UPDATE，见 B-17、LEASE-038B |
| A-08 | 旧 fence 修改新租约（改 token） | PASS（规则存在） | fence 回退/跳号拒绝；LEASE-038/038A |
| A-08A | 旧 fence 纯续期形状写入 | NOT PROVEN / 数据库层不闭合 | 同上；LEASE-038B |
| A-09 | Task 终态后更新 | PASS（规则存在） | `trg_tasks_terminal_immutable`；TASK-026..030 |
| A-10 | Step 终态后更新 | PASS（规则存在） | `trg_task_steps_terminal_immutable`；STEP-017..020 |
| A-11 | 非法 Task/Step 字段组合 | PASS（规则存在） | `trg_tasks_update_state_fields` / `trg_task_steps_state_fields`；TASK-031..037、STEP-021..025 |
| A-12 | 删除 Task/Step/Lease | PASS（规则存在） | `trg_*_no_delete`；TASK-017..020、STEP-013..016、LEASE-S-012..013 |
| A-13 | Trigger 在 SQLite 3.43.1 的实际行为 | NOT PROVEN | 未执行 DDL；缺运行时证据 |
| A-14 | `date()` / `julianday()` 对非法日期/时区的实际处理 | NOT PROVEN | 未在目标版本执行；Python 重复校验 |
| A-15 | `PRAGMA foreign_keys=OFF` 绕过 | NOT PROVEN | 未执行；FK 不是唯一防线 |

### 15.2 B：Python 校验 / 并发

> 本节编号使用 `PY-` 前缀，避免与第 11 节阻塞项 `B-01..B-17` 冲突。

| 编号 | 检查 | 结论 | 证据 |
|---|---|---|---|
| PY-01 | `parse_utc()` 严格性 | PASS（规则存在） | ALG §1.3；UTC-001..028 |
| PY-02 | Lease 事务内重新校验 | PASS（规则存在） | ALG §3.5；LEASE-028 |
| PY-03 | 条件 UPDATE + rowcount=1 | PASS（规则存在） | ALG §3.2–3.4 |
| PY-04 | Sequence 严格连续 | PASS（规则存在） | ALG §4.7；SEQ-001..010、SEQ-101..135 |
| PY-05 | 多进程并发 | NOT PROVEN | CON-001..015 未执行 |
| PY-06 | WAL / busy_timeout 实际行为 | NOT PROVEN | 未建立数据库 |
| PY-07 | Python 侧 Task/Step 字段校验 | PASS（规则存在） | FINAL-DESIGN §5.3B/5.3C |
| PY-08 | 现有 263 测试回归 | NOT PROVEN | 未执行 |

### 15.3 C：制品指纹 / 权限 / 运行时隔离

| 编号 | 检查 | 结论 | 证据 |
|---|---|---|---|
| C-01 | 十字段 payload | PASS（规则存在） | ALG §5.3；ART-101..103 |
| C-02 | 原始字节 SHA-256 | PASS（规则存在） | ALG §5.5；ART-001..004 |
| C-03 | 路径穿越/绝对/反斜杠/符号链接 | PASS（规则存在） | ALG §5.4；ART-115..123 |
| C-04 | 依赖锁摘要 | PASS（规则存在） | ALG §5.7；ART-124..127 |
| C-05 | 声明依赖摘要 | PASS（规则存在） | ALG §5.8；ART-128..134 |
| C-06 | 算法迁移 | PASS（规则存在） | ALG §5.15；ART-201..203 |
| C-07 | 指纹不是沙箱 | PASS（边界已声明） | ALG §5.1/5.16；FINAL-DESIGN §9.4 |
| C-08 | ToolExecutor 最终门禁 | PASS（边界已声明） | FINAL-DESIGN §9.4；2A 不执行生产 Skill |
| C-09 | 文件摘要实现/路径行为 | NOT PROVEN | 未实现、未执行 |
| C-10 | 依赖锁是否存在/可解析 | NOT PROVEN | 未确认项目现状 |
| C-11 | 操作系统级隔离 | NOT PROVEN | 未设计、未实现 |
| C-12 | TOCTOU 窗口 | NOT PROVEN | 读取到摘要之间无原子文件锁 |

### 15.4 D：Task / Step / Lease 状态与生命周期

| 编号 | 检查 | 结论 | 证据 |
|---|---|---|---|
| D-01 | Task 终态集合 | PASS | FINAL-DESIGN §5.3A |
| D-02 | Step 终态集合 | PASS | FINAL-DESIGN §5.3A |
| D-03 | 终态禁止业务更新 | PASS（规则存在） | SCHEMA §5.2A / §5.5；TASK-026..030、STEP-017..020 |
| D-04 | Task 字段矩阵 | PASS | FINAL-DESIGN §5.3B；SCHEMA §5.2B |
| D-05 | Step 字段矩阵 | PASS | FINAL-DESIGN §5.3C；SCHEMA §5.5A |
| D-06 | Lease 续期/释放/接管 | PASS（规则存在） | FINAL-DESIGN §6；SCHEMA §5.6 |
| D-07 | 禁止删除历史 | PASS | FINAL-DESIGN §5.6；SCHEMA §7 |
| D-08 | 001 CASCADE 惰性 | PASS（推理） | 父表 BEFORE DELETE 无条件 ABORT |
| D-09 | Trigger 真实执行 | NOT PROVEN | 未执行 DDL |
| D-10 | 并发下状态一致性 | NOT PROVEN | 未执行 |
| D-11 | 旧 owner/旧 fence 纯续期形状写入 | NOT PROVEN / 数据库层不闭合 | 无调用者身份；应用层条件 UPDATE；B-17 |

### 15.5 E：五份文档一致性

| 检查 | 结论 | 证据 |
|---|---|---|
| 版本均为 `final-rebuild-2` | PASS | 五份文档头部 |
| 唯一算法 `skill-artifact-v1` | PASS | F-D §9.1、SCHEMA §4.1、ALG §5、TEST SNAP-034、DECISION D-02/D-26 |
| 字段名一致 | PASS | Snapshot 十六字段在 F-D §8.1、SCHEMA §4.1、ALG §5.3 一致 |
| Trigger 名一致 | PASS | F-D §6.6、SCHEMA §5、TEST 引用一致 |
| 删除策略一致 | PASS | F-D §5.6、SCHEMA §7、TEST TASK-019 等、DECISION D-29 |
| 终态规则一致 | PASS | F-D §5.3A、SCHEMA §5.2A/§5.5、TEST TASK/STEP、DECISION D-28 |
| 测试 ID 可追溯 | PASS（文本） | TEST §11 覆盖映射 |
| 测试已执行 | NOT PROVEN | 全部未运行 |

### 15.6 残余缺陷与不得掩盖项

1. SQLite 3.43.1 的 `date()` / `julianday()` 行为未验证；若其规范化非法日期，Trigger 可能放行，必须由 Python 拒绝。
2. 文件读取与摘要计算之间存在 TOCTOU；当前只能缩小窗口，不能消除。
3. `skill-artifact-v1` 不能证明运行期无副作用；不得以 fingerprint 代替沙箱。
4. 项目依赖锁文件是否存在、能否解析出依赖制品摘要，未确认；缺失时必须失败关闭。
5. `SkillSpec.version` 承载方式未裁决（HD-04）。
6. `TaskStatus.approved` 与 DDL 不一致未修复（HD-01）。
7. LCJ 不满足 2A 准入，不得执行。
8. 操作系统级隔离未设计。
9. 所有测试未执行；不得写成通过。
10. 历史第 1–5 轮报告缺失，早期规则不可逐字追溯。
11. SQLite Trigger 无法识别纯续期形状写入的调用者；旧 owner/旧 fence 的此类写入在数据库层不被拒绝，只能由应用层条件 UPDATE 拦截（B-17）。不得宣称数据库已闭合该攻击面。
12. 释放路径要求 `now > acquired_at`；若调用方在 `now == acquired_at` 时释放，只能失败并等待下一微秒，不能用 `acquired + 1us` 伪造释放时间（ALG §3.7）。
