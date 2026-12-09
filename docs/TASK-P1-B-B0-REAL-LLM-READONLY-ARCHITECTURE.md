# TASK-P1-B-B0：真实 LLM 与真实只读数据源架构设计

- 文档状态：`B0 DESIGN ONLY`
- 设计范围：P1-B 真实 LLM、真实只读数据源、证据验证、环境范围、超时与审计、B1–B4 计划
- 本阶段不修改任何 Python 文件、测试、数据库、迁移或配置
- 本阶段不读取 `.env`、密钥、访问令牌
- 本阶段不调用 DeepSeek / OpenAI / 其他外部 API
- 本阶段不连接 LCJ、不连接数据库
- 本阶段未开始 B1

标记约定：

- `[代码事实]`：来自当前代码的实际实现，附文件与行号。
- `[设计建议]`：本设计提出的方案，尚未实现。
- `[待确认]`：缺少 LCJ 或业务资料，不能自行假设。

---

## 1. 当前架构现状

### 1.1 P1-A 实际执行链

`[代码事实]` P1-A 的实际执行路径是：

```text
用户输入
→ ReadonlyAgent.run()
→ LangGraph: decide → (execute_tool → decide)* → review → report
→ Mock LLM Gateway
→ ToolPolicy
→ ToolExecutor
→ 三个本地 Mock 只读工具
→ ReadonlyEvidence
→ 确定性 Evidence Review
→ ReadonlyReport
```

关键代码：

| 组件 | 位置 | 当前行为 |
|---|---|---|
| `ReadonlyAgent` | `agent/readonly_agent.py:144` | 接收 `LLMGateway`；每个任务创建独立 `ToolPolicy`；编译并执行只读图 |
| `ReadonlyAgent.run` | `agent/readonly_agent.py:173` | 生成 `RO-XXXXXXXX` task_id；保存进程内执行记录；返回深拷贝报告 |
| 图构建 | `agent/readonly_agent.py:233` | `START → decide → execute_tool/review → report → END` |
| `decide_node` | `agent/readonly_agent.py:263` | 检查 step/budget；构造只读工具上下文；调用 `gateway.decide()`；严格校验决策 |
| `execute_tool_node` | `agent/readonly_agent.py:326` | 调用 `ToolPolicy.execute_call()`；拒绝调用不进入 ToolExecutor |
| `review_node` | `agent/readonly_agent.py:388` | Python 确定性规则决定证据状态；LLM 只提供解释 |
| `report_node` | `agent/readonly_agent.py:459` | 生成最终报告和验证范围字段 |
| `_deterministic_status` | `agent/readonly_agent.py:517` | 根据日志 ERROR、直播时长为 0、同步 failed/success 判定状态 |
| `_resolve_execution_status` | `agent/readonly_agent.py:700` | 将证据状态与工具调用结果映射为执行状态 |

### 1.2 Tool Policy 当前边界

`[代码事实]` `agent/tool_policy.py` 当前实现：

- 固定白名单：

```python
ALLOWED_TOOLS = (
    "query_logs",
    "query_live_data",
    "query_sync_records",
)
```

- 每个任务最多 3 次工具调用：`MAX_TOOL_CALLS = 3`。
- 所有工具只接受 `question` 参数。
- 参数校验包括：
  - 工具必须在白名单；
  - 参数必须是字典；
  - 不允许未知参数；
  - `question` 必须是字符串；
  - 不允许 NUL；
  - 去除首尾空白后长度为 1–2000；
  - 拒绝发生在消耗预算和调用执行器之前。
- 执行包装：

```python
future = pool.submit(executor.execute, tool_name, arguments)
result = future.result(timeout=self._timeout_seconds)
```

`[代码事实]` 超时只表示“等待超时”：

- `future.cancel()` 不能保证 handler 终止；
- 迟到结果不会被读取；
- 记录为 `status="unknown"`、`success=False`、`result_known=False`；
- 预算已消耗；
- 不自动重试。

### 1.3 ToolRegistry / ToolExecutor 当前边界

`[代码事实]`

- `core/registry.py:46` 的 `ToolSpec` 只声明：
  - `name`；
  - `description`；
  - `handler`；
  - `risk_level`；
  - `required_args`；
  - `optional_args`。
- `ToolSpec` 没有参数类型、长度、范围、格式 schema。
- `core/registry.py:125` 的 `ToolRegistry` 是显式白名单，不支持按名称动态导入。
- `core/executor.py:108` 的 `ToolExecutor.execute()`：
  - 从 Registry 查工具；
  - 校验必填/未知参数；
  - `read` 级工具直接执行；
  - `write` / `destructive` 需要一次性 Grant；
  - handler 同步调用；
  - 捕获异常并结构化返回；
  - 不具有执行超时；
  - 不接受类型/长度/范围 schema。

### 1.4 三个 Mock 工具

`[代码事实]`

| 工具 | 当前实现 | 数据来源 | 返回字段 |
|---|---|---|---|
| `query_logs` | `tools/log_tool.py:56` | 内置 `_MOCK_LOGS` | `success`、`source`、`summary`、`records`、`error` |
| `query_live_data` | `tools/database_tool.py:57` | 内置 `_MOCK_ROWS` | `success`、`source`、`summary`、`rows`、`row_count`、`error` |
| `query_sync_records` | `tools/sync_tool.py:47` | 内置 `_MOCK_RECORDS` | `success`、`source`、`summary`、`records`、`error` |

三个工具：

- 不读取真实日志文件；
- 不连接真实业务数据库；
- 不执行 SQL；
- 不访问调度系统；
- 不读取 `.env`；
- 不修改业务数据；
- 当前仅接受 `question`。

`tools/registry.py:25` 的 `build_default_registry()` 显式注册三个 read 级工具，测试可注入替换 handler。

### 1.5 现有旧工作流与导入副作用

`[代码事实]`

- `agent/graph.py:32` 的旧工作流是：
  `START → triage → llm_analyze → investigate → evidence_review → END`。
- `agent/nodes.py:126` 的默认规则分析在节点执行时延迟 `import main`。
- `agent/nodes.py:150` 的默认 LLM 分析在节点执行时延迟 `import llm_service`。
- `agent/nodes.py:166` 的默认证据审查器明确抛出 `NotImplementedError`，当前不可用。
- `main.py:6` 顶层导入 `llm_service`；`main.py:179-180` 导入 `database` 并执行 `init_db()`。
- `llm_service.py:5-20` 顶层导入 `dotenv`、`openai`，执行 `load_dotenv()`，读取 `DEEPSEEK_API_KEY`，创建 `OpenAI` client。

`[代码事实]` 因此，P1-A 刻意避免导入 `main.py` / `llm_service.py` / `database.py`：

- `agent/readonly_agent.py` 顶层只导入 `agent.llm_gateway`、`agent.tool_policy`、`core.registry`、`tools.registry` 等；
- `ToolExecutor` 在 `ReadonlyAgent.__init__` 中按需导入；
- `validate_evidence_review` 在 `_validate_with_existing()` 中延迟导入。

`tests/test_readonly_agent.py` 中的隔离子进程测试验证：

- 不导入 `dotenv`；
- 不导入 `main` / `llm_service` / `database`；
- 不导入 `sqlite3`；
- 不导入 `openai`；
- 不读取 API Key 环境变量。

---

## 2. P1-A 可复用组件

| 组件 | 位置 | P1-B 复用方式 |
|---|---|---|
| `LLMGateway` Protocol | `agent/llm_gateway.py:50` | 保持 `decide()` / `explain_review()` 两个方法的协议，不改变编排层依赖 |
| `MockLLMGateway` | `agent/llm_gateway.py:165` | 继续作为默认测试/离线 Gateway；真实 Gateway 必须遵守同一输出契约 |
| `validate_tool_decision` | `agent/llm_gateway.py:58` | 继续作为模型输出的第一道结构校验 |
| `validate_review_explanation` | `agent/llm_gateway.py:103` | 继续校验 LLM 解释结构；不允许额外字段 |
| `ToolPolicy` | `agent/tool_policy.py:130` | 保留白名单、预算、参数校验、等待超时语义；B2 扩展参数 schema 和重复调用控制 |
| `ToolCallBudget` | `agent/tool_policy.py:98` | 保留每任务最多 3 次实际执行 |
| `ToolRegistry` / `ToolExecutor` | `core/registry.py:125`、`core/executor.py:79` | 继续作为最终权限检查点；B2 只扩展 schema 校验，不引入绕过路径 |
| `ReadonlyAgent` 图 | `agent/readonly_agent.py:233` | 继续承载 `decide → execute_tool → review → report` |
| `ReadonlyState` | `agent/readonly_agent.py:75` | 继续作为独立状态；不修改 `AgentState` |
| `ReadonlyEvidence` | `agent/readonly_agent.py:68` | B3 扩展真实来源字段，但保留现有字段兼容 |
| `ReadonlyReport` | `agent/readonly_agent.py:92` | 保留 P1-A-AC 的验证范围字段；B3/B4 增补验证记录 |
| `_deterministic_status` | `agent/readonly_agent.py:517` | B3 替换/扩展为真实证据规则；LLM 仍不能决定状态 |
| `_validate_with_existing` | `agent/readonly_agent.py:622` | 继续复用 `agent.nodes.validate_evidence_review()` 做结构/证据 ID 校验 |
| `InMemoryReadonlyExecutionStore` | `agent/readonly_agent.py:108` | 继续用于测试和单进程演示；B4 持久化另行设计 |
| 隔离测试模式 | `tests/test_readonly_agent.py` | 继续作为真实 Gateway/真实工具测试的模板 |

---

## 3. 当前架构缺口

