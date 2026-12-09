# TASK-012-MINIMAL-AGENT P1 实施方案

- 文档版本：`minimal-agent-p1-plan-v2-security-revision`
- 日期：2026-11-13
- 依据：`docs/TASK-012-MINIMAL-AGENT-P0-REVIEW.md` 与当前源码
- 文档性质：实施方案，不是编码许可，不是设计批准
- 最终状态：`P1 PLAN SECURITY REVISION ONLY`

> 本轮严格只读：未修改任何 Python 文件、测试文件或原有设计文档；未执行数据库操作；未执行迁移；未读取 `.env` 或密钥；未调用外部 API；未连接 LCJ；未运行任何 Skill；未安装依赖；未执行任何测试（包括根目录测试）。
>
> 本方案中所有“现有行为”均来自源码静态阅读，未经过运行验证。凡不能从代码确认的内容，均标 `NOT PROVEN`，不假设已经实现。

---

## 0. 本轮安全修订摘要

本轮只修改本实施方案文档，重点补充：

1. **工具超时语义拆分：** 等待超时、执行终止、结果未知三种情况分别定义；P1-A 不把线程 `Future` 超时描述为终止 handler；超时后的后台任务不得影响状态与报告。
2. **复用模块导入安全审查：** 对 `agent/state.py`、`agent/nodes.py`、`core/registry.py`、`core/executor.py` 与三个只读工具做静态导入链检查；明确 `core/__init__.py` 的包级导入影响；无法运行时证明的部分标记 `NOT PROVEN`。
3. **Tool Policy 最终执行边界：** 将“LLM 提议 → Python 校验 → ToolExecutor 执行”规定为不可绕过的单一路径，并补充 3 次预算、失败不得伪装成功、证据不足/冲突不得确认结论。
4. **范围不变：** 仍为 4 个新文件、零修改现有文件；不引入进程执行框架，不扩大 P1-A 范围。

本轮未修改任何 Python 文件、测试文件或其他文档；未执行模块导入、测试、数据库操作、迁移、`.env` 读取、外部 API 调用或 LCJ 连接。

---

## 1. 当前模块复用分析

### 1.1 必须复用的模块

| 模块 | 位置 | 可直接复用的部分 | 不能直接复用的部分 |
|---|---|---|---|
| 工具注册表 | `core/registry.py:125-166` | `ToolRegistry.get()`（143-153）、`has()`（155-158）、显式白名单语义 | 没有参数类型/长度 schema（`ToolSpec` 只声明参数名，46-122） |
| 工具执行器 | `core/executor.py:108-258` | 查找、必填/未知参数校验（159-180）、read 直接执行（182-194, 204-205）、异常捕获（204-217）、结构化结果 | 没有执行超时；没有参数类型校验；handler 在调用线程内同步执行 |
| 日志工具 | `tools/log_tool.py:56-104` | 纯内存模拟数据，无外部副作用 | 只返回模拟日志，不是真实 LCJ 日志 |
| 业务数据工具 | `tools/database_tool.py:57-105` | 纯内存模拟数据，不连库、不执行 SQL | 只返回模拟行，不是真实业务库 |
| 同步记录工具 | `tools/sync_tool.py:47-89` | 纯内存模拟数据，无外部副作用 | 只返回模拟同步记录 |
| 证据结构 | `agent/state.py:77-100` | `EvidenceItem` 字段（evidence_id/kind/source/summary/success/collected_at） | 没有结构化事实字段，需要新增兼容字段 |
| 证据确定性校验 | `agent/nodes.py:312-430` | 结构、枚举、证据 ID 存在性、采集成功性、`confirmed` 支持证据校验 | 状态枚举是 `confirmed/insufficient/conflicting/invalid`，不包含 `tool_failure` 与 `budget_exhausted`；它是“校验 LLM 结果”，不是“生成审查结论” |
| 工具注册入口 | `tools/registry.py:25-71` | 三个 read 级工具的显式注册 | 不应在 P1 扩展注册新工具 |

### 1.2 复用时的关键限制

1. **`core/executor.py` 没有超时能力。**
   `ToolExecutor.execute()` 在 `core/executor.py:204-205` 直接调用 `spec.handler(...)`，没有 `future`、线程或进程隔离。P1 不能宣称执行器已具备执行超时；超时只能由新策略层实现，并且必须写明其局限（见 §5.4）。

2. **`core/executor.py` 的参数校验不包含类型/长度。**
   它只检查“必填参数存在、未知参数不存在”（`core/executor.py:159-180`）。LLM 传入 `question=123` 或 2001 字符字符串时，执行器本身不会拒绝；必须在 `tool_policy.py` 中新增 schema 校验。

3. **`agent/nodes.py` 的 `_run_tool` 是私有函数。**
   `_run_tool`（`agent/nodes.py:192-249`）负责“执行器结果 → EvidenceItem”的适配，但以下划线开头，不是公开 API。P1 不修改 `agent/nodes.py`，而是在新模块中实现一个最小的同类适配，复用其语义而不是复制其全部异常分支。

4. **`validate_evidence_review()` 可以复用，但不能直接作为最终状态机。**
   它可以校验 LLM 输出的结构、证据 ID、`success` 与 `confirmed` 支持关系（`agent/nodes.py:312-430`）。P1 的最终审查状态由 Python 规则决定，LLM 输出只作为解释和候选信息；不能把 `validate_evidence_review()` 返回的 `confirmed` 直接当成最终结论。

5. **不要导入 `main`、`llm_service`、`database`、`skills`。**
   - `main.py:179-180` 导入即 `init_db()`；
   - `llm_service.py:8-20` 导入即读 `.env`、创建 OpenAI client；
   - `skills/lcj_diagnosis.py:65-86` 默认 runner 会触发上述路径。
   P1 的新模块不得在导入时触发这些副作用。

6. **可以安全导入 `agent.nodes`。**
   `agent.nodes` 顶层只导入 `agent.state`、`core.executor`、`tools.*`（`agent/nodes.py:18-35`），这些模块不导入 `main`、`llm_service`、`database`、`sqlite3`。默认节点实例在 `agent/nodes.py:620-623` 创建，但创建阶段不执行工具、不调用模型。P1 复用 `validate_evidence_review()` 是可行的；测试仍需用子进程证明没有引入外部模块（见 §9）。

### 1.3 明确不复用的模块

| 模块 | 位置 | 原因 |
|---|---|---|
| `agent/graph.py` | `agent/graph.py:32-79` | 旧图固定三工具、无报告节点；直接改会破坏现有测试；P1 新建只读图 |
| `agent/session_graph.py` | `agent/session_graph.py:155-179` | 只做模拟聊天，不接模型与工具 |
| `core/planner.py` | `core/planner.py:43-242` | 只接受显式 `skill_name`，不是 LLM 规划器 |
| `core/task_executor.py` | `core/task_executor.py:98-301` | 面向审批中断/恢复，P1 只读不需要 |
| `core/approval.py` | `core/approval.py:241-629` | P1 不实现 Approval / Grant |
| `core/task_checkpoint.py` | `core/task_checkpoint.py:164-236` | 内存 Checkpoint，不是 P1 所需 |
| `database.py` | `database.py:34-69` | 写 `tickets` 表，违反只读要求 |
| `llm_service.py` | `llm_service.py:8-88` | 导入副作用 + 只做单次分析，不是 Gateway 接口 |
| `skills/lcj_diagnosis.py` | `skills/lcj_diagnosis.py:65-86` | 默认 runner 不安全，且会扩大 P1 范围 |

