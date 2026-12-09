# TASK-012-2A SCHEMA MANIFEST

- 版本：final-rebuild-2
- 最终状态：`NOT READY FOR HUMAN REVIEW`
- 当前唯一 Fingerprint：`skill-artifact-v1`
- 目标数据库：独立 SQLite `agent_runtime.db`
- 目标 SQLite：3.43.1（设计假设；未执行验证）
- 目标 Python：CPython 3.11.8
- 状态：设计稿，未执行
- 规范优先级：低于 `TASK-012-2A-FINAL-DESIGN.md`，高于历史轮次报告

> 本文件是 2A 唯一数据库结构规范。未修改任何项目文件，未创建/连接数据库，未执行迁移，未执行测试。
>
> 所有 DDL 均为设计稿；没有在 SQLite 中执行过。`NOT PROVEN` 的项目不得被解释为已验证。

---

## 1. 迁移组织

### 1.1 文件

| 版本 | 文件 | 内容 | 来源 |
|---|---|---|---|
| 1 | `runtime/migrations/001_init.sql` | `schema_meta`、`tasks`、`task_steps`、`task_leases`、`audit_events` | 已存在，冻结 |
| 2 | `runtime/migrations/002_2a_skill_snapshot.sql` | `task_skill_snapshots`、Snapshot Trigger、Task/Step/Lease Guard | 本规范新增 |
| 3 | `runtime/migrations/003_2a_tool_call_sequence.sql` | `tool_call_sequence`、Sequence Trigger | 本规范新增 |

### 1.2 加载器

```python
def load_default_migrations() -> tuple[MigrationSpec, ...]:
    # 保持现状：只返回 001
    ...


def load_2a_migrations() -> tuple[MigrationSpec, ...]:
    # 返回 001、002、003
    ...
```

要求：

- `load_default_migrations()` 不得改变；现有测试断言默认版本为 1；
- 2A 运行时和 2A 测试显式使用 `load_2a_migrations()`；
- 001 已发布内容不得修改；
- 002/003 不得包含 `BEGIN` / `COMMIT` / `ROLLBACK`；
- 每个迁移由 `MigrationRunner` 在 `BEGIN IMMEDIATE` 中执行；
- 校验和由 `MigrationRunner` 计算并写入 `schema_meta`。

### 1.3 创建顺序

```text
001: schema_meta -> tasks -> task_steps -> task_leases -> audit_events
002: task_skill_snapshots -> snapshot triggers -> task/step/lease guards
003: tool_call_sequence -> sequence indexes -> sequence triggers
```

`tool_call_sequence.skill_snapshot_id` 依赖 `task_skill_snapshots`，所以 003 必须在 002 之后。

---

## 2. 基础表（001，冻结）

以下 DDL 与 `runtime/migrations/001_init.sql` 一致。SHA-256：

```text
38D70325E2F66662ADCFD89B9E30F7BA27B4749596600A1EBE6CA5226D9D6F4C
```

### 2.1 `schema_meta`

```sql
CREATE TABLE schema_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
```

### 2.2 `tasks`

```sql
CREATE TABLE tasks (
    task_id                TEXT PRIMARY KEY,
    goal                   TEXT NOT NULL,
    plan_json              TEXT NOT NULL,
    status                 TEXT NOT NULL CHECK (status IN (
                               'pending',
                               'running',
                               'waiting_approval',
                               'approved',
                               'manual_review',
                               'success',
                               'partial',
                               'failed',
                               'denied'
                           )),
    next_step_index        INTEGER NOT NULL DEFAULT 0
                           CHECK (next_step_index >= 0),
    paused_step_id         TEXT NOT NULL DEFAULT '',
    paused_logical_call_id TEXT NOT NULL DEFAULT '',
    approval_request_id    TEXT NOT NULL DEFAULT '',
    error                  TEXT,
    version                INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at             TEXT NOT NULL,
    updated_at             TEXT NOT NULL
);
```

字段关系：

- `task_id`：Task 唯一标识；
- `goal`：非空目标；
- `plan_json`：`TaskPlan` 的确定性 JSON；
- `status`：Task 状态机；
- `next_step_index`：下一次执行的步骤索引；
- `paused_step_id`：暂停步骤；
- `paused_logical_call_id`：暂停逻辑调用；
- `approval_request_id`：2B 审批请求；
- `error`：失败/人工复核原因；
- `version`：乐观并发版本；
- `created_at` / `updated_at`：固定 UTC 32 字符。

Python 额外校验：

- `plan_json` 必须是 JSON object，且能重建 `TaskPlan`；
- `goal` 非空；
- `created_at` / `updated_at` 通过 `parse_utc()`；
- `version` 必须整数；
- 2A 只写 `pending/running/manual_review/success/partial/failed`；
- `waiting_approval/approved/denied` 由 2B 写入，2A 只读。

### 2.3 `task_steps`

```sql
CREATE TABLE task_steps (
    task_id     TEXT NOT NULL,
    step_index  INTEGER NOT NULL,
    step_id     TEXT NOT NULL,
    skill_name  TEXT NOT NULL,
    status      TEXT NOT NULL CHECK (status IN (
                    'pending',
                    'running',
                    'waiting_approval',
                    'success',
                    'failed',
                    'skipped'
                )),
    result_json TEXT,
    error       TEXT,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (task_id, step_index),
    UNIQUE (task_id, step_id),
    FOREIGN KEY (task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
);
```

