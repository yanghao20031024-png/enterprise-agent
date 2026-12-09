# TASK-012-2A 决策状态一致性审查

- 文档版本：final-rebuild-2-consistency-review
- 日期：2026-11-13
- 审查范围：六份文档
- 审查性质：只审查，不修改任何文件
- 最终状态：`DECISION CONSISTENCY REVIEW ONLY`
- 编码许可：`NOT GRANTED`

> 本报告只记录审查发现，不修改原有文档，不替负责人选择方案，不把 AI 建议视为人工批准。
> 未读取项目 Python 源码、数据库、`.env`、密钥或生产数据；未连接数据库；未执行迁移、测试或任何代码；未调用外部 API；未连接 LCJ。

---

## 0. 审查对象与方法

### 0.1 审查对象

1. `docs/TASK-012-2A-FINAL-DESIGN.md`
2. `docs/TASK-012-2A-SCHEMA-MANIFEST.md`
3. `docs/TASK-012-2A-ALGORITHM-SPEC.md`
4. `docs/TASK-012-2A-TEST-MATRIX.md`
5. `docs/TASK-012-2A-DECISION-LOG.md`
6. `docs/TASK-012-2A-HUMAN-DECISION-PACKET.md`

补充说明：为核对 HD-08 的 B 方案，本报告只引用了 `TASK-012-2A-round6-design-report.md` 与 `TASK-012-2A-round7-design-report.md` 顶部的 `SUPERSEDED` 横幅；未使用其正文规则，也未把它们计入六份审查对象。

### 0.2 审查规则

- 只有负责人明确、可追溯的批准记录才可标记 `APPROVED`；
- 文档内部的 `CONFIRMED` / `REVISED` 是设计状态，不等于人工批准；
- 未明确批准的决策保持 `PENDING`；
- 发现冲突时只记录，不自行选择方案；
- 不改变 HD 编号和原始问题。

### 0.3 结论摘要

| 编号 | 问题 | 严重度 | 是否需负责人裁决 |
|---|---|---|---|
| CR-01 | D-30 将 2A 范围标为 `CONFIRMED`，HD-03 仍为 `PENDING` | 高 | 是（HD-03） |
| CR-02 | HD-01 的 B/C 选项含义在 D-19 正文与 HD 表中相反 | 高 | 是（HD-01） |
| CR-03 | Sequence 的创建/写入边界存在表述歧义，设计文本已按 A 展开 | 高 | 是（HD-07） |
| CR-04 | 审计不可变性与审计失败策略在 D-24 中状态混用，且缺少失败注入测试 | 高 | 是（HD-02） |
| CR-05 | `SkillSpec.version` 在 SCHEMA/TEST 中被当作已存在，HD-04 仍待裁决 | 高 | 是（HD-04） |
| CR-06 | 锁文件被写成强制要求，但无实际文件证据，HD-05 仍待裁决 | 中高 | 是（HD-05） |
| CR-07 | 旧本地时间在 D-20/D-31 已按「拒绝」展开，HD-06 仍待裁决 | 中高 | 是（HD-06） |
| CR-08 | 历史资料缺失：六份文档当前均标 `NOT READY`，但 HD-08 的 B 与 round6/7 的 `SUPERSEDED` 横幅冲突 | 中高 | 是（HD-08） |
| CR-09 | `source_files` 责任未定义；ALG 的「提供」不等于「作者声明」 | 中 | 是（HD-09） |
| CR-10 | 多份文档用 `CONFIRMED`/`REVISED` 表达设计状态，缺少「非人工批准」的显式区分 | 中 | 是（流程确认） |

---

## 1. CR-01：D-30 与 HD-03 的状态冲突

### 1.1 问题编号

`CR-01`

### 1.2 涉及文档

- `TASK-012-2A-DECISION-LOG.md`
- `TASK-012-2A-HUMAN-DECISION-PACKET.md`
- `TASK-012-2A-FINAL-DESIGN.md`

### 1.3 原文依据

`TASK-012-2A-DECISION-LOG.md` §1 摘要：

```text
| D-30 | 2A 范围 | 只做持久化基础设施，不执行生产 Skill | `CONFIRMED` |
```

`TASK-012-2A-DECISION-LOG.md` §D-30：

```text
**决策**
- 2A 不执行生产 Skill；
- 2A 不提供沙箱；
- 2A 只允许设计/合成数据；
- 生产 Skill 执行必须另行评审运行时隔离。

**状态**
`CONFIRMED`（对齐最新人工要求）。
```

同一文档 §5：

```text
| HD-03 | 2A 是否只做持久化基础设施 | A 只做基础设施，不执行生产 Skill；B 允许执行只读 Skill | A（当前安全结论） |
```

并明确：

```text
以下均为**待人工裁决**，不得表述为已确认。
```

`TASK-012-2A-HUMAN-DECISION-PACKET.md` §4.2：

```text
**本文件不把 D-30 当作人工批准。** HD-03 仍为 `PENDING`。
```

### 1.4 冲突说明

同一事项在两处被赋予不同状态：

- D-30 写 `CONFIRMED`，并注明「对齐最新人工要求」；
- HD-03 写「待人工裁决」，决策包写 `PENDING`。

如果 D-30 的 `CONFIRMED` 代表负责人已经批准，则 HD-03 不应继续是 `PENDING`；如果 HD-03 确实未批准，则 D-30 的 `CONFIRMED` 不能使用「对齐最新人工要求」这种容易被理解为人工批准的表达。

当前文档没有给出可追溯的负责人批准记录，因此不能认定 HD-03 已获批准。

### 1.5 风险

- 读者可能把 D-30 当作已批准，从而跳过 HD-03；
- 2A 实施范围可能在没有人工裁决的情况下被固定为「仅基础设施」；
- 若负责人后来选择 B（允许只读 Skill），D-30 已 `CONFIRMED` 的文本会与决定冲突；
- 影响最终审批资格：状态不一致会削弱「所有待决项均为 PENDING」的可信度。