### 1.4 现有 AgentState 的处理

约束要求“暂不修改原有 AgentState”。因此：

- `AgentState`（`agent/state.py:236-261`）保持不变；
- P1 在新的 `agent/readonly_agent.py` 中定义独立的 `ReadonlyState`；
- `ReadonlyState` 复用 `EvidenceItem` 类型（`agent/state.py:77-100`），但不复用 `AgentState` 的字段集合；
- 不把只读字段写入 `AgentState`，避免污染旧图与会话图。

### 1.5 复用模块导入安全审查（仅静态）

审查方法：只读取源码中的 `import` / `from ... import ...`、模块级语句和函数内延迟导入；**未执行任何模块**，未读取 `.env`，未访问数据库，未创建 API client。因此下表“静态结论”只代表源码文本层面，运行时导入安全性统一标记为 `NOT PROVEN`。

#### 1.5.1 直接与间接导入链

| 模块 | 顶层直接导入 | 关键间接导入 | 是否触发 `main` / `llm_service` / `.env` / DB / API |
|---|---|---|---|
| `agent/state.py:10-11` | `operator`、`typing` | 无 | 否 |
| `agent/nodes.py:12-35` | `json`、`uuid`、`collections.abc`、`datetime`、`typing`、`agent.state`、`core.executor`、`tools.database_tool`、`tools.log_tool`、`tools.registry`、`tools.sync_tool` | 见 1.5.2；`import main`（126）与 `import llm_service`（150）只在函数体内延迟执行 | 顶层否；调用默认适配器时会，但 P1 不调用 |
| `core/registry.py:13-16` | `re`、`collections.abc`、`dataclasses`、`typing` | 无 | 否 |
| `core/executor.py:27-38` | `collections.abc`、`typing`、`core.approval`、`core.audit`、`core.registry`、`core.task_context` | `core/approval` → `core.audit` / `core.registry`；`core/task_context` → `core.approval` / `core.audit` | 否（静态） |
| `tools/log_tool.py:6` | `typing` | 无 | 否 |
| `tools/database_tool.py:9` | `typing` | 无 | 否 |
| `tools/sync_tool.py:6` | `typing` | 无 | 否 |
| `tools/registry.py:10-15` | `collections.abc`、`core.registry`、三个工具模块 | `core.registry` | 否（静态） |
| `agent/__init__.py:3-12` | `agent.state` 的 8 个符号 | 无 | 否 |
| `tools/__init__.py:9-11` | 三个工具模块 | 无 | 否 |
| `core/__init__.py:22-81` | `core.approval`、`core.audit`、`core.executor`、`core.task_checkpoint`、`core.task_context`、`core.registry`、`core.planner`、`core.skill_executor`、`core.skill_registry`、`core.task_executor`、`core.task_models` | 见 1.5.2 | 否（静态）；但这是最大的导入面，运行时 `NOT PROVEN` |

#### 1.5.2 关键事实

1. **`agent.nodes` 的两个危险导入是函数内延迟导入。**
   - `agent/nodes.py:126`：`_default_rule_analyzer` 内部 `import main`；
   - `agent/nodes.py:150`：`_default_llm_analyzer` 内部 `import llm_service`。
   模块导入阶段不会执行这两个函数。默认节点实例在 `agent/nodes.py:620-623` 创建，但只是构造闭包和注册表，不调用分析器、不执行工具。

2. **导入 `core.*` 子模块会先执行 `core/__init__.py`。**
   Python 在导入 `core.executor` 时会先初始化 `core` 包，因此 `core/__init__.py:22-81` 中的全部导入都会发生。不能仅凭 `core/executor.py` 自身的导入列表判断导入面。静态检查显示 `core/__init__.py` 只导入 `core.*` 子模块，没有导入 `main`、`llm_service`、`database`、`sqlite3`、`openai`、`dotenv`、`skills` 或 `runtime`。

3. **三个工具模块只有 `typing` 导入。**
   `tools/log_tool.py`、`tools/database_tool.py`、`tools/sync_tool.py` 顶层没有文件读取、数据库连接、网络客户端或环境变量访问；模拟数据是模块级常量（`tools/log_tool.py:34-53`、`tools/database_tool.py:35-54`、`tools/sync_tool.py:31-44`）。

4. **静态 grep 结果。**
   对 `core/`、`agent/`、`tools/` 做静态检索：
   - 未发现对 `main`、`llm_service`、`database`、`sqlite3`、`openai`、`dotenv`、`skills`、`runtime` 的顶层导入；
   - 未发现 `load_dotenv`、`os.getenv`、`os.environ`；
   - 未发现 `importlib`、`__import__`、`open()`、`requests`、`httpx`、`urllib`、`socket`、`subprocess`；
   - 唯一命中是 `agent/nodes.py:126` 与 `agent/nodes.py:150`，且均为函数内延迟导入。
   该检索是文本级检查，不能替代运行时验证。

5. **`tools/log_tool.py` 返回的是模块内记录的引用，不是副本。**
   `query_logs()` 返回 `"records": matched`（`tools/log_tool.py:92`），`matched` 中的元素直接引用 `_MOCK_LOGS`（`tools/log_tool.py:34-53`）。P1 只读取、不修改这些记录；不得对工具返回值做原地修改，否则会污染后续调用的模拟数据。`query_live_data()` 与 `query_sync_records()` 返回的是 `dict(row)` 副本（`tools/database_tool.py:91`、`tools/sync_tool.py:76`）。

#### 1.5.3 结论与替代方案

| 判断 | 内容 |
|---|---|
| 静态结论 | 上述模块的顶层导入链未发现 `main`、`llm_service`、`.env`、数据库初始化/连接、外部 API client 初始化 |
| 运行时结论 | `NOT PROVEN`：本轮未执行模块，不能排除运行时副作用或未来代码变化 |
| P1 必须保留的验证 | `tests/test_readonly_agent.py` 的 T-13～T-16：子进程运行完整只读流程，断言 `dotenv`、`openai`、`main`、`llm_service`、`database`、`sqlite3` 不在 `sys.modules`，且无 `.db` 文件产生 |
| 若验证失败 | 优先改为在节点函数内延迟导入 `agent.nodes.validate_evidence_review`，避免 `agent/readonly_agent.py` 顶层触发 `agent.nodes` / `core` 包；若仍失败，则在 `tool_policy.py` 内实现最小结构校验并停止复用，需人工批准后才能改变设计 |
| 不允许的规避 | 不得通过修改 `core/__init__.py`、`agent/__init__.py` 或 `agent/nodes.py` 来“净化”导入链；P1 不修改现有文件 |

---

## 2. 最小文件变更清单

### 2.1 文件数量评估

任务列出 5 个候选文件：`readonly_graph.py`、`readonly_nodes.py`、`tool_policy.py`、`llm_gateway.py`、`test_readonly_agent.py`。

评估结论：**P1 可以合并为 4 个新文件，零修改现有文件。**

理由：

- `readonly_graph.py`、`readonly_nodes.py` 与报告结构在 P1 都只服务于同一条只读链路，合并后约 300～400 行，边界清晰；
- 拆成 3 个文件会增加跨文件循环依赖与导入管理成本；
- `tool_policy.py` 与 `llm_gateway.py` 边界独立，保留；
- 测试独立保留。

