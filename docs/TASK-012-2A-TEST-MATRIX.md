# TASK-012-2A TEST MATRIX

- 版本：final-rebuild-2
- 最终状态：`NOT READY FOR HUMAN REVIEW`
- 状态：设计稿，未执行；`Execution: NOT RUN`
- 目标：CPython 3.11.8、SQLite 3.43.1、pytest 9.1.1
- 规范来源：
  - `TASK-012-2A-FINAL-DESIGN.md`
  - `TASK-012-2A-SCHEMA-MANIFEST.md`
  - `TASK-012-2A-ALGORITHM-SPEC.md`

> 本文件只定义测试规则。未修改任何测试文件，未执行 pytest，未创建/连接数据库，未读取 `.env`，未调用外部 API，未连接真实 LCJ。
>
> 所有结果均为“预期”，不是“已通过”。

---

## 0. 测试环境规则

### 0.1 允许

- 使用 `tmp_path` 创建临时目录；
- 使用独立临时 `agent_runtime.db`；
- 使用 `load_2a_migrations()` 显式加载 001/002/003；
- 使用 `sqlite3` 直接 SQL 验证 Trigger/CHECK；
- 使用 fake clock 注入 `now`；
- 使用 synthetic `ExpectedCall` / `LeaseSnapshot`；
- 使用纯函数 fixture 计算指纹；
- 使用 `monkeypatch` 隔离环境；
- 使用多连接测试并发。

### 0.2 禁止

- 连接 `enterprise_agent.db`；
- 读取 `.env`、密钥、Token；
- 调用 DeepSeek 或任何外部 API；
- 连接真实 LCJ；
- 修改项目源码；
- 修改现有 263 个测试；
- 使用生产数据库路径；
- 在测试中执行 write/destructive Tool；
- 在 2A 测试中实现 Approval/Grant/Attempt/Transaction C。

### 0.3 建议命令（未执行）

```powershell
python -m pytest tests/test_runtime_2a_*.py -q
```

禁止直接运行根目录全量测试来替代 2A 定向测试；全量回归必须另行人工确认。

---

## 1. 迁移与加载器

| ID | 层 | 前置 | 操作 | 预期 | 失败原因 | 规则 |
|---|---|---|---|---|---|---|
| MIG-001 | Python | 空目录 | `load_default_migrations()` | 仅返回版本 1 | 默认加载器被改成 001+002+003 | FINAL-DESIGN §迁移 |
| MIG-002 | Python | 空目录 | `load_2a_migrations()` | 返回版本 1、2、3，顺序正确 | 缺文件/顺序错 | SCHEMA §1 |
| MIG-003 | Python | 001 文件 | 计算 SHA-256 | `38D703...D6F4C` | 001 被修改 | SCHEMA §2 |
| MIG-004 | SQLite | 001 已应用 | 应用 002 | 成功创建 Snapshot 与 Guard | 002 引用了尚不存在的 Sequence | SCHEMA §4/§5 |
| MIG-005 | SQLite | 001+002 | 应用 003 | 成功创建 Sequence 与 003 Trigger | 003 顺序错误 | SCHEMA §6 |
| MIG-006 | SQLite | 002 失败注入 | 执行 002 | 全部回滚；无残留表/Trigger | `executescript` 隐式提交 | FINAL-DESIGN §迁移 |
| MIG-007 | SQLite | 002/003 已应用 | 再次运行迁移 | 版本不变；不重复建表 | 非幂等 | FINAL-DESIGN §迁移 |
| MIG-008 | Python | 002/003 文件 | 扫描 `BEGIN/COMMIT/ROLLBACK` | 无事务控制语句 | `ensure_no_transaction_control()` 拒绝 | FINAL-DESIGN §迁移 |
| MIG-009 | SQLite | 001 有旧数据 | 应用 002/003 | 旧数据保留；新 Trigger 生效 | 数据丢失/表重建 | SCHEMA §1 |
| MIG-010 | SQLite | 任意连接 | 检查 `PRAGMA foreign_keys` | `1` | 外键未启用 | FINAL-DESIGN §连接 |
| MIG-011 | SQLite | 任意连接 | 检查 `journal_mode` | `wal` | WAL 未启用 | FINAL-DESIGN §连接 |
| MIG-012 | SQLite | 任意连接 | 检查 `synchronous` | `2`（FULL） | 同步级别错误 | FINAL-DESIGN §连接 |
| MIG-013 | SQLite | 任意连接 | 检查 `busy_timeout` | `5000` | 并发立即失败 | FINAL-DESIGN §连接 |
| MIG-014 | SQLite | 002 单独应用 | 查询 `sqlite_master` | 002 不依赖 `tool_call_sequence` | 002 引用缺失表 | SCHEMA §5.7 |
| MIG-015 | SQLite | 003 单独应用 | 查询 Trigger | 003 才创建 Sequence 删除限制 | Trigger 顺序错误 | SCHEMA §6.5 |
| MIG-016 | Python | 001 旧测试 | 保持 `load_default_migrations()` | 旧测试仍只看到版本 1 | 默认行为改变 | 现有测试约束 |
| MIG-017 | SQLite | 002 应用中途失败 | 查询 `schema_meta` | 版本仍为 1 | 部分提交 | FINAL-DESIGN §迁移 |
| MIG-018 | SQLite | 003 应用中途失败 | 查询 `schema_meta` | 版本仍为 2 | 部分提交 | FINAL-DESIGN §迁移 |

---

## 2. UTC 时间

| ID | 层 | 前置 | 操作 | 预期 | 失败原因 | 规则 |
|---|---|---|---|---|---|---|
| UTC-001 | Python | 无 | `format_utc(2026-01-01T00:00:00Z)` | `2026-01-01T00:00:00.000000+00:00` | 非固定格式 | ALG §1.2 |
| UTC-002 | Python | 无 | `parse_utc` 合法串 | 返回 aware UTC datetime | 解析错误 | ALG §1.3 |
| UTC-003 | Python | 无 | 年份 `0001` | 合法 | 年份补零错误 | ALG §1.3 |
| UTC-004 | Python | 无 | 年份 `9999` | 合法 | 溢出 | ALG §1.3 |
| UTC-005 | Python | 无 | `2024-02-29` | 合法 | 闰年错误 | ALG §1.3 |
| UTC-006 | Python | 无 | `2023-02-29` | `UTC_TIME_CALENDAR` | 接受非法日期 | ALG §1.3 |
| UTC-007 | Python | 无 | `2026-02-30` | `UTC_TIME_CALENDAR` | 接受非法日期 | ALG §1.3 |
| UTC-008 | Python | 无 | `24:00:00` | `UTC_TIME_CALENDAR` | 接受 24 时 | ALG §1.3 |
| UTC-009 | Python | 无 | `23:59:60` | `UTC_TIME_CALENDAR` | 接受闰秒 | ALG §1.3 |
| UTC-010 | Python | 无 | 无微秒 | `UTC_TIME_LENGTH` | 长度错误 | ALG §1.3 |
| UTC-011 | Python | 无 | 5 位微秒 | `UTC_TIME_LENGTH` | 长度错误 | ALG §1.3 |
| UTC-012 | Python | 无 | 7 位微秒 | `UTC_TIME_LENGTH` | 长度错误 | ALG §1.3 |
| UTC-013 | Python | 无 | 后缀 `Z` | `UTC_TIME_SHAPE` | 接受 Z | ALG §1.3 |
| UTC-014 | Python | 无 | `+0000` | `UTC_TIME_SHAPE` | 接受非冒号偏移 | ALG §1.3 |
| UTC-015 | Python | 无 | `+01:00` | `UTC_TIME_SHAPE` | 接受非 UTC | ALG §1.3 |
| UTC-016 | Python | 无 | 非 ASCII 数字 | `UTC_TIME_SHAPE` | 接受 Unicode 数字 | ALG §1.3 |
| UTC-017 | Python | 无 | `None` | `UTC_TIME_TYPE` | 类型错误 | ALG §1.3 |
| UTC-018 | Python | 无 | `2026-02-30...` 但形状合法 | Python 拒绝 | 只做 GLOB | ALG §1.7 |
| UTC-019 | SQLite | 002 | 直接插入 Task `created_at` 31 字符 | Trigger 拒绝 | 形状检查缺失 | SCHEMA §5.4 |
| UTC-020 | SQLite | 002 | 直接插入 Step `updated_at` 无微秒 | Trigger 拒绝 | 形状检查缺失 | SCHEMA §5.5 |
| UTC-021 | SQLite | 002 | 直接插入 Lease 非 UTC | Trigger 拒绝 | 形状检查缺失 | SCHEMA §5.6 |
| UTC-022 | SQLite | 002 | 直接插入 Snapshot 非 UTC | CHECK 拒绝 | 形状检查缺失 | SCHEMA §4.1 |
| UTC-023 | SQLite | 003 | 直接插入 Sequence 非 UTC | CHECK 拒绝 | 形状检查缺失 | SCHEMA §6.1 |
| UTC-024 | SQLite | 002 | 直接插入 Audit 非 UTC | Trigger 拒绝 | 形状检查缺失 | SCHEMA §5.7 |
| UTC-025 | Python | 无 | `now_utc()` | 32 字符 UTC | 本地时间 | ALG §1.4 |
| UTC-026 | Python | 无 | `+08:00` 输入 `format_utc` | 转换为 UTC | 保留本地偏移 | ALG §1.2 |
| UTC-027 | SQLite | 002 | 直接插入 `2026-02-30` | SQLite GLOB 通过，Python 读取拒绝 | SQLite 无法校验日历 | ALG §1.7 |
| UTC-028 | Python | 无 | `parse_utc` 后再 `format_utc` | 字节级相同 | 非规范输入通过 | ALG §1.3 |