字段关系：

- `(task_id, step_index)`：步骤顺序；
- `(task_id, step_id)`：步骤业务 ID；
- `skill_name`：Skill 名称；
- `status`：Step 状态机；
- `result_json`：成功结果 JSON；
- `error`：失败原因；
- `updated_at`：固定 UTC。

Python 额外校验：

- `step_index >= 0`；
- `step_id` 与 `TaskPlan` 唯一；
- `skill_name` 与 Snapshot 一致；
- `result_json` 为 JSON object 或 NULL；
- `error` 与状态一致；
- `updated_at` 通过 `parse_utc()`。

### 2.4 `task_leases`

```sql
CREATE TABLE task_leases (
    task_id          TEXT PRIMARY KEY,
    owner_id         TEXT NOT NULL,
    fencing_token    INTEGER NOT NULL CHECK (fencing_token >= 1),
    acquired_at      TEXT NOT NULL,
    lease_expires_at TEXT NOT NULL,
    FOREIGN KEY (task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
);
```

字段关系：

- 一行一个 Task；
- `owner_id` 当前持有者；
- `fencing_token` 单调递增；
- `acquired_at` 当前租约开始；
- `lease_expires_at` 当前租约结束；
- 释放通过把 `lease_expires_at` 设为当前时间；
- 不删除行。

Python 额外校验：

- `owner_id` 非空；
- `fencing_token >= 1`；
- `acquired_at < lease_expires_at`；
- 两者通过 `parse_utc()`；
- 续期不改变 `acquired_at` 和 fence；
- 接管 `fencing_token + 1`，`acquired_at >= old.lease_expires_at`。

### 2.5 `audit_events`

```sql
CREATE TABLE audit_events (
    sequence     INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id     TEXT NOT NULL UNIQUE,
    event_type   TEXT NOT NULL,
    task_id      TEXT NOT NULL DEFAULT '',
    step_id      TEXT NOT NULL DEFAULT '',
    request_id   TEXT NOT NULL DEFAULT '',
    grant_ref    TEXT NOT NULL DEFAULT '',
    execution_id TEXT NOT NULL DEFAULT '',
    tool_name    TEXT NOT NULL DEFAULT '',
    risk_level   TEXT NOT NULL DEFAULT '',
    actor        TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT '',
    error        TEXT,
    created_at   TEXT NOT NULL
);
```

2A 只追加 `task/lease/snapshot` 审计；不复用 `grant_ref` 语义。

---

## 3. 001 现有索引

```sql
CREATE INDEX idx_tasks_status
    ON tasks(status);

CREATE INDEX idx_task_steps_status
    ON task_steps(task_id, status);

CREATE INDEX idx_audit_events_task
    ON audit_events(task_id, sequence);

CREATE INDEX idx_audit_events_type
    ON audit_events(event_type, sequence);
```

这些索引已存在，不重复创建。

---

## 4. 002：Skill Snapshot

### 4.1 完整 DDL

```sql
CREATE TABLE task_skill_snapshots (
    snapshot_id              TEXT PRIMARY KEY NOT NULL
                             CHECK (length(trim(snapshot_id)) > 0),
    task_id                  TEXT NOT NULL,
    step_id                  TEXT NOT NULL,
    skill_name               TEXT NOT NULL
                             CHECK (length(trim(skill_name)) > 0),
    skill_version            TEXT NOT NULL
                             CHECK (length(trim(skill_version)) > 0),
    required_tools_json      TEXT NOT NULL,
    artifact_manifest_json   TEXT NOT NULL,
    dependency_lock_path     TEXT NOT NULL
                             CHECK (
                                 length(trim(dependency_lock_path)) > 0
                                 AND dependency_lock_path NOT LIKE '/%'
                                 AND dependency_lock_path NOT LIKE '%..%'
                                 AND instr(dependency_lock_path, char(92)) = 0
                             ),
    dependency_lock_digest   TEXT NOT NULL
                             CHECK (
                                 length(dependency_lock_digest) = 71
                                 AND substr(dependency_lock_digest, 1, 7) = 'sha256:'
                                 AND substr(dependency_lock_digest, 8)
                                     NOT GLOB '*[^0-9a-f]*'
                             ),
    declared_dependencies_json TEXT NOT NULL,
    python_implementation    TEXT NOT NULL
                             CHECK (python_implementation = 'CPython'),
    python_version           TEXT NOT NULL
                             CHECK (python_version = '3.11.8'),
    canonicalization         TEXT NOT NULL
                             CHECK (canonicalization = 'skill-artifact-v1-canonical'),
    fingerprint_algorithm    TEXT NOT NULL
                             CHECK (fingerprint_algorithm = 'skill-artifact-v1'),
    fingerprint              TEXT NOT NULL
                             CHECK (
                                 length(fingerprint) = 71
                                 AND substr(fingerprint, 1, 7) = 'sha256:'
                                 AND substr(fingerprint, 8)
                                     NOT GLOB '*[^0-9a-f]*'
                             ),
    created_at               TEXT NOT NULL
                             CHECK (
                                 length(created_at) = 32
                                 AND created_at GLOB
                                 '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
                             ),

    UNIQUE (task_id, step_id),

    CHECK (
        json_valid(required_tools_json)
        AND json_type(required_tools_json) = 'array'
    ),
    CHECK (
        json_valid(artifact_manifest_json)
        AND json_type(artifact_manifest_json) = 'array'
    ),
    CHECK (
        json_valid(declared_dependencies_json)
        AND json_type(declared_dependencies_json) = 'array'
    ),

    FOREIGN KEY (task_id, step_id)
        REFERENCES task_steps(task_id, step_id)
);
```