### 2.2 新增文件

| 文件 | 职责 | 复用 | 依赖 | 对现有系统影响 |
|---|---|---|---|---|
| `agent/tool_policy.py` | 工具白名单、参数 Schema、3 次调用预算、超时包装、工具调用记录、确定性证据规则 | `core/registry.py`、`core/executor.py` | 仅标准库 + `core.*` | 新文件，无导入副作用 |
| `agent/llm_gateway.py` | `LLMGateway` 协议、`MockLLMGateway`、`DeepSeekGateway`（延迟初始化，P1-B 设计）、严格 JSON 解析 | 无旧模块 | 标准库；真实客户端的 `openai` 仅在 P1-B 实例化时导入 | 新文件，模块导入不读 `.env`、不创建 client |
| `agent/readonly_agent.py` | `ReadonlyState`、图节点、条件边、证据审查、最终报告、内存执行记录 | `agent.state.EvidenceItem`、`agent.nodes.validate_evidence_review`、`core.executor.ToolExecutor`、`tools.registry.build_default_registry` | `tool_policy`、`llm_gateway` | 新文件，不修改旧图/旧 API |
| `tests/test_readonly_agent.py` | 16 项离线测试：Mock LLM + 模拟工具 + 导入隔离 + 参数/上限/异常/报告 | 测试风格参考 `tests/test_agent_graph.py`、`tests/test_investigation_tools.py` | `pytest` | 新测试，不影响旧测试 |

### 2.3 修改文件

**无。** P1 不修改任何现有 Python 文件、测试文件或设计文档。

### 2.4 明确不新增

- 不新增数据库表；
- 不新增迁移；
- 不新增任务持久化体系；
- 不新增 Approval / Grant；
- 不新增 ExecutionLedger；
- 不新增写工具；
- 不新增 `__init__.py` 导出（直接按模块路径导入即可）。

---

## 3. P1-A：Mock LLM 闭环

### 3.1 Gateway 接口

Mock LLM 与真实 LLM 必须实现同一个协议。建议接口（放在 `agent/llm_gateway.py`）：

```python
class LLMGateway(Protocol):
    def decide(self, context: DecisionContext) -> ToolDecision: ...
    def explain_review(self, context: ReviewContext) -> ReviewExplanation: ...
```

`DecisionContext` 只包含：

- `question: str`
- `goal: str`
- `allowed_tools: tuple[ToolSpecView, ...]`（仅名称、描述、参数名，不含 handler）
- `previous_calls: tuple[ToolCallView, ...]`（已执行工具、参数、成功/失败、摘要）
- `remaining_calls: int`

`ToolDecision` 严格结构：

```python
class ToolDecision(TypedDict):
    action: Literal["call_tool", "finish"]
    tool_name: str          # action=finish 时为空字符串
    arguments: dict         # action=finish 时为空字典
    reason: str
```

`ReviewExplanation` 严格结构：

```python
class ReviewExplanation(TypedDict):
    reason: str
    candidate_root_cause: str
    supporting_evidence_ids: list[str]
    contradicting_evidence_ids: list[str]
    missing_information: list[str]
```

约束：

- Gateway 只返回结构化决策，不执行工具、不访问注册表 handler；
- Gateway 不决定权限，权限由 `tool_policy.py` 决定；
- Gateway 输出任何结构错误，都由调用方转为安全终止，不执行工具。

### 3.2 Mock LLM 的行为

`MockLLMGateway` 接受一组“脚本化决策”：

```python
MockLLMGateway(decisions=[
    {"action": "call_tool", "tool_name": "query_logs",
     "arguments": {"question": "日历跨天后直播数据不显示"}, "reason": "需要日志证据"},
    {"action": "finish", "tool_name": "", "arguments": {}, "reason": "证据已足够"},
])
```

每次 `decide()` 消耗一条决策；耗尽后返回 `finish`，不无限循环。`explain_review()` 返回固定解释或按测试注入。

Mock 必须支持以下场景：

1. 判断需要查询日志，并选择 `query_logs`；
2. 接收上一次工具结果后继续决策（`DecisionContext.previous_calls` 包含结果）；
3. 判断证据已足够并 `finish`；
4. 选择未知工具（用于拒绝测试）；
5. 传入错误参数类型/超长参数（用于策略测试）；
6. 连续请求超过 3 次（用于预算测试）；
7. 无需工具直接 `finish`（用于无证据测试）。

### 3.3 P1-A 执行流程

```text
START
  → decide
      ├─ action=finish ──────────────→ review
      ├─ 预算已用尽 ─────────────────→ review（status=budget_exhausted）
      ├─ 决策结构非法 ───────────────→ review（status=insufficient，termination=invalid_llm_output）
      └─ action=call_tool
            → validate_and_execute
                ├─ 工具/参数非法 ─────→ 记录拒绝，回到 decide（不执行）
                ├─ 执行成功/失败 ─────→ 记录 ToolCallRecord + EvidenceItem，回到 decide
                └─ 等待超时 ──────────→ 记录 status=unknown，不回填迟到结果，回到 decide
  → review
  → report
  → END
```

关键控制：

- 每轮 `decide` 前检查 `tool_call_count < 3`；
- `validate_and_execute` 只在 `tool_policy` 校验通过后调用 `ToolExecutor`；
- 工具执行结果无论成功失败都记录，失败证据也进入 `evidence`，但 `success=False`；
- `review` 使用确定性规则决定最终状态；
- `report` 只根据 `review` 状态和证据生成，不允许 LLM 直接写最终结论。

### 3.4 不读取 `.env` 的证明方式

P1-A 测试只实例化 `MockLLMGateway`；`agent/llm_gateway.py` 顶层不得导入 `dotenv`、`openai`、`llm_service`。测试用子进程验证：

```text
python -I -c "import sys; import agent.readonly_agent; ..."
assert 'dotenv' not in sys.modules
assert 'openai' not in sys.modules
assert 'llm_service' not in sys.modules
assert 'main' not in sys.modules
assert 'database' not in sys.modules
```

同时在没有 `DEEPSEEK_API_KEY` 的环境变量下运行同一段代码，必须成功。该测试不读取 `.env`，也不依赖当前 shell 是否有 key。

---

## 4. P1-B：真实 LLM 接入设计（仅设计，不执行）

### 4.1 设计目标

- 通过 `agent/llm_gateway.py` 的 `DeepSeekGateway` 接入真实模型；
- 延迟初始化：模块导入时不创建 client、不读取 `.env`、不检查 key；
- 不影响 `llm_service.py`；
- 模型输出必须经过严格结构解析；
- 模型输出不能绕过 Python 权限校验；
- 真实 API 调用等待单独授权。

### 4.2 配置来源

`DeepSeekGateway.__init__` 显式接收或读取以下配置：

| 配置 | 来源 | 说明 |
|---|---|---|
| `api_key` | 构造参数优先；否则 `os.environ["DEEPSEEK_API_KEY"]` | 不打印、不写入日志、不进入异常消息 |
| `base_url` | 构造参数；默认 `https://api.deepseek.com` | 与现有 `llm_service.py:17` 保持一致 |
| `model` | 构造参数；否则 `os.environ.get("DEEPSEEK_MODEL")` | **不使用** `llm_service.py:46` 的硬编码 `deepseek-flash` 作为新模块的默认值；模型名必须在 P1-B 启动前确认 |
| `timeout` | 构造参数；默认 30 秒 | 与现有 `llm_service.py:18` 一致 |
| `max_retries` | 构造参数；默认 1 | 与现有 `llm_service.py:19` 一致 |