| 缺口 | 当前事实 | 影响 |
|---|---|---|
| 真实 LLM 未实现 | `DeepSeekGateway` 在 `agent/llm_gateway.py:210` 只保存配置，调用直接抛 `LLMNotAuthorizedError` | 无法进行真实模型决策 |
| 真实 Gateway 缺少配置/密钥注入契约 | 当前没有安全配置入口；`llm_service.py` 在导入时读取 `.env` | 直接复用会破坏导入隔离 |
| 缺少 LLM 错误分类 | 目前 `decide_node` 对所有异常统一转 `invalid_llm_output` | 无法区分超时、限流、鉴权失败、协议错误 |
| 缺少 LLM 审计 | 当前只有 `MockLLMGateway.contexts` 内存记录 | 无法审计真实模型调用 |
| 真实只读工具不存在 | `tools/*` 全部是 Mock | 无法获取真实证据 |
| 工具参数只有 `question` | `ToolSpec` 无类型 schema；`ToolPolicy` 硬编码 `question` | 无法表达时间范围、服务、job、limit 等真实查询条件 |
| 无重复调用防护 | 当前只有 3 次预算和 8 步上限 | 模型可能重复请求相同工具 |
| Evidence 字段不足 | 当前只有 `evidence_id/kind/source/summary/success/collected_at/tool_name/facts` | 缺少环境、事件时间、查询参数、原始引用、可靠性、限制 |
| 无真实环境验证 | `real_environment_verified` 固定 `False` | 无法表达 staging/production 验证状态 |
| `confirmed` 仍存在 | P1-A-AC 保留为 deprecated 兼容字段 | 旧调用方仍可能误读 |
| 无敏感数据脱敏 | Mock 数据无真实敏感内容 | 真实日志/失败原因可能包含敏感信息 |
| 无持久化审计 | `InMemoryReadonlyExecutionStore` 和 `AuditLogger` 都是内存实现 | 进程退出后无法审计 |
| 等待超时不能终止 handler | `ToolPolicy._execute_with_guard` 使用线程 Future | 真实阻塞调用可能继续运行 |

---

## 4. 目标架构

### 4.1 目标架构图

```text
┌──────────────────────┐
│      User Input      │
└──────────┬───────────┘
           │
           v
┌──────────────────────┐
│   ReadonlyAgent      │
│   LangGraph:         │
│   decide → execute   │
│   → review → report  │
└──────────┬───────────┘
           │ decide(context)
           v
┌──────────────────────┐        ┌──────────────────────────┐
│    LLM Gateway       │───────>│  LLM Provider (optional) │
│  Mock / Real         │        │  DeepSeek / compatible   │
└──────────┬───────────┘        └──────────────────────────┘
           │ ToolDecision（纯数据，不是权限）
           v
┌──────────────────────┐
│  Python Tool Policy  │
│  - 白名单            │
│  - 参数 schema       │
│  - 预算              │
│  - 重复调用防护      │
│  - 等待超时语义      │
└──────────┬───────────┘
           │ 只接收通过校验的调用
           v
┌──────────────────────┐
│    ToolExecutor      │
│  最终执行检查点      │
└──────────┬───────────┘
           │
           v
┌──────────────────────┐
│  Read-only Tools     │
│  log / live / sync   │
│  adapters            │
└──────────┬───────────┘
           │
           v
┌──────────────────────┐
│  Real Data Sources   │
│  staging / production│
│  read-only only      │
└──────────┬───────────┘
           │
           v
┌──────────────────────┐
│ Evidence Normalizer  │
│ 统一证据结构         │
└──────────┬───────────┘
           │
           v
┌──────────────────────┐        ┌──────────────────────────┐
│  Evidence Review     │<──────>│  LLM Explanation only    │
│  Python 确定性规则   │        │  不能设置状态/证据/验证  │
└──────────┬───────────┘        └──────────────────────────┘
           │
           v
┌──────────────────────┐        ┌──────────────────────────┐
│    Final Report      │<──────>│ Human Verification /     │
│  scope / evidence /  │        │ Manual Review Record     │
│  manual handling     │        │ 只影响真实验证字段       │
└──────────────────────┘        └──────────────────────────┘
```

### 4.2 必须保持的禁止边

`[设计建议]` 以下路径必须被代码结构阻止，而不是只靠提示词：

```text
LLM Gateway ──×──> ToolExecutor
LLM Gateway ──×──> Read-only Tools
LLM Gateway ──×──> Real Data Sources
LLM Gateway ──×──> ToolRegistry 动态注册
LLM Gateway ──×──> real_environment_verified
LLM Gateway ──×──> confirmed
```

LLM 只能输出：

- `ToolDecision`；
- `ReviewExplanation`。

它不能：

- 执行工具；
- 修改白名单；
- 改变预算；
- 签发审批；
- 设置真实环境验证；
- 设置最终确认状态；
- 读取原始敏感数据。

---

## 5. 真实 LLM 接入设计

### 5.1 现有 `LLMGateway` 接口是否足够

`[代码事实]` 当前协议只有两个方法：

```python
class LLMGateway(Protocol):
    def decide(self, context: Mapping[str, Any]) -> ToolDecision: ...
    def explain_review(self, context: Mapping[str, Any]) -> ReviewExplanation: ...
```

`[设计建议]` 对编排层来说，这个接口足够：

- `decide()` 返回“调用工具/结束”的结构化决策；
- `explain_review()` 返回解释结构；
- 两者都已由 `validate_tool_decision` / `validate_review_explanation` 严格校验。

但真实接入还需要适配器内部具备：

- 配置与密钥注入；
- 超时、重试、限流；
- 错误分类；
- JSON 解析；
- 调用日志；
- provider/model 元数据。

`[设计建议]` 不改变 `LLMGateway` 的两个方法签名，以免破坏 `MockLLMGateway` 与现有图。新增内容放在真实 Gateway 的实现和内部类型中。

### 5.2 Mock 与真实 Gateway 的一致性

`[设计建议]` 两者必须共享同一契约：

1. 输入 `context` 的结构一致；
2. 输出 `ToolDecision` / `ReviewExplanation` 的字段完全一致；
3. 都通过 `validate_tool_decision()` / `validate_review_explanation()`；
4. 非法输出都抛 `LLMProtocolError`；
5. 测试使用同一组契约用例；
6. 编排层不判断“当前是 Mock 还是真实模型”。

建议新增契约测试矩阵：

| 用例 | Mock | Real（FakeTransport） |
|---|---|---|
| 正常 `call_tool` | 通过 | 通过 |
| 正常 `finish` | 通过 | 通过 |
| 未知工具名 | 由 ToolPolicy 拒绝 | 由 ToolPolicy 拒绝 |
| 多余字段 | `LLMProtocolError` | `LLMProtocolError` |
| 缺少字段 | `LLMProtocolError` | `LLMProtocolError` |
| 非 JSON 文本 | `LLMProtocolError` | `LLMProtocolError` |
| `finish` 带参数 | `LLMProtocolError` | `LLMProtocolError` |
| 超时 | 由测试替身模拟 | `LLMTimeoutError` |

### 5.3 是否需要独立 `DeepSeekGateway`

`[代码事实]` 现有 `DeepSeekGateway` 只是占位类，没有真实调用；目前没有其他代码依赖它。

`[设计建议]` 采用 provider-agnostic 方案：

```text
OpenAICompatibleGateway
  ├── provider = "deepseek"     ← 只是配置预设
  ├── provider = "other"        ← 未来可替换
  └── transport = OpenAI SDK / HTTP
```

- 不把 DeepSeek 写死进 `ReadonlyAgent`；
- 不把 `https://api.deepseek.com` 写死进图或 ToolPolicy；
- `DeepSeekGateway` 可以保留为兼容别名或预设工厂；
- 未来更换供应商只替换 Gateway 配置/transport，不改编排层。

建议的配置结构（设计草案）：

```python
class LLMGatewayConfig:
    provider: str
    base_url: str
    model: str
    api_key: SecretValue       # 不进入 repr / State / Report / 日志
    timeout_seconds: float
    max_retries: int
    json_mode: bool
```

`[待确认]` 实际 provider、模型名、JSON mode 支持、限流和计费策略。

### 5.4 API Key 的安全配置入口

`[设计建议]`

- `agent/llm_gateway.py` 不导入 `dotenv`，不在模块导入时调用 `os.getenv()`；
- 由 composition root / 启动入口显式构造 `LLMGatewayConfig`；
- 启动入口可以在进程启动阶段读取环境变量或密钥管理服务；
- API Key 只存在于配置对象和 HTTP client 内部；
- API Key 不进入：
  - `ReadonlyState`；
  - `ReadonlyReport`；
  - `ToolCallRecord`；
  - `AuditEvent`；
  - 异常消息；
  - 日志；
  - LLM prompt。

建议的密钥包装：

```python
class SecretValue:
    def __init__(self, value: str) -> None: ...
    def reveal(self) -> str: ...      # 只在 client 初始化时调用
    def __repr__(self) -> str:        # 返回 "<redacted>"
        ...
```

`[待确认]` 项目最终使用环境变量、Vault、云密钥管理还是其他方式；当前设计只要求“显式注入、模块导入不读取”。

### 5.5 模块导入时不读取 `.env` / 不调用 API

`[设计建议]` 真实 Gateway 必须满足：

1. `import agent.llm_gateway` 不导入 `dotenv`；
2. 不执行 `load_dotenv()`；
3. 不创建 `OpenAI` client；
4. 不发起 DNS/网络请求；
5. 不在导入时校验 API Key；
6. 只有显式构造真实 Gateway 或首次调用时才初始化 transport。

建议在测试中加入子进程断言：

```text
import agent.llm_gateway
assert "dotenv" not in sys.modules
assert "openai" not in sys.modules
```

真实 Gateway 的 `openai` 导入应延迟到 `_ensure_client()` 或 `__init__` 内部，并允许测试注入 `FakeTransport`，完全避开外部 SDK 和网络。

### 5.6 API 超时、网络异常、限流、错误 JSON

`[设计建议]` 定义明确的错误类型：

```text
LLMGatewayError
├── LLMTimeoutError
├── LLMNetworkError
├── LLMRateLimitError
├── LLMAuthError
├── LLMProviderError
└── LLMProtocolError
```

处理原则：

| 情况 | 处理 |
|---|---|
| 连接/读取超时 | 抛 `LLMTimeoutError`；不在 Agent 内盲目重试工具 |
| DNS/连接失败 | 抛 `LLMNetworkError`；可做有限次退避重试（仅模型调用） |
| 429 限流 | 抛 `LLMRateLimitError`；按配置有限退避，不无限重试 |
| 401/403 | 抛 `LLMAuthError`；不重试，立即失败关闭 |
| 5xx | 抛 `LLMProviderError`；有限重试 |
| 返回非 JSON | 抛 `LLMProtocolError`；不猜测、不修补 |
| JSON 字段缺失/多余/类型错误 | `LLMProtocolError`；失败关闭 |
| 模型返回空内容 | `LLMProtocolError`；失败关闭 |