### 4.2 索引

`UNIQUE(task_id, step_id)` 已自动创建唯一索引，不重复创建。

PK 已覆盖 `snapshot_id`，不重复创建。

### 4.3 Trigger

```sql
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

### 4.4 字段责任

| 字段 | SQLite | Python |
|---|---|---|
| `snapshot_id` | PK、非空 | UUID 格式、唯一 |
| `task_id` | NOT NULL、FK | 存在、与 Task 匹配 |
| `step_id` | NOT NULL、FK | 与 Step 匹配 |
| `skill_name` | 非空 | 与 `SkillSpec.name` 一致 |
| `skill_version` | 非空 | 与 `SkillSpec.version` 一致 |
| `required_tools_json` | JSON array | 字符串、非空、去重、排序、与 SkillSpec 一致、全部已注册 |
| `artifact_manifest_json` | JSON array | 精确键、相对 POSIX 路径、排序、去重、SHA-256、路径逃逸/符号链接拒绝 |
| `dependency_lock_path` | 非空、无绝对路径/反斜杠/`..` | 相对 POSIX、存在、位于 root 内、非符号链接 |
| `dependency_lock_digest` | 长度/前缀/字符集 | 从实际文件字节重算 |
| `declared_dependencies_json` | JSON array | 精确键、名称/版本/制品摘要、排序、去重 |
| `python_implementation` | 固定 `CPython` | 固定 |
| `python_version` | 固定 `3.11.8` | 固定 |
| `canonicalization` | 固定 `skill-artifact-v1-canonical` | 固定 |
| `fingerprint_algorithm` | 固定 `skill-artifact-v1` | 固定，不可变 |
| `fingerprint` | 长度/前缀/字符集 | 重新计算比对 |
| `created_at` | 形状 | `parse_utc()` |

列与 `skill-artifact-v1` payload 的对应关系（字段名必须一致，不得产生第二套命名）：

| 表列 | payload 键 |
|---|---|
| `skill_name` | `skill_name` |
| `skill_version` | `skill_version` |
| `required_tools_json` | `required_tools` |
| `artifact_manifest_json` | `source_files` |
| `dependency_lock_path` + `dependency_lock_digest` | `dependency_lock`（对象 `{path, sha256}`） |
| `declared_dependencies_json` | `declared_dependencies` |
| `python_implementation` | `python_implementation` |
| `python_version` | `python_version` |
| `canonicalization` | `canonicalization` |
| `fingerprint_algorithm` | `algorithm` |

`artifact_manifest_json` 的每个元素必须精确为 `{"path": ..., "sha256": ...}`，即 payload 的 `source_files` 元素；不得使用别名或额外键。

### 4.5 不可变

- 任何 UPDATE 拒绝；
- 任何 DELETE 拒绝；
- 同一 `(task_id, step_id)` 第二个 Snapshot 由 UNIQUE 拒绝；
- 不允许“替换”语义；
- 新版本 Skill 必须产生新的 Task/Step/Snapshot，不得覆盖旧 Snapshot；
- `fingerprint_algorithm` 创建后不可变更，禁止用另一算法重新解释同一 Snapshot；
- 历史 `skill-ast-v1` 标记为 **DEPRECATED**，仅用于追溯；不得写入新 Snapshot，不得作为 2A 安全证明；
- 002 尚未发布，因此直接使用 `skill-artifact-v1`，不建立 `skill-ast-v1` 兼容层；
- 若未来需要新算法，必须新建 Snapshot/新表或新库，不得原地改变算法语义。

---

## 5. 002：Task / Step / Lease Guard

> 这些 Trigger 只存在于 002；`load_default_migrations()` 不加载 002，因此现有 001 测试不受影响。

### 5.1 Task 身份与版本

```sql
CREATE TRIGGER trg_tasks_identity_immutable
BEFORE UPDATE ON tasks
WHEN NEW.task_id IS NOT OLD.task_id
 OR NEW.created_at IS NOT OLD.created_at
BEGIN
    SELECT RAISE(ABORT, 'task identity immutable');
END;

CREATE TRIGGER trg_tasks_version
BEFORE UPDATE ON tasks
WHEN NEW.version <> OLD.version + 1
BEGIN
    SELECT RAISE(ABORT, 'task version must increase by 1');
END;
```

### 5.2 Task 状态转换

```sql
CREATE TRIGGER trg_tasks_status_transition
BEFORE UPDATE OF status ON tasks
WHEN NOT (
    (OLD.status = 'pending'
     AND NEW.status IN ('running', 'failed', 'denied'))
    OR
    (OLD.status = 'running'
     AND NEW.status IN (
         'waiting_approval', 'manual_review',
         'success', 'partial', 'failed', 'denied'
     ))
    OR
    (OLD.status = 'waiting_approval'
     AND NEW.status IN ('approved', 'denied', 'failed'))
    OR
    (OLD.status = 'approved'
     AND NEW.status IN (
         'running', 'waiting_approval',
         'manual_review', 'failed', 'denied'
     ))
    OR
    (OLD.status = 'manual_review'
     AND NEW.status IN ('success', 'partial', 'failed', 'denied'))
)
BEGIN
    SELECT RAISE(ABORT, 'illegal task status transition');