---

## 3. Task / Step / Lease / Audit 结构守卫

### 3.1 Task

| ID | 层 | 前置 | 操作 | 预期 | 失败原因 | 规则 |
|---|---|---|---|---|---|---|
| TASK-001 | SQLite | 002 | 插入 pending/version=1 | 成功 | 初始状态错误 | SCHEMA §5.4 |
| TASK-002 | SQLite | 002 | 插入 running/version=1 | Trigger 拒绝 | 绕过初始状态 | SCHEMA §5.4 |
| TASK-003 | SQLite | 002 | 插入 pending/version=2 | Trigger 拒绝 | 初始版本错误 | SCHEMA §5.4 |
| TASK-004 | SQLite | 002 | `version=version+1` 更新 | 成功 | 版本不增 | SCHEMA §5.1 |
| TASK-005 | SQLite | 002 | 版本不变更新 | Trigger 拒绝 | 版本未增 | SCHEMA §5.1 |
| TASK-006 | SQLite | 002 | `version+2` | Trigger 拒绝 | 跳跃版本 | SCHEMA §5.1 |
| TASK-007 | SQLite | 002 | `pending -> running` | 成功 | 合法转换被拒 | SCHEMA §5.2 |
| TASK-008 | SQLite | 002 | `running -> success` | 成功 | 合法转换被拒 | SCHEMA §5.2 |
| TASK-009 | SQLite | 002 | `pending -> success` | Trigger 拒绝 | 跳过 running | SCHEMA §5.2 |
| TASK-010 | SQLite | 002 | `success -> running` | Trigger 拒绝 | 终态不可变 | SCHEMA §5.2 |
| TASK-011 | SQLite | 002 | `manual_review -> success` | 成功 | 人工复核出口缺失 | SCHEMA §5.2 |
| TASK-012 | SQLite | 002 | 修改 `task_id` | Trigger 拒绝 | 身份可变 | SCHEMA §5.1 |
| TASK-013 | SQLite | 002 | `goal = ''` | Trigger 拒绝 | 空目标 | SCHEMA §5.4 |
| TASK-014 | SQLite | 002 | `plan_json='not json'` | Trigger 拒绝 | 非 JSON | SCHEMA §5.4 |
| TASK-015 | SQLite | 002 | `plan_json='[]'` | Trigger 拒绝 | JSON 不是 object | SCHEMA §5.4 |
| TASK-016 | SQLite | 002 | `created_at` 31 字符 | Trigger 拒绝 | 时间形状 | SCHEMA §5.4 |
| TASK-017 | SQLite | 002 | 删除有 Audit 的 Task | Trigger 拒绝 | 审计可删 | SCHEMA §5.3 |
| TASK-018 | SQLite | 002 | 删除有 Snapshot 的 Task | Trigger 拒绝 | 快照可删 | SCHEMA §5.3 |
| TASK-019 | SQLite | 002 | 删除无历史的 Task（含 Step/Lease） | Trigger 拒绝 | 禁止删除历史 | SCHEMA §7 |
| TASK-020 | SQLite | 002 | 删除有 Sequence 的 Task | Trigger 拒绝 | 禁止删除历史 | SCHEMA §7 |
| TASK-021 | SQLite | 002 | 非法 `task_id` FK | FK 拒绝 | 无外键 | SCHEMA §7 |
| TASK-022 | SQLite | 002 | `UPDATE tasks SET status=status` | Trigger 拒绝 | 同状态伪更新 | SCHEMA §5.2 |
| TASK-023 | SQLite | 002 | `status='approved'` 插入 | Trigger 拒绝 | 非 pending 初始 | SCHEMA §5.4 |
| TASK-024 | Python | 002 | `TaskStatus` 读取 approved 行 | 能读或明确拒绝 | Python enum 缺 approved | FINAL-DESIGN §冲突 |
| TASK-025 | Python | 002 | `TaskPlan.created_at` 本地时间 | 2A 不直接写该值 | 本地时间入库 | FINAL-DESIGN §时间 |
| TASK-026 | SQLite | 002 | Task `success -> failed` | Trigger 拒绝 | 终态可变 | SCHEMA §5.2A |
| TASK-027 | SQLite | 002 | Task `partial -> running` | Trigger 拒绝 | 终态可变 | SCHEMA §5.2A |
| TASK-028 | SQLite | 002 | Task `failed -> success` | Trigger 拒绝 | 终态可变 | SCHEMA §5.2A |
| TASK-029 | SQLite | 002 | Task `denied -> running` | Trigger 拒绝 | 终态可变 | SCHEMA §5.2A |
| TASK-030 | SQLite | 002 | 终态 Task 仅改 `updated_at` | Trigger 拒绝 | 审计更新例外 | SCHEMA §5.2A |
| TASK-031 | SQLite | 002 | `pending` 且 `error` 非空 | Trigger 拒绝 | 字段组合 | SCHEMA §5.2C |
| TASK-032 | SQLite | 002 | `running` 且 `paused_step_id` 非空 | Trigger 拒绝 | 字段组合 | SCHEMA §5.2C |
| TASK-033 | SQLite | 002 | `waiting_approval` 缺 `approval_request_id` | Trigger 拒绝 | 字段组合 | SCHEMA §5.2C |
| TASK-034 | SQLite | 002 | `success` 且 `error` 非空 | Trigger 拒绝 | 字段组合 | SCHEMA §5.2C |
| TASK-035 | SQLite | 002 | `failed` 且 `error=''` | Trigger 拒绝 | 字段组合 | SCHEMA §5.2C |
| TASK-036 | SQLite | 002 | `partial` 且 `error IS NULL` | Trigger 拒绝 | 字段组合 | SCHEMA §5.2C |
| TASK-037 | SQLite | 002 | `approved` 且 `paused_logical_call_id='x'` | Trigger 拒绝 | 字段组合 | SCHEMA §5.2C |
| TASK-038 | SQLite | 002 | 修改 `created_at` | Trigger 拒绝 | 审计时间可变 | SCHEMA §5.1 |

### 3.2 Step

| ID | 层 | 前置 | 操作 | 预期 | 失败原因 | 规则 |
|---|---|---|---|---|---|---|
| STEP-001 | SQLite | 002 | 插入 pending/null result/null error | 成功 | 初始状态错误 | SCHEMA §5.5 |
| STEP-002 | SQLite | 002 | 插入 success | Trigger 拒绝 | 绕过初始状态 | SCHEMA §5.5 |
| STEP-003 | SQLite | 002 | 插入 result_json 非空 | Trigger 拒绝 | 初始结果不允许 | SCHEMA §5.5 |
| STEP-004 | SQLite | 002 | 插入 error 非空 | Trigger 拒绝 | 初始错误不允许 | SCHEMA §5.5 |
| STEP-005 | SQLite | 002 | `pending -> running` | 成功 | 合法转换被拒 | SCHEMA §5.5 |
| STEP-006 | SQLite | 002 | `running -> success` | 成功 | 合法转换被拒 | SCHEMA §5.5 |
| STEP-007 | SQLite | 002 | `success -> running` | Trigger 拒绝 | 终态可变 | SCHEMA §5.5 |
| STEP-008 | SQLite | 002 | 修改 `step_index` | Trigger 拒绝 | 身份可变 | SCHEMA §5.5 |
| STEP-009 | SQLite | 002 | 修改 `step_id` | Trigger 拒绝 | 身份可变 | SCHEMA §5.5 |
| STEP-010 | SQLite | 002 | 修改 `skill_name=''` | Trigger 拒绝 | 空 Skill | SCHEMA §5.5 |
| STEP-011 | SQLite | 002 | `result_json='[]'` | Trigger 拒绝 | 非 object | SCHEMA §5.5 |
| STEP-012 | SQLite | 002 | `updated_at` 无微秒 | Trigger 拒绝 | 时间形状 | SCHEMA §5.5 |
| STEP-013 | SQLite | 002 | 删除有 Snapshot 的 Step | Trigger 拒绝 | 禁止删除历史 | SCHEMA §5.5C |
| STEP-014 | SQLite | 002 | 删除有 Audit 的 Step | Trigger 拒绝 | 禁止删除历史 | SCHEMA §5.5C |
| STEP-015 | SQLite | 002 | 删除有 Sequence 的 Step | Trigger 拒绝 | 禁止删除历史 | SCHEMA §7 |
| STEP-016 | SQLite | 002 | 负 `step_index` | Trigger 拒绝 | 负索引 | SCHEMA §5.5 |
| STEP-017 | SQLite | 002 | Step `success -> failed` | Trigger 拒绝 | 终态可变 | SCHEMA §5.5A |
| STEP-018 | SQLite | 002 | Step `failed -> success` | Trigger 拒绝 | 终态可变 | SCHEMA §5.5A |
| STEP-019 | SQLite | 002 | Step `skipped -> running` | Trigger 拒绝 | 终态可变 | SCHEMA §5.5A |
| STEP-020 | SQLite | 002 | 终态 Step 仅改 `updated_at` | Trigger 拒绝 | 纯审计更新例外 | SCHEMA §5.5A |
| STEP-021 | SQLite | 002 | `success` 且 `result_json=NULL` | Trigger 拒绝 | 字段组合 | SCHEMA §5.5B |
| STEP-022 | SQLite | 002 | `success` 且 `result_json='[]'` | Trigger 拒绝 | 非 object | SCHEMA §5.5B |
| STEP-023 | SQLite | 002 | `failed` 且 `error=NULL` | Trigger 拒绝 | 字段组合 | SCHEMA §5.5B |
| STEP-024 | SQLite | 002 | `skipped` 且 `result_json` 非空 | Trigger 拒绝 | 字段组合 | SCHEMA §5.5B |
| STEP-025 | SQLite | 002 | `pending` 且 `error` 非空 | Trigger 拒绝 | 字段组合 | SCHEMA §5.5B |