`[设计建议]` 错误分类必须明确“谁抛出、谁捕获、谁映射”，不能只定义异常类型：

| Gateway 异常 | 抛出位置 | 捕获/映射位置 | `termination_reason` | `ExecutionStatus` |
|---|---|---|---|---|
| `LLMTimeoutError` | `agent/llm_gateway.py` | `agent/readonly_agent.py::_make_decide_node` | `llm_timeout` | `stopped_llm_timeout` |
| `LLMRateLimitError` | `agent/llm_gateway.py` | `agent/readonly_agent.py::_make_decide_node` | `llm_rate_limited` | `stopped_llm_rate_limited` |
| `LLMAuthError` | `agent/llm_gateway.py` | `agent/readonly_agent.py::_make_decide_node` | `llm_auth_error` | `stopped_llm_auth_error` |
| `LLMNetworkError` | `agent/llm_gateway.py` | `agent/readonly_agent.py::_make_decide_node` | `llm_network_error` | `stopped_llm_unavailable` |
| `LLMProviderError` | `agent/llm_gateway.py` | `agent/readonly_agent.py::_make_decide_node` | `llm_provider_error` | `stopped_llm_unavailable` |
| `LLMProtocolError` | `agent/llm_gateway.py` 或 `validate_tool_decision()` | `agent/readonly_agent.py::_make_decide_node` | `invalid_llm_output` | `stopped_invalid_llm_output` |
| 未分类 `LLMGatewayError` | `agent/llm_gateway.py` | `agent/readonly_agent.py::_make_decide_node` | `llm_unavailable` | `stopped_llm_unavailable` |

具体职责：

- `agent/llm_gateway.py`：定义异常类型，并在真实调用、JSON 解析、字段校验失败时抛出对应异常；
- `agent/readonly_agent.py::_make_decide_node`：按异常类型捕获并写入 `termination_reason`，不再把所有异常统一写成 `invalid_llm_output`；
- `agent/readonly_agent.py::_resolve_execution_status`：把 `termination_reason` 映射为 `ExecutionStatus`；
- `agent/readonly_agent.py::report_node`：把终止原因写入报告和 `unconfirmed_items`；
- `agent/readonly_agent.py::_safe_explanation`：`explain_review()` 抛 `LLMGatewayError` 时不终止图，保持确定性规则结果，并记录 `llm_explanation_error`；
- 测试：`tests/test_llm_gateway_real.py` 验证 Gateway 抛出的异常类型；`tests/test_readonly_agent_llm_errors.py` 验证 Agent 捕获、状态映射和报告字段。

`[设计建议]` `ExecutionStatus` 需要新增：

```text
stopped_llm_timeout
stopped_llm_rate_limited
stopped_llm_auth_error
stopped_llm_unavailable
stopped_invalid_llm_output
```

`[设计建议]` 模型调用重试不能与工具执行重试混在一起；工具执行永远不因模型重试而自动重放。

### 5.7 限制模型输出格式

`[设计建议]`

1. System prompt 明确要求只返回 JSON；
2. 如 provider 支持，使用 `response_format={"type": "json_object"}`；
3. 使用 `json.loads()` 严格解析；
4. 禁止 Markdown code fence；
5. 使用 `validate_tool_decision()` 做精确字段集合校验；
6. 使用 `validate_review_explanation()` 做精确字段集合校验；
7. 任何多余字段都拒绝，防止模型夹带 `risk_level`、`confirmed`、`real_environment_verified` 等字段；
8. 解析失败时安全结束，不把自然语言猜测写入 State。

### 5.8 防止模型绕过 Tool Policy

`[设计建议]` 保持当前安全链：

```text
模型输出 ToolDecision
→ validate_tool_decision（字段/类型/动作）
→ ToolPolicy.validate_call（白名单/参数/预算/重复调用）
→ ToolExecutor（最终注册表/风险等级/参数检查）
→ handler
```

必须遵守：

- 模型输出只是数据；
- 模型不能直接调用 handler；
- 模型不能修改 `ToolRegistry`；
- 模型不能修改 `ALLOWED_TOOLS`；
- 模型不能修改预算；
- 模型不能提供 `approval_grant`；
- 模型不能提供 `risk_level`；
- 模型不能提供 `sql` / `query` / `statement` 等 SQL 字符串；
- 模型不能指定任意表名/列名，只能使用工具参数 schema 中的白名单字段；
- 模型不能提供 `real_environment_verified`；
- 模型不能提供 `confirmed`。

### 5.9 防止模型反复请求相同工具

`[设计建议]` 三层防护：

1. **Prompt 层**：明确要求不要重复相同工具和相同参数；
2. **Policy 层**：对 `(tool_name, canonical_json(arguments))` 计算指纹；完全重复的调用直接拒绝，错误码 `duplicate_call`；
3. **Graph 层**：增加“无进展”计数；连续两次重复/无新增证据时，安全结束并进入人工复核。

现有硬上限继续保留：

- 每个任务最多 3 次实际工具执行；
- 最多 8 个决策步；
- 超时/失败不自动重试。

`[设计建议]` 重复调用不应被伪装成新证据；报告中记录为 `rejected`，不生成成功 Evidence。

### 5.10 模型调用日志与敏感信息

#### 5.10.1 `LLMCallRecord` 定义

`[设计建议]` `LLMCallRecord` 由 `agent/llm_gateway.py` 定义，采用普通 `TypedDict`，不进入 `ReadonlyState`、`ReadonlyReport` 或 Tool 参数：

```text
call_id              # Gateway 生成
task_id              # 从 context 读取，由 ReadonlyAgent 注入
linking_status       # linked / unlinked
operation            # decide / explain_review
provider
model
started_at
finished_at
latency_ms
status               # success / timeout / rate_limited / auth_error / network_error / provider_error / protocol_error
error_code
request_id
prompt_tokens
completion_tokens
prompt_hash          # 可选，不保存原文
response_hash        # 可选，不保存原文
```

#### 5.10.2 谁生成 `call_id`

`[设计建议]`

- 由 `agent/llm_gateway.py` 的真实 Gateway 在每次调用开始时生成；
- 建议格式：`LLM-<task_id>-<sequence>` 或 `uuid4().hex`；
- 同一任务内单调递增，便于按任务审计；
- `call_id` 不包含 API Key、用户输入或敏感数据。

#### 5.10.3 如何关联 `task_id`

`[设计建议]`

- B1 修改 `agent/readonly_agent.py`，在 `_make_decide_node` 和 `_safe_explanation` 的 `context` 中加入 `task_id`；
- Gateway 从 `context["task_id"]` 读取；
- 如果 Gateway 被单独调用且没有 `task_id`，记录 `task_id=""`、`linking_status="unlinked"`，不伪造关联；
- Agent 路径下必须保证 `task_id` 存在；测试覆盖“有 task_id / 无 task_id”两种情况。

#### 5.10.4 谁负责记录调用状态

`[设计建议]`

- 真实 Gateway 的 `_call()` 包装负责：
  - 生成 `call_id`；
  - 记录 `started_at`；
  - 在 `finally` 中记录 `finished_at`、`latency_ms`、`status`、`error_code`；
  - 成功和失败都写入同一个 sink；
  - 超时、限流、鉴权失败、协议错误也必须留下记录。
- `ReadonlyAgent` 不直接写审计，只负责传递 `task_id` 和注入 Gateway。
- 审计写入失败不能把成功的模型调用伪装成失败，也不能让失败调用变成成功；审计异常单独记录，业务结果保持原状。

#### 5.10.5 如何注入审计记录器

`[设计建议]` 在 `agent/llm_gateway.py` 中定义最小协议：

```python
class LLMCallAuditSink(Protocol):
    def record(self, record: LLMCallRecord) -> None: ...
```

真实 Gateway 构造时注入：

```python
OpenAICompatibleGateway(
    config=config,
    transport=transport,
    audit_sink=audit_sink,
)
```

- `audit_sink` 由 composition root 注入；
- `agent/llm_gateway.py` 不读取 `.env`，不自行创建全局 sink；
- B4 的 `agent/readonly_runtime.py` 负责选择内存、文件或持久化 sink；
- 测试使用内存 sink，不访问外部系统。

#### 5.10.6 内存实现如何完成测试

`[设计建议]` 在 `agent/llm_gateway.py` 提供：

```python
class InMemoryLLMCallAuditSink:
    def __init__(self) -> None:
        self.records: list[LLMCallRecord] = []

    def record(self, record: LLMCallRecord) -> None:
        self.records.append(dict(record))
```

测试断言：

- 成功调用产生一条记录；
- 超时/限流/协议错误也产生记录；
- `task_id` 正确；
- `call_id` 唯一；
- `status` 与异常类型一致；
- 记录中不包含 API Key、Authorization、完整 prompt、完整响应。

#### 5.10.7 允许记录与禁止记录

允许记录：

- `call_id`、`task_id`、`operation`；
- provider、model；
- 开始/结束时间、延迟；
- 状态、错误码；
- 请求 ID；
- token 数；
- prompt/response 的不可逆散列（可选）。

禁止记录：

- API Key、Authorization Header、Cookie；
- 完整 Prompt；
- 完整模型响应；
- 原始敏感日志；
- 数据库连接串；
- 用户个人敏感信息；
- 任何可直接还原敏感内容的字段。

`[设计建议]` 如需调试，只能在受控环境开启“脱敏样本”开关，且不能默认开启。

---

## 6. 真实只读数据源设计

### 6.1 通用原则

`[设计建议]`

- P1-B 仍然只读，不增加写入、修复、自动执行能力；
- 真实数据源必须使用只读凭据；
- 真实 staging 读取前必须启用第 9.9.1 节的最小真实读取审计；
- 每个数据源单独配置，不允许自动从 staging 回退到 production；
- 每次查询必须带有：
  - 环境；
  - 时间范围；
  - 查询参数；
  - 行数/字节上限；
  - 超时；
  - 数据来源版本或配置指纹；
- 查询结果必须区分：
  - 查询成功且有数据；
  - 查询成功但无数据；
  - 查询失败；
  - 等待超时/结果未知；
  - 被策略拒绝。

`[待确认]` LCJ 的实际数据接口、表名、字段名、日志路径、API 地址、认证方式。本文不假设这些内容。

### 6.2 `query_logs`