### 1.6 建议处理方式

- 不自行把 D-30 改成 `PENDING`，也不自行把 HD-03 改成 `APPROVED`；
- 由负责人先回答 HD-03；
- 在回答前，所有引用 D-30 的文档应明确标注「D-30 是设计稿内部状态，不是人工批准」；
- 若负责人批准 A，再把 D-30 的状态与批准记录关联；若批准 B，D-30 必须重写。

### 1.7 是否需要负责人裁决

**是。对应 HD-03。**

---

## 2. CR-02：HD-01 的 B/C 选项含义在文档内部相反

### 2.1 问题编号

`CR-02`

### 2.2 涉及文档

- `TASK-012-2A-DECISION-LOG.md`
- `TASK-012-2A-HUMAN-DECISION-PACKET.md`

### 2.3 原文依据

`TASK-012-2A-DECISION-LOG.md` §5 HD-01 表：

```text
| HD-01 | `TaskStatus.approved` | A 增加枚举值；B 只改 DDL；C 保留字符串 | A（与 DDL 对齐） |
```

同一文档 §D-19「人工确认」：

```text
- 选择 A：在 `TaskStatus` 增加 `approved`，并补测试。
- 选择 B：2A 只用字符串状态，不依赖枚举；但类型安全下降。
- 选择 C：修改 DDL 移除 `approved`；这会破坏 2B 设计，不推荐。
```

`TASK-012-2A-HUMAN-DECISION-PACKET.md` §2.3：

```text
| A | 在 Python `TaskStatus` 中增加 `approved`，与 SQLite DDL 对齐 |
| B | 修改 DDL，使 `tasks.status` 不再包含 `approved`，与现有 Python 枚举对齐 |
| C | 保留字符串状态，不强制 Python 枚举覆盖 `approved` |
```

同一节说明：

```text
说明：原文只写「B 只改 DDL」，未写明具体改法。本文件按「改 DDL 以移除或对齐 `approved`」理解；
若负责人采用 B，必须先明确改法。该解释本身需要确认，不能当作既定事实。
```

### 2.4 冲突说明

HD-01 表和决策包把 **B 解释为「改 DDL」、C 解释为「保留字符串」**；D-19 正文则把 **B 解释为「只用字符串」、C 解释为「改 DDL」**。

同一组字母在两处指向相反方案。若负责人只回答「选 B」，无法判断是「改 DDL」还是「保留字符串」。

这不是措辞细节，而是会直接改变实施内容与迁移风险的选项定义冲突。

### 2.5 风险

- 负责人按 HD 表选 B，实施者按 D-19 正文理解成「保留字符串」，做错方案；
- 选项统计、审批记录和测试计划无法对齐；
- 可能误改 001 迁移（C/D-19 的「修改 DDL」）或误保留无类型状态；
- 影响 HD-01 的批准有效性：选项本身未定义清楚，批准不能视为有效。

### 2.6 建议处理方式

- 不自行统一 B/C 的含义；
- 由负责人先确认三个选项的准确定义，再作选择；
- 在确认前，HD-01 必须保持 `PENDING`；
- 所有引用 HD-01 的文档应同时引用 D-19 正文与 HD 表，避免只引一处。

### 2.7 是否需要负责人裁决

**是。对应 HD-01，且需先裁决选项定义，再裁决选项。**

---

## 3. CR-03：Sequence 的创建、写入、启用边界不一致

### 3.1 问题编号

`CR-03`

### 3.2 涉及文档

- `TASK-012-2A-FINAL-DESIGN.md`
- `TASK-012-2A-SCHEMA-MANIFEST.md`
- `TASK-012-2A-TEST-MATRIX.md`
- `TASK-012-2A-DECISION-LOG.md`
- `TASK-012-2A-HUMAN-DECISION-PACKET.md`

### 3.3 原文依据

`TASK-012-2A-FINAL-DESIGN.md` §3.1（节选）将 2A 范围写成：

```text
- Sequence 表、索引、Trigger、校验算法；
```

`TASK-012-2A-FINAL-DESIGN.md` §7.1（节选）：

```text
- 2A 只允许 read-only / pure 工具。
- 2A 生产路径**不写 Sequence**。
- 2A 只建立表、索引、Trigger 和校验算法。
- 合成测试数据可以使用测试夹具直接插入。
```

`TASK-012-2A-SCHEMA-MANIFEST.md` §6：

```text
## 6. 003：Tool Call Sequence
```

`TASK-012-2A-TEST-MATRIX.md` MIG-005 / MIG-014 / MIG-015：

```text
| MIG-005 | SQLite | 001+002 | 应用 003 | 成功创建 Sequence 与 003 Trigger | 003 顺序错误 | SCHEMA §6 |
| MIG-014 | SQLite | 002 单独应用 | 查询 `sqlite_master` | 002 不依赖 `tool_call_sequence` | 002 引用缺失表 | SCHEMA §5.7 |
| MIG-015 | SQLite | 003 单独应用 | 查询 Trigger | 003 才创建 Sequence 删除限制 | Trigger 顺序错误 | SCHEMA §6.5 |
```

`TASK-012-2A-DECISION-LOG.md` §D-01：

```text
5. 2A 只建立表、索引、Trigger、校验算法和合成测试夹具。
6. 合成测试可以伪造 `write`/`destructive` 行，以验证表与算法；不得把测试夹具当成生产授权。
```

`TASK-012-2A-DECISION-LOG.md` §D-18：

```text
- 不创建生产 Sequence；
```

`TASK-012-2A-DECISION-LOG.md` §5 HD-07：

```text
| HD-07 | 2A 是否创建 Sequence 表 | A 创建但生产不写；B 完全不创建 | A（保留结构，合成测试） |
```

`TASK-012-2A-HUMAN-DECISION-PACKET.md` §8.2「已经规定的内容」（节选）：