**不在 gateway 内调用 `load_dotenv()`。** 生产环境由启动脚本或部署环境注入环境变量；如果必须使用 `.env`，由调用方在显式初始化前加载，gateway 本身不依赖 `python-dotenv`。这样 P1-A 测试导入 gateway 时不会触碰 `.env`。

### 4.3 延迟初始化

```python
class DeepSeekGateway:
    def __init__(self, *, api_key=None, base_url=None, model=None, timeout=30.0, max_retries=1):
        self._api_key = api_key or os.environ.get("DEEPSEEK_API_KEY")
        self._client = None  # 不在构造时创建
        ...

    def _client_or_create(self):
        if self._client is None:
            if not self._api_key:
                raise LLMConfigurationError("未提供 DEEPSEEK_API_KEY")
            from openai import OpenAI  # 延迟导入
            self._client = OpenAI(...)
        return self._client
```

要点：

- `openai` 只在首次真实调用时导入；
- 缺少 key 时只在 `decide()` / `explain_review()` 调用时失败，不影响模块导入；
- 异常消息只说明“配置缺失”，不包含 key 值；
- 日志只记录模型名、耗时、结果状态，不记录请求/响应全文中的敏感内容。

### 4.4 严格输出解析

`DeepSeekGateway` 对模型返回：

1. 取 `response.choices[0].message.content`；
2. 去除首尾空白，拒绝空内容；
3. `json.loads`；
4. 校验顶层必须是 dict；
5. 校验字段集合精确匹配：`action`、`tool_name`、`arguments`、`reason`（多余字段拒绝）；
6. 校验 `action ∈ {"call_tool", "finish"}`；
7. 校验 `tool_name` 是字符串、`arguments` 是 dict、`reason` 是字符串；
8. 校验通过后返回；任何失败抛出 `LLMProtocolError`，调用方转为安全终止。

**解析成功不等于授权。** 模型给出的 `tool_name` 仍必须经过 `tool_policy` 白名单校验，`arguments` 仍必须经过 schema 校验。

### 4.5 真实调用的授权边界

- P1-A 不实例化 `DeepSeekGateway`；
- P1-B 的真实调用必须在单独任务中明确授权；
- 未授权前，测试中只能使用 `MockLLMGateway`；
- 不得为了“验证接入”而临时调用 DeepSeek。

---

## 5. Tool Policy 设计

### 5.1 白名单

```python
ALLOWED_TOOLS: tuple[str, ...] = (
    "query_logs",
    "query_live_data",
    "query_sync_records",
)
```

- 与 `tools/registry.py:18-20` 的三个常量一致；
- 策略层持有独立白名单，不依赖 LLM 传入的工具名；
- 即使 `ToolRegistry` 中存在其他工具，策略层也只允许这三个；
- 禁止动态注册：`tool_policy` 不提供 `register()`，不暴露可变的工具集合。

### 5.2 参数 Schema

| 工具 | 参数 | 类型 | 约束 |
|---|---|---|---|
| `query_logs` | `question` | `str` | 1～2000 字符；去除首尾空白后非空；禁止 NUL（`\x00`） |
| `query_live_data` | `question` | `str` | 同上 |
| `query_sync_records` | `question` | `str` | 同上 |

校验规则：

- `arguments` 必须是 `dict`；
- 只允许 schema 中声明的键；未知键拒绝；
- 缺少必填键拒绝；
- `bool` 不是合法字符串（避免 `True` 被当成 `str`）；
- 非 `str` 类型拒绝；
- 长度按 Python 字符数计算，`len(value)`；
- 超长、超短、含 NUL 拒绝；
- 拒绝后不调用 `ToolExecutor`，记录 `ToolCallRecord(status="rejected", success=False, error=...)`。

### 5.3 调用预算

- 每个任务最多 3 次**实际交给 ToolExecutor 的调用**；
- 被策略拒绝的调用是否计数：**不计数**，因为未执行；但必须记录拒绝事件，防止无限尝试；
- 第 3 次执行后，下一步决策若非 `finish`，强制进入 `review`，状态为 `budget_exhausted`；
- 预算由每个任务新建的 `ToolCallBudget` 维护，不使用全局变量。

### 5.4 执行超时策略：等待超时、执行终止、结果未知

`core/executor.py:204-205` 同步调用 `spec.handler(...)`，本身没有超时机制。P1 必须把以下三个概念分开，不得混用：

| 概念 | 定义 | P1-A 是否可实现 |
|---|---|---|
| 等待超时（wait timeout） | 调用方在 `T` 秒后停止等待；例如 `future.result(timeout=T)` 抛 `TimeoutError` | 可实现 |
| 执行终止（execution termination） | handler 已经停止运行，不再占用线程/资源 | **不可保证**；线程无法被强制终止 |
| 结果未知（unknown outcome） | 调用方不知道 handler 是否完成、是否产生部分结果 | 必须按“未知”记录 |

#### 5.4.1 P1-A 的原则

1. P1-A 的三个工具是确定性的本地模拟函数（`tools/log_tool.py:56-104`、`tools/database_tool.py:57-105`、`tools/sync_tool.py:47-89`），正常路径可以同步调用，不需要超时。
2. 超时包装只作为防御性/测试注入能力，**不得描述为生产级硬超时**。
3. 不引入 `multiprocessing`、`subprocess`、独立进程池或新的执行框架；P1-A 保持四文件最小范围。
4. 如果使用 `ThreadPoolExecutor`，必须写成“等待超时”，不得写成“终止执行”：

```python
pool = ThreadPoolExecutor(max_workers=1)
future = pool.submit(executor.execute, tool_name, args)
try:
    result = future.result(timeout=TOOL_TIMEOUT_SECONDS)
except FuturesTimeoutError:
    future.cancel()
    pool.shutdown(wait=False, cancel_futures=True)
    return ToolOutcome.unknown("wait_timeout")
```

注意：

- `future.cancel()` 只能取消尚未开始的任务，不能停止已经运行的 handler；
- `shutdown(wait=False, cancel_futures=True)` 不会终止正在运行的线程；
- 非 daemon 的工作线程可能在解释器退出时被等待，若 handler 永久阻塞，进程退出可能被拖延；
- 因此该包装只能用于 P1-A 的快速模拟工具与有界测试 handler，不能用于真实 I/O 工具。

#### 5.4.2 超时后的隔离规则

如果等待超时但 handler 仍在后台运行，必须保证它不能继续影响 Agent 状态和最终报告：