END;
```

终态：

```text
success
partial
failed
denied
```

终态不得更新。

### 5.2A Task 终态不可变

```sql
CREATE TRIGGER trg_tasks_terminal_immutable
BEFORE UPDATE ON tasks
WHEN OLD.status IN ('success', 'partial', 'failed', 'denied')
BEGIN
    SELECT RAISE(ABORT, 'terminal task immutable');
END;
```

终态禁止更新所有业务字段，包括 `updated_at`、`version`、`error`、`plan_json`、暂停字段和审批字段。审计信息只能写入 `audit_events`，不得回写 Task。

### 5.2B Task 字段状态矩阵

| 字段 | pending | running | waiting_approval | approved | manual_review | success | partial | failed | denied |
|---|---|---|---|---|---|---|---|---|---|
| `goal` | 非空 | 非空 | 非空 | 非空 | 非空 | 非空 | 非空 | 非空 | 非空 |
| `plan_json` | object | object | object | object | object | object | object | object | object |
| `next_step_index` | 0 | >=0 | >=0 | >=0 | >=0 | >=0 | >=0 | >=0 | >=0 |
| `paused_step_id` | `''` | `''` | 非空 | 非空 | 可选 | `''` | `''` | `''` | `''` |
| `paused_logical_call_id` | `''` | `''` | `pos:n` | `pos:n` | 可选 | `''` | `''` | `''` | `''` |
| `approval_request_id` | `''` | `''` | 非空 | 非空 | 可选 | `''` | `''` | `''` | `''` |
| `error` | NULL | NULL | NULL | NULL | NULL 或非空 | NULL | 非空 | 非空 | 非空 |
| `version` | 1 | >=2 | >=2 | >=2 | >=2 | >=2 | >=2 | >=2 | >=2 |
| `updated_at` | UTC | UTC | UTC | UTC | UTC | UTC | UTC | UTC | UTC |

说明：

- `paused_logical_call_id` 的 `pos:n` 由 Python 严格校验；SQLite 只检查前缀和数字形状。
- `manual_review` 的暂停字段允许为空；若 `paused_step_id` 非空，则 `paused_logical_call_id` 必须为 `pos:n`。
- `success` 不允许 `error`；`failed`/`partial`/`denied` 必须带非空 `error` 作为原因。
- 终态禁止更新；上表仅用于读取校验。

### 5.2C Task 字段组合 Trigger

```sql
CREATE TRIGGER trg_tasks_insert_state_fields
BEFORE INSERT ON tasks
WHEN NEW.next_step_index <> 0
 OR NEW.paused_step_id <> ''
 OR NEW.paused_logical_call_id <> ''
 OR NEW.approval_request_id <> ''
 OR NEW.error IS NOT NULL
BEGIN
    SELECT RAISE(ABORT, 'invalid pending task fields');
END;

CREATE TRIGGER trg_tasks_update_state_fields
BEFORE UPDATE ON tasks
WHEN (
    NEW.status = 'pending'
    AND (
        NEW.next_step_index <> 0
        OR NEW.paused_step_id <> ''
        OR NEW.paused_logical_call_id <> ''
        OR NEW.approval_request_id <> ''
        OR NEW.error IS NOT NULL
    )
)
OR (
    NEW.status = 'running'
    AND (
        NEW.paused_step_id <> ''
        OR NEW.paused_logical_call_id <> ''
        OR NEW.approval_request_id <> ''
        OR NEW.error IS NOT NULL
    )
)
OR (
    NEW.status IN ('waiting_approval', 'approved')
    AND (
        length(trim(NEW.paused_step_id)) = 0
        OR NEW.paused_logical_call_id NOT GLOB 'pos:[1-9]*'
        OR substr(NEW.paused_logical_call_id, 5) GLOB '*[^0-9]*'
        OR length(trim(NEW.approval_request_id)) = 0
        OR NEW.error IS NOT NULL
    )
)
OR (
    NEW.status = 'manual_review'
    AND (
        (NEW.paused_step_id = '' AND NEW.paused_logical_call_id <> '')
        OR (NEW.paused_step_id <> ''
            AND (NEW.paused_logical_call_id NOT GLOB 'pos:[1-9]*'
                 OR substr(NEW.paused_logical_call_id, 5) GLOB '*[^0-9]*'))
        OR (NEW.error IS NOT NULL AND length(trim(NEW.error)) = 0)
    )
)
OR (
    NEW.status = 'success'
    AND (
        NEW.paused_step_id <> ''
        OR NEW.paused_logical_call_id <> ''
        OR NEW.approval_request_id <> ''
        OR NEW.error IS NOT NULL
    )
)
OR (
    NEW.status IN ('partial', 'failed', 'denied')
    AND (
        NEW.paused_step_id <> ''
        OR NEW.paused_logical_call_id <> ''
        OR NEW.approval_request_id <> ''
        OR NEW.error IS NULL
        OR length(trim(NEW.error)) = 0
    )
)
BEGIN
    SELECT RAISE(ABORT, 'invalid task state fields');