### 3.3 Lease 结构

| ID | 层 | 前置 | 操作 | 预期 | 失败原因 | 规则 |
|---|---|---|---|---|---|---|
| LEASE-S-001 | SQLite | 002 | 插入 fence=1 | 成功 | 初始 fence 错 | SCHEMA §5.6 |
| LEASE-S-002 | SQLite | 002 | 插入 fence=2 | Trigger 拒绝 | 初始 fence 非 1 | SCHEMA §5.6 |
| LEASE-S-003 | SQLite | 002 | `owner_id=''` | Trigger 拒绝 | 空 owner | SCHEMA §5.6 |
| LEASE-S-004 | SQLite | 002 | `expires <= acquired` | Trigger 拒绝 | 区间非法 | SCHEMA §5.6 |
| LEASE-S-005 | SQLite | 002 | 非 UTC acquired | Trigger 拒绝 | 时间形状 | SCHEMA §5.6 |
| LEASE-S-006 | SQLite | 002 | 续期，fence 不变 | 成功 | 合法续期被拒 | SCHEMA §5.6 |
| LEASE-S-007 | SQLite | 002 | 续期时 fence+1 | Trigger 拒绝 | 续期改 fence | SCHEMA §5.6 |
| LEASE-S-008 | SQLite | 002 | 同 owner 过期后 fence+1 重取 | 成功 | 合法重取被拒 | SCHEMA §5.6 |
| LEASE-S-009 | SQLite | 002 | 新 owner 同 fence | Trigger 拒绝 | fence 未增 | SCHEMA §5.6 |
| LEASE-S-010 | SQLite | 002 | 新租约 acquired < 旧 expires | Trigger 拒绝 | 租约重叠 | SCHEMA §5.6 |
| LEASE-S-011 | SQLite | 002 | 修改 `task_id` | Trigger 拒绝 | 身份可变 | SCHEMA §5.6 |
| LEASE-S-012 | SQLite | 002 | 删除任意 Lease | Trigger 拒绝 | 禁止删除历史 | SCHEMA §7 |
| LEASE-S-013 | SQLite | 002 | 删除无历史 Lease | Trigger 拒绝 | 禁止删除历史 | SCHEMA §7 |
| LEASE-S-014 | SQLite | 002 | 释放：expires=now | 成功 | 释放被拒 | SCHEMA §5.6 |
| LEASE-S-015 | SQLite | 002 | 释放：expires<=acquired | Trigger 拒绝 | 区间非法 | SCHEMA §5.6 |
| LEASE-S-016 | SQLite | 002 | 续期：expires 缩短（仍在未来） | Trigger 拒绝 | 续期必须延长 | SCHEMA §5.6 |
| LEASE-S-017 | SQLite | 002 | 续期：expires 不变 | Trigger 拒绝 | 未延长 | SCHEMA §5.6 |
| LEASE-S-018 | SQLite | 002 | 续期：expires 延到过去 | Trigger 拒绝 | 过期续期 | SCHEMA §5.6 |
| LEASE-S-019 | SQLite | 002 | 已过期 Lease 原地延长 | Trigger 拒绝 | 必须 fence+1 | SCHEMA §5.6 |
| LEASE-S-020 | SQLite | 002 | 接管：fence 5 -> 100 | Trigger 拒绝 | 跳号 | SCHEMA §5.6 |
| LEASE-S-021 | SQLite | 002 | 接管：fence 5 -> 4 | Trigger 拒绝 | 回退 | SCHEMA §5.6 |
| LEASE-S-022 | SQLite | 002 | 接管：fence 5 -> 6 但 acquired < old expires | Trigger 拒绝 | 租约重叠 | SCHEMA §5.6 |
| LEASE-S-023 | SQLite | 002 | 接管：fence 5 -> 6 但 expires <= acquired | Trigger 拒绝 | 区间非法 | SCHEMA §5.6 |
| LEASE-S-024 | SQLite | 002 | `acquired_at='2026-02-30T00:00:00.000000+00:00'` | Trigger 拒绝 | 非法日历 | SCHEMA §5.6 |
| LEASE-S-025 | SQLite | 002 | `lease_expires_at` 用 `+08:00` | Trigger 拒绝 | 非 UTC | SCHEMA §5.6 |
| LEASE-S-026 | SQLite | 002 | `lease_expires_at` 无微秒 | Trigger 拒绝 | 形状 | SCHEMA §5.6 |
| LEASE-S-027 | SQLite | 002 | 旧 owner 修改新 Lease | Trigger 拒绝 | 陈旧 owner | SCHEMA §5.6 |
| LEASE-S-028 | SQLite | 002 | 旧 fence 修改新 Lease | Trigger 拒绝 | 陈旧 fence | SCHEMA §5.6 |

### 3.4 Audit

| ID | 层 | 前置 | 操作 | 预期 | 失败原因 | 规则 |
|---|---|---|---|---|---|---|
| AUD-001 | SQLite | 002 | 插入合法事件 | 成功 | 审计不可写 | SCHEMA §5.7 |
| AUD-002 | SQLite | 002 | `event_id=''` | Trigger 拒绝 | 空 ID | SCHEMA §5.7 |
| AUD-003 | SQLite | 002 | `event_type=''` | Trigger 拒绝 | 空类型 | SCHEMA §5.7 |
| AUD-004 | SQLite | 002 | `created_at` 无微秒 | Trigger 拒绝 | 时间形状 | SCHEMA §5.7 |
| AUD-005 | SQLite | 002 | `UPDATE audit_events` | Trigger 拒绝 | 审计可改 | SCHEMA §5.7 |
| AUD-006 | SQLite | 002 | `DELETE audit_events` | Trigger 拒绝 | 审计可删 | SCHEMA §5.7 |

---

## 4. Lease 算法