#### 1. 当前 Mock 实现

`[代码事实]` `tools/log_tool.py`：

- 使用 `_LOG_KEYWORDS = ("跨天", "日历", "直播", "数据", "同步")`；
- 在 `_MOCK_LOGS` 中按关键词匹配；
- 返回 3 条模拟日志；
- 来源固定为 `calendar-service.log（模拟）`；
- 包含 `timestamp`、`level`、`service`、`message`；
- 不读取真实日志文件。

#### 2. 未来真实数据来源

`[待确认]` 需要 LCJ 负责人提供：

- 日志平台/API 或只读日志文件路径；
- 查询协议；
- 认证方式；
- 时间字段与时区；
- 可用服务名；
- 日志保留周期；
- 最大查询范围和限流。

`[设计建议]` 优先接入集中式日志平台/只读 API，而不是让 Agent 直接读生产服务器文件。

#### 3. 当前是否已有可复用数据访问接口

`[代码事实]`

- `database.py` 是本地工单 SQLite，不是 LCJ 日志接口；
- `runtime/` 是内部任务持久化，不是业务日志接口；
- `tools/log_tool.py` 是 Mock；
- 当前没有真实 LCJ 日志访问接口可复用。

#### 4. 查询参数

`[设计建议]` 当前只有 `question`，真实工具需要结构化参数。建议至少支持：

```text
question        # 原始用户问题，保留兼容
time_start      # 必填，ISO 8601
time_end        # 必填，ISO 8601
service         # 可选，服务名
level           # 可选，INFO/WARN/ERROR
keyword         # 可选，关键词
limit           # 必填，最大返回条数
```

`[待确认]` 实际字段名、时区、是否支持全文检索、是否支持游标分页。

#### 5. 查询结果字段

`[设计建议]` 保留当前字段，并增加：

```text
success
source
source_environment
summary
records[]
  timestamp
  level
  service
  message
  trace_id / request_id      # 待确认实际字段
row_count
truncated
error
```

#### 6. 敏感数据

`[设计建议]`

- 日志可能包含用户 ID、手机号、IP、Token、请求参数；
- 默认只向 LLM 提供摘要和归一化事实；
- 原文只保存在受控 `raw_reference` 指向的位置；
- 报告不写原始敏感日志；
- 脱敏规则由安全/业务负责人确认。

#### 7. 查询权限

`[设计建议]`

- 只读日志查询账号；
- 仅允许 LCJ 相关服务；
- 时间范围限制；
- 行数/字节限制；
- 查询审计；
- 禁止删除、修改、导出全量日志。

#### 8. 超时、空结果、异常和数据不完整

`[设计建议]`

| 情况 | 标记 |
|---|---|
| 查询成功，有匹配日志 | `result_status="success"` |
| 查询成功，无匹配日志 | `result_status="empty"`，不等于故障 |
| 查询失败 | `result_status="failed"` |
| 等待超时/结果未知 | `result_status="unknown"`，`success=False` |
| 只返回部分结果 | `truncated=True`，`reliability` 降级 |

#### 9. 防止查询范围过大

`[设计建议]`

- 强制 `time_start` / `time_end`；
- 强制 `limit`；
- 最大时间窗口；
- 最大返回行数/字节；
- 禁止无索引全量扫描；
- 超出范围时返回 `query_scope_too_large`，不静默截断。

#### 10. 区分 Mock 与真实数据

`[设计建议]`

- `source_environment`：`local_mock_only` / `staging_readonly` / `production_readonly`；
- `source` 保留可读来源名；
- `raw_reference` 指向真实查询；
- `confirmation_scope` 在报告中记录；
- Mock 数据不得标记为真实环境。

### 6.3 `query_live_data`

#### 1. 当前 Mock 实现

`[代码事实]` `tools/database_tool.py`：

- 返回 `_MOCK_ROWS` 三条直播统计；
- 来源固定为 `lcj_business.live_stat（模拟）`；
- 字段：`stat_date`、`room_name`、`duration_minutes`、`viewer_count`；
- 不执行 SQL，不连接数据库；
- 返回 `row_count`。

#### 2. 未来真实数据来源

`[待确认]` 需要 LCJ 业务/DBA 提供：

- 可读视图或只读表；
- 字段定义；
- 日期/时区；
- 直播间主键；
- 数据更新频率；
- 索引；
- 只读账号；
- 查询限流。

`[设计建议]` 优先使用只读视图，不直接暴露业务大表。

#### 3. 当前是否已有可复用数据访问接口

`[代码事实]`

- `database.py` 是工单 SQLite，不可复用；
- `tools/database_tool.py` 是 Mock；
- 没有 LCJ 业务数据库访问层。

#### 4. 查询参数

`[设计建议]`

```text
question
stat_date_start
stat_date_end
room_id / room_name        # 待确认实际键
limit
```

#### 5. 查询结果字段

`[设计建议]`

```text
success
source
source_environment
summary
rows[]
  stat_date
  room_id / room_name
  duration_minutes
  viewer_count
  updated_at
row_count
truncated
error
```

#### 6. 敏感数据

`[设计建议]`

- 直播时长、观看人数可能属于业务敏感数据；
- 默认只向 LLM 提供聚合事实；
- 不返回无关用户级数据；
- 报告不包含不必要的原始行。

#### 7. 查询权限与数据库安全约束

`[设计建议]` 真实数据库工具必须同时满足：

1. **固定查询模板**：`tools/real_database_tool.py` 内置固定 SQL 模板，模板 ID 由工具代码选择；
2. **参数化查询**：只允许绑定参数，不允许字符串拼接；
3. **只允许指定视图或表**：通过 allowlist 限定视图/表名；
4. **只读账号**：数据库账号只有 SELECT 权限，禁止 DDL/DML/存储过程写操作；
5. **限制时间窗口、行数和执行时间**：强制日期范围、`limit`、statement timeout；
6. **禁止模型生成任意 SQL**：LLM 不能提供 SQL 文本、表名、列名或 WHERE 片段；
7. **不允许 LLM 直接传入 SQL 字符串**：工具参数只接受结构化字段，如日期、room 键、limit；
8. **禁止 `SELECT *` 全表扫描**：只查询白名单字段；
9. **审计查询参数（脱敏后）**：记录模板 ID、时间范围、行数上限，不记录 SQL 原文中的敏感值；
10. **查询失败/超时关闭连接**：不重试、不猜测结果。

`[设计建议]` 工具参数 schema 应拒绝：

- `sql`；
- `query`；
- `statement`；
- `table` / `column` 任意值；
- 注释、分号、多语句；
- 非白名单视图名。

`[待确认]` 实际视图名、字段名、数据库类型和只读账号配置。

#### 8. 超时、空结果、异常和数据不完整

`[设计建议]`

- 成功但 0 行：`result_status="empty"`；
- 有行但关键字段缺失：`partial=True`，`reliability` 降级；
- 查询失败：`failed`；
- 超时：`unknown`；
- 数据过期：`stale=True`。

#### 9. 防止查询范围过大

`[设计建议]`

- 强制日期范围；
- 强制 `limit`；
- 禁止 `SELECT *` 全表；
- 限制扫描行数/执行时间；
- 大范围查询直接拒绝。

#### 10. 区分 Mock 与真实数据

同 `query_logs`：`source_environment`、`raw_reference`、`confirmation_scope`。

### 6.4 `query_sync_records`

#### 1. 当前 Mock 实现

`[代码事实]` `tools/sync_tool.py`：

- 返回 `_MOCK_RECORDS` 两条同步记录；
- 来源固定为 `data-sync-job（模拟）`；
- 字段：`sync_time`、`job_name`、`status`、`failure_reason`；
- 不访问真实调度系统。

#### 2. 未来真实数据来源

`[待确认]` 需要同步任务负责人提供：

- 调度系统 API 或只读元数据表；
- job 名称；
- 运行状态字段；
- 失败原因字段；
- 重试次数；
- 时间字段与时区；
- 查询权限。

#### 3. 当前是否已有可复用数据访问接口

`[代码事实]` 没有；`tools/sync_tool.py` 是 Mock。

#### 4. 查询参数

`[设计建议]`

```text
question
job_name
time_start
time_end
status
limit
```

#### 5. 查询结果字段

`[设计建议]`

```text
success
source
source_environment
summary
records[]
  job_id
  job_name
  run_id
  scheduled_at
  started_at
  finished_at
  status
  failure_reason
  retry_count
row_count
truncated
error
```

#### 6. 敏感数据

`[设计建议]`

- 失败原因可能包含内部路径、IP、账号、SQL 片段；
- 默认只向 LLM 提供脱敏摘要；
- 原始失败原因保存在受控引用中。

#### 7. 查询权限

`[设计建议]`

- 只读 API/只读账号；
- 仅允许查询指定 job；
- 时间范围和行数限制；
- 审计。

#### 8. 超时、空结果、异常和数据不完整

同前：

- `success` / `empty` / `failed` / `unknown` / `rejected`；
- 超时归入 `unknown`，并记录 `error_code="timeout"`；
- 无记录不等于同步成功；
- 最新记录缺失时不能推断正常；
- 失败原因缺失时标记 `partial`。

#### 9. 防止查询范围过大

`[设计建议]`

- 强制 `time_start`/`time_end`；
- 强制 `job_name` 或 job 白名单；
- `limit`；
- 禁止无界扫描。

#### 10. 区分 Mock 与真实数据

同前。

### 6.5 数据读取顺序

`[设计建议]` 默认顺序遵循任务要求：

1. **真实日志查询**：低耦合、高信号、通常不需要业务库，适合先定位时间窗口和错误；
2. **真实直播数据查询**：确认业务症状，如时长为 0、记录缺失；
3. **真实同步记录查询**：确认跨天汇总任务是否失败，解释数据为何缺失。

理由：

- 日志通常最容易获得且对业务库压力较小；
- 直播数据直接对应用户看到的“数据不显示”；
- 同步记录是因果链证据，但依赖调度系统接口，可能最后接入。

`[待确认]` 如果 LCJ 的实际依赖是“必须先看同步任务才能解释直播数据缺失”，则顺序可调整为日志 → 同步 → 直播；调整必须有实际接口/数据依赖依据，不能凭空假设。

---

## 7. Evidence 数据结构

### 7.1 当前结构

`[代码事实]` `agent/readonly_agent.py:68`：