```text
- 002 不创建 Sequence，003 创建 `tool_call_sequence`、索引、Trigger（SCHEMA §6、MIG-014/MIG-015）；
- 2A 只建立表、索引、Trigger 和校验算法；生产路径不写 Sequence（FINAL §7.1）；
```

同节「尚未确定的内容」（节选）：

```text
- 2A 是否真的创建 003；
```

`TASK-012-2A-HUMAN-DECISION-PACKET.md` §8.6：

```text
2. 若选 A，如何硬禁用 2A 生产写入（代码开关、白名单、测试检查）？
```

`TASK-012-2A-SCHEMA-MANIFEST.md` §6.1 / §6.3：

```sql
risk_level TEXT NOT NULL CHECK (risk_level IN ('write', 'destructive')),
```

```sql
CREATE TRIGGER trg_sequence_insert_contiguous
BEFORE INSERT ON tool_call_sequence
...
```

### 3.4 冲突说明

文档之间存在三层不同表述：

1. **创建**：FINAL §3.1、SCHEMA §6、TEST MIG-005、D-01 都按「2A 创建 003 与 Sequence 表」展开；
2. **不写**：FINAL §7.1、D-01、HD-07 A 都要求「生产路径不写」；
3. **不创建**：D-18 使用「不创建生产 Sequence」，字面上可被读成「不创建 Sequence 表」，与第 1 点冲突；HD-07 B 也提供「完全不创建」。

「不创建生产 Sequence」的意图可能是「不创建生产序列记录」，但原文没有限定为「行」还是「表」。这是一处真实的表述歧义。

此外，HD-07 仍为 `PENDING`，但 FINAL/SCHEMA/TEST/D-01 已经按 A 方案展开。这是「设计文本先选 A、人工决策未完成」的状态不一致。

还有一层「启用」边界没有被定义：按 SQLite 的 Trigger 语义，003 创建 `trg_sequence_insert_contiguous` 后即生效；DDL 中没有单独的禁用/启用机制。该行为未在目标 SQLite 3.43.1 上执行验证，按本项目规则应标 `NOT PROVEN`。从 DDL 条件看，该 Trigger 只校验 `risk_level IN ('write','destructive')` 与连续性，**没有拒绝一条合法 2A 生产 `write`/`destructive` 插入的条件**。因此「2A 生产路径不写」只能靠应用代码不使用插入路径来实现，数据库层没有硬开关。决策包 §8.6 第 2 问「如何硬禁用 2A 生产写入」正说明该问题尚未回答。

### 3.5 风险

- 实施者可能按 D-18 字面不建 003，导致 MIG-005/MIG-015 与 SCHEMA §6 无法执行；
- 也可能建表后被误写生产 Sequence，违反 2A 只读边界；从 DDL 看，Trigger 没有拦截合法 `write`/`destructive` 行的条件，所以「不写」没有数据库级保证（Trigger 实际行为未执行验证）；
- 「启用」没有定义：若负责人理解的「不启用」是「Trigger 不生效」，当前 003 DDL 没有提供禁用机制；
- 迁移版本号、测试矩阵和 2B/2C 的依赖关系会随选择变化；
- 若负责人选 B，现有 003、MIG-005、MIG-015、SEQ 测试和 DECISION D-01 都要重写。

### 3.6 建议处理方式

- 不自行解释 D-18 的「不创建生产 Sequence」；
- 由负责人先裁决 HD-07；
- 在裁决前，把 FINAL/SCHEMA/TEST 中的 003 描述标注为「按方案 A 展开的假设，未获批准」；
- 明确区分三个动作：建表、写生产行、在生产路径启用校验；
- 明确「启用」是否指 Trigger 生效；若是，则 003 创建即启用，没有单独的启用开关；
- 明确「不写」由什么机制保证（代码开关、白名单、测试检查或数据库约束），并记录该机制未验证。

### 3.7 是否需要负责人裁决

**是。对应 HD-07，并需澄清 D-18 的措辞。**

---

## 4. CR-04：审计不可变性与审计写入失败策略被混用

### 4.1 问题编号

`CR-04`

### 4.2 涉及文档

- `TASK-012-2A-SCHEMA-MANIFEST.md`
- `TASK-012-2A-DECISION-LOG.md`
- `TASK-012-2A-TEST-MATRIX.md`
- `TASK-012-2A-HUMAN-DECISION-PACKET.md`

### 4.3 原文依据