1. **唯一写入者：** `ReadonlyState`、`evidence`、`ToolCallRecord` 只由图节点写入；worker 只返回一个值，不接收 state、不接收 evidence store、不注册回调。
2. **丢弃 Future：** 超时后立即丢弃 Future 引用，不再调用 `.result()`，不注册 `add_done_callback`，不把 Future 放入 state 或报告。
3. **不重试：** 超时调用消耗一次预算（因为 handler 可能已执行），不得自动重试，避免重复副作用。
4. **记录未知：** 追加 `ToolCallRecord(status="unknown", success=False, result_known=False, error="wait_timeout")`；不生成 `facts`，不生成成功证据。
5. **报告如实：** 最终报告的工具调用记录必须包含该次调用，并标注“等待超时，执行结果未知”；`execution_status` 使用 `stopped_tool_timeout`（见 §8.3）。
6. **不回填迟到结果：** 即使后台任务稍后完成，其结果也不会被读取、不会补写证据、不会改变审查状态。P1-A 不实现“迟到结果接管”。
7. **纯模拟工具无共享写入：** 三个工具静态上不写数据库、不写文件、不发网络请求；`query_logs()` 返回内部记录引用（`tools/log_tool.py:92`），因此 P1 只读、不原地修改返回值。
8. **未来真实工具：** 若需要真正终止，必须使用进程隔离、数据库查询超时或 HTTP 超时；这属于后续阶段，不在 P1-A 实现。

#### 5.4.3 超时与审查状态

- 单次超时不等同于“工具明确失败”，但按保守原则计入 `tool_failure` 证据；
- 若还有其他成功证据，审查仍可按 §7.1 的规则判断 `supported` / `insufficient` / `conflicting`；
- 若所有调用均超时或失败，审查为 `tool_failure`，报告 `confirmed=False`；
- 超时记录不得被改写为 `success=True`，也不得被静默丢弃。

### 5.5 异常处理

- `ToolExecutor.execute()` 自身捕获 handler 异常并返回结构化失败（`core/executor.py:204-217`），策略层不重复吞异常；
- 若 `ToolExecutor` 本身抛出未预期异常，策略层捕获 `Exception`，记录 `status="failed"`，不向上抛出；
- 工具返回 `success=False` 时，必须原样记录失败，不得改写成成功；
- 工具返回非 dict 时，`ToolExecutor` 已视为失败（`core/executor.py:219-230`），策略层沿用；
- 未知工具、非法参数、预算超限均直接拒绝，不调用 handler。

### 5.6 双重校验

即使策略层已校验，仍把参数交给 `ToolExecutor`，由它再次校验必填/未知参数（`core/executor.py:159-180`）。这是防御性重复，不是冗余：

- 策略层负责类型/长度/白名单；
- 执行器负责注册表查找与最终执行；
- 任何一层拒绝都安全失败。

### 5.7 最终执行边界（规范性）

以下规则是 P1 的硬边界，不是建议；实现时不得以“简化”为由绕过：

1. **LLM 只提出工具调用请求。**
   `LLMGateway` 返回的 `ToolDecision` 只是意图，不包含执行能力；gateway 不持有 `ToolRegistry`、不持有 handler、不执行工具。
2. **Python Tool Policy 独立执行白名单和参数校验。**
   `tool_policy.validate_call()` 不依赖 LLM 返回值自证合法；白名单是固定常量，schema 是固定表，未知工具/未知参数/错误类型/超长参数一律拒绝。
3. **`ToolExecutor` 只能接收通过校验的工具调用。**
   节点中的唯一调用路径是 `validate_call()` 成功 → `ToolExecutor.execute()`；不存在“先执行再校验”或“校验失败仍调用”的分支。
4. **未通过校验不得执行 handler。**
   未知工具、非法参数、预算超限、决策结构非法，都必须在到达 `ToolExecutor.execute()` 之前拒绝；拒绝记录为 `status="rejected"`。
5. **每个任务最多执行 3 次工具调用。**
   预算按“实际进入 `ToolExecutor` 的调用”计数；超时也计数；拒绝不计数但记录；第 3 次后强制进入审查。
6. **工具失败不得伪装成成功。**
   `ToolExecutionResult.success=False`、异常、非 dict 返回、超时/未知，都必须以 `success=False` 进入证据；不得只根据“工具被调用了”就推断成功。
7. **证据不足或冲突时不得生成已确认的故障结论。**
   只有 §7.1 的 `supported` 才允许 `confirmed=True`；`insufficient`、`conflicting`、`tool_failure`、`budget_exhausted` 一律 `confirmed=False`，报告结论为“未确认”或“无法确认”。
8. **不存在旁路。**
   `tool_policy` 不暴露 `register()`，不提供“跳过校验”的开关；`ReadonlyState` 不保存 handler；报告生成器不接收 LLM 的 `status` 作为最终状态。
9. **现有执行器校验只是第二道防线。**
   `ToolExecutor` 的必填/未知参数检查（`core/executor.py:159-180`）不能替代类型/长度/白名单校验；P1 不得只依赖它。

---

## 6. State 数据结构

### 6.1 原则

- 不修改 `AgentState`（`agent/state.py:236-261`）；
- `ReadonlyState` 独立定义在 `agent/readonly_agent.py`；
- 复用 `EvidenceItem`（`agent/state.py:77-100`）；
- 所有字段 JSON 友好，不存放 handler、client、异常对象或密钥；
- 时间统一使用 `datetime.now(timezone.utc).isoformat()`，不使用本地 naive 时间。

### 6.2 `ReadonlyState`

```python
class ReadonlyState(TypedDict, total=False):
    task_id: str
    issue: dict                 # {"system_name": str, "content": str}
    goal: str
    decision: dict              # 当前 LLM 决策
    tool_calls: Annotated[list[ToolCallRecord], operator.add]
    tool_call_count: int
    evidence: Annotated[list[ReadonlyEvidence], operator.add]
    review: dict                # 确定性审查结果
    report: dict                # 最终报告
    termination_reason: str     # finish / budget_exhausted / invalid_llm_output / tool_failure / tool_timeout
    status: str                 # running / completed / stopped
```

### 6.3 `ToolCallRecord`

```python
class ToolCallRecord(TypedDict):
    call_index: int             # 1..3
    tool_name: str
    arguments: dict
    status: str                 # success / failed / rejected / unknown（等待超时）
    success: bool               # unknown 时为 False
    result_known: bool          # 等待超时时为 False；其余成功/明确失败为 True
    summary: str
    error: str | None
    executed_at: str            # UTC ISO 8601
```

### 6.4 `ReadonlyEvidence`

```python
class ReadonlyEvidence(EvidenceItem):
    facts: dict                 # 结构化事实，用于确定性审查
```

事实映射：

| 工具 | facts 键 | 类型 | 来源 |
|---|---|---|---|
| `query_logs` | `has_error` | `bool` | 工具返回 `records` 中是否存在 `level == "ERROR"` |
| `query_logs` | `error_message` | `str` | 最新 ERROR 的 message；无则为空 |
| `query_live_data` | `row_count` | `int` | 工具返回 `row_count` |
| `query_live_data` | `zero_duration_count` | `int` | `rows` 中 `duration_minutes == 0` 的数量 |
| `query_sync_records` | `latest_sync_status` | `str` | `records[0].status`；无则为空 |

说明：`facts` 是从工具返回值确定性提取的，不由 LLM 生成。

### 6.5 执行记录

```python
class ReadonlyExecutionRecord(TypedDict):
    task_id: str
    issue: dict
    goal: str
    tool_calls: list[ToolCallRecord]
    evidence: list[ReadonlyEvidence]
    review: dict
    report: dict
    created_at: str
    finished_at: str
```

P1 使用进程内 `dict[task_id, ReadonlyExecutionRecord]` 保存，不写数据库、不新增持久化体系。进程退出即丢失，这一点必须在文档与测试中明确，不得描述为“持久化执行记录”。