| ID | 层 | 前置 | 操作 | 预期 | 失败原因 | 规则 |
|---|---|---|---|---|---|---|
| LEASE-001 | Python+SQLite | 无 Lease | `acquire` | 插入 fence=1 | 首取失败 | ALG §3.2 |
| LEASE-002 | Python+SQLite | 有效 Lease 属 A | B `acquire` | `LEASE_HELD` | 抢占有效租约 | ALG §3.2 |
| LEASE-003 | Python+SQLite | 有效 Lease 属 A | A `acquire` | 续期，fence 不变 | 续期失败 | ALG §3.2 |
| LEASE-004 | Python+SQLite | A 过期 | A `acquire` | fence+1，acquired=now | 未 fencing | ALG §3.2 |
| LEASE-005 | Python+SQLite | A 过期 | B `acquire` | fence+1，owner=B | 未接管 | ALG §3.2 |
| LEASE-006 | Python+SQLite | A `release` | B `acquire` | 成功 | 释放不生效 | ALG §3.4 |
| LEASE-007 | Python+SQLite | A 过期 | A `renew` | `LEASE_EXPIRED` | 过期续期 | ALG §3.3 |
| LEASE-008 | Python+SQLite | A 过期 | A `release` | `LEASE_EXPIRED` | 过期释放 | ALG §3.4 |
| LEASE-009 | Python+SQLite | now < acquired | 任意 | `LEASE_CLOCK_BACKWARDS` | 时钟倒退 | ALG §3.5 |
| LEASE-010 | Python+SQLite | 并发续期 | 两个连接 | 一个成功，一个 rowcount=0 | 丢失更新 | ALG §3.2 |
| LEASE-011 | Python+SQLite | 连续 takeover | 观察 fence | 严格递增 | fence 回退 | ALG §3.6 |
| LEASE-012 | Python+SQLite | 有效 Lease | `validate` | 成功 | 校验失败 | ALG §3.5 |
| LEASE-013 | Python+SQLite | 过期 Lease | `validate` | `LEASE_EXPIRED` | 过期可用 | ALG §3.5 |
| LEASE-014 | Python+SQLite | owner 不符 | `validate` | `LEASE_OWNER_MISMATCH` | 旧 owner 可用 | ALG §3.5 |
| LEASE-015 | Python+SQLite | fence 不符 | `validate` | `LEASE_FENCE_MISMATCH` | 旧 fence 可用 | ALG §3.5 |
| LEASE-016 | Python | `ttl_us=0` | `acquire` | `LEASE_TTL_RANGE` | 零租约 | ALG §1.5 |
| LEASE-017 | Python | `ttl_us=86400000001` | `acquire` | `LEASE_TTL_RANGE` | 超长租约 | ALG §1.5 |
| LEASE-018 | Python | `ttl_us` 溢出 | `acquire` | `LEASE_TTL_OVERFLOW` | 溢出 | ALG §1.5 |
| LEASE-019 | Python | `now == expires` | `validate` | `LEASE_EXPIRED` | 边界错误 | ALG §3.7 |
| LEASE-020 | Python | `now == acquired` | `validate` | 成功 | 边界错误 | ALG §3.7 |
| LEASE-021 | Python | 不存在的 Task | `acquire` | `TASK_NOT_FOUND` | 无 Task | ALG §3.2 |
| LEASE-022 | Python | Task=success | `acquire` | `TASK_NOT_LEASABLE` | 终态可执行 | ALG §3.2 |
| LEASE-023 | Python | 两个连接同时首取 | `acquire` | 一个成功 | 双持有 | ALG §3.2 |
| LEASE-024 | Python+SQLite | A 执行中 B 接管 | A 写入 | A 条件更新失败 | 旧 fence 写入 | FINAL-DESIGN §fencing |
| LEASE-025 | SQLite | A 释放 | 查询行 | 行仍存在，expires=release_at | 删除行 | ALG §3.4 |
| LEASE-026 | Python | 非法 owner 字符 | `acquire` | `OWNER_ID_FORMAT` | 注入/空 | ALG §3.2 |
| LEASE-027 | Python | `now` 非法 | `acquire` | `UTC_TIME_*` | 时间未校验 | ALG §1.3 |
| LEASE-028 | Python | 进入事务前校验后过期 | 写事务 | 事务内重新校验失败 | TOCTOU | ALG §3.5 |
| LEASE-029 | SQLite | 直接 `UPDATE fence=fence-1` | 更新 | Trigger 拒绝 | fence 回退 | SCHEMA §5.6 |
| LEASE-030 | SQLite | 直接 `UPDATE acquired` 同租约 | 更新 | Trigger 拒绝 | 续期改 acquired | SCHEMA §5.6 |
| LEASE-031 | SQLite | 当前 fence=5 | 直接 `UPDATE fencing_token=100` | Trigger 拒绝 | fence 跳号 | SCHEMA §5.6 |
| LEASE-032 | SQLite | 当前 fence=5 | 直接 `UPDATE fencing_token=4` | Trigger 拒绝 | fence 回退 | SCHEMA §5.6 |
| LEASE-033 | SQLite | 同一 owner 有效 Lease | 直接缩短 `lease_expires_at`（未来） | Trigger 拒绝 | 续期必须延长 | SCHEMA §5.6 |
| LEASE-034 | SQLite | 插入/更新 | `acquired_at='2026-02-30T...'` | Trigger 拒绝 | 非法日期 | SCHEMA §5.6 |
| LEASE-035 | SQLite | 插入/更新 | `lease_expires_at` 带 `+08:00` | Trigger 拒绝 | 非 UTC | SCHEMA §5.6 |
| LEASE-036 | SQLite | 旧租约已过期 | 新租约 `acquired_at < 旧 expires` | Trigger 拒绝 | 时间重叠 | SCHEMA §5.6 |
| LEASE-037 | SQLite | 已接管给 B | 旧 owner A 以条件 `WHERE owner_id='A' AND fencing_token=5` 更新 | `rowcount=0` | 旧 owner 修改新租约 | SCHEMA §5.6 |
| LEASE-037A | SQLite | 已接管给 B | 直接 `UPDATE ... SET owner_id='A'`（无 WHERE） | Trigger 拒绝（fence 非 OLD+1 / acquired 重叠） | 旧 owner 篡改身份 | SCHEMA §5.6 |
| LEASE-038 | SQLite | 已接管 fence=6 | 旧 fence=5 以条件 `WHERE fencing_token=5` 更新 | `rowcount=0` | 旧 fence 修改新租约 | SCHEMA §5.6 |
| LEASE-038A | SQLite | 已接管 fence=6 | 直接 `UPDATE ... SET fencing_token=5`（无 WHERE） | Trigger 拒绝（fence 回退） | 旧 fence 篡改 token | SCHEMA §5.6 |
| LEASE-038B | SQLite | 已接管 fence=6 | 直接 `UPDATE ... SET lease_expires_at=<未来更晚值>`，owner/acquired/fence 全不变 | **Trigger 放行**（`NOT PROVEN`/已知边界） | 纯续期形状无法识别调用者 | FINAL-DESIGN §6.6 B-17 |
| LEASE-039 | SQLite | 旧租约已过期 | 接管时 `acquired_at >= 旧 expires` 但 `lease_expires_at <= now` | Trigger 拒绝 | 接管出生即过期 | SCHEMA §5.6 |
| LEASE-040 | SQLite | 无 Lease | 首次插入 `acquired_at > now` | Trigger 拒绝 | 未来租约 | SCHEMA §5.6 |

---

## 5. Sequence

### 5.1 正常路径

| ID | 层 | 前置 | 操作 | 预期 | 失败原因 | 规则 |
|---|---|---|---|---|---|---|
| SEQ-001 | Python+SQLite | 无行、无调用 | `validate_sequence_prefix` | 成功，M=0 | 空序列失败 | ALG §4.7 |
| SEQ-002 | Python+SQLite | 无行、1 调用 | `append_sequence` | 插入 index 1 | 首调用失败 | ALG §4.8 |
| SEQ-003 | Python+SQLite | 行 1 | 目标 2 调用 | 追加 index 2 | 正常追加失败 | ALG §4.8 |
| SEQ-004 | Python+SQLite | 行 1、2、3 | 目标 3 调用 | 通过，当前行绑定当前 lease | 当前行校验失败 | ALG §4.7 |
| SEQ-005 | Python+SQLite | 行 1、2 | 目标 2 调用 | 通过 | 历史行误判 | ALG §4.7 |
| SEQ-006 | Python+SQLite | 行 1..5 | 目标 5 | 全部历史行逐行校验 | 只校验当前行 | ALG §4.7 |
| SEQ-007 | Python+SQLite | 行 1..5 | 修改第 2 行参数后读取 | 校验失败 | 历史参数未校验 | ALG §4.4 |
| SEQ-008 | Python+SQLite | 行 1..5 | 修改第 2 行 lease 后读取 | 校验失败 | 历史 lease 未校验 | ALG §4.4 |
| SEQ-009 | Python+SQLite | 同一 lease 续期 | 行 1、2 expires 不同 | 通过 | 续期被误判 | ALG §4.5 |
| SEQ-010 | Python+SQLite | 新 lease 接管 | 行 1 旧、行 2 新 | 通过，fence 增 | 接管被误判 | ALG §4.5 |

### 5.2 非法路径