END;
```

### 5.3 Task 删除限制

```sql
CREATE TRIGGER trg_tasks_no_delete
BEFORE DELETE ON tasks
BEGIN
    SELECT RAISE(ABORT, 'task deletion forbidden');
END;
```

规则：

- Task 永久保留；
- 不区分“有无历史”；
- 001 的 `ON DELETE CASCADE` 不再有可达删除路径；
- 测试清理通过删除临时数据库文件完成，不通过 SQL DELETE。

### 5.4 Task JSON / 时间（唯一规范写法）

```sql
CREATE TRIGGER trg_tasks_insert_initial
BEFORE INSERT ON tasks
WHEN NEW.status <> 'pending'
 OR NEW.version <> 1
BEGIN
    SELECT RAISE(ABORT, 'task must start pending at version 1');
END;

CREATE TRIGGER trg_tasks_insert_shape
BEFORE INSERT ON tasks
WHEN length(trim(NEW.goal)) = 0
 OR NOT (json_valid(NEW.plan_json)
         AND json_type(NEW.plan_json) = 'object')
 OR length(NEW.created_at) <> 32
 OR length(NEW.updated_at) <> 32
 OR NEW.created_at NOT GLOB
    '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
 OR NEW.updated_at NOT GLOB
    '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
BEGIN
    SELECT RAISE(ABORT, 'invalid task insert shape');
END;

CREATE TRIGGER trg_tasks_update_shape
BEFORE UPDATE ON tasks
WHEN length(trim(NEW.goal)) = 0
 OR NOT (json_valid(NEW.plan_json)
         AND json_type(NEW.plan_json) = 'object')
 OR length(NEW.created_at) <> 32
 OR length(NEW.updated_at) <> 32
 OR NEW.created_at NOT GLOB
    '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
 OR NEW.updated_at NOT GLOB
    '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
BEGIN
    SELECT RAISE(ABORT, 'invalid task update shape');
END;
```

### 5.5 Step 身份、状态、删除

```sql
CREATE TRIGGER trg_task_steps_identity_immutable
BEFORE UPDATE ON task_steps
WHEN NEW.task_id IS NOT OLD.task_id
 OR NEW.step_index IS NOT OLD.step_index
 OR NEW.step_id IS NOT OLD.step_id
BEGIN
    SELECT RAISE(ABORT, 'task step identity immutable');
END;

CREATE TRIGGER trg_task_steps_status_transition
BEFORE UPDATE OF status ON task_steps
WHEN NOT (
    (OLD.status = 'pending'
     AND NEW.status IN ('running', 'failed', 'skipped'))
    OR
    (OLD.status = 'running'
     AND NEW.status IN (
         'waiting_approval', 'success', 'failed'
     ))
    OR
    (OLD.status = 'waiting_approval'
     AND NEW.status IN ('running', 'success', 'failed'))
)
BEGIN
    SELECT RAISE(ABORT, 'illegal task step status transition');
END;

CREATE TRIGGER trg_task_steps_terminal_immutable
BEFORE UPDATE ON task_steps
WHEN OLD.status IN ('success', 'failed', 'skipped')
BEGIN
    SELECT RAISE(ABORT, 'terminal task step immutable');
END;
```

### 5.5A Step 字段状态矩阵

| 字段 | pending | running | waiting_approval | success | failed | skipped |
|---|---|---|---|---|---|---|
| `result_json` | NULL | NULL | NULL | 非 NULL object | NULL | NULL |
| `error` | NULL | NULL | NULL | NULL | 非空 | NULL |
| `updated_at` | UTC | UTC | UTC | UTC | UTC | UTC |

`updated_at` 必须为 32 字符 UTC。SQLite 只校验 Shape；是否要求严格递增由 Python 在写入前校验，当前未设计 Trigger（`NOT PROVEN`）。

规则：

- `success` 必须具有合法 JSON object；
- `failed` 必须具有非空 `error`；
- `pending` 不允许预先拥有结果或错误；
- `skipped` 不得拥有成功结果或错误文本；
- 终态禁止任何业务字段更新。

### 5.5B Step 字段组合 Trigger

```sql
CREATE TRIGGER trg_task_steps_state_fields
BEFORE UPDATE ON task_steps
WHEN (
    NEW.status IN ('pending', 'running', 'waiting_approval', 'skipped')
    AND (NEW.result_json IS NOT NULL OR NEW.error IS NOT NULL)
)
OR (
    NEW.status = 'success'
    AND (
        NEW.result_json IS NULL
        OR NOT (json_valid(NEW.result_json)
                AND json_type(NEW.result_json) = 'object')
        OR NEW.error IS NOT NULL
    )
)
OR (
    NEW.status = 'failed'
    AND (
        NEW.result_json IS NOT NULL
        OR NEW.error IS NULL
        OR length(trim(NEW.error)) = 0
    )
)
BEGIN
    SELECT RAISE(ABORT, 'invalid task step state fields');
END;
```

### 5.5C Step 删除与形状

```sql
CREATE TRIGGER trg_task_steps_no_delete
BEFORE DELETE ON task_steps
BEGIN
    SELECT RAISE(ABORT, 'task step deletion forbidden');
END;

CREATE TRIGGER trg_task_steps_insert_initial
BEFORE INSERT ON task_steps
WHEN NEW.status <> 'pending'
 OR NEW.result_json IS NOT NULL
 OR NEW.error IS NOT NULL
BEGIN
    SELECT RAISE(ABORT, 'task step must start pending without result/error');