---

## 7. 证据审查机制

### 7.1 五种状态

| 状态 | 含义 | 判定规则（Python） |
|---|---|---|
| `supported` | 有成功证据，且多来源一致支持同一候选原因 | `has_error == True` 且 `zero_duration_count > 0` 且 `latest_sync_status == "failed"`，且无冲突 |
| `insufficient` | 没有足够证据支持结论 | 有成功证据但不满足 `supported` 条件；或 LLM 提前 finish；或没有成功证据但存在部分失败 |
| `conflicting` | 成功证据之间互相矛盾 | `latest_sync_status == "success"` 且 `has_error == True` 且 `zero_duration_count > 0` |
| `tool_failure` | 所有工具调用均失败/结果未知，或关键工具失败导致无法判断 | 所有 `tool_calls` 非成功（含 `status="unknown"`），或所有证据 `success=False` |
| `budget_exhausted` | 已用满 3 次调用，仍未达到 `supported` | `tool_call_count == 3` 且状态不为 `supported` |

判定顺序（必须固定）：

1. 若有 `tool_failure` 条件 → `tool_failure`；
2. 若冲突规则命中 → `conflicting`；
3. 若 `supported` 规则命中 → `supported`；
4. 若预算用尽 → `budget_exhausted`；
5. 否则 → `insufficient`。

### 7.2 LLM 的角色

- LLM 可以调用 `explain_review()` 生成 `reason`、`candidate_root_cause`、`supporting_evidence_ids`、`contradicting_evidence_ids`、`missing_information`；
- LLM 不决定最终 `status`；
- LLM 给出的 `candidate_root_cause` 在 `insufficient` / `conflicting` / `tool_failure` / `budget_exhausted` 下只能作为“候选”，不能进入报告的“已确认结论”；
- 如果 LLM 输出与确定性证据冲突，以 Python 规则为准；
- 复用 `agent/nodes.py:312-430` 的结构校验与证据 ID 校验，但不接受它返回的 `confirmed` 作为最终状态。

### 7.3 证据引用校验

报告中的证据引用必须满足：

- 每个 ID 都存在于 `evidence`；
- 引用证据的 `success is True`；
- `supported` 至少引用一条支持证据；
- `conflicting` 至少列出两条相互矛盾的证据；
- 不存在凭空生成的证据 ID。

复用方式：把 `ReviewExplanation` 与确定性草案状态组装成一个完整的 raw review 字典，再调用 `agent.nodes.validate_evidence_review(raw, evidence)`（`agent/nodes.py:312-430`）。该函数要求完整字段 `status` / `candidate_root_cause` / `supporting_evidence_ids` / `contradicting_evidence_ids` / `missing_information` / `reason` / `next_action`；其中 `status` 只是“草案状态”，最终状态仍由 §7.1 规则覆盖。

注意：证据 ID 校验逻辑 `_valid_ids` 是 `validate_evidence_review()` 内部的嵌套函数（`agent/nodes.py:379-397`），不能被外部直接调用；只能通过调用整个 `validate_evidence_review()` 来复用。若其返回 `validation_errors` 非空，报告必须降级为未确认。

### 7.4 “不编造”规则

- 无证据时，报告 `confirmed=False`，`diagnosis_conclusion="未确认"`；
- 工具失败时，报告必须写明失败工具与错误摘要；
- 预算耗尽时，报告必须写明“已达到最大查询次数 3 次，证据仍不足”；
- 不得把 `possible_causes` 或 LLM 解释写成“已确认”。

---

## 8. 最终报告结构

### 8.1 字段定义

```python
class ReadonlyReport(TypedDict):
    task_id: str
    question: str
    analysis_goal: str
    tool_calls: list[ToolCallRecord]
    query_results: list[dict]        # 每次工具调用的原始结果摘要
    evidence: list[ReadonlyEvidence]
    evidence_status: str             # supported / insufficient / conflicting / tool_failure / budget_exhausted
    diagnosis_conclusion: str        # 已确认结论，或“未确认”
    recommendations: list[str]
    unconfirmed_items: list[str]
    confirmed: bool
    execution_status: str            # completed / completed_without_evidence / stopped_tool_failure / stopped_tool_timeout / stopped_budget_exhausted / stopped_invalid_llm_output
    generated_at: str                # UTC ISO 8601
```

### 8.2 字段语义

| 字段 | 规则 |
|---|---|
| `task_id` | 每次执行生成，例如 `RO-<8位HEX>`；不依赖数据库 |
| `question` | 用户原始问题，不改写 |
| `analysis_goal` | 固定为“基于只读证据判断问题原因，不执行修复” |
| `tool_calls` | 按调用顺序完整记录，包括被拒绝的调用 |
| `query_results` | 每次工具调用的结果摘要；失败时包含错误 |
| `evidence` | 成功与失败的证据都保留；失败证据 `success=False` |
| `evidence_status` | 五态之一，由 §7.1 规则决定 |
| `diagnosis_conclusion` | `supported` 时为基于证据的候选结论；其他状态为“未确认”或“无法确认” |
| `recommendations` | 只给排查建议，不声称已修复 |
| `unconfirmed_items` | 缺失信息、未执行检查、需要人工补充的内容 |
| `confirmed` | 仅 `supported` 时为 `True`；其他一律 `False` |
| `execution_status` | 见 §8.3 |
| `generated_at` | UTC ISO 8601，32 字符格式不作为 P1 强制要求，但必须是带时区的 ISO 8601 |

### 8.3 执行状态

| 状态 | 触发条件 |
|---|---|
| `completed` | 正常 `finish` 且审查为 `supported` |
| `completed_without_evidence` | 正常 `finish`，但审查为 `insufficient` |
| `stopped_tool_failure` | 审查为 `tool_failure`，且失败原因不是等待超时 |
| `stopped_tool_timeout` | 至少一次调用等待超时；报告必须包含“执行结果未知” |
| `stopped_budget_exhausted` | 审查为 `budget_exhausted` |
| `stopped_invalid_llm_output` | 决策结构非法，无法继续 |

注意：`stopped_tool_timeout` 只表示“调用方停止等待”，不表示“handler 已终止”。若同时存在其他成功证据，`evidence_status` 仍按 §7.1 独立判定，但 `execution_status` 保留超时事实。

### 8.4 报告生成约束

- 报告不写入数据库；
- 报告中不包含密钥、`.env` 内容、完整工具入参之外的敏感信息；
- `query_results` 只保留与诊断相关的字段，不保留 OpenAI 原始响应；
- 报告可 JSON 序列化，不包含 dataclass、异常对象或 client。

---

## 9. 测试矩阵

测试文件：`tests/test_readonly_agent.py`。全部使用 `MockLLMGateway` 与现有模拟工具，不读 `.env`、不连数据库、不调外部 API。