```python
class ReadonlyEvidence(EvidenceItem):
    tool_name: str
    facts: dict[str, Any]
```

继承 `agent/state.py:77` 的 `EvidenceItem`：

```text
evidence_id
kind
source
summary
success
collected_at
```

### 7.2 建议的真实证据结构

#### 7.2.1 当前类型体系

`[代码事实]` 当前是 TypedDict 体系：

- `agent/state.py:77` 的 `EvidenceItem(TypedDict)`：
  - `evidence_id`、`kind`、`source`、`summary`、`success` 为必填；
  - `collected_at: NotRequired[str]`。
- `agent/readonly_agent.py:68` 的 `ReadonlyEvidence(EvidenceItem)`：
  - 增加必填 `tool_name: str`；
  - 增加必填 `facts: dict[str, Any]`。

#### 7.2.2 不采用的写法

`[设计建议]` 不采用：

```python
class RealReadonlyEvidence(ReadonlyEvidence, total=False):
    ...
```

原因：

- 当前 `EvidenceItem` 已经使用 `NotRequired`，项目类型风格是“必填字段显式声明、可选字段用 `NotRequired`”；
- 在子类上使用 `total=False` 会让“新增字段可选”和“继承字段必填”混在同一个类声明里，阅读和维护成本高；
- B3 需要保持 `ReadonlyEvidence` 作为既有报告/状态的稳定基类，不能让 `total=False` 改变对既有字段的理解。

#### 7.2.3 兼容写法

`[设计建议]` 使用 `NotRequired` 扩展：

```python
ResultStatus = Literal["success", "empty", "failed", "unknown", "rejected"]


class RealReadonlyEvidence(ReadonlyEvidence):
    source_type: NotRequired[str]
    source_name: NotRequired[str]
    source_environment: NotRequired[str]
    event_time: NotRequired[str]
    correlation_id: NotRequired[str]
    query_parameters: NotRequired[dict[str, Any]]
    result_status: NotRequired[ResultStatus]
    error_code: NotRequired[str]
    raw_reference: NotRequired[str]
    normalized_facts: NotRequired[dict[str, Any]]
    reliability: NotRequired[str]
    limitations: NotRequired[list[str]]
    truncated: NotRequired[bool]
    stale: NotRequired[bool]
```

兼容性说明：

- `evidence_id`、`kind`、`source`、`summary`、`success`、`tool_name`、`facts` 仍为必填；
- `collected_at` 继续从 `EvidenceItem` 继承为可选；
- `RealReadonlyEvidence` 是 `ReadonlyEvidence` 的结构子类型，可放入 `list[ReadonlyEvidence]`；
- B3 可把 `ReadonlyState.evidence` 声明为 `list[ReadonlyEvidence | RealReadonlyEvidence]`，但不修改 `agent/state.py` 的 `EvidenceItem`；
- `facts` 保留为 P1-A 兼容字段；`normalized_facts` 是 B3 新规则的规范字段。适配器应在边界处生成两者，但规则计算只使用一个来源，避免双重事实来源；
- 不新增独立 Dataclass，也不改变现有 `EvidenceItem` 的必填字段，避免破坏旧调用方。

#### 7.2.4 字段含义

| 字段 | 含义 | 是否可由 LLM 设置 |
|---|---|---|
| `evidence_id` | 证据编号 | 否，Python 生成 |
| `source_type` | 日志/数据库/同步/人工 | 否 |
| `source_name` | 数据源名称 | 否 |
| `source_environment` | local_mock_only/staging_readonly/production_readonly | 否，adapter 配置 |
| `collected_at` | 采集时间，继承自 `EvidenceItem` | 否 |
| `event_time` | 业务事件时间 | 否，adapter 归一化 |
| `correlation_id` | 任务/请求关联 ID | 否 |
| `query_parameters` | 脱敏查询参数 | 否 |
| `result_status` | success/empty/failed/unknown/rejected | 否 |
| `error_code` | 具体错误码，如 `timeout`、`query_scope_too_large` | 否 |
| `raw_reference` | 原始数据指针/游标/散列，不是原文 | 否 |
| `normalized_facts` | 确定性事实 | 否，Python 提取 |
| `reliability` | high/medium/low | 否，规则计算 |
| `limitations` | 数据限制 | 否 |
| `truncated` | 是否截断 | 否 |
| `stale` | 是否过期 | 否 |

### 7.3 `result_status` 定义

`[设计建议]` `result_status` 固定为五个值，不再增加 `timeout` 状态：

| 值 | 含义 |
|---|---|
| `success` | 查询成功，有有效数据 |
| `empty` | 查询成功，但无匹配记录 |
| `failed` | 查询/接口/数据库失败 |
| `unknown` | 结果未知，不能假设成功 |
| `rejected` | Tool Policy 拒绝，未执行 |

统一规则：

- 超时归入 `unknown`，通过独立 `error_code="timeout"` 记录；
- `empty` 不等于 `failed`；
- `empty` 不等于“故障已确认”；
- `unknown` 不允许自动重试；
- `rejected` 表示没有实际执行，不产生成功 Evidence；
- `timeout` 不是 `result_status` 的取值，只能作为 `error_code`、`timed_out` 或 `limitations` 的内容。

### 7.4 日志、直播数据、同步记录如何关联

`[设计建议]` 使用通用 `correlation` 结构，不假设 LCJ 字段名：

```text
correlation:
  task_id
  date / time_window
  service
  room_key
  job_name
  trace_id / request_id
```

`[待确认]` 实际可用的关联键。没有代码或资料依据时，不得假设具体表名、字段名或业务主键。

### 7.5 数据缺失是否等于故障

`[设计建议]` 不等于。

- 查询成功但无记录：`empty`；
- 可能是数据未生成、查询条件错误、权限不足、时间窗口错误，或数据确实缺失；
- 需要日志/同步记录等其他证据交叉验证；
- 单一 `empty` 只能进入 `insufficient` 或人工复核，不能确认根因。

### 7.6 不同数据源冲突

`[设计建议]`

- 由 Python 确定性规则检测；
- 冲突时 `evidence_status="conflicting"`；
- `evidence_supports_candidate=false`；
- `real_environment_verified=false`；
- 报告中列出冲突证据 ID；
- 转人工复核。

### 7.7 数据过期

`[设计建议]`

- 每条证据记录 `event_time`、`collected_at`；
- 每个数据源配置最大允许延迟；
- 过期证据 `stale=True`，`reliability` 降级；
- 过期证据不能支持 `real_environment_verified=true`；
- 报告中明确数据时间范围。

### 7.8 查询失败与查询成功但无记录

`[设计建议]`

| 情况 | `result_status` | `error_code` | `success` | 说明 |
|---|---|---|---|---|
| 查询成功有数据 | `success` | `None` | true | 有效证据 |
| 查询成功无数据 | `empty` | `None` | true | 不是执行失败，但也不是故障确认 |
| 查询失败 | `failed` | 具体错误码 | false | 无有效证据 |
| 等待超时 | `unknown` | `timeout` | false | 结果未知，handler 可能仍在运行 |
| 策略拒绝 | `rejected` | 策略错误码 | false | 未执行，不产生成功 Evidence |

### 7.9 防止 LLM 把猜测当证据

`[设计建议]`

- Evidence 只能由 adapter / Python 生成；
- LLM 只能读取证据摘要和事实，不能写入新证据；
- LLM 的解释不能改变 `evidence_status`；
- LLM 不能设置 `evidence_supports_candidate`；
- LLM 不能设置 `real_environment_verified`；
- LLM 不能设置 `confirmed`；
- 证据 ID 必须由 Python 校验存在且 `success=True`；
- 任何引用不存在的证据 ID 都降级为人工复核。

### 7.10 何时可以设置 `evidence_supports_candidate=true`

`[设计建议]` 不再默认“所有问题都必须同时满足日志 ERROR、直播时长为 0、同步失败”。B3 先按问题类型选择规则，再由 Python 确定性执行。

通用前置条件：

1. 选中的规则返回 `supported`；
2. 规则要求的 `required_evidence` 全部满足；
3. 关键证据 `result_status="success"`；
4. 无规则的 `conflict_conditions`；
5. 满足 `freshness_requirements`；
6. 不满足 `insufficient_conditions`；
7. 证据 ID 校验通过；
8. LLM 解释不参与该布尔值计算。

`real_environment_verified=true` 不在此条件内；它需要额外的环境验证记录。

### 7.11 按问题类型的 Evidence Review 规则

`[设计建议]` 规则由 `agent/readonly_evidence.py` 中的 Python 规则表定义，LLM 只解释，不选择规则、不改变规则结果。

#### 7.11.1 规则结构

```python
class EvidenceRule(TypedDict):
    rule_id: str
    rule_version: str
    required_evidence: tuple[str, ...]      # 例如 ("logs", "live_data", "sync")
    optional_evidence: tuple[str, ...]
    conflict_conditions: tuple[str, ...]    # 规则代码标识
    freshness_requirements: dict[str, str]
    insufficient_conditions: tuple[str, ...]
```

#### 7.11.2 规则选择

`[设计建议]`

- 选择依据：问题类型、分析目标、可用工具、证据种类；
- 选择由 Python 确定性函数完成；
- LLM 不能指定 `rule_id`；
- 未匹配到规则时，默认进入 `insufficient`，不生成候选根因；
- 规则版本写入 review/report，便于审计：
  - `rule_id`
  - `rule_version`

#### 7.11.3 示例规则

以下只是设计示例，不是 LCJ 最终业务规则；实际规则需业务负责人确认。

| `rule_id` | 适用问题 | `required_evidence` | `optional_evidence` | 典型冲突 | 典型不足 |
|---|---|---|---|---|---|
| `R-LIVE-MISSING-CROSS-DAY` | 跨天直播数据缺失 | logs、live_data、sync | 无 | sync success 但 logs ERROR 且 live 为 0/缺失 | 任一项 failed/unknown/rejected；sync 无记录 |
| `R-LIVE-ZERO-DURATION` | 直播时长为 0 | logs、live_data | sync | sync success，但 logs ERROR 且 live 时长为 0 | 缺少 logs 或 live；数据过期 |
| `R-SYNC-FAILURE` | 同步任务失败 | sync、logs | live_data | sync success 与 logs ERROR 同时存在 | sync 记录缺失或无法读取 |
| `R-LOG-ERROR-ONLY` | 仅日志异常 | logs | live_data、sync | 其他证据明确否定日志结论 | 只有单一日志，无法交叉验证 |