END;

CREATE TRIGGER trg_task_steps_insert_shape
BEFORE INSERT ON task_steps
WHEN length(trim(NEW.skill_name)) = 0
 OR NEW.step_index < 0
 OR length(NEW.updated_at) <> 32
 OR NEW.updated_at NOT GLOB
    '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
 OR (NEW.result_json IS NOT NULL
     AND NOT (json_valid(NEW.result_json)
              AND json_type(NEW.result_json) = 'object'))
BEGIN
    SELECT RAISE(ABORT, 'invalid task step insert shape');
END;

CREATE TRIGGER trg_task_steps_update_shape
BEFORE UPDATE ON task_steps
WHEN length(trim(NEW.skill_name)) = 0
 OR length(NEW.updated_at) <> 32
 OR NEW.updated_at NOT GLOB
    '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
 OR (NEW.result_json IS NOT NULL
     AND NOT (json_valid(NEW.result_json)
              AND json_type(NEW.result_json) = 'object'))
BEGIN
    SELECT RAISE(ABORT, 'invalid task step update shape');
END;
```

### 5.6 Lease Insert / Update

```sql
CREATE TRIGGER trg_task_leases_insert_valid
BEFORE INSERT ON task_leases
WHEN NEW.owner_id IS NULL
 OR length(trim(NEW.owner_id)) = 0
 OR NEW.fencing_token <> 1
 OR NEW.acquired_at NOT GLOB
    '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
 OR NEW.lease_expires_at NOT GLOB
    '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
 OR date(NEW.acquired_at) IS NULL
 OR date(NEW.lease_expires_at) IS NULL
 OR date(NEW.acquired_at) <> substr(NEW.acquired_at, 1, 10)
 OR date(NEW.lease_expires_at) <> substr(NEW.lease_expires_at, 1, 10)
 OR julianday(NEW.lease_expires_at) <= julianday(NEW.acquired_at)
 OR julianday(NEW.lease_expires_at) <= julianday('now')
 OR julianday(NEW.acquired_at) > julianday('now')
BEGIN
    SELECT RAISE(ABORT, 'invalid lease insert');
END;

CREATE TRIGGER trg_task_leases_update_monotonic
BEFORE UPDATE ON task_leases
WHEN NEW.task_id IS NOT OLD.task_id
 OR NEW.owner_id IS NULL
 OR length(trim(NEW.owner_id)) = 0
 OR NEW.fencing_token < 1
 OR NEW.acquired_at NOT GLOB
    '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
 OR NEW.lease_expires_at NOT GLOB
    '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
 OR date(NEW.acquired_at) IS NULL
 OR date(NEW.lease_expires_at) IS NULL
 OR date(NEW.acquired_at) <> substr(NEW.acquired_at, 1, 10)
 OR date(NEW.lease_expires_at) <> substr(NEW.lease_expires_at, 1, 10)
 OR julianday(NEW.lease_expires_at) <= julianday(NEW.acquired_at)
 OR julianday(NEW.acquired_at) > julianday('now')
 OR (
     NEW.owner_id = OLD.owner_id
     AND NEW.acquired_at = OLD.acquired_at
     AND (
         julianday(OLD.lease_expires_at) <= julianday('now')
         OR NEW.fencing_token <> OLD.fencing_token
         OR (
             julianday(NEW.lease_expires_at) > julianday('now')
             AND julianday(NEW.lease_expires_at) <= julianday(OLD.lease_expires_at)
         )
         OR (
             julianday(NEW.lease_expires_at) <= julianday('now')
             AND julianday(NEW.lease_expires_at) >= julianday(OLD.lease_expires_at)
         )
     )
 )
 OR (
     NOT (
         NEW.owner_id = OLD.owner_id
         AND NEW.acquired_at = OLD.acquired_at
     )
     AND (
         NEW.fencing_token <> OLD.fencing_token + 1
         OR julianday(NEW.acquired_at) < julianday(OLD.lease_expires_at)
         OR julianday(NEW.lease_expires_at) <= julianday('now')
     )
 )
BEGIN
    SELECT RAISE(ABORT, 'invalid lease update');
END;

CREATE TRIGGER trg_task_leases_no_delete
BEFORE DELETE ON task_leases
BEGIN
    SELECT RAISE(ABORT, 'lease deletion forbidden');
END;
```

规则：

- 续期：owner、acquired_at、fence 不变；`lease_expires_at` 严格大于旧值，且晚于 `now`；
- 释放：owner、acquired_at、fence 不变；`lease_expires_at` 必须严格小于旧值，且不晚于 `now`；这是唯一允许缩短 expires 的路径；
- 已过期租约（`OLD.lease_expires_at <= now`）不允许原地续期或原地延长；必须走接管，fence 恰好 +1，并更新 `acquired_at`；
- 新租约/接管：fence 必须等于旧 fence + 1，不允许跳号；`acquired_at >= 旧 lease_expires_at`；`lease_expires_at > acquired_at`；`lease_expires_at > now`（Trigger 明示拒绝“出生即过期”的接管）；
- 新 `acquired_at` 不得晚于 `now`（插入与更新 Trigger 都校验）；
- 非法日期由 `date()` 与原始前缀比较拒绝；
- 非 UTC 由 GLOB 拒绝；
- 旧 owner/旧 fence 若试图改变 `owner_id`、`acquired_at` 或 `fencing_token`，Trigger 拒绝；
- 纯续期形状的陈旧写入（只延长 `lease_expires_at`，owner/acquired/fence 全不变）在 SQLite 层**无法与合法续期区分**：Trigger 会放行。应用层必须用条件 `UPDATE ... WHERE owner_id=? AND fencing_token=?` 并检查 `rowcount=1`；直接写库权限本身已超出应用信任边界，2A 不得声称数据库拒绝此类写入；
- Lease 永久保留，不删除。

说明：`date()` / `julianday()` 的实际行为在 SQLite 3.43.1 上**未执行验证**（`NOT PROVEN`），因此 Python 侧 `parse_utc()` 与 `validate_lease()` 仍必须重复校验；数据库 Trigger 是第二道防线，不是唯一防线。

### 5.7 Audit 只追加

```sql
CREATE TRIGGER trg_audit_events_no_update
BEFORE UPDATE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit events append-only');
END;