| 编号 | 测试场景 | 输入/注入 | 断言 |
|---|---|---|---|
| T-01 | 正常调用 `query_logs` | Mock 决策先 `query_logs`，再 `finish` | 1 条工具记录；证据含 `has_error`；报告字段完整 |
| T-02 | 正常调用 `query_live_data` | Mock 决策指向 `query_live_data` | 证据含 `zero_duration_count`；工具记录成功 |
| T-03 | 正常调用 `query_sync_records` | Mock 决策指向 `query_sync_records` | 证据含 `latest_sync_status`；工具记录成功 |
| T-04 | 模型选择未知工具 | `tool_name="delete_ticket"` | 策略拒绝；`ToolExecutor` 未被调用；无证据；报告未确认 |
| T-05 | 模型传入错误参数类型 | `{"question": 123}` | 策略拒绝；记录 `status="rejected"`；不执行 |
| T-06 | 模型传入超长参数 | `"a" * 2001` | 策略拒绝；不执行；错误信息包含长度限制 |
| T-07 | 工具执行异常 | 注入 handler 抛 `RuntimeError` | 证据 `success=False`；审查 `tool_failure`；报告写明失败 |
| T-08 | 三次调用上限 | Mock 连续请求 4 次 | 仅 3 条执行记录；第 4 次被预算拒绝；审查 `budget_exhausted` |
| T-09 | 证据不足 | Mock 只调用 `query_logs` 后 `finish` | 审查 `insufficient`；`confirmed=False`；结论“未确认” |
| T-10 | 证据冲突 | 注入 `latest_sync_status="success"` + 日志 ERROR + 零时长 | 审查 `conflicting`；`confirmed=False` |
| T-11 | 无需调用工具 | Mock 直接 `finish` | 0 条工具记录；审查 `insufficient`；报告未确认 |
| T-12 | 最终报告字段完整 | 正常流程 | 断言 §8.1 全部字段存在且类型正确 |
| T-13 | 不读取 `.env` | 子进程，不设置 `DEEPSEEK_API_KEY`，导入并跑 Mock 流程 | `'dotenv' not in sys.modules`；流程成功 |
| T-14 | 不导入 `main.py` | 子进程 | `'main' not in sys.modules` |
| T-15 | 不连接数据库 | 子进程，工作目录为 `tmp_path` | `'sqlite3' not in sys.modules`；`tmp_path` 下无 `.db` 文件 |
| T-16 | 不调用外部 API | Mock 流程 | `'openai' not in sys.modules`；无网络调用 |

补充测试（建议但不在最低 16 项内）：

- T-17：策略白名单与 `tools/registry.py` 的三个工具常量一致；
- T-18：被拒绝的调用不计入 3 次预算，但记录拒绝事件；
- T-19：LLM 输出多余字段/缺少字段时安全终止；
- T-20：报告时间为 UTC 且带时区；
- T-21：等待超时（有界慢 handler）记录为 `status="unknown"`、`success=False`、`result_known=False`，报告 `execution_status="stopped_tool_timeout"`；
- T-22：超时后的迟到结果不被回填到 `evidence` / `review` / `report`，且不改变已生成报告；
- T-23：导入 `agent.readonly_agent` 并执行 Mock 流程后，`core` 包级导入未引入 `main`、`llm_service`、`database`、`sqlite3`、`openai`、`dotenv`（与 T-13～T-16 合并断言）。

### 9.1 测试隔离要求

- 只运行 `pytest tests/test_readonly_agent.py`；
- **禁止运行根目录完整测试集**：`test_main.py:1-6` 导入 `main` 会触发 `init_db()`（`main.py:179-180`）并读取 `.env`（`llm_service.py:8-20`）；`test_llm_service_manual.py:1-10` 与 `llm_test.py:46-53` 是模块级真实 API 调用；
- 子进程测试使用 `-I` 或显式干净环境，避免继承当前 shell 的 `DEEPSEEK_API_KEY`；
- 测试目录参考现有隔离模式：`tests/test_agent_graph.py:149-183`、`tests/test_investigation_tools.py:276-311`、`tests/test_runtime_import_isolation.py:25-60`。

---

## 10. 预期风险

| 编号 | 风险 | 证据/原因 | 影响 | 缓解 |
|---|---|---|---|---|
| RP-01 | 不修改 `AgentState` 导致字段重复 | `agent/state.py:236-261` 保持不变 | 只读状态与旧状态可能字段漂移 | 明确定义 `ReadonlyState`，不复用 `AgentState` 字段；后续若合并需单独设计 |
| RP-02 | 线程超时不能终止 handler | `core/executor.py:204-205` 同步调用 | 等待超时后 handler 仍可能运行，结果未知；非 daemon 线程可能拖延进程退出 | P1 只用于快速模拟工具；超时记录为 `unknown`，丢弃 Future，不回填迟到结果；真实工具必须进程隔离或超时下推到 DB/HTTP 层 |
| RP-03 | 现有工具只有模拟数据 | `log_tool.py:34-53`、`database_tool.py:35-54`、`sync_tool.py:31-44` | 报告只能是演示级 | 报告中明确“模拟数据”，不得宣称真实 LCJ 诊断 |
| RP-04 | 复用 `validate_evidence_review` 的状态语义不匹配 | 其状态为 `confirmed/insufficient/conflicting/invalid`（`agent/nodes.py:312-430`） | 可能误用 `confirmed` | 只复用它做结构校验，最终状态由 §7.1 规则决定 |
| RP-05 | 导入 `agent.nodes` 会创建默认节点实例 | `agent/nodes.py:620-623` | 可能有人误以为会执行 | 创建阶段不执行；测试用子进程验证无外部导入 |
| RP-06 | 工具参数 Schema 与注册表参数名可能漂移 | 白名单/schema 在 `tool_policy.py` 新定义 | 参数名不一致会导致全部拒绝 | T-17 断言策略与 `tools/registry.py:25-71` 一致 |
| RP-07 | LLM 输出不稳定 | P1-B 真实模型 | 解析失败、工具选择异常 | 严格 JSON、字段精确校验、失败安全终止；P1-A 只用 Mock |
| RP-08 | 无持久化执行记录 | P1 明确不新增数据库 | 进程重启丢失 | 报告与内存记录明确标注“非持久化” |
| RP-09 | 无 OS/容器隔离 | 现有只读靠白名单 | 新工具误标 `read` 会执行 | 白名单固定为 3 个；新增工具需人工评审并更新策略 |
| RP-10 | 根目录测试有外部副作用 | `test_main.py:1-6`、`test_llm_service_manual.py:1-10`、`llm_test.py:46-53` | 误跑会调 API/写 DB | 只运行指定测试文件；CI 不收集根目录 |
| RP-11 | 本地时间混用 | `core/task_executor.py:47-48`、`core/task_models.py:191-192`、`core/audit.py:86` | 时间排序/跨时区问题 | 新代码统一 `datetime.now(timezone.utc)` |
| RP-12 | LangGraph 递归/条件边行为未运行验证 | `agent/graph.py:16-29` 仅静态阅读 | 可能无限循环 | Python 侧硬上限 3 次 + 图递归上限双重保护 |
| RP-13 | 真实模型名未确认 | `llm_service.py:46` 使用 `deepseek-flash`；新 gateway 不沿用默认 | P1-B 可能调用失败 | 通过 `DEEPSEEK_MODEL` 显式配置，P1-B 前确认 |
| RP-14 | `query_logs()` 返回内部记录引用 | `tools/log_tool.py:92` 返回 `matched`，元素引用模块级 `_MOCK_LOGS` | 若消费方原地修改，会污染后续调用 | P1 只读，不修改工具返回值；需要改写时先复制 |
| RP-15 | 包级导入面大于单模块导入面 | `core/__init__.py:22-81` 在导入任何 `core.*` 时全部执行 | 静态安全不等于运行时安全 | T-13～T-16、T-23 子进程验证；失败时按 §1.5.3 降级为延迟导入或本地校验 |
| RP-16 | 超时测试可能拖慢或阻塞测试进程 | 工作线程不可强制终止 | 测试挂起或退出变慢 | 超时测试使用有界 `sleep`，不使用永久阻塞；断言后等待短时间收敛 |
| RP-17 | 把“等待超时”误写成“执行终止” | 线程语义限制 | 安全报告失真 | 文档与代码注释统一使用“等待超时/结果未知”；禁止 `terminated` 字样 |