#### 7.11.4 规则执行约束

- `required_evidence` 中的每一类证据都必须有 `result_status="success"` 的记录；
- `empty` 不能替代 `required_evidence`，除非规则显式允许；
- `failed` / `unknown` / `rejected` 不能作为支持证据；
- 冲突条件命中时，状态必须为 `conflicting`；
- 不满足新鲜度时，状态必须为 `insufficient` 或降级；
- 规则只能由 Python 执行；
- LLM 的 `candidate_root_cause` 只能作为解释文本，不能改变 `evidence_supports_candidate`。

---

## 8. 真实环境验证规则

### 8.1 环境范围

`[设计建议]` 报告必须同时保留四个字段：

| 字段 | 含义 | 写入者 |
|---|---|---|
| `confirmation_scope` | 本次报告声明的分析范围 | Python 报告层 |
| `source_environment` | 每条证据的实际来源环境 | adapter 配置 |
| `real_environment_verified` | 声明的 scope 是否有匹配的验证记录 | Python `EnvironmentVerifier` |
| `verification_record_id` | 验证记录 ID；没有则为空 | 验证记录提供方 |

环境范围：

| `confirmation_scope` | 数据来源 | `real_environment_verified` | 语义 |
|---|---|---|---|
| `local_mock_only` | 本地 Mock | 永远 `false` | 仅本地模拟 |
| `staging_readonly` | 测试环境只读真实数据 | 只有匹配的 staging 验证记录时才可为 `true` | 只证明 staging，不证明 production |
| `production_readonly` | 生产环境只读真实数据 | 只有匹配的 production 验证记录且单独授权时才可为 `true` | 只证明 production |
| `mixed` | 多环境证据混合 | 默认 `false`；只有验证记录明确覆盖全部环境时才可为 `true` | 默认不能声称任何单一环境已验证 |

关键约束：

- staging 验证记录只证明 staging 环境验证，**不证明 production 环境验证**；
- `verification_record.scope` 必须与 `confirmation_scope` 完全匹配，否则 `real_environment_verified=false`；
- 证据的 `source_environment` 必须与 `confirmation_scope` 一致，否则不得设置 `real_environment_verified=true`；
- `verification_record_id` 为空时，`real_environment_verified` 必须为 `false`；
- LLM 不能写上述任何字段。

`[待确认]` 项目实际环境名称、网络隔离、授权人和验证流程。

### 8.2 从 Mock 进入测试环境

`[设计建议]` 必须同时满足：

- 显式配置 staging 环境；
- 使用独立 staging 只读凭据；
- 真实工具 registry 与 Mock registry 分离；
- 不允许 staging 自动回退 production；
- 第 9.9.1 节的最小真实读取审计已启用；
- 通过 staging 只读集成测试；
- 记录配置指纹和环境来源。

### 8.3 读取生产环境

`[设计建议]` 必须单独授权：

- 业务负责人批准；
- 运维/安全批准；
- 只读账号；
- 时间窗口和查询范围限制；
- 审计；
- 禁止写入、修复、导出全量数据；
- 明确的数据保留和脱敏规则。

### 8.4 谁负责授权

`[设计建议]`

- 真实 LLM API Key：系统负责人/安全；
- staging 读取：系统负责人 + 安全；
- production 读取：业务负责人 + 运维 + 安全；
- `real_environment_verified`：授权的人工验证者或独立验证服务；
- LLM 不能授权，Agent 不能自行授权，普通用户不能单方面授权生产访问。

### 8.5 防止测试环境证据被误认为生产证据

`[设计建议]`

- `source_environment` 由 adapter 配置写入，不由 LLM 写入；
- 每个工具实例绑定一个环境；
- report 的 `confirmation_scope` 取自实际证据环境；
- 混合环境证据时，取最低范围或标记 `mixed`，默认 `real_environment_verified=false`；
- `staging_readonly` 的验证记录不得用于 `production_readonly` 报告；
- `production_readonly` 的验证记录不得由 staging 数据推导；
- 环境与配置指纹写入审计；
- 环境不匹配时拒绝生成“真实验证”结论。

### 8.6 确保 `real_environment_verified` 不受 LLM 控制

`[设计建议]`

- 该字段只由 Python `EnvironmentVerifier` 设置；
- 输入是证据元数据 + 验证记录，不是 LLM 文本；
- LLM 输出中不允许出现该字段；
- `validate_tool_decision` / `validate_review_explanation` 拒绝额外字段；
- report 层不能从 LLM 解释中读取该字段；
- 测试必须证明：即使 Mock LLM 在解释中声称“已生产验证”，报告仍为 `false`。

### 8.7 保留来源与验证记录

`[设计建议]`

建议新增验证记录：

```text
verification_id
scope
environment
verified_by
verified_at
method
evidence_ids
configuration_fingerprint
limitations
```

报告必须同时保留：

```text
confirmation_scope
source_environment        # 每条证据上的实际来源环境
real_environment_verified
verification_record_id
```

报告可增加：

```text
verification_scope         # 验证记录覆盖的范围
verified_by
verified_at
```

`[待确认]` 验证记录由人工填写、独立服务生成，还是接入现有审批系统。

---

## 9. 超时与异常处理

### 9.1 模型调用超时

`[设计建议]`

- Gateway 配置连接/读取超时；
- 超时抛 `LLMTimeoutError`；
- 不产生工具调用；
- 不消耗工具预算；
- 报告进入 `stopped_llm_timeout` 或人工复核；
- 不允许把模型超时解释为“工具未发现问题”。

### 9.2 工具调用超时

`[代码事实]` 当前 `ToolPolicy._execute_with_guard()`：

```python
future = pool.submit(executor.execute, tool_name, arguments)
result = future.result(timeout=self._timeout_seconds)
```

`[代码事实]` 超时后：

- `future.cancel()` 只尝试取消；
- 线程中的 handler 可能仍在运行；
- 不读取迟到结果；
- 记录 `status="unknown"`；
- 预算已消耗；
- 不自动重试。

`[设计建议]` 真实工具必须再加一层 adapter 级超时：

- HTTP connect/read timeout；
- 数据库 statement timeout；
- 查询取消/游标关闭；
- 最大执行时间。

但必须承认：

```text
adapter timeout 也可能无法强制终止底层 handler；
因此结果仍可能是 unknown。
```

### 9.3 工具执行结果未知

`[设计建议]`

- 记录 `result_status="unknown"`；
- 记录 `error_code="timeout"`；
- `success=False`；
- `result_known=False`；
- `reliability="low"`；
- `limitations` 写入“等待超时，handler 可能仍在运行”；
- 不补填结果；
- 不自动重试；
- 不允许后续后台线程修改 State 或 Report；
- 报告中进入 `stopped_tool_timeout` / 人工复核。

### 9.4 重复查询

`[设计建议]`

- 指纹：`(tool_name, canonical_json(arguments))`；
- 完全重复：`duplicate_call` 拒绝；
- 连续无进展：安全结束；
- 预算和 max_steps 继续作为硬上限；
- 不把重复查询计为新的成功证据。

### 9.5 最大调用次数

`[代码事实]` 当前 `MAX_TOOL_CALLS = 3`，每个任务独立预算。

`[设计建议]` P1-B 保持 3 次，不因真实数据源而放宽；如果未来需要增加，必须单独安全评估。

### 9.6 证据不足

`[设计建议]`

- `evidence_status="insufficient"`；
- `evidence_supports_candidate=false`；
- `real_environment_verified=false`；
- `manual_handling_allowed=true`；
- 报告写“证据不足，无法确认故障原因”；
- 不生成候选根因。

### 9.7 证据冲突

`[设计建议]`

- `evidence_status="conflicting"`；
- 列出冲突证据；
- 不确认根因；
- 不设置真实验证；
- 转人工复核。

### 9.8 敏感信息脱敏

`[设计建议]`

- 日志、失败原因、查询参数按 allowlist 输出；
- 对 token、Cookie、Authorization、手机号、邮箱、IP、连接串等进行脱敏；
- LLM 只接收摘要和归一化事实；
- `raw_reference` 只保存指针，不保存原文；
- 报告和审计不写密钥。

### 9.9 审计日志

`[设计建议]` 审计分为两个阶段，不能等到 B4 才第一次建立真实读取审计。

#### 9.9.1 B2 之前必须具备的最小真实读取审计

在接入任何真实 staging 数据之前，必须具备最小可追踪审计：

| 字段 | 说明 |
|---|---|
| `task_id` | 任务 ID |
| `actor` / `run_subject` | 调用者或运行主体 |
| `environment` | `staging_readonly` / `production_readonly` |
| `tool_name` | 只读工具名 |
| `redacted_query_scope` | 脱敏后的查询范围（时间、服务、job、limit；不含原始敏感值） |
| `started_at` | 开始时间 |
| `finished_at` | 结束时间 |
| `result_status` | success/empty/failed/unknown/rejected |
| `error_code` | 具体错误码，如 `timeout`、`query_scope_too_large` |

实现建议：

- 新增 `core/readonly_audit.py`；
- 定义 `QueryAuditRecord`、`QueryAuditSink`、`InMemoryQueryAuditSink`、`AppendOnlyJsonlQueryAuditSink`；
- `agent/tool_policy.py` 在每次工具调用结束（包括失败、超时、拒绝）时写入 sink；
- `agent/readonly_agent.py` 在 `run()` 中把 `task_id`、`environment`、`run_subject` 注入 `ToolPolicy`；
- 真实 staging/production 环境禁止使用 `NoopQueryAuditSink`；缺失 sink 时启动失败；
- 审计 sink 写入失败时，不得继续把该查询结果作为支持证据；查询前失败则拒绝执行，查询后失败则标记 `unknown` 并转人工复核；
- 测试使用 `InMemoryQueryAuditSink`，不访问文件系统或外部系统。

#### 9.9.2 B4 完善的审计能力

- 复用 `core/audit.py` 的不可变事件思路；
- 扩展事件类型：
  - `llm_call_started`
  - `llm_call_succeeded`
  - `llm_call_failed`
  - `llm_protocol_error`
  - `query_audit_recorded`
  - `evidence_collected`
  - `evidence_reviewed`
  - `environment_verification_recorded`