| ID | 层 | 前置 | 操作 | 预期 | 失败原因 | 规则 |
|---|---|---|---|---|---|---|
| SEQ-101 | Python | 目标 3，DB 仅 1 | `validate` | `SEQUENCE_TARGET_GAP` | 跳过 index 2 | ALG §4.7 |
| SEQ-102 | Python | 目标 3，DB 空 | `append` | `SEQUENCE_TARGET_GAP` | 一次跳写 3 行 | ALG §4.7 |
| SEQ-103 | SQLite | DB 行 1、3 | 读取 | 连续性失败 | gap 被接受 | ALG §4.7 |
| SEQ-104 | Python | 目标 2，DB 1、2、3 | `validate` | `SEQUENCE_TARGET_SHORTER` | 历史被截断 | ALG §4.7 |
| SEQ-105 | Python | tool_name 不同 | `validate` | `SEQUENCE_TOOL_MISMATCH` | Tool 替换 | ALG §4.4 |
| SEQ-106 | Python | args_digest 不同 | `validate` | `SEQUENCE_ARGS_MISMATCH` | 参数替换 | ALG §4.4 |
| SEQ-107 | Python | risk_level 不同 | `validate` | `SEQUENCE_RISK_MISMATCH` | 风险降级 | ALG §4.4 |
| SEQ-108 | Python | 目标含 `read` | `validate` | `SEQUENCE_RISK_NOT_BOUND` | read 写入序列 | ALG §4.2 |
| SEQ-109 | Python | `logical_call_id='1'` | `validate` | `SEQUENCE_LOGICAL_ID` | 非 `pos:n` | ALG §4.4 |
| SEQ-110 | Python | snapshot_id 不同 | `validate` | `SEQUENCE_SNAPSHOT_MISMATCH` | 换快照 | ALG §4.4 |
| SEQ-111 | Python | snapshot 不存在 | `validate` | `SNAPSHOT_NOT_FOUND` | 无快照 | ALG §4.7 |
| SEQ-112 | Python | Task/Step 不存在 | `validate` | `TASK_NOT_FOUND` / `STEP_NOT_FOUND` | 悬挂序列 | ALG §4.7 |
| SEQ-113 | Python | 历史行 created_at 非 UTC | `validate` | `UTC_TIME_*` | 时间未校验 | ALG §4.4 |
| SEQ-114 | Python | 历史行 created_at 在 lease 外 | `validate` | `SEQUENCE_CREATED_OUTSIDE_LEASE` | 时间穿越 | ALG §4.4 |
| SEQ-115 | Python | 历史行 lease_acquired >= expires | `validate` | `SEQUENCE_LEASE_INTERVAL` | 区间非法 | ALG §4.4 |
| SEQ-116 | Python | 同 lease fence 改变 | `validate` | `SEQUENCE_FENCE_CHANGED_WITHIN_LEASE` | fence 被改写 | ALG §4.5 |
| SEQ-117 | Python | 新 lease fence 未增 | `validate` | `SEQUENCE_FENCE_NOT_INCREASING` | 旧 fence 复用 | ALG §4.5 |
| SEQ-118 | Python | 新 lease 与旧租约重叠 | `validate` | `SEQUENCE_LEASE_OVERLAP` | 双持有 | ALG §4.5 |
| SEQ-119 | Python | 当前行 owner 不同 | `validate` | `CURRENT_LEASE_OWNER` | 旧 owner 当前 | ALG §4.6 |
| SEQ-120 | Python | 当前行 fence 不同 | `validate` | `CURRENT_LEASE_FENCE` | 旧 fence 当前 | ALG §4.6 |
| SEQ-121 | Python | 当前行 acquired 不同 | `validate` | `CURRENT_LEASE_ACQUIRED` | 旧租约当前 | ALG §4.6 |
| SEQ-122 | Python | 当前行 expires 不同 | `validate` | `CURRENT_LEASE_EXPIRES` | 旧租约当前 | ALG §4.6 |
| SEQ-123 | Python | 当前 lease 过期 | `validate` | `LEASE_EXPIRED` | 过期可写 | ALG §4.6 |
| SEQ-124 | Python | 当前行 created_at 越界 | `validate` | `SEQUENCE_CREATED_OUTSIDE_LEASE` | 时间穿越 | ALG §4.4 |
| SEQ-125 | Python | 追加时当前 lease 的 fence 未增 | `validate` | `CURRENT_LEASE_FENCE_NOT_INCREASING` | 旧 fence 追加 | ALG §4.7 |
| SEQ-126 | Python | 追加时新 lease 与历史重叠 | `validate` | `CURRENT_LEASE_OVERLAP` | 双持有追加 | ALG §4.7 |
| SEQ-127 | Python | 历史行 `created_at > authorized_at` | `validate` | `SEQUENCE_CREATED_AFTER_AUTHORIZED` | 授权早于创建 | ALG §4.4 |
| SEQ-128 | Python | 历史行 `authorized_at >= lease_expires_at` | `validate` | `SEQUENCE_AUTHORIZED_OUTSIDE_LEASE` | 授权越出租约 | ALG §4.4 |
| SEQ-129 | Python | 当前行 `authorized_at` 不在当前 lease | `validate` | `CURRENT_AUTHORIZED_OUTSIDE_LEASE` | 旧授权当前 | ALG §4.6 |
| SEQ-130 | Python | 当前行 `authorized_at > now` | `validate` | `CURRENT_AUTHORIZED_AFTER_NOW` | 未来授权 | ALG §4.6 |
| SEQ-131 | Python | 当前行 `created_at > authorized_at` | `validate` | `CURRENT_CREATED_AFTER_AUTHORIZED` | 创建晚于授权 | ALG §4.6 |
| SEQ-132 | Python | 追加新行时 `authorized_at` 在旧 lease | `append` | `CURRENT_AUTHORIZED_OUTSIDE_LEASE` | 旧授权绑定新行 | ALG §4.6 |
| SEQ-133 | Python | 追加新行时 `authorized_at > now` | `append` | `CURRENT_AUTHORIZED_AFTER_NOW` | 未来授权 | ALG §4.6 |
| SEQ-134 | Python | 同 lease 的后续行 `lease_expires_at` 回退 | `validate` | `SEQUENCE_LEASE_EXPIRES_REWIND` | 租约窗口回退 | ALG §4.5 |
| SEQ-135 | Python | 同 lease 的后续行 `created_at` 倒序 | `validate` | `SEQUENCE_CREATED_ORDER` | 调用时间倒序 | ALG §4.5 |

### 5.3 直接 SQL Bypass

| ID | 层 | 前置 | 操作 | 预期 | 失败原因 | 规则 |
|---|---|---|---|---|---|---|
| SEQ-201 | SQLite | 003 | 直接插入 call_index=2（无 1） | Trigger 拒绝 | gap | SCHEMA §6.3 |
| SEQ-202 | SQLite | 003 | 直接插入 call_index=4（有 1、2） | Trigger 拒绝（只允许 3） | 跳写 | SCHEMA §6.3 |
| SEQ-202A | SQLite | 003 | 直接插入 call_index=3（有 1、2） | 允许（单行连续 +1） | Trigger 误拒 | SCHEMA §6.3 |
| SEQ-203 | SQLite | 003 | 直接插入 `logical_call_id='x'` | CHECK/Trigger 拒绝 | 非 `pos:n` | SCHEMA §6.1 |
| SEQ-204 | SQLite | 003 | 直接插入 `risk_level='read'` | CHECK 拒绝 | read 入序列 | SCHEMA §6.1 |
| SEQ-205 | SQLite | 003 | 直接插入 `args_digest='sha256:zzzz'` | CHECK 拒绝 | 摘要格式 | SCHEMA §6.1 |
| SEQ-206 | SQLite | 003 | 直接插入 `args_digest` 63 hex | CHECK 拒绝 | 长度 | SCHEMA §6.1 |
| SEQ-207 | SQLite | 003 | 直接插入 `args_digest` 64 hex + `!` | CHECK 拒绝 | 长度/字符 | SCHEMA §6.1 |
| SEQ-208 | SQLite | 003 | 直接插入 snapshot 不匹配 | Trigger 拒绝 | 快照替换 | SCHEMA §6.3 |
| SEQ-209 | SQLite | 003 | 直接插入 lease owner 不匹配 | Trigger 拒绝 | 旧 lease | SCHEMA §6.3 |
| SEQ-210 | SQLite | 003 | 直接插入 lease fence 不匹配 | Trigger 拒绝 | 旧 fence | SCHEMA §6.3 |
| SEQ-211 | SQLite | 003 | 直接插入 created_at 在 lease 外 | Trigger 拒绝 | 时间穿越 | SCHEMA §6.3 |
| SEQ-212 | SQLite | 003 | 直接 `UPDATE tool_call_sequence` | Trigger 拒绝 | 可改写 | SCHEMA §6.4 |
| SEQ-213 | SQLite | 003 | 直接 `DELETE tool_call_sequence` | Trigger 拒绝 | 可删除 | SCHEMA §6.4 |
| SEQ-214 | SQLite | 003 | 直接插入 `logical_call_id` 重复 | UNIQUE 拒绝 | 重复逻辑调用 | SCHEMA §6.1 |
| SEQ-215 | SQLite | 003 | 直接插入 call_index 重复 | PK 拒绝 | 重复位置 | SCHEMA §6.1 |
| SEQ-216 | SQLite | 003 | 直接插入 snapshot 不存在 | FK/Trigger 拒绝 | 无快照 | SCHEMA §6.1 |
| SEQ-217 | SQLite | 003 | 直接插入 Task/Step 不存在 | FK 拒绝 | 悬挂 | SCHEMA §6.1 |
| SEQ-218 | SQLite | 003 | 直接插入 `lease_acquired_at` 31 字符 | CHECK 拒绝 | 时间形状 | SCHEMA §6.1 |
| SEQ-219 | SQLite | 003 | 直接插入 `created_at >= lease_expires_at` | CHECK 拒绝 | 时间穿越 | SCHEMA §6.1 |
| SEQ-219A | SQLite | 003 | 直接插入 `authorized_at` 31 字符 | CHECK 拒绝 | 时间形状 | SCHEMA §6.1 |
| SEQ-219B | SQLite | 003 | 直接插入 `authorized_at` 非 UTC/TZ | CHECK 拒绝 | 时间语义 | SCHEMA §6.1 |
| SEQ-219C | SQLite | 003 | 直接插入 `created_at > authorized_at` | CHECK 拒绝 | 授权早于创建 | SCHEMA §6.1 |
| SEQ-219D | SQLite | 003 | 直接插入 `authorized_at >= lease_expires_at` | CHECK/Trigger 拒绝 | 授权越出租约 | SCHEMA §6.1/§6.3 |
| SEQ-219E | SQLite | 003 | 直接插入 `authorized_at < lease_acquired_at` | CHECK/Trigger 拒绝 | 授权早于租约 | SCHEMA §6.1/§6.3 |
| SEQ-220 | SQLite | 003 | `PRAGMA foreign_keys=OFF` 后插入 | 可能绕过 FK | SQLite 信任边界 | SCHEMA §8 |
| SEQ-221 | SQLite | 003 | 直接修改 snapshot 后读取 Sequence | Snapshot Trigger 拒绝 | 快照可改 | SCHEMA §4.3 |
| SEQ-222 | SQLite | 003 | 直接删除 Snapshot | Trigger 拒绝 | 快照可删 | SCHEMA §4.3 |

---

## 6. Skill Snapshot