### 10.1 未确认事项

- Python / LangGraph / pytest 的实际版本：本轮未运行版本查询，`NOT PROVEN`；
- `deepseek-flash` 是否仍可用：`NOT PROVEN`；
- `.env` 是否存在有效 key：未读取，`NOT PROVEN`；
- `enterprise_agent.db` 是否包含真实数据：未读取，`NOT PROVEN`；
- `agent.nodes` 在当前环境导入是否完全无副作用：源码显示无，但未运行验证，`NOT PROVEN`；
- `core/__init__.py` 包级导入在当前环境是否完全无副作用：静态检查未发现禁止模块，但未运行验证，`NOT PROVEN`；
- 三个只读工具在运行时是否绝对不触碰文件/数据库/网络：静态阅读显示只读模块级模拟数据，但未运行验证，`NOT PROVEN`。

---

## 11. 实施顺序

### 步骤 1：`agent/tool_policy.py`

- 定义白名单、参数 Schema、`ToolCallBudget`、`validate_call()`、`execute_with_timeout()`；
- 明确定义“等待超时 / 执行终止 / 结果未知”，不引入进程执行框架；
- 超时返回 `unknown`，丢弃 Future，不回填迟到结果，预算照常消耗；
- 只依赖标准库与 `core.registry` / `core.executor`；
- 单元测试前先保证不导入 `main`、`llm_service`、`database`。

### 步骤 2：`agent/llm_gateway.py`

- 定义协议与 `MockLLMGateway`；
- `DeepSeekGateway` 只写骨架与延迟初始化逻辑，P1-A 不实例化；
- 模块顶层不导入 `dotenv`、`openai`、`llm_service`。

### 步骤 3：`agent/readonly_agent.py`

- 定义 `ReadonlyState`、`ToolCallRecord`、`ReadonlyEvidence`、`ReadonlyReport`；
- 实现 `decide`、`validate_and_execute`、`review`、`report` 节点；
- 组装 `StateGraph`，加入条件边与递归上限；
- 实现内存 `ReadonlyExecutionStore`；
- 如 §1.5.3 的导入验证失败，`validate_evidence_review` 改为节点内延迟导入；仍失败则停止复用并请求人工批准。

### 步骤 4：`tests/test_readonly_agent.py`

- 先写 T-11（无工具）与 T-01（单工具）最小闭环；
- 再补 T-04～T-10 的拒绝/异常/预算/证据状态；
- 补 T-21、T-22 的等待超时与迟到结果隔离测试；
- 最后补 T-13～T-16、T-23 的导入隔离子进程测试。

### 步骤 5：离线验证

- 在获得编码许可后，只运行：
  ```text
  pytest tests/test_readonly_agent.py -q
  ```
- 不运行根目录测试；
- 不设置 `DEEPSEEK_API_KEY`；
- 不连接 `agent_runtime.db` 或 `enterprise_agent.db`。

### 步骤 6：停止

- P1-A 完成后停止，等待人工验收；
- P1-B 真实 LLM 接入必须单独授权，不与 P1-A 合并实施；
- 不进入 TASK-012-2B / 2C。

---

## 12. 第一阶段验收标准

| 编号 | 验收项 | 对应设计 | 验证方式 |
|---|---|---|---|
| AC-01 | 用户问题可进入只读流程 | `ReadonlyState.issue`、`readonly_agent` 入口 | 直接构造 State 或后续 API 测试 |
| AC-02 | Mock LLM 与真实 LLM 使用同一 Gateway 接口 | `agent/llm_gateway.py` 的 `LLMGateway` 协议 | T-01～T-12 使用 Mock；P1-B 实现同一协议 |
| AC-03 | 只允许三个已审核只读工具 | `tool_policy.ALLOWED_TOOLS` | T-04；T-17 白名单一致性 |
| AC-04 | 工具名、参数类型、长度、范围均校验 | `tool_policy.validate_call()` | T-05、T-06 |
| AC-05 | 每任务最多 3 次工具调用 | `ToolCallBudget` + 图条件边 | T-08 |
| AC-06 | 工具异常不伪装为成功 | `ToolExecutor` 失败结果 + 证据 `success=False` | T-07 |
| AC-07 | 无证据时明确未确认 | §7.1 规则 + 报告 `confirmed=False` | T-09、T-11 |
| AC-08 | 证据冲突可识别 | 冲突规则（同步成功 vs 日志错误 vs 零时长） | T-10 |
| AC-09 | 报告字段完整、可序列化 | §8.1 `ReadonlyReport` | T-12 |
| AC-10 | 测试不读 `.env`、不导入 `main`、不连数据库、不调外部 API | 导入隔离设计 | T-13～T-16、T-23 |
| AC-11 | 不修改旧图、旧 API、旧 `AgentState` | §2.3 | 文件变更审查 |
| AC-12 | 不新增数据库表/迁移/持久化 | §2.4 | 文件变更审查 |
| AC-13 | 不实现 Approval / Grant / ExecutionLedger / 写操作 | §2.4 | 代码审查 |
| AC-14 | 报告不把模拟数据写成真实证据 | §8.2、RP-03 | 报告审查 + 测试断言 |
| AC-15 | 超时只表示“等待超时”，不得声称“执行终止” | §5.4 | 代码注释、报告文案、T-21 |
| AC-16 | 超时后的迟到结果不影响状态/审查/报告 | §5.4.2 | T-22 |
| AC-17 | 导入链静态安全，运行时由子进程测试证明 | §1.5 | T-13～T-16、T-23；未通过则 `NOT PROVEN`，不得放行 |

### 12.1 验收时必须遵守

- 不得把尚未执行的测试写成通过；
- 不得因为“P1 只读”而降低参数校验标准；
- 不得把线程超时描述为硬终止；
- 不得把超时记录为 `success=True`，也不得把“结果未知”写成“已确认失败原因”；
- 不得把 `validate_evidence_review()` 的 `confirmed` 直接当最终结论；
- 不得在导入安全未通过子进程验证时宣称“无副作用”；
- 不得运行根目录可能访问 DeepSeek 或操作 `enterprise_agent.db` 的测试；
- 不得在 P1-A 中调用真实模型。

---

## 13. 最终状态

```text
CODING PERMISSION: NOT GRANTED
DATABASE ACCESS: NOT GRANTED
EXTERNAL API ACCESS: NOT GRANTED
LCJ ACCESS: NOT GRANTED
FINAL STATUS: P1 PLAN SECURITY REVISION ONLY
```

本文件是实施方案，不构成编码许可、不构成真实 API 调用授权、不构成 TASK-012-2B / 2C 的启动许可。所有“已实现”判断均以实际代码为准；本轮未运行任何模块、测试或迁移。