CREATE TRIGGER trg_audit_events_no_delete
BEFORE DELETE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit event deletion forbidden');
END;

CREATE TRIGGER trg_audit_events_insert_shape
BEFORE INSERT ON audit_events
WHEN length(trim(NEW.event_id)) = 0
 OR length(trim(NEW.event_type)) = 0
 OR length(NEW.created_at) <> 32
 OR NEW.created_at NOT GLOB
    '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
BEGIN
    SELECT RAISE(ABORT, 'invalid audit insert shape');
END;
```

> 2A 只写入审计；不更新、不删除。`audit_events` 没有 FK，数据库无法阻止 `PRAGMA foreign_keys=OFF` 后绕过；Python 事务仍是边界。

---

## 6. 003：Tool Call Sequence

### 6.1 完整 DDL

```sql
CREATE TABLE tool_call_sequence (
    task_id           TEXT NOT NULL,
    step_id           TEXT NOT NULL,
    call_index        INTEGER NOT NULL CHECK (call_index >= 1),
    logical_call_id   TEXT NOT NULL,
    tool_name         TEXT NOT NULL
                      CHECK (length(trim(tool_name)) > 0),
    args_digest       TEXT NOT NULL
                      CHECK (
                          length(args_digest) = 71
                          AND substr(args_digest, 1, 7) = 'sha256:'
                          AND substr(args_digest, 8)
                              NOT GLOB '*[^0-9a-f]*'
                      ),
    risk_level        TEXT NOT NULL
                      CHECK (risk_level IN ('write', 'destructive')),
    skill_snapshot_id TEXT NOT NULL
                      CHECK (length(trim(skill_snapshot_id)) > 0),
    lease_owner       TEXT NOT NULL
                      CHECK (length(trim(lease_owner)) > 0),
    fencing_token     INTEGER NOT NULL CHECK (fencing_token >= 1),
    lease_acquired_at TEXT NOT NULL
                      CHECK (
                          length(lease_acquired_at) = 32
                          AND lease_acquired_at GLOB
                          '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
                      ),
    lease_expires_at  TEXT NOT NULL
                      CHECK (
                          length(lease_expires_at) = 32
                          AND lease_expires_at GLOB
                          '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
                      ),
    created_at        TEXT NOT NULL
                      CHECK (
                          length(created_at) = 32
                          AND created_at GLOB
                          '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
                      ),
    authorized_at     TEXT NOT NULL
                      CHECK (
                          length(authorized_at) = 32
                          AND authorized_at GLOB
                          '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00'
                      ),

    PRIMARY KEY (task_id, step_id, call_index),
    UNIQUE (task_id, step_id, logical_call_id),

    CHECK (logical_call_id = 'pos:' || call_index),
    CHECK (lease_acquired_at < lease_expires_at),
    CHECK (created_at >= lease_acquired_at),
    CHECK (created_at < lease_expires_at),
    CHECK (created_at <= authorized_at),
    CHECK (authorized_at >= lease_acquired_at),
    CHECK (authorized_at < lease_expires_at),

    FOREIGN KEY (task_id, step_id)
        REFERENCES task_steps(task_id, step_id),
    FOREIGN KEY (skill_snapshot_id)
        REFERENCES task_skill_snapshots(snapshot_id)
);
```

### 6.2 索引

```sql
CREATE INDEX idx_sequence_snapshot
ON tool_call_sequence(skill_snapshot_id);
```

说明：

- PK `(task_id, step_id, call_index)` 覆盖按 Task/Step 的顺序查询；
- UNIQUE `(task_id, step_id, logical_call_id)` 覆盖逻辑调用查询；
- 不重复创建 `(task_id, step_id, call_index)` 索引；
- `idx_sequence_snapshot` 用于 FK 子表查询。

### 6.3 INSERT Trigger

```sql
CREATE TRIGGER trg_sequence_insert_contiguous
BEFORE INSERT ON tool_call_sequence
WHEN NEW.logical_call_id <> ('pos:' || NEW.call_index)
 OR NEW.call_index <> COALESCE(
     (
         SELECT MAX(s.call_index) + 1
           FROM tool_call_sequence s
          WHERE s.task_id = NEW.task_id
            AND s.step_id = NEW.step_id
     ),
     1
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
       FROM task_skill_snapshots snap
      WHERE snap.snapshot_id = NEW.skill_snapshot_id
        AND snap.task_id = NEW.task_id
        AND snap.step_id = NEW.step_id
 )
 OR NOT EXISTS (
     SELECT 1
       FROM task_leases l
      WHERE l.task_id = NEW.task_id
        AND l.owner_id = NEW.lease_owner
        AND l.fencing_token = NEW.fencing_token
        AND l.acquired_at = NEW.lease_acquired_at
        AND l.lease_expires_at = NEW.lease_expires_at
        AND NEW.created_at >= l.acquired_at
        AND NEW.created_at < l.lease_expires_at
        AND NEW.authorized_at >= l.acquired_at
        AND NEW.authorized_at < l.lease_expires_at
 )