| ID | 层 | 前置 | 操作 | 预期 | 失败原因 | 规则 |
|---|---|---|---|---|---|---|
| SNAP-001 | SQLite | 002 | 插入合法 Snapshot | 成功 | 结构错误 | SCHEMA §4.1 |
| SNAP-002 | SQLite | 002 | `fingerprint_algorithm='x'` | CHECK 拒绝 | 算法漂移 | SCHEMA §4.1 |
| SNAP-003 | SQLite | 002 | `fingerprint='sha256:zzzz'` | CHECK 拒绝 | 格式 | SCHEMA §4.1 |
| SNAP-004 | SQLite | 002 | `fingerprint` 63 hex | CHECK 拒绝 | 长度 | SCHEMA §4.1 |
| SNAP-005 | SQLite | 002 | `fingerprint` 65 hex | CHECK 拒绝 | 长度 | SCHEMA §4.1 |
| SNAP-006 | SQLite | 002 | `fingerprint` 64 hex + `!` | CHECK 拒绝 | 字符 | SCHEMA §4.1 |
| SNAP-007 | SQLite | 002 | `required_tools_json='{}'` | CHECK 拒绝 | 非 array | SCHEMA §4.1 |
| SNAP-008 | SQLite | 002 | `artifact_manifest_json='{}'` | CHECK 拒绝 | 非 array | SCHEMA §4.1 |
| SNAP-009 | SQLite | 002 | `required_tools_json='[1]'` | SQLite 通过，Python 拒绝 | 元素类型 | SCHEMA §4.4 |
| SNAP-010 | SQLite | 002 | source 元素带额外 key | SQLite 通过，Python 拒绝 | 精确 key | ALG §5.5 |
| SNAP-011 | SQLite | 002 | source 未排序 | SQLite 通过，Python 拒绝 | 排序 | ALG §5.5 |
| SNAP-012 | SQLite | 002 | source 重复 | SQLite 通过，Python 拒绝 | 去重 | ALG §5.5 |
| SNAP-031 | SQLite | 002 | `dependency_lock_path='/abs'` | CHECK 拒绝 | 绝对路径 | SCHEMA §4.1 |
| SNAP-032 | SQLite | 002 | `dependency_lock_path` 含反斜杠 | CHECK 拒绝 | Windows 路径 | SCHEMA §4.1 |
| SNAP-033 | SQLite | 002 | `dependency_lock_digest='sha256:zzzz'` | CHECK 拒绝 | 格式 | SCHEMA §4.1 |
| SNAP-034 | SQLite | 002 | `declared_dependencies_json='{}'` | CHECK 拒绝 | 非 array | SCHEMA §4.1 |
| SNAP-035 | SQLite | 002 | `python_implementation='PyPy'` | CHECK 拒绝 | 实现漂移 | SCHEMA §4.1 |
| SNAP-036 | SQLite | 002 | `python_version='3.12'` | CHECK 拒绝 | 版本漂移 | SCHEMA §4.1 |
| SNAP-037 | SQLite | 002 | `canonicalization='x'` | CHECK 拒绝 | 规范化漂移 | SCHEMA §4.1 |
| SNAP-038 | SQLite | 002 | `fingerprint_algorithm='skill-ast-v1'` | CHECK 拒绝 | 废弃算法 | SCHEMA §4.1 |
| SNAP-013 | SQLite | 002 | `created_at` 无微秒 | CHECK 拒绝 | 时间形状 | SCHEMA §4.1 |
| SNAP-014 | SQLite | 002 | 同一 `(task,step)` 第二次插入 | UNIQUE 拒绝 | 快照替换 | SCHEMA §4.1 |
| SNAP-015 | SQLite | 002 | `UPDATE Snapshot` | Trigger 拒绝 | 可变 | SCHEMA §4.3 |
| SNAP-016 | SQLite | 002 | `DELETE Snapshot` | Trigger 拒绝 | 可删 | SCHEMA §4.3 |
| SNAP-017 | SQLite | 002 | 插入不存在的 Step | FK 拒绝 | 悬挂 | SCHEMA §4.1 |
| SNAP-018 | Python | 合法 spec | `build_snapshot` | 写入 1 行 | 事务缺失 | ALG §5.13 |
| SNAP-019 | Python | 指纹失败 | `build_snapshot` | 不写行 | 先写后算 | ALG §5.13 |
| SNAP-020 | Python | Task 状态 success | `build_snapshot` | `TASK_NOT_SNAPSHOTABLE` | 终态快照 | ALG §5.13 |
| SNAP-021 | Python | Step 状态 running | `build_snapshot` | 失败 | 已执行后补快照 | ALG §5.13 |
| SNAP-022 | Python | Step.skill_name 不符 | `build_snapshot` | 失败 | 绑定错误 | ALG §5.13 |
| SNAP-023 | Python | 已存在 Snapshot | `build_snapshot` | 失败 | 替换 | ALG §5.13 |
| SNAP-024 | Python | required_tools 含 write | `build_snapshot` | `SKILL_NOT_2A_ELIGIBLE` | 2A 写工具 | ALG §5.13 |
| SNAP-025 | Python | required_tools 未注册 | `build_snapshot` | 失败 | 依赖缺失 | ALG §5.13 |
| SNAP-026 | Python | Snapshot 读取 | `verify_snapshot` | 指纹一致 | 漂移 | ALG §5.14 |
| SNAP-027 | Python | 源码改动 | `verify_snapshot` | `ARTIFACT_DRIFT` | 漂移通过 | ALG §5.15 |
| SNAP-028 | Python | required_tools 改动 | `verify_snapshot` | `ARTIFACT_DRIFT` | 依赖漂移 | ALG §5.15 |
| SNAP-029 | Python | 锁文件改动 | `verify_snapshot` | `ARTIFACT_DRIFT` | 锁漂移 | ALG §5.15 |
| SNAP-030 | Python | 解释器 3.12 | `build_snapshot` | `ARTIFACT_PYTHON_VERSION` | 版本漂移 | ALG §5.9 |

---

## 7. 指纹 `skill-artifact-v1`

### 7.1 正常路径

| ID | 层 | 前置 | 操作 | 预期 | 失败原因 | 规则 |
|---|---|---|---|---|---|---|
| ART-001 | Python | 固定文件字节 | 计算两次 | fingerprint 相同 | 非确定性 | ALG §5.11 |
| ART-002 | Python | 单文件一个字节变化 | 重算 | fingerprint 不同 | 字节未覆盖 | ALG §5.5 |
| ART-003 | Python | 仅 mtime 变化 | 重算 | fingerprint 相同 | 误用 mtime | ALG §5.5 |
| ART-004 | Python | 文件大小相同、内容不同 | 重算 | fingerprint 不同 | 误用 size | ALG §5.5 |
| ART-005 | Python | `skill_version` 变化 | 重算 | fingerprint 不同 | 版本未绑定 | ALG §5.3 |
| ART-006 | Python | `required_tools` 顺序变化 | 重算 | fingerprint 相同 | 未排序 | ALG §5.3 |
| ART-007 | Python | `required_tools` 增加一项 | 重算 | fingerprint 不同 | 工具未绑定 | ALG §5.3 |
| ART-008 | Python | source 清单增加一项 | 重算 | fingerprint 不同 | 清单未覆盖 | ALG §5.5 |
| ART-009 | Python | source 顺序交换 | 重算 | fingerprint 相同 | 排序不稳定 | ALG §5.5 |
| ART-010 | Python | 锁文件字节变化 | 重算 | fingerprint 不同 | 锁未绑定 | ALG §5.7 |
| ART-011 | Python | 声明依赖版本变化 | 重算 | fingerprint 不同 | 依赖未绑定 | ALG §5.8 |
| ART-012 | Python | 依赖 artifact_digest 变化 | 重算 | fingerprint 不同 | 制品未绑定 | ALG §5.8 |
| ART-013 | Python | 合法 payload | `compute_artifact_fingerprint` | 71 字符 | 格式错误 | ALG §5.11 |
| ART-014 | Python | 合法 payload | 重算 | 与 stored 相同 | 重算不一致 | ALG §5.14 |
| ART-015 | Python | 非 ASCII 名称 | 序列化 | ASCII 输出稳定 | 编码漂移 | ALG §5.11 |

### 7.2 失败关闭