- B4 完善持久化、保留期限、查询能力和访问权限；
- 只记录 ID、状态、错误摘要，不记录完整 prompt/响应/参数；
- 审计写入失败不能绕过权限检查；真实查询审计失败按第 9.9.1 节处理（拒绝执行或标记 unknown）。

### 9.10 人工复核入口

`[设计建议]`

报告至少保留：

- `manual_handling_allowed`；
- `unconfirmed_items`；
- `diagnosis_evidence_refs`；
- `evidence`；
- `confirmation_scope`；
- `real_environment_verified`；
- 失败/超时/拒绝记录。

人工复核只能基于证据进行，不允许 Agent 自动修复或写入。

---

## 10. 权限和审计设计

### 10.1 权限原则

`[设计建议]`

```text
LLM 只提议
→ Python Tool Policy 校验
→ ToolExecutor 最终执行检查
→ 只读工具
→ 只读数据源
```

- P1-B 不增加任何 write / destructive 能力；
- 真实只读凭据与 Mock 分离；
- 生产只读凭据与 staging 分离；
- 模型不能提供或修改授权；
- 工具注册表保持显式白名单；
- 任何真实数据读取必须经过 `ToolExecutor`。

### 10.2 审计原则

`[设计建议]`

- 记录“谁在什么环境、用什么工具、查询了什么范围、结果状态如何”；
- 不记录原始敏感数据；
- 调用日志、工具日志、证据审查、报告生成分别有事件；
- B2 接入任何真实 staging 数据之前，必须先具备第 9.9.1 节的最小真实读取审计；
- 真实环境不允许静默跳过审计；
- 审计失败不能绕过权限检查；
- 审计记录不可由 LLM 修改。

### 10.3 与现有审批体系的关系

`[代码事实]`

- `core/executor.py` 对 `write` / `destructive` 工具要求一次性 Grant；
- `core/approval.py` 负责审批请求和授权；
- P1-A 只读工具不需要 Grant。

`[设计建议]`

- P1-B 只读阶段继续不需要写审批；
- 不能用“只读”作为跳过 ToolPolicy/ToolExecutor 的理由；
- 如果未来增加写操作，必须复用现有 ApprovalManager，不得新建绕过路径。

---

## 11. B1–B4 实施计划

### B1：真实 LLM Gateway

| 项目 | 内容 |
|---|---|
| 目标 | 实现 provider-agnostic 真实 LLM Gateway；保持 Mock/真实一致；严格 JSON；错误分类与 Agent 终止状态映射；`LLMCallRecord` 审计落地；无导入副作用 |
| 预计修改文件 | `agent/llm_gateway.py`、`agent/readonly_agent.py` |
| 新增文件 | `tests/test_llm_gateway_real.py`、`tests/test_readonly_agent_llm_errors.py` |
| 是否涉及配置 | 是；通过显式 `LLMGatewayConfig` 和 `LLMCallAuditSink` 注入；模块导入不读 `.env` |
| 是否涉及外部 API | 是；仅在显式配置和真实调用时；测试使用 FakeTransport |
| 是否涉及数据库 | 否 |
| 是否涉及 LCJ | 否 |
| 是否需要单独授权 | 是；真实 API Key、provider、模型、网络访问单独授权 |
| 测试范围 | 契约测试、FakeTransport、超时/限流/鉴权/网络/协议异常、Agent 状态映射、`LLMCallRecord`、task_id 关联、导入隔离、密钥不泄漏 |
| 验收标准 | Mock/真实同契约；第 5.6 节异常映射表可实现；非法输出失败关闭；模型不能绕过 ToolPolicy；导入不读取 `.env`/不创建 client；`LLMCallRecord` 无密钥、无完整 prompt/响应 |
| 回滚方案 | 默认仍用 `MockLLMGateway`；真实 Gateway 通过显式工厂启用；失败可切回 Mock；回滚 `agent/llm_gateway.py` 和 `agent/readonly_agent.py` 的 B1 改动 |

### B2：真实只读工具与最小真实读取审计

| 项目 | 内容 |
|---|---|
| 目标 | 接入真实日志、直播数据、同步记录只读查询；参数 schema；环境标记；超时和范围限制；在首次真实 staging 读取前建立最小审计 |
| 预计修改文件 | `core/registry.py`、`core/executor.py`、`agent/tool_policy.py`、`tools/registry.py`、`agent/readonly_agent.py` |
| 新增文件 | `core/tool_schema.py`、`core/readonly_audit.py`、`tools/real_log_tool.py`、`tools/real_database_tool.py`、`tools/real_sync_tool.py`、`tests/test_real_readonly_tools.py`、`tests/test_readonly_audit.py` |
| 是否涉及配置 | 是；只读 endpoint/凭据/环境/审计 sink 由 composition root 注入 |
| 是否涉及外部 API | 是；日志平台、调度系统 API（待确认） |
| 是否涉及数据库 | 是；LCJ 业务数据库只读查询；不执行迁移、不写入；固定模板、参数化查询 |
| 是否涉及 LCJ | 是；真实只读环境，需单独授权 |
| 是否需要单独授权 | 是；staging/production 分别授权 |
| 测试范围 | Fake client；参数 schema；固定模板/参数化查询/拒绝任意 SQL；超时；空结果；失败；行数/时间限制；环境标记；最小审计字段；缺失审计 sink 时 fail closed；敏感字段脱敏 |
| 验收标准 | 只读；无写入；查询范围受限；结果统一为 success/empty/failed/unknown/rejected；unknown 带 `error_code=timeout`；source_environment 正确；staging 读取前审计已写入；不泄漏凭据 |
| 回滚方案 | 默认仍用 `build_default_registry()` 的 Mock；真实 registry 通过显式工厂启用；关闭 staging feature flag；回滚新增适配器、审计模块与 registry 选择 |

### B3：真实 Evidence Review

| 项目 | 内容 |
|---|---|
| 目标 | 扩展 Evidence 类型；按问题类型规则集；真实环境/时间/可靠性/限制；`real_environment_verified` 独立验证 |
| 预计修改文件 | `agent/readonly_agent.py` |
| 新增文件 | `agent/readonly_evidence.py`、`tests/test_readonly_evidence.py` |
| 是否涉及配置 | 是；规则表、环境范围、过期阈值、验证记录配置 |
| 是否涉及外部 API | 否（直接） |
| 是否涉及数据库 | 否（直接） |
| 是否涉及 LCJ | 否（直接；使用 B2 结果） |
| 是否需要单独授权 | 是；证据规则和报告语义变更需单独授权 |
| 测试范围 | `RealReadonlyEvidence` 的 `NotRequired` 类型；规则选择；每套规则的 required/optional/conflict/freshness/insufficient；supported/insufficient/conflicting/tool_failure/timeout/stale/empty；staging 验证不等于 production 验证；LLM 不能设置字段；`confirmed` 兼容 |
| 验收标准 | `evidence_supports_candidate` 只由匹配规则的 Python 结果设置；`real_environment_verified` 只由匹配 scope 的验证记录设置；`verification_record_id` 为空时必为 false；`confirmed` 仍为 deprecated；报告证据可追溯 |
| 回滚方案 | P1-A 规则保留在 feature flag 后；失败切回 `local_mock_only` 规则；回滚 `agent/readonly_agent.py` 和 `agent/readonly_evidence.py` |

### B4：运行时组装、端到端集成和验收

| 项目 | 内容 |
|---|---|
| 目标 | 新增独立运行时组装入口；真实 LLM + 真实只读工具 + 真实 Evidence Review 的 staging 端到端；完善审计持久化与报告验收 |
| 预计修改文件 | `agent/readonly_agent.py`、`tools/registry.py`、`agent/llm_gateway.py`、`core/readonly_audit.py` |
| 新增文件 | `agent/readonly_runtime.py`、`tests/test_readonly_runtime.py`、`tests/test_p1b_integration.py` |
| 是否涉及配置 | 是；staging/production 配置分离；feature flag；审计 sink 选择 |
| 是否涉及外部 API | 是；staging LLM/日志/调度 API；production 需另行授权 |
| 是否涉及数据库 | 是；staging 只读业务库；不迁移、不写入 |
| 是否涉及 LCJ | 是；staging 只读；production 需另行单独授权 |
| 是否需要单独授权 | 是；staging 集成和 production 读取分别授权 |
| 测试范围 | 运行时组装；Gateway/Registry/环境/审计/Agent 注入；不导入 `main`/`llm_service`/`database`；端到端 staging；超时/限流/非法 JSON；空结果/冲突/不足；无写入；无密钥泄漏；审计持久化 |
| 验收标准 | 真实 staging 只读链路可运行；证据可追溯；`real_environment_verified` 仅在有匹配 scope 验证记录时为 true；staging 验证不被写成 production 验证；报告明确人工处理；无生产写入 |
| 回滚方案 | 切回 Mock Gateway + Mock Registry；关闭 staging feature flag；回滚组合层修改；保留审计文件供排查 |

### 11.5 B4 运行时组装入口

`[设计建议]` 新增 `agent/readonly_runtime.py`，作为独立 composition root：

```text
build_readonly_runtime(config) -> ReadonlyRuntime
  ├── LLMGateway（Mock 或真实）
  ├── ToolRegistry（Mock 或真实只读）
  ├── EnvironmentConfig（local_mock_only / staging_readonly / production_readonly）
  ├── Audit Recorder（LLMCallAuditSink + QueryAuditSink）
  └── ReadonlyAgent
```

职责：

- 读取运行时配置并构造依赖；
- 校验环境与审计 sink 匹配；
- 真实 staging/production 缺失审计 sink 时启动失败；
- 不读取 `.env`；配置由外层显式注入；
- 不修改 `main.py`、`llm_service.py`、`database.py`；
- 测试可构造纯内存 runtime，不访问外部服务。

`[设计建议]` `agent/readonly_runtime.py` 只负责组装，不承载业务规则；证据规则仍在 `agent/readonly_evidence.py`，工具权限仍在 `ToolPolicy`/`ToolExecutor`。

---

## 12. 文件修改清单

### 12.1 本阶段新增

| 文件 | 状态 |
|---|---|
| `docs/TASK-P1-B-B0-REAL-LLM-READONLY-ARCHITECTURE.md` | 本阶段新增，唯一新增文件 |

### 12.2 后续阶段建议