`TASK-012-2A-SCHEMA-MANIFEST.md` §5.7：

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
```

`TASK-012-2A-DECISION-LOG.md` §D-24：

```text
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
```

`TASK-012-2A-DECISION-LOG.md` §1 摘要：

```text
| D-24 | 审计只追加 | 禁止 UPDATE/DELETE | `CONFIRMED` |
```

`TASK-012-2A-TEST-MATRIX.md` 审计测试：

```text
| AUD-001 | SQLite | 002 | 插入合法事件 | 成功 | 审计不可写 | SCHEMA §5.7 |
| AUD-002 | SQLite | 002 | `event_id=''` | Trigger 拒绝 | 空 ID | SCHEMA §5.7 |
| AUD-003 | SQLite | 002 | `event_type=''` | Trigger 拒绝 | 空类型 | SCHEMA §5.7 |
| AUD-004 | SQLite | 002 | `created_at` 无微秒 | Trigger 拒绝 | 时间形状 | SCHEMA §5.7 |
| AUD-005 | SQLite | 002 | `UPDATE audit_events` | Trigger 拒绝 | 审计可改 | SCHEMA §5.7 |
| AUD-006 | SQLite | 002 | `DELETE audit_events` | Trigger 拒绝 | 审计可删 | SCHEMA §5.7 |
```

`TASK-012-2A-HUMAN-DECISION-PACKET.md` §3.2「已经规定的内容」（节选）：

```text
- `audit_events` 只允许 INSERT，禁止 UPDATE/DELETE（SCHEMA §5.7、D-24）；
- 当前设计倾向「同一事务内阻断」，即审计失败则主操作回滚（D-24）；
```

同节「尚未确定的内容」（节选）：

```text
- 该「同事务阻断」是否作为正式项目决策；
```

### 4.4 冲突说明

这里混用了两个不同层次的问题：

1. **审计记录不可变**：`audit_events` 只允许 INSERT，禁止 UPDATE/DELETE。这一条有 Trigger 依据，状态为 `CONFIRMED` 是合理的。
2. **审计写入失败时业务是否回滚**：这是事务策略，D-24 正文明确写「人工需确认」，HD-02 为 `PENDING`。

冲突点在于：

- D-24 标题是「审计只追加」，但正文把失败策略也放入同一决策；
- 摘要表把 D-24 整体标为 `CONFIRMED`，容易被读成「审计失败策略也已确认」；
- TEST 只有 AUD-001..006，覆盖插入、UPDATE/DELETE 拒绝，**没有任何审计失败导致业务回滚的测试**；
- 因此，即使 `CONFIRMED` 只针对不可变性，当前证据也不足以证明失败策略已实现或已验证。

### 4.5 风险

- 2A/2B/2C 可能在没有正式裁决的情况下采用「回滚」或「继续」，造成审计缺口；
- 若把不可变性的 `CONFIRMED` 当成失败策略的批准，会跳过 HD-02；
- 缺少失败注入测试，无法验证「审计失败时主操作不提交」；
- 2C 的授权消费、Attempt 插入与审计同事务，风险会被放大。

### 4.6 建议处理方式

- 不自行把 D-24 拆成已批准决策；
- 由负责人回答 HD-02；
- 在文档中明确区分「不可变性（已确认）」与「失败事务策略（待确认）」；
- 增加审计失败注入测试（例如审计表不可写、Trigger 拒绝、磁盘错误），但本任务不执行测试，只记录缺口。

### 4.7 是否需要负责人裁决

**是。对应 HD-02。**

---

## 5. CR-05：`SkillSpec.version` 与 `SnapshotSkillSpec.version` 的定义不一致

### 5.1 问题编号

`CR-05`

### 5.2 涉及文档

- `TASK-012-2A-SCHEMA-MANIFEST.md`
- `TASK-012-2A-ALGORITHM-SPEC.md`
- `TASK-012-2A-TEST-MATRIX.md`
- `TASK-012-2A-FINAL-DESIGN.md`
- `TASK-012-2A-DECISION-LOG.md`
- `TASK-012-2A-HUMAN-DECISION-PACKET.md`

### 5.3 原文依据

`TASK-012-2A-ALGORITHM-SPEC.md` §5.2：

```text
当前 `core/skill_registry.py` 的 `SkillSpec` 为：
@dataclass(frozen=True)
class SkillSpec:
    name: str
    description: str
    when_to_use: str
    required_tools: tuple[str, ...]
    runner: SkillRunner
    category: str = "general"

它没有 `version`、`source_files`、`fingerprint`、`snapshot_id`。
```

同节：

```text
@dataclass(frozen=True)
class SnapshotSkillSpec:
    skill: SkillSpec
    version: str                     # 显式、不可变、非空
    source_files: tuple[ArtifactSource, ...]
    dependency_lock_path: str
    dependency_lock_digest: str
    declared_dependencies: tuple[DeclaredDependency, ...]