| ID | 层 | 前置 | 操作 | 预期 | 失败原因 | 规则 |
|---|---|---|---|---|---|---|
| ART-101 | Python | payload 多 key | `validate` | `ARTIFACT_PAYLOAD_KEYS` | 字段漂移 | ALG §5.3 |
| ART-102 | Python | payload 缺 key | `validate` | `ARTIFACT_PAYLOAD_KEYS` | 字段缺失 | ALG §5.3 |
| ART-103 | Python | `algorithm` 非 `skill-artifact-v1` | `validate` | `ARTIFACT_ALGORITHM` | 算法漂移 | ALG §5.3 |
| ART-104 | Python | `canonicalization` 非预期 | `validate` | `ARTIFACT_CANONICALIZATION` | 规范化漂移 | ALG §5.10 |
| ART-105 | Python | `python_implementation='PyPy'` | `validate` | `ARTIFACT_PYTHON_IMPLEMENTATION` | 实现漂移 | ALG §5.9 |
| ART-106 | Python | `python_version='3.12'` | `validate` | `ARTIFACT_PYTHON_VERSION` | 版本漂移 | ALG §5.9 |
| ART-107 | Python | source 元素多 key | `validate` | `ARTIFACT_SOURCE_KEYS` | 精确 key | ALG §5.5 |
| ART-108 | Python | source 为空 | `validate` | `ARTIFACT_SOURCE_EMPTY` | 空清单 | ALG §5.5 |
| ART-109 | Python | source 路径重复 | `validate` | `ARTIFACT_SOURCE_DUPLICATE` | 去重 | ALG §5.5 |
| ART-110 | Python | source 未排序 | `validate` | `ARTIFACT_SOURCE_ORDER` | 排序 | ALG §5.5 |
| ART-111 | Python | 摘要格式非法 | `validate` | `ARTIFACT_DIGEST_FORMAT` | 格式 | ALG §5.5 |
| ART-112 | Python | 文件不存在 | `build` | `ARTIFACT_FILE_MISSING` | 缺失 | ALG §5.5 |
| ART-113 | Python | 路径是目录 | `build` | `ARTIFACT_PATH_NOT_FILE` | 非普通文件 | ALG §5.4 |
| ART-114 | Python | 声明摘要与字节不符 | `build` | `ARTIFACT_FILE_DIGEST_MISMATCH` | 字节未校验 | ALG §5.5 |
| ART-115 | Python | 路径绝对 | `validate` | `ARTIFACT_PATH_ABSOLUTE` | 绝对路径 | ALG §5.4 |
| ART-116 | Python | 路径含盘符 | `validate` | `ARTIFACT_PATH_DRIVE` | Windows 路径 | ALG §5.4 |
| ART-117 | Python | 路径含反斜杠 | `validate` | `ARTIFACT_PATH_BACKSLASH` | 分隔符 | ALG §5.4 |
| ART-118 | Python | 路径含空段 | `validate` | `ARTIFACT_PATH_EMPTY_SEGMENT` | 路径格式 | ALG §5.4 |
| ART-119 | Python | 路径含 `.` | `validate` | `ARTIFACT_PATH_DOT_SEGMENT` | 路径格式 | ALG §5.4 |
| ART-120 | Python | 路径含 `..` | `validate` | `ARTIFACT_PATH_TRAVERSAL` | 穿越 | ALG §5.4 |
| ART-121 | Python | 路径含 NUL | `validate` | `ARTIFACT_PATH_NUL` | 注入 | ALG §5.4 |
| ART-122 | Python | realpath 逃逸项目根 | `build` | `ARTIFACT_PATH_OUTSIDE_ROOT` | 逃逸 | ALG §5.4 |
| ART-123 | Python | 符号链接逃逸 | `build` | `ARTIFACT_PATH_SYMLINK_ESCAPE` | 链接逃逸 | ALG §5.4 |
| ART-124 | Python | 锁文件缺失 | `build` | `ARTIFACT_LOCK_MISSING` | 锁缺失 | ALG §5.7 |
| ART-125 | Python | 锁文件是目录 | `build` | `ARTIFACT_LOCK_NOT_FILE` | 非文件 | ALG §5.7 |
| ART-126 | Python | 锁摘要格式非法 | `build` | `ARTIFACT_LOCK_DIGEST_FORMAT` | 格式 | ALG §5.7 |
| ART-127 | Python | 锁摘要与字节不符 | `build` | `ARTIFACT_LOCK_DIGEST_MISMATCH` | 字节未校验 | ALG §5.7 |
| ART-128 | Python | 依赖项多 key | `validate` | `ARTIFACT_DEP_KEYS` | 精确 key | ALG §5.8 |
| ART-129 | Python | 依赖名非法 | `validate` | `ARTIFACT_DEP_NAME` | 名称 | ALG §5.8 |
| ART-130 | Python | 依赖版本为空 | `validate` | `ARTIFACT_DEP_VERSION` | 版本 | ALG §5.8 |
| ART-131 | Python | 依赖摘要格式非法 | `validate` | `ARTIFACT_DEP_DIGEST_FORMAT` | 格式 | ALG §5.8 |
| ART-132 | Python | 依赖重复 | `validate` | `ARTIFACT_DEP_DUPLICATE` | 去重 | ALG §5.8 |
| ART-133 | Python | 依赖未排序 | `validate` | `ARTIFACT_DEP_ORDER` | 排序 | ALG §5.8 |
| ART-134 | Python | 依赖摘要无法解析 | `build` | `ARTIFACT_DEP_UNRESOLVED` | 锁不可用 | ALG §5.8 |
| ART-135 | Python | 执行前文件变化 | `verify_snapshot` | `ARTIFACT_DRIFT` | 漂移未检测 | ALG §5.15 |
| ART-136 | Python | 指纹格式非法 | `verify_snapshot` | `ARTIFACT_FINGERPRINT_FORMAT` | 格式 | ALG §5.14 |
| ART-137 | Python | 指纹重算不一致 | `verify_snapshot` | `ARTIFACT_FINGERPRINT_MISMATCH` | 未重算 | ALG §5.14 |
| ART-138 | Python | 读取 `skill-ast-v1` Snapshot | `verify_snapshot` | `ARTIFACT_ALGORITHM_DEPRECATED` | 废弃算法 | ALG §5.20 |
| ART-139 | Python | 未知算法 | `verify_snapshot` | `ARTIFACT_ALGORITHM_UNKNOWN` | 算法漂移 | ALG §5.14 |
| ART-140 | Python | LCJ 作为可执行 Skill | `build_snapshot` / 准入 | 拒绝 | 不满足 2A | ALG §5.18 |
| ART-141 | Python | `source_files` 清单外动态导入 | 运行期 | fingerprint 不变 | 已知边界，不是沙箱 | ALG §5.6 |

### 7.3 算法迁移

| ID | 层 | 前置 | 操作 | 预期 | 失败原因 | 规则 |
|---|---|---|---|---|---|---|
| ART-201 | Python | `skill-artifact-v1` Snapshot | 用 v2 算法重算 | 拒绝 | 原地重算 | ALG §5.15 |
| ART-202 | Python | 同算法新文件 | 创建新 Snapshot | 新行，不改旧行 | 覆盖历史 | ALG §5.15 |
| ART-203 | SQLite | 旧 Snapshot | `UPDATE fingerprint` | Trigger 拒绝 | 可变 | SCHEMA §4.3 |

## 8. 2A 边界与回归

| ID | 层 | 前置 | 操作 | 预期 | 失败原因 | 规则 |
|---|---|---|---|---|---|---|
| BND-001 | Python | 2A registry | 列出 Tool | 仅 read | write 工具暴露 | FINAL-DESIGN §2A |
| BND-002 | Python | 2A executor | 调用 write | 拒绝 | 2A 写执行 | FINAL-DESIGN §2A |
| BND-003 | Python | 2A executor | 调用 destructive | 拒绝 | 2A 破坏执行 | FINAL-DESIGN §2A |
| BND-004 | Python | 2A 代码 | 搜索 `append_sequence` 生产调用 | 无 | 越界实现 2C | FINAL-DESIGN §2A |
| BND-005 | Python | 2A 代码 | 搜索 `approval_requests` | 无 | 越界实现 2B | FINAL-DESIGN §2A |
| BND-006 | Python | 2A 代码 | 搜索 `grants` | 无 | 越界实现 2B | FINAL-DESIGN §2A |
| BND-007 | Python | 2A 代码 | 搜索 `tool_execution_attempts` | 无 | 越界实现 2C | FINAL-DESIGN §2A |
| BND-008 | Python | 2A 代码 | 搜索 `Transaction C` / `D0` | 无 | 越界实现 2C | FINAL-DESIGN §2A |
| BND-009 | Python | 2A 执行 | LCJ skill | 不执行 | 外部/DB/.env | ALG §5.24 |
| BND-010 | Python | 2A 执行 | 读取 `.env` | 不发生 | 禁止 | FINAL-DESIGN §约束 |
| BND-011 | Python | 2A 执行 | 外部 API | 不发生 | 禁止 | FINAL-DESIGN §约束 |
| BND-012 | Python | 2A 执行 | 真实 LCJ | 不发生 | 禁止 | FINAL-DESIGN §约束 |
| BND-013 | Python | 2A 测试 | `load_default_migrations` | 仍为 001 | 旧测试破坏 | MIG-001 |
| BND-014 | Python | 2A 测试 | 现有 263 测试 | 预期全通过（未执行） | 回归未知 | 现有测试约束 |
| BND-015 | Python | 2A 代码 | `SkillSpec.version` | 存在 | 快照缺版本 | ALG §5.1 |
| BND-016 | Python | 2A 代码 | `SnapshotSkillSpec.source_files` | 存在 | 快照缺制品清单 | ALG §5.2 |
| BND-017 | Python | 2A 代码 | `TaskStatus.approved` | 补齐或明确拒绝 | enum 冲突 | FINAL-DESIGN §冲突 |
| BND-018 | Python | 2A 代码 | 本地时间写入 | 不发生 | `_now_iso` 误用 | FINAL-DESIGN §时间 |

---

## 9. 并发与竞态