| 阶段 | 现有文件（修改） | 新增文件（建议） |
|---|---|---|
| B1 | `agent/llm_gateway.py`、`agent/readonly_agent.py` | `tests/test_llm_gateway_real.py`、`tests/test_readonly_agent_llm_errors.py` |
| B2 | `core/registry.py`、`core/executor.py`、`agent/tool_policy.py`、`tools/registry.py`、`agent/readonly_agent.py` | `core/tool_schema.py`、`core/readonly_audit.py`、`tools/real_log_tool.py`、`tools/real_database_tool.py`、`tools/real_sync_tool.py`、`tests/test_real_readonly_tools.py`、`tests/test_readonly_audit.py` |
| B3 | `agent/readonly_agent.py` | `agent/readonly_evidence.py`、`tests/test_readonly_evidence.py` |
| B4 | `agent/readonly_agent.py`、`tools/registry.py`、`agent/llm_gateway.py`、`core/readonly_audit.py` | `agent/readonly_runtime.py`、`tests/test_readonly_runtime.py`、`tests/test_p1b_integration.py` |

说明：

- 以上新增文件均为设计建议，当前不存在；
- B1 修改 `agent/readonly_agent.py` 是必要的：异常捕获/状态映射和 `task_id` 注入发生在该文件；
- B2 修改 `agent/readonly_agent.py` 是必要的：`run()` 需要向 `ToolPolicy` 注入 `task_id`、环境和审计 sink；
- B2 修改 `core/executor.py` 属于安全边界变更，必须单独授权并跑现有工具/审批测试；
- B3 若现有 `tests/test_readonly_agent.py` 断言旧行为，需要单独授权更新测试，不能在本计划中默认修改；
- B4 新增 `agent/readonly_runtime.py` 作为独立组装入口；不因此默认修改 `main.py`、`llm_service.py`、`database.py`；
- P1-B 不修改 `agent/state.py`、`agent/nodes.py`、`main.py`、`llm_service.py`、`database.py`，除非后续单独授权并说明原因。

---

## 13. 待确认问题

| 编号 | 问题 | 需要谁提供 | 影响 |
|---|---|---|---|
| Q-01 | LCJ 日志平台/API/文件路径、认证、字段、时区、保留周期 | LCJ 负责人/运维 | `query_logs` 真实接入 |
| Q-02 | LCJ 业务数据库只读视图/表、字段、索引、账号、限流 | LCJ 业务/DBA | `query_live_data` 真实接入 |
| Q-03 | 同步任务 API/元数据表、job 名称、状态字段、失败原因 | 数据同步负责人 | `query_sync_records` 真实接入 |
| Q-04 | 日志、直播、同步之间的业务关联键 | LCJ 业务/数据负责人 | 跨源证据关联 |
| Q-05 | staging/production 环境定义、网络隔离、授权人 | 运维/安全 | 环境范围与授权 |
| Q-06 | `real_environment_verified` 的定义、验证者和记录格式 | 业务/运维/安全 | 真实验证语义 |
| Q-07 | 敏感数据分类与脱敏规则 | 安全/业务 | 日志和报告脱敏 |
| Q-08 | API Key/数据库凭据的最终管理方式 | 安全/运维 | 配置注入 |
| Q-09 | 真实 LLM provider、模型、JSON mode、限流、成本 | 系统负责人 | B1 接入 |
| Q-10 | 审计日志保留期限、存储位置、访问权限 | 安全/运维 | 审计设计 |
| Q-11 | 人工复核入口和工单流程 | 业务/产品 | `manual_handling_allowed` 落地 |
| Q-12 | 数据新鲜度阈值和最大查询时间窗口 | LCJ 业务/运维 | 证据可靠性 |
| Q-13 | 单次查询最大行数/字节/执行时间 | LCJ/DBA/运维 | 防止范围过大 |
| Q-14 | `confirmed` 的废弃时间表和兼容调用方 | 架构/调用方 | 报告兼容性 |
| Q-15 | 是否已有 LCJ 只读 API 可直接复用 | LCJ 负责人 | 是否新建适配器 |
| Q-16 | 生产环境是否允许 Agent 读取，以及读取窗口 | 业务/安全 | production_readonly |
| Q-17 | 按问题类型的 Evidence Review 规则由谁定义、谁批准 | LCJ 业务/产品/架构 | 规则集与验收 |
| Q-18 | B2 最小审计的落盘位置、权限和轮转方式 | 安全/运维 | 真实 staging 读取前置条件 |
| Q-19 | `actor` / `run_subject` 的实际身份来源 | 安全/平台 | 审计责任归属 |
| Q-20 | 固定 SQL 模板、白名单视图和字段清单 | LCJ 业务/DBA | `tools/real_database_tool.py` |
| Q-21 | `verification_record_id` 的签发系统和格式 | 业务/运维/安全 | 环境验证语义 |

---

## 14. 风险清单

| 风险 | 影响 | 缓解 |
|---|---|---|
| Prompt Injection | 模型诱导越权工具调用 | 严格白名单、ToolPolicy、ToolExecutor、工具输出视为不可信数据 |
| 模型幻觉 | 伪造根因或证据 | Python 确定性规则、证据 ID 校验、LLM 只解释 |
| 真实数据读取范围过大 | 生产库压力/数据泄露 | 时间窗口、行数/字节限制、只读视图、查询审计 |
| 凭据泄漏 | API Key/数据库密码泄露 | 显式注入、SecretValue、日志脱敏、不进入 State/Report |
| 超时后 handler 继续运行 | 迟到结果或资源占用 | adapter 超时、unknown 语义、不读取迟到结果、不自动重试 |
| 重复查询 | 浪费预算、模型死循环 | 指纹去重、无进展计数、3 次预算、8 步上限 |
| 环境误标 | staging 证据被当成 production | adapter 配置环境、source_environment、验证记录、报告 scope |
| 数据过期 | 基于旧数据确认根因 | event_time/collected_at/freshness、reliability 降级 |
| 跨源关联错误 | 错误拼接证据 | correlation 键待确认、冲突检测、人工复核 |
| `confirmed` 误用 | 旧调用方误读 | deprecated、新字段、报告文本、迁移计划 |
| 审计延迟到 B4 | 真实 staging 读取无法追溯 | B2 先建立最小审计，B4 再完善持久化 |
| staging 验证被当成 production | 误报生产已验证 | verification scope 必须匹配；staging 记录不得用于 production |
| 模型生成任意 SQL | 越权读取/数据泄露 | 固定模板、参数化、视图白名单、只读账号、拒绝 SQL 字符串 |
| 规则过度泛化 | 不同问题被错误确认 | 按问题类型规则集；规则版本；未匹配默认 insufficient |
| provider 锁定 | 更换模型成本高 | provider-agnostic Gateway + 配置预设 |
| 现有测试破坏 | 回归风险 | feature flag、默认 Mock、分阶段测试、单独授权 |
| 生产读取影响业务 | 查询负载 | staging 先行、限流、低峰、只读副本/视图 |

---

## 15. 验收标准

### B0

- 本文档完成；
- 未修改任何源代码、测试、数据库、配置；
- 未读取 `.env`/密钥；
- 未调用外部 API；
- 未连接 LCJ/数据库；
- 明确列出待确认问题。

### B1

- 真实 Gateway 与 Mock 共享 `LLMGateway` 契约；
- 严格 JSON 校验；
- 模型不能绕过 ToolPolicy/ToolExecutor；
- 第 5.6 节异常映射表在 `agent/readonly_agent.py` 中实现并有测试；
- `LLMCallRecord` 由 Gateway 生成并写入注入的 `LLMCallAuditSink`；
- `task_id` 正确关联；无 task_id 时标记 unlinked；
- 导入不读取 `.env`、不创建 client；
- 日志不含密钥、完整 prompt 或完整响应；
- 测试使用 FakeTransport，不调用真实 API（除非单独授权集成测试）。

### B2

- 三个真实只读工具可查询 staging；
- 不执行写入/DDL/DML；
- 查询参数有 schema、时间范围和行数限制；
- 数据库工具使用固定模板、参数化查询、白名单视图和只读账号；
- 拒绝模型生成的任意 SQL 或 SQL 字符串；
- 区分 success/empty/failed/unknown/rejected；
- 超时归入 unknown，并带 `error_code=timeout`；
- source_environment 正确；
- 真实 staging 读取前，最小审计记录已写入；
- 缺失审计 sink 时真实环境 fail closed；
- 审计写入失败不会产生支持性证据；
- 敏感字段脱敏。

### B3

- `RealReadonlyEvidence` 使用 `NotRequired` 扩展，不使用子类 `total=False`；
- Evidence 字段完整；
- 按问题类型的规则集存在 `rule_id`、`rule_version`、required/optional/conflict/freshness/insufficient；
- `evidence_supports_candidate` 只由匹配规则的 Python 结果设置；
- `real_environment_verified` 只由匹配 scope 的验证记录设置；
- staging 验证不被写成 production 验证；
- LLM 不能设置证据/验证/确认字段；
- 冲突、过期、空结果、超时均有明确状态；
- `confirmed` 仍为 deprecated 兼容字段。

### B4

- `agent/readonly_runtime.py` 可独立组装 Gateway、Registry、环境配置、审计和 ReadonlyAgent；
- 不修改 `main.py`、`llm_service.py`、`database.py` 完成 P1-B 接入；
- staging 端到端可运行；
- 真实 LLM + 真实只读工具 + Evidence Review 全链路；
- 报告可追溯证据；
- `real_environment_verified` 不会因 LLM 文本变 true；
- staging 验证不会被报告成 production 验证；
- 无生产写入；
- 审计可查，B4 持久化能力生效；
- 可回滚到 Mock；
- production 读取仍需单独授权。

---

## 16. 设计边界声明

本设计只覆盖 B0。它不表示：

- 已实现真实 LLM；
- 已实现真实只读工具；
- 已获得 LCJ 访问权限；
- 已获得数据库权限；
- 已获得生产环境读取权限；
- 已实现 `real_environment_verified`；
- 已实现持久化审计；
- 已开始 B1。

```text
B0 DESIGN ONLY
B0-AC: DOCUMENT REVISION ONLY
B1/B2/B3/B4: NOT STARTED
REAL LLM / REAL LCJ / DATABASE / PRODUCTION ACCESS: NOT AUTHORIZED
```