```

同节：

```text
`SkillSpec.version` 是否直接增加、还是由 `SnapshotSkillSpec.version` 承载，属于人工决策 HD-04；
在决策前按 `NOT PROVEN` 处理，不得假设任一方案已确认。
```

`TASK-012-2A-SCHEMA-MANIFEST.md` §4.4：

```text
| `skill_version` | 非空 | 与 `SkillSpec.version` 一致 |
```

`TASK-012-2A-TEST-MATRIX.md` BND-015：

```text
| BND-015 | Python | 2A 代码 | `SkillSpec.version` | 存在 | 快照缺版本 | ALG §5.1 |
```

BND-015 的最后一列写 `ALG §5.1`，但 `SkillSpec` 的定义实际在 ALG §5.2；这是引用位置错误，不改变「测试假设该字段存在」的事实。

`TASK-012-2A-FINAL-DESIGN.md` §8.2：

```text
- `skill_name`、`skill_version` 必须与创建时显式声明一致；
```

`TASK-012-2A-FINAL-DESIGN.md` B-06：

```text
| B-06 | `SkillSpec` 没有 `version` 字段 | Snapshot 需要 `skill_version` | 2A 实施前必须补字段 |
```

B-06 的结论「2A 实施前必须补字段」没有说明补到 `SkillSpec` 还是 `SnapshotSkillSpec`；如果读成前者，同样是在 HD-04 裁决前按 A 展开。

`TASK-012-2A-DECISION-LOG.md` §5 HD-04：

```text
| HD-04 | `SkillSpec.version` 承载方式 | A 直接加字段；B 由 `SnapshotSkillSpec` 承载 | A（单一来源，便于校验） |
```

### 5.4 冲突说明

文档同时存在三种状态：

1. **事实层**：`SkillSpec` 没有 `version`（ALG §5.2、B-06）；
2. **设计要求层**：`skill_version` 必须与 `SkillSpec.version` 一致（SCHEMA §4.4），并且 BND-015 期望 `SkillSpec.version` 存在；
3. **决策层**：HD-04 仍未裁决，A/B 都可能。

其中 SCHEMA §4.4 与 BND-015 已经**预先假设 A**（`SkillSpec.version` 存在），B-06 的「补字段」也未排除同一读法；ALG §5.2 的结构只定义了 `SnapshotSkillSpec.version`，更接近 B。FINAL §8.2 只写「创建时显式声明」，没有说明声明来自哪里。

因此，`SkillSpec.version` 与 `SnapshotSkillSpec.version` 的职责没有被一致定义：

- 若选 A，`SnapshotSkillSpec.version` 是否仍保留？是否必须等于 `SkillSpec.version`？
- 若选 B，SCHEMA §4.4 的「与 `SkillSpec.version` 一致」没有对象；
- BND-015 在 B 方案下会失败，但测试矩阵没有条件分支。

### 5.5 风险

- 实施者可能按 SCHEMA/BND-015 直接给 `SkillSpec` 加字段，等于提前执行 A；
- 若负责人选 B，Snapshot 版本来源、校验规则和测试都要改；
- 版本可能被写死在两处，产生不一致；
- 影响 fingerprint 的 `skill_version` 字段来源，进而影响 Snapshot 身份。

### 5.6 建议处理方式

- 不自行统一为 A 或 B；
- 由负责人先回答 HD-04；
- 在裁决前，将 SCHEMA §4.4 的「与 `SkillSpec.version` 一致」和 BND-015 标注为「按 A 方案的假设，未批准」；
- 补充定义：无论选 A 还是 B，`SnapshotSkillSpec.version` 是否保留、是否必须与 Skill 声明一致。

### 5.7 是否需要负责人裁决

**是。对应 HD-04。**

---

## 6. CR-06：依赖锁文件的强制要求缺少实际文件证据

### 6.1 问题编号

`CR-06`

### 6.2 涉及文档

- `TASK-012-2A-ALGORITHM-SPEC.md`
- `TASK-012-2A-FINAL-DESIGN.md`
- `TASK-012-2A-DECISION-LOG.md`
- `TASK-012-2A-HUMAN-DECISION-PACKET.md`

### 6.3 原文依据

`TASK-012-2A-ALGORITHM-SPEC.md` §5.7（节选）：

```text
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
```

`TASK-012-2A-FINAL-DESIGN.md` B-14：

```text
| B-14 | 项目是否存在显式依赖锁文件未确认 | `dependency_lock` 无法保证可用 | NOT PROVEN；缺失时必须失败关闭 |
```

`TASK-012-2A-DECISION-LOG.md` §5 HD-05：

```text
| HD-05 | 依赖锁文件 | A 固定 `requirements.lock`；B 固定 `uv.lock`；C 其他 | 需先确认项目现状，不能猜 |
```

`TASK-012-2A-HUMAN-DECISION-PACKET.md` §6.2「尚未确定的内容」：

```text
- 项目是否存在锁文件；
- 使用 `requirements.lock`、`uv.lock` 还是其他；
- 锁文件格式能否解析出 `name/version/artifact_digest`；
- 若不存在锁文件，2A 是否允许创建 Snapshot。
```

### 6.4 冲突说明

ALG §5.7 把「项目必须存在显式依赖锁文件」写成硬性要求，但同一节立即承认「当前项目是否存在可用锁文件：`NOT PROVEN`」。B-14 也明确未确认。

这不是文档之间的逻辑矛盾，而是**强制要求与事实证据之间的缺口**：

- 设计要求：没有锁文件，Snapshot 创建必须失败；
- 项目事实：是否有锁文件、路径、格式均未证明；
- 决策状态：HD-05 仍为 `PENDING`。

本次审查只读取六份文档，未读取项目依赖文件，因此无法补足该证据。文档中也没有给出任何锁文件路径、摘要或校验记录。

### 6.5 风险

- 如果项目实际没有锁文件，2A 的所有 Snapshot 创建都会失败关闭，2A 无法完成端到端验收；
- 如果锁文件格式无法解析 `artifact_digest`，同样失败；
- 实施者可能为了通过验收而选择「无锁通过」，违反 ALG §5.7；
- 锁文件选型会直接影响 fingerprint 的值与跨机器可复现性。

### 6.6 建议处理方式

- 不自行假定锁文件存在；
- 由负责人回答 HD-05，并提供项目实际锁文件路径与格式；
- 在裁决前，2A 的 Snapshot 创建应按「失败关闭」设计，不得退化为无锁；
- 若项目没有锁文件，应先建立锁文件，或明确接受 2A 无法创建 Snapshot 的后果。

### 6.7 是否需要负责人裁决

**是。对应 HD-05。**

---

## 7. CR-07：本地时间的禁止写入、转换与拒绝策略不一致

### 7.1 问题编号

`CR-07`

### 7.2 涉及文档

- `TASK-012-2A-ALGORITHM-SPEC.md`
- `TASK-012-2A-FINAL-DESIGN.md`
- `TASK-012-2A-DECISION-LOG.md`
- `TASK-012-2A-HUMAN-DECISION-PACKET.md`

### 7.3 原文依据

`TASK-012-2A-ALGORITHM-SPEC.md` §1.4：

```text
- 每次操作只调用一次；
- 同一次事务内不得多次取 `now`；
- 不允许把本地时间写入数据库；
- 不允许把 `datetime.now().isoformat()` 直接写入 2A 表。
```

`TASK-012-2A-FINAL-DESIGN.md` B-08 / B-09：

```text
| B-08 | `TaskPlan.created_at` 默认使用本地 `datetime.now().isoformat()` | 非 UTC、非固定 32 字符 | 2A 持久化不得直接使用该值 |
| B-09 | `TaskExecutor._now_iso()` 使用本地 `datetime.now().isoformat()` | 非 UTC | 2A 持久化不得直接使用 |
```

`TASK-012-2A-DECISION-LOG.md` §D-20：

```text
**决策**
- 2A 持久化不得直接使用这两个值。
- 所有 2A 写入使用 `format_utc(datetime.now(timezone.utc))`。
- 读取旧本地时间字符串必须失败 `UTC_TIME_*`，不得猜测时区。
- 不修改现有 `TaskPlan`/`TaskExecutor` 的时间函数，除非另立任务。