| ID | 层 | 前置 | 操作 | 预期 | 失败原因 | 规则 |
|---|---|---|---|---|---|---|
| CON-001 | SQLite | 两个连接 | 同时 `acquire` 空 Task | 一个成功，一个 `LEASE_HELD`/rowcount=0 | 双持有 | ALG §3.2 |
| CON-002 | SQLite | A 有效 | B 同时 takeover | B 等待 A 释放/过期 | 提前接管 | ALG §3.2 |
| CON-003 | SQLite | A 续期 | B 接管 | 条件更新串行化 | 丢失更新 | ALG §3.2 |
| CON-004 | SQLite | 两个连接 | 同时插入 Snapshot | 一个 UNIQUE 失败 | 双快照 | SCHEMA §4.1 |
| CON-005 | SQLite | 两个连接 | 同时追加同一 Sequence index | 一个 PK 失败 | 双写序列 | SCHEMA §6.1 |
| CON-006 | SQLite | 两个连接 | 同时 `version+1` Task | 一个 rowcount=0 | 丢失更新 | SCHEMA §5.1 |
| CON-007 | SQLite | WAL | 读写并发 | 读不阻塞写 | WAL 未启用 | FINAL-DESIGN §连接 |
| CON-008 | SQLite | `busy_timeout` | 锁等待 | 5 秒内重试 | 立即 SQLITE_BUSY | FINAL-DESIGN §连接 |
| CON-009 | SQLite | A 持有 Lease | A 过期后 B 接管 | A 条件写入失败 | 旧 fence | FINAL-DESIGN §fencing |
| CON-010 | SQLite | Sequence 追加中 | 另一连接读 | 只读到已提交行 | 脏读 | FINAL-DESIGN §事务 |
| CON-011 | SQLite | Snapshot 构建中 | 另一连接构建 | 一个 UNIQUE 失败 | 双构建 | ALG §5.13 |
| CON-012 | SQLite | Task 状态转换 | 两个连接 | 一个成功 | 状态双写 | SCHEMA §5.2 |
| CON-013 | SQLite | Lease 释放 | 另一连接立即接管 | 成功 | 释放不生效 | ALG §3.4 |
| CON-014 | SQLite | 旧 fence 写 Sequence | 直接 SQL | Trigger 拒绝 | 旧租约写 | SCHEMA §6.3 |
| CON-015 | SQLite | 迁移并发 | 两个进程 | 一个成功，一个版本冲突 | 重复迁移 | FINAL-DESIGN §迁移 |

---

## 10. 直接 SQL 绕过矩阵

| 目标 | 直接 SQL | SQLite 结果 | Python 结果 | 结论 |
|---|---|---|---|---|
| 伪 fingerprint | `sha256:zzzz` | CHECK 拒绝 | 拒绝 | 闭合 |
| 伪 fingerprint | `sha256:` + 63 hex | CHECK 拒绝 | 拒绝 | 闭合 |
| 伪 fingerprint | `sha256:` + 64 hex + `!` | CHECK 拒绝 | 拒绝 | 闭合 |
| 伪 args | `sha256:aaaa` | CHECK 拒绝 | 拒绝 | 闭合 |
| JSON 结构 | `'{}'` | CHECK 拒绝 | 拒绝 | 闭合 |
| JSON 元素类型 | `'[1]'` | 通过 | 拒绝 | SQLite 不闭合；Python 闭合 |
| source 额外 key | 构造 JSON | 通过 | 拒绝 | SQLite 不闭合；Python 闭合 |
| source 未排序 | 构造 JSON | 通过 | 拒绝 | SQLite 不闭合；Python 闭合 |
| 路径穿越 | `../x` | CHECK 拒绝 | 拒绝 | 闭合 |
| 绝对路径 | `/x` | CHECK 拒绝 | 拒绝 | 闭合 |
| 反斜杠路径 | `a\\b` | CHECK 拒绝 | 拒绝 | 闭合 |
| 符号链接逃逸 | realpath 在根外 | 无法感知 | 拒绝 | SQLite 不闭合；Python 闭合 |
| 锁摘要不符 | 构造 digest | 通过 | 拒绝 | SQLite 不闭合；Python 闭合 |
| 依赖摘要不符 | 构造 JSON | 通过 | 拒绝 | SQLite 不闭合；Python 闭合 |
| fingerprint 重算 | 构造任意 71 字符 | 通过 | 拒绝 | SQLite 不闭合；Python 闭合 |
| Sequence gap | 无 1、2 时直接插入 3 | Trigger 拒绝 | 拒绝 | 闭合 |
| Sequence 乱序 | 插入 2 后 1 | Trigger 拒绝 | 拒绝 | 闭合 |
| Sequence 更新 | `UPDATE` | Trigger 拒绝 | 拒绝 | 闭合 |
| Sequence 删除 | `DELETE` | Trigger 拒绝 | 拒绝 | 闭合 |
| Snapshot 更新 | `UPDATE` | Trigger 拒绝 | 拒绝 | 闭合 |
| Snapshot 删除 | `DELETE` | Trigger 拒绝 | 拒绝 | 闭合 |
| Task 版本 | 不变/跳跃 | Trigger 拒绝 | 拒绝 | 闭合 |
| Task 终态 | `success -> running` | Trigger 拒绝 | 拒绝 | 闭合 |
| Step 终态 | `success -> running` | Trigger 拒绝 | 拒绝 | 闭合 |
| Lease fence 回退 | `fence-1` | Trigger 拒绝 | 拒绝 | 闭合 |
| Lease 跳号 | `fence=100` | Trigger 拒绝 | 拒绝 | 闭合 |
| Lease 缩短续期 | 未来缩短 | Trigger 拒绝 | 拒绝 | 闭合 |
| Lease 非法日期 | `2026-02-30` | date/GLOB 拒绝 | 拒绝 | 闭合（运行期待验证） |
| Lease 非 UTC | `+08:00` | GLOB 拒绝 | 拒绝 | 闭合 |
| Lease 重叠 | 新租约提前 | Trigger 拒绝 | 拒绝 | 闭合 |
| Lease 旧 owner（改身份） | 接管后 `SET owner_id='A'` | Trigger 拒绝 | 拒绝 | 闭合 |
| Lease 旧 fence（改 token） | 接管后 `SET fencing_token=5` | Trigger 拒绝 | 拒绝 | 闭合 |
| Lease 旧 owner/fence（纯续期形状） | 只延长 expires，owner/acquired/fence 不变 | **通过** | 应用层条件 UPDATE 拦截 | **数据库不闭合**；已知边界 B-17，不得写成闭合 |
| Lease 删除 | 任意行 | Trigger 拒绝 | 拒绝 | 闭合 |
| Task 删除 | 任意行 | Trigger 拒绝 | 拒绝 | 闭合 |
| Step 删除 | 任意行 | Trigger 拒绝 | 拒绝 | 闭合 |
| Audit 更新 | `UPDATE` | Trigger 拒绝 | 拒绝 | 闭合 |
| Audit 删除 | `DELETE` | Trigger 拒绝 | 拒绝 | 闭合 |
| FK 绕过 | `PRAGMA foreign_keys=OFF` | 可能通过 | 不保证 | 不能完全闭合 |
| 过期 lease 写 | 直接插入旧 created_at | 可能通过 | 拒绝 | SQLite 不能读取当前时间 |
| 非规范时间 | `2026-02-30` | GLOB 通过 | 拒绝 | SQLite 不闭合；Python 闭合 |
| 源码/代码漂移 | 改文件 | 无法感知 | 指纹拒绝 | Python 闭合 |

---

## 11. 覆盖映射

| 规则 | 测试 |
|---|---|
| UTC 格式/解析 | UTC-001..028 |
| 迁移原子性 | MIG-004..018 |
| Task 状态机/终态/字段 | TASK-001..038 |
| Step 状态机/终态/字段 | STEP-001..025 |
| Lease 结构/算法/直攻 | LEASE-S-001..028, LEASE-001..040 |
| Sequence 连续性 | SEQ-001..010, SEQ-101..135, SEQ-201..222（含 202A、219A..219E） |
| Snapshot 结构/不可变 | SNAP-001..038 |
| 指纹算法 | ART-001..015, ART-101..141, ART-201..203 |
| 2A 边界 | BND-001..018 |
| 并发 | CON-001..015 |
| SQLite/Python 边界 | §10 全部 |

---

## 12. 未执行与未证明

1. 本矩阵未执行；
2. 未生成任何指纹 golden hash；
3. 未验证 SQLite 3.43.1 的 Trigger/GLOB/JSON/date/julianday 行为；
4. 未验证文件字节摘要、路径 realpath、符号链接逃逸；
5. 未验证依赖锁文件是否存在及能否解析；
6. 未验证 LCJ 是否能通过纯函数适配器；
7. 未验证现有 263 个测试；
8. 未验证 `SkillSpec.version` / `SnapshotSkillSpec` 实施；
9. 未验证 `TaskStatus.approved` 修复；
10. 未验证本地时间修复；
11. 未验证并发测试在 WAL 下的实际行为；
12. 未验证操作系统级隔离（未设计）；
13. 未验证“纯续期形状”旧 owner/旧 fence 写入只能靠应用层条件 UPDATE 拦截（数据库层不闭合，B-17；LEASE-038B 预期放行）。

---

## 13. 结论

```text
Test Matrix：TEXT COMPLETE
Execution：NOT RUN
Runtime proof：NOT PROVEN
Final status：NOT READY FOR HUMAN REVIEW
```

本文件不授予编码许可。