BEGIN
    SELECT RAISE(ABORT, 'invalid sequence insert');
END;
```

### 6.4 Update / Delete Trigger

```sql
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

### 6.5 003：不新增删除 Trigger

删除策略已在 002 唯一确定：

```text
Task 不允许删除
Step 不允许删除
Lease 不允许删除
Snapshot 不允许删除
Sequence 不允许删除
```

002 已创建：

```text
trg_tasks_no_delete
trg_task_steps_no_delete
trg_task_leases_no_delete
trg_skill_snapshot_no_delete
```

003 只创建 Sequence 自身的 `trg_sequence_no_delete`。  
不允许再创建按“是否有历史”条件判断的删除 Trigger，避免策略分叉。

### 6.6 2A 使用规则

- 2A 不执行 write/destructive，所以生产路径不插入 Sequence；
- 2A 只建表和算法；
- 合成测试数据通过测试夹具直接插入；
- 合成数据必须满足 Trigger；
- 2A 不提供生产 `append_sequence()` 接口；
- 2A 不把 read-only 调用写入 Sequence；
- 2A 不得声称已实现通用调用序列。

---

## 7. 外键与删除语义

| 关系 | 行为 |
|---|---|
| `task_steps.task_id -> tasks.task_id` | 001 声明 `ON DELETE CASCADE`，但 002 的 BEFORE DELETE Trigger 使父行删除不可达 |
| `task_leases.task_id -> tasks.task_id` | 001 声明 `ON DELETE CASCADE`，但 002 的 BEFORE DELETE Trigger 使父行删除不可达 |
| `task_skill_snapshots (task_id, step_id) -> task_steps` | 默认 RESTRICT |
| `tool_call_sequence (task_id, step_id) -> task_steps` | 默认 RESTRICT |
| `tool_call_sequence.skill_snapshot_id -> task_skill_snapshots` | 默认 RESTRICT |

唯一最终删除策略：

```text
Task 不允许删除
Step 不允许删除
Lease 不允许删除
Snapshot 不允许删除
Sequence 不允许删除
Audit 不允许删除
```

- 001 的 `ON DELETE CASCADE` 是历史 DDL，不再有可达删除路径；
- 不提供“无历史 Task 可删除”的例外；
- 测试清理通过删除临时数据库文件完成，不执行 SQL DELETE；
- `PRAGMA foreign_keys=OFF` 仍不能绕过 BEFORE DELETE Trigger；但直接删除 Trigger/重建表不在 SQLite 可证明范围内，属于数据库文件信任边界。

---

## 8. SQLite / Python 责任矩阵

| 项目 | SQLite 强制 | Python 必须 |
|---|---|---|
| 主键/唯一 | 是 | 生成前检查 |
| NOT NULL | 是 | 生成前检查 |
| 非空文本 | 是（显式 `IS NOT NULL` + trim） | 同义 |
| 外键 | 是（连接 `foreign_keys=ON`） | 事务内先查 |
| JSON 语法 | `json_valid` | 解析 |
| JSON 结构 | 否 | 精确键/类型/排序/唯一 |
| fingerprint 格式 | 是（长度/前缀/字符集） | 同义 + 重算 |
| UUID/ID 格式 | 否 | 是 |
| UTC 形状 | 是（GLOB） | 是 |
| 真实日期/闰年 | 否 | `parse_utc()` |
| Sequence 连续性 | 是（INSERT Trigger） | 完整前缀算法 |
| Lease 当前性 | 部分（Trigger） | 事务内读取 + 校验 |
| Task version | 是（Trigger） | 条件更新 + rowcount |
| Task/Step 状态机 | 是（Trigger） | 同义 |
| 状态字段一致性 | 部分 | 是 |
| 直接 SQL 绕过 | 不能完全阻止 | 信任边界 |

---

## 9. 目标 SQLite 验证项

实施前必须验证：

1. `json_valid()` / `json_type()` 在 3.43.1 可用；
2. `GLOB` 字符类 `[0-9]` / `[^0-9a-f]` 行为；
3. `CREATE TRIGGER` 内 `COALESCE(MAX(...), ...)` 子查询；
4. Trigger 内 `RAISE(ABORT, ...)`；
5. `PRAGMA foreign_keys=ON`；
6. `UNIQUE` 自动索引；
7. `NOT GLOB` 语法；
8. 迁移脚本中 Trigger 的 `BEGIN...END` 不被 `ensure_no_transaction_control()` 误判；
9. `MigrationRunner` 事务包裹 002/003；
10. 001 默认加载器不变。

这些项目前均为 `NOT PROVEN`。

---

## 10. 结论

```text
Schema Manifest：DESIGN COMPLETE
Runtime verification：NOT PROVEN
```

本文件不授予编码许可。