**状态**
`REVISED`。
```

`TASK-012-2A-DECISION-LOG.md` §D-31：

```text
- 2A 持久化只接受 `format_utc()` 生成的 32 字符 UTC；
- 不猜测本地时间；
- 无法转换或拒绝的旧字段不得写入；
- `TaskPlan.created_at` / `TaskExecutor._now_iso()` 的本地时间不得直接进入 2A。
```

`TASK-012-2A-DECISION-LOG.md` §5 HD-06：

```text
| HD-06 | 遗留本地时间字段 | A 写入前转换；B 拒绝写入 | A（无法确认时区则 B） |
```

`TASK-012-2A-HUMAN-DECISION-PACKET.md` §7.5：

```text
- 如果能确认旧数据产生时的时区（固定偏移或 IANA 时区），选 **A：写入前转换**；
- 如果无法确认时区，选 **B：拒绝写入**，不得猜测本地时区；
- 无论选哪个，2A 都不得直接把 naive 本地时间写入数据库。
```

### 7.4 冲突说明

这里存在两层不一致：

1. **禁止直接写入**：ALG §1.4、B-08/B-09、FINAL 都一致，2A 不得直接写本地 naive 时间。
2. **旧值处理策略**：D-20 已经写成「读取旧本地时间字符串必须失败 `UTC_TIME_*`，不得猜测时区」，这实际上是 **HD-06 的 B 方案（拒绝）**；但 HD-06 仍标 `PENDING`，且推荐是「能确认时区则 A」。
3. **状态表达**：D-20/D-31 的状态是 `REVISED`，不是 `PENDING`；读者可能认为旧时间策略已经定案。

因此，文档一方面说 HD-06 待裁决，另一方面已经把「拒绝旧本地时间」写成决策。二者不能同时成立。

### 7.5 风险

- 实施者按 D-20 直接拒绝旧时间，等于提前执行 B；
- 若负责人后来选 A（转换），D-20 的「必须失败」与决定冲突；
- 旧数据可能被拒绝而导致业务中断，或为了兼容而绕过 UTC 校验；
- 时间错误会直接影响 Lease、授权窗口和审计顺序。

### 7.6 建议处理方式

- 不自行修改 D-20；
- 由负责人回答 HD-06，并明确「转换」与「拒绝」的适用条件；
- 在裁决前，把 D-20 的「必须失败」标注为「按 B 方案的假设，未批准」；
- 明确旧数据是否存在于 2A 的 `agent_runtime.db`；若不存在，可降低迁移复杂度，但仍需回答策略。

### 7.7 是否需要负责人裁决

**是。对应 HD-06。**

---

## 8. CR-08：历史资料缺失与最终审批资格

### 8.1 问题编号

`CR-08`

### 8.2 涉及文档

- `TASK-012-2A-FINAL-DESIGN.md`
- `TASK-012-2A-DECISION-LOG.md`
- `TASK-012-2A-HUMAN-DECISION-PACKET.md`

### 8.3 原文依据

`TASK-012-2A-FINAL-DESIGN.md` B-01：

```text
| B-01 | 第 1-5 轮报告不存在 | 历史规则无法逐条追溯 | NOT PROVEN；阻塞最终审查 |
```

`TASK-012-2A-FINAL-DESIGN.md` §12：

```text
NOT READY FOR HUMAN REVIEW
```

原因第 1 条：

```text
1. 第 1-5 轮设计资料不可获得，历史来源不可完整追溯；
```

`TASK-012-2A-DECISION-LOG.md` §5 HD-08：

```text
| HD-08 | 历史第 1–5 轮缺失是否阻断 | A 阻断最终批准；B 以 round6/7 为准 | A（当前结论） |
```

`TASK-012-2A-DECISION-LOG.md` §6.2：

```text
Human decisions: PENDING (HD-01..HD-09)
Final status: NOT READY FOR HUMAN REVIEW
```

`TASK-012-2A-HUMAN-DECISION-PACKET.md` §9.2「已经规定的内容」：

```text
- B-01 将「第 1–5 轮报告不存在」列为阻塞最终审查；
- FINAL §2 基于 001、round6、round7 重建历史矩阵；
- round6/round7 报告存在，但 round7 中的 `skill-ast-v1` 已被 final-rebuild-2 废弃；
- final-rebuild-2 五份文档自称文本闭环，但明确标注历史来源不完整；
- 当前最终状态为 `NOT READY FOR HUMAN REVIEW`。
```

审查范围外的直接相关证据：`TASK-012-2A-round6-design-report.md` 与 `TASK-012-2A-round7-design-report.md` 顶部横幅：

```text
> **SUPERSEDED（final-rebuild-2）**：本文件是历史评审记录，不是当前 2A 规范。
> 其中关于 Skill Fingerprint、Sequence、Lease、Attempt 的旧规则可能已被后续轮次取代，
> 不得用于 2A 判定、实现或验收。
```

```text
> **SUPERSEDED（final-rebuild-2）**：本文件是历史评审记录，不是当前 2A 规范。
> 其中全部 `skill-ast-v1`、AST/字节码静态分析、... 规则均已**废弃**，
> 不得用于 2A 判定、实现或验收。
```

（第二段为节选，`...` 表示原文省略的规则名列表。）

这两份文件不在本任务指定的六份审查对象内；此处只引用其横幅，用于核对 HD-08 的 B 方案是否可执行。

### 8.4 冲突说明

在六份审查文档内部，这一项**没有发现直接矛盾**：

- FINAL B-01 明确说阻塞最终审查；
- FINAL §12 明确 `NOT READY FOR HUMAN REVIEW`；
- DECISION §6.2 同样标 `NOT READY`；
- HD-08 仍为 `PENDING`；
- 决策包没有把 HD-08 标为已批准。

但有两个问题：

1. **状态精度**：`NOT READY` 是设计文档的结论，HD-08 的 A/B 仍待负责人选择。若负责人选 B（以 round6/7 为准），则 `NOT READY` 的理由需要重写；若选 A，则维持阻断。
2. **B 方案与历史文档横幅冲突**：DECISION HD-08 的 B 是「以 round6/7 为准」，决策包 §9.3 的 B 是「以 round6/round7 + final-rebuild-2 为准」；但 round6/7 顶部均标注 `SUPERSEDED（final-rebuild-2）`，并明确写「不得用于 2A 判定、实现或验收」。如果负责人选 B，就与这两份文件自己的横幅冲突；如果维持横幅，则 B 不能按字面执行。

因此，不能把 HD-08 的 B 当作「已经可用的替代依据」。B 方案至少需要澄清：是「仅作为历史追溯」还是「作为规范依据」；「round6/7 + final-rebuild-2 同时为准」也需要说明冲突时谁优先。

### 8.5 风险

- 读者可能认为最终审批已经被正式拒绝，而实际上只是 HD-08 未决；
- 也可能认为只要文档写 `NOT READY`，就不需要负责人再回答 HD-08；
- 如果选 B，历史缺口会被接受，但当前文档没有记录风险接受人、范围和补偿措施；
- 如果选 B 且把 round6/7 当作规范依据，会直接违反其 `SUPERSEDED` 横幅，造成新的规范来源冲突。

### 8.6 建议处理方式

- 保持 HD-08 为 `PENDING`；
- 由负责人明确选择 A 或 B；
- 若选 B，必须同时澄清 round6/7 是「历史追溯」还是「规范依据」，并处理 `SUPERSEDED` 横幅；
- 若选 B，必须补充书面风险接受记录：接受哪些缺口、谁接受、何时复审；
- 不自行把 `NOT READY` 改成 `READY`，也不自行改成 `REJECTED`。

### 8.7 是否需要负责人裁决

**是。对应 HD-08。**

---

## 9. CR-09：`source_files` 责任归属的歧义

### 9.1 问题编号

`CR-09`

### 9.2 涉及文档

- `TASK-012-2A-ALGORITHM-SPEC.md`
- `TASK-012-2A-FINAL-DESIGN.md`
- `TASK-012-2A-SCHEMA-MANIFEST.md`
- `TASK-012-2A-DECISION-LOG.md`
- `TASK-012-2A-HUMAN-DECISION-PACKET.md`

### 9.3 原文依据

`TASK-012-2A-ALGORITHM-SPEC.md` §5.5：

```text
`source_files` 是**显式、封闭的清单**：
- 不允许目录扫描；
- 不允许 glob 自动扩展；
- 不允许隐式包含同目录其他文件；
- 清单由 `SnapshotSkillSpec.source_files` 提供；
- 每个元素恰好两个 key：`path`、`sha256`；
```

`TASK-012-2A-FINAL-DESIGN.md` §8.3：

```text
`artifact_manifest_json`：
- 根节点必须是数组；
- 每个元素恰好 `{path, sha256}` 两个 key；
- `path` 是项目根相对的 POSIX 路径；
...
```

`TASK-012-2A-SCHEMA-MANIFEST.md` §4.4：

```text
| `artifact_manifest_json` | JSON array | 精确键、相对 POSIX 路径、排序、去重、SHA-256、路径逃逸/符号链接拒绝 |
```

`TASK-012-2A-DECISION-LOG.md` §5 HD-09：

```text
| HD-09 | `source_files` 清单责任 | A 由 Skill 作者显式声明并评审；B 由构建脚本生成 | A（可审计） |
```

`TASK-012-2A-HUMAN-DECISION-PACKET.md` §10.2「已经规定的内容」（节选）：

```text
- 清单由 `SnapshotSkillSpec.source_files` 提供；
```

同节「尚未确定的内容」（节选）：

```text
- 谁负责生成/维护清单尚未确定。
```

### 9.4 冲突说明

没有发现「A 文档说作者、B 文档说脚本」这种直接对立。实际问题是**责任主体缺失**：

- ALG §5.5 说清单「由 `SnapshotSkillSpec.source_files` 提供」，这是数据结构载体，不是责任人；
- FINAL §8.3 与 SCHEMA §4.4 只规定校验规则，没有说明谁生成清单；
- DECISION HD-09 才第一次提出「作者声明 vs 构建脚本」；
- 决策包也确认「谁负责生成/维护尚未确定」。

因此，`source_files` 的责任归属在不同文档中没有矛盾，但也没有一致定义。ALG 的「提供」可能被误读为「系统自动识别」，而 HD-09 明确禁止把自动扫描当成默认方案；这属于**表述可能引发误读**，不是硬冲突。

### 9.5 风险

- 实施者可能把 `SnapshotSkillSpec.source_files` 当作自动采集入口，绕过作者声明；
- 构建脚本可能自动扩展清单，违反「不允许目录扫描/glob」；
- 漏报文件不会被 fingerprint 发现，因为 fingerprint 只覆盖清单内文件；
- 责任不清会导致评审记录缺失。

### 9.6 建议处理方式

- 不自行指定作者或脚本；
- 由负责人回答 HD-09；
- 在裁决前，把 ALG §5.5 的「由 `SnapshotSkillSpec.source_files` 提供」解释为「载体」，不是「责任主体」；
- 明确清单的来源、评审人、保存位置和变更流程。

### 9.7 是否需要负责人裁决

**是。对应 HD-09。**

---

## 10. CR-10：`CONFIRMED` / `REVISED` 的状态语义缺少统一约束

### 10.1 问题编号

`CR-10`

### 10.2 涉及文档

- `TASK-012-2A-FINAL-DESIGN.md`
- `TASK-012-2A-DECISION-LOG.md`
- `TASK-012-2A-HUMAN-DECISION-PACKET.md`

### 10.3 原文依据

`TASK-012-2A-FINAL-DESIGN.md` §1.3：

```text
- `CONFIRMED`：有明确文件依据，且未发现冲突。
```

`TASK-012-2A-DECISION-LOG.md` §0：

```text
| `CONFIRMED` | 有历史文档或当前源码直接支持，设计与之一致 |
```

`TASK-012-2A-DECISION-LOG.md` §1 中多项设计决策使用 `CONFIRMED`，例如：

```text
| D-18 | 2A/2B/2C 边界 | 2A 不做 Approval/Grant/Attempt/Transaction C | `CONFIRMED` |
| D-24 | 审计只追加 | 禁止 UPDATE/DELETE | `CONFIRMED` |
| D-30 | 2A 范围 | 只做持久化基础设施，不执行生产 Skill | `CONFIRMED` |
```

`TASK-012-2A-HUMAN-DECISION-PACKET.md` §0.3：

```text
| `APPROVED` | 负责人已明确批准，需有可追溯的确认记录 |
```

### 10.4 冲突说明

`CONFIRMED` 在六份文档中被用作「设计有依据、未发现冲突」，不是「负责人已批准」。但：

- 决策包把 `APPROVED` 定义为负责人明确批准；
- DECISION-LOG 没有定义 `CONFIRMED` 与 `APPROVED` 的关系；
- 读者容易把 `CONFIRMED` 当作人工确认，尤其是 D-30 写在「2A 范围」这种关键决策上。

这属于**状态语义不统一**，不是单个决策的内容矛盾，但会放大 CR-01、CR-04、CR-05 的误读风险。

### 10.5 风险

- 未经批准的决策被当作已确认；
- 后续实施以 `CONFIRMED` 为依据，跳过负责人；
- 审批记录与设计状态混淆，无法审计「谁批准了什么」。

### 10.6 建议处理方式

- 由负责人确认状态词汇表：`CONFIRMED` 仅表示设计一致性，`APPROVED` 必须有批准记录；
- 在 DECISION-LOG 和 FINAL 中增加一句「`CONFIRMED` 不等于人工批准」；
- 对 D-30 这类涉及 HD 的条目，增加 `HD-XX PENDING` 的交叉引用；
- 不自行批量改状态。

### 10.7 是否需要负责人裁决

**是。属于流程/状态定义确认，不等同于 HD-01～HD-09 的内容裁决。**

---

## 11. HD-01～HD-09 状态交叉表

| HD | DECISION-LOG 状态 | 决策包状态 | 是否存在提前假设 | 具体位置 |
|---|---|---|---|---|
| HD-01 | `PENDING`（选项定义有冲突） | `PENDING` | D-19 正文与 HD 表 B/C 含义相反 | CR-02 |
| HD-02 | `PENDING` | `PENDING` | D-24 整体标 `CONFIRMED`，失败策略混入 | CR-04 |
| HD-03 | `PENDING` | `PENDING` | D-30 标 `CONFIRMED` | CR-01 |
| HD-04 | `PENDING` | `PENDING` | SCHEMA §4.4、TEST BND-015 假设 `SkillSpec.version` 存在 | CR-05 |
| HD-05 | `PENDING` | `PENDING` | ALG §5.7 硬性要求锁文件，但无文件证据 | CR-06 |
| HD-06 | `PENDING` | `PENDING` | D-20 已写「旧本地时间必须失败」，等于 B | CR-07 |
| HD-07 | `PENDING` | `PENDING` | FINAL/SCHEMA/TEST/D-01 按 A 展开；D-18 措辞歧义 | CR-03 |
| HD-08 | `PENDING` | `PENDING` | 无提前批准；`NOT READY` 是设计结论；B 与 round6/7 的 `SUPERSEDED` 横幅冲突 | CR-08 |
| HD-09 | `PENDING` | `PENDING` | 无直接矛盾；责任主体未定义 | CR-09 |

### 11.1 是否存在 `APPROVED`

六份文档中未发现任何 HD-01～HD-09 被标记为 `APPROVED`。决策包明确写「本文件中没有任何一项是 `APPROVED`」。

### 11.2 是否存在等效于批准的提前假设

是，至少有五处：

1. HD-02：D-24 摘要整体标 `CONFIRMED`，但失败策略仍在正文中待确认（CR-04）；
2. HD-03：D-30 `CONFIRMED`（CR-01）；
3. HD-04：SCHEMA §4.4 + TEST BND-015 假设 A（CR-05）；
4. HD-06：D-20 已按 B 写死「必须失败」（CR-07）；
5. HD-07：FINAL/SCHEMA/TEST/D-01 按 A 展开（CR-03）。

这些不是 `APPROVED` 标签，但在实施层面等效于提前选择方案，必须在人工裁决前显式标注。

---

## 12. 审查结论

### 12.1 总体结论

六份文档在「HD-01～HD-09 均未标记 `APPROVED`」这一点上是一致的；但在**设计文本是否已经提前采用某方案**这一点上不一致。

最需要负责人先处理的冲突是：

1. `CR-01 / HD-03`：D-30 `CONFIRMED` 与 HD-03 `PENDING`；
2. `CR-02 / HD-01`：B/C 选项含义相反，选项本身未定义清楚；
3. `CR-05 / HD-04`：SCHEMA/TEST 已假设 `SkillSpec.version` 存在；
4. `CR-07 / HD-06`：D-20 已按「拒绝」写死；
5. `CR-03 / HD-07`：Sequence 已按「建表不写」展开，但 HD-07 未决。

### 12.2 不得据此报告推断的内容

- 不得推断负责人已确认任何 HD；
- 不得把 `CONFIRMED` 当作 `APPROVED`；
- 不得把决策包中的「AI 工程建议（Codex）」当作项目决策；
- 不得因为本报告列出冲突，就自行选择某一方案；
- 不得声称任何设计已经运行验证。

### 12.3 本报告的限制

- 只读取六份审查文档；为核对 HD-08 的 B 方案，仅查看了 round6/7 的顶部 `SUPERSEDED` 横幅，未使用其正文规则；
- 未读取项目源码、依赖文件或数据库；
- 未验证锁文件是否存在；
- 未验证 `SkillSpec` 的实际字段；
- 未验证 SQLite/Trigger/时间行为；
- 未执行任何测试；
- 因此，所有「实际文件证据」类问题保持 `NOT PROVEN`。

---

## 13. 最终状态

```text
CODING PERMISSION: NOT GRANTED
FINAL STATUS: DECISION CONSISTENCY REVIEW ONLY
```

本报告不修改任何原有文档，不构成设计批准，不构成实施许可。
