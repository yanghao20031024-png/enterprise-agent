# TASK-012 最小可运行 Agent：P0 现状盘点

- 文档版本：`minimal-agent-p0-review-v1`
- 日期：2026-11-13
- 盘点对象：`F:\enterprise-agent`
- 文档性质：只读架构盘点，不是设计方案批准，不是编码许可
- 最终状态：`P0 READ-ONLY ARCHITECTURE REVIEW`

> 本轮严格只读：未修改任何 Python 文件、现有测试或数据库；未执行迁移；未读取 `.env`、密钥或生产数据；未调用外部 API；未连接 LCJ；未执行任何 Skill；未安装依赖；未运行任何测试（包括根目录测试集）。本报告中所有“当前行为”均来自源码静态阅读，未经过运行验证；凡未验证项均标 `NOT PROVEN`。

---

## 0. 盘点方法与边界

### 0.1 已读取的文件

| 区域 | 文件 |
|---|---|
| HTTP 入口 | `main.py` |
| LLM 服务 | `llm_service.py` |
| 旧数据库 | `database.py` |
| LangGraph 状态 | `agent/state.py` |
| LangGraph 诊断图 | `agent/graph.py`、`agent/nodes.py` |
| 会话原型图 | `agent/session_graph.py` |
| 工具 | `tools/registry.py`、`tools/log_tool.py`、`tools/database_tool.py`、`tools/sync_tool.py` |
| 工具执行 | `core/registry.py`、`core/executor.py` |
| Skill | `core/skill_registry.py`、`core/skill_executor.py`、`skills/__init__.py`、`skills/lcj_diagnosis.py` |
| 任务编排 | `core/planner.py`、`core/task_models.py`、`core/task_executor.py`、`core/task_checkpoint.py`、`core/task_context.py` |
| 审批与审计 | `core/approval.py`、`core/audit.py` |
| 持久化基础层 | `runtime/models.py`、`runtime/interfaces.py`、`runtime/sqlite_store.py`、`runtime/uow.py`、`runtime/migrations.py`、`runtime/leases.py`、`runtime/errors.py`、`runtime/migrations/001_init.sql` |
| 测试 | `tests/` 全部测试文件的目录与关键隔离测试；根目录 `test_main.py`、`test_database.py`、`test_llm_service_manual.py`、`llm_test.py` |

### 0.2 未读取的内容

- 未读取 `.env` 内容，只看到根目录存在 `.env` 文件（52 字节）；
- 未读取 `enterprise_agent.db` 内容，只看到根目录存在该文件（12,288 字节）；
- 未读取 `__pycache__`、`.pytest_cache`；
- 未读取任何日志文件中的真实业务数据。

### 0.3 未执行的内容

- 未运行 `pytest`，包括 `tests/` 和根目录测试；
- 未导入任何会触发 `.env`、数据库或外部 API 的模块；
- 未执行任何 Skill；
- 未执行任何迁移；
- 未连接任何数据库；
- 未调用 DeepSeek 或 LCJ。

### 0.4 结论可信度

本报告区分三种状态：

| 状态 | 含义 |
|---|---|
| `READ` | 已通过源码静态阅读确认 |
| `NOT PROVEN` | 源码显示某种行为，但未运行验证 |
| `MISSING` | 源码中不存在对应实现 |

---

## 1. 当前架构真实执行链路

### 1.1 现有 HTTP 入口

`main.py:10-13` 创建 FastAPI 应用；当前只有三个接口：

| 方法 | 路径 | 处理函数 | 位置 |
|---|---|---|---|
| GET | `/` | `home` | `main.py:23-28` |
| POST | `/analyze` | `analyze_issue` | `main.py:182-191` |
| POST | `/analyze-ai` | `analyze_ai` | `main.py:194-226` |

请求模型 `Issue` 只有 `system_name`、`content` 两个字段（`main.py:16-20`）。

### 1.2 链路 A：`POST /analyze`（规则分析 + 写库）

```text
用户输入
  → main.analyze_issue(issue)                 main.py:182
  → main.analyze_problem(issue)               main.py:157
      → classify_issue(content)               main.py:48
      → identify_module(content)              main.py:32
      → assess_priority(content)              main.py:86
      → generate_steps(issue_type)            main.py:122
  → database.save_ticket(result)              main.py:188 → database.py:34
  → enterprise_agent.db 的 tickets 表         database.py:5, 40-67
  → 返回 JSON                                 main.py:191
```

特点：

- 完全基于关键词规则，不调用 LLM；
- 不经过 LangGraph、不经过 ToolRegistry、不经过 TaskExecutor；
- **会写数据库**：`database.init_db()` 在 `main.py:179-180` 导入时执行，`save_ticket` 在 `database.py:34-69` 执行 INSERT；
- 数据库路径固定为相对路径 `enterprise_agent.db`（`database.py:5`），依赖进程工作目录。

### 1.3 链路 B：`POST /analyze-ai`（单次 LLM 分析）

```text
用户输入
  → main.analyze_ai(issue)                    main.py:194
  → llm_service.analyze_with_llm(...)         main.py:202 → llm_service.py:42
  → OpenAI client → https://api.deepseek.com  llm_service.py:15-20, 45-55
  → JSON 结构校验                              llm_service.py:57-87
  → 返回 {analysis_source: "DeepSeek"}         main.py:212-216
```

特点：

- 只做一次自由文本分析，返回 `problem_summary / possible_modules / possible_causes / troubleshooting_steps / confirmed`；
- **没有工具选择、没有工具调用、没有证据收集、没有证据审查、没有最终诊断报告**；
- 模块导入时即读取 `.env` 并创建 OpenAI client（`llm_service.py:8-20`）；缺少 `DEEPSEEK_API_KEY` 时导入即抛 `ValueError`（`llm_service.py:10-13`）；
- 不写数据库。

### 1.4 链路 C：LangGraph 诊断图

图定义在 `agent/graph.py:32-79`：

```text
START
  → triage            agent/graph.py:73
  → llm_analyze       agent/graph.py:74
  → investigate       agent/graph.py:75
  → evidence_review   agent/graph.py:76
  → END               agent/graph.py:77
```

节点实现：

| 节点 | 实现 | 真实行为 |
|---|---|---|
| `triage` | `agent/nodes.py:433-460` | 默认 `_default_rule_analyzer` 延迟导入 `main`，调用 `main.analyze_problem`（`agent/nodes.py:119-140`） |
| `llm_analyze` | `agent/nodes.py:463-490` | 默认 `_default_llm_analyzer` 延迟导入 `llm_service`，真实调用 DeepSeek（`agent/nodes.py:143-163`） |
| `investigate` | `agent/nodes.py:493-549` | 固定调用三个工具：`query_logs`、`query_live_data`、`query_sync_records`（`agent/nodes.py:519-537`），经 `ToolExecutor` 执行（`agent/nodes.py:512-517`） |
| `evidence_review` | `agent/nodes.py:552-616` | 默认 `_default_evidence_reviewer` 直接 `raise NotImplementedError`（`agent/nodes.py:166-177`），因此默认执行时审查结果必为 `invalid` + `manual_review`（`agent/nodes.py:596-604`） |

关键事实：

- 图**没有接入 FastAPI**：`main.py` 没有导入 `agent.graph`；
- 图**没有最终报告节点**：`END` 直接接在 `evidence_review` 后（`agent/graph.py:77`），`FinalReport` 类型虽已定义（`agent/state.py:170-189`）但从未生成；
- 工具选择是**硬编码的固定三件套**，不是 LLM 决策；
- 证据审查默认不可用，真实 LLM 审查接口不存在；
- 图可以注入 Fake 并在离线环境运行（`agent/graph.py:41-53`，`tests/test_agent_graph.py:149-183`）。

调用链示例（通过 Skill）：

```text
SkillExecutor.execute("lcj_diagnosis", {"issue": {...}})
  → skills/lcj_diagnosis.py:65-84 runner
  → agent/graph.py:32 build_graph(...)
  → graph.invoke(input_data)
  → 上述四个节点
```

但默认 runner 使用默认节点，会触发 `main` 导入、`.env` 读取、DeepSeek 调用和 `enterprise_agent.db` 初始化（`agent/nodes.py:119-163`，`main.py:179-180`）。因此该 Skill **默认不可安全执行**。

### 1.5 链路 D：Task / Skill / Tool 编排

```text
TaskPlanner.plan(goal, context)               core/planner.py:67
  → 默认规划器要求 context.skill_name         core/planner.py:101-127
  → TaskPlan                                  core/task_models.py:142-194
TaskExecutor.execute(plan)                    core/task_executor.py:98
  → SkillExecutor.execute(...)                core/task_executor.py:339 / 435
  → SkillSpec.runner(input_data)              core/skill_executor.py:164-179
  → ToolExecutor.execute(...)                 core/executor.py:108
  → handler                                   core/executor.py:204-205
```

特点：

- 这是一条**通用编排链**，本身完整；
- 但默认 Planner 不是 LLM 规划器，只是“把调用方给定的 `skill_name` 包装成单步计划”（`core/planner.py:101-127`）；
- `TaskExecutor` 的 Checkpoint 是**进程内内存**（`core/task_checkpoint.py:1-17`、`164-236`），不是持久化；
- `TaskExecutor` 的时间戳使用本地 naive 时间：`_now_iso()` 为 `datetime.now().isoformat()`（`core/task_executor.py:47-48`），`TaskPlan.created_at` 亦然（`core/task_models.py:191-192`）；
- 这条链**没有接入 FastAPI**，除测试外没有生产调用方。

### 1.6 是否存在“Agent”？

**结论：存在可运行的 LangGraph 诊断流程和通用编排组件，但不存在一个从用户输入到最终回答的完整 Agent 闭环。**

用户输入不会进入 LangGraph：`main.py` 只提供规则接口和单次 LLM 接口（`main.py:182-226`）。LangGraph 图只能通过直接调用 `build_graph(...).invoke(...)` 或 `SkillExecutor` 进入，且默认节点会调用旧业务代码与外部模型。

### 1.7 断点清单

| 断点 | 位置 | 影响 |
|---|---|---|
| API 与 LangGraph 未连接 | `main.py:182-226` 无 `agent.graph` 引用 | 用户提交的问题不会进入诊断图 |
| 无 LLM 工具选择 | `agent/nodes.py:519-537` 固定三工具 | 无法根据问题决定调用哪个工具 |
| 默认证据审查不可用 | `agent/nodes.py:166-177` | 默认执行必为 `invalid`，无真实审查 |
| 无最终报告节点 | `agent/graph.py:73-77` | 图执行结束仍没有用户可读的最终回答 |
| 无工具调用次数上限 | `agent/nodes.py:525-537` | 当前固定 3 次，但无可配置的通用上限 |
| 无持久执行记录 | `core/audit.py:51-102`、`core/task_checkpoint.py:164-236` | 进程退出后审计与进度丢失 |
| 无 LLM 规划入口 | `core/planner.py:101-127` | 只能执行调用方指定的 Skill |
| 默认 Skill 不安全 | `skills/lcj_diagnosis.py:65-86` + `agent/nodes.py:119-163` | 执行即可能触达 `.env`、旧 DB、DeepSeek |

---

## 2. 可复用模块清单

### 2.1 可直接复用

| 模块 | 路径:行号 | 复用理由 | 限制 |
|---|---|---|---|
| 工具注册表 | `core/registry.py:125-166` | 显式白名单、名称校验、风险等级、参数声明完整 | 不含参数类型校验 |
| 工具执行器 | `core/executor.py:79-258` | 唯一执行入口；查找、参数、风险等级、异常捕获、审计齐全 | 只校验“必填/未知参数”，不校验类型与长度 |
| 三个只读工具 | `tools/log_tool.py:56-104`、`tools/database_tool.py:57-105`、`tools/sync_tool.py:47-89` | 纯内存模拟数据，无 DB/文件/API 副作用 | 只返回模拟数据，不是真实 LCJ 证据 |
| 工具注册入口 | `tools/registry.py:25-71` | 显式注册三个 read 级工具，无动态导入 | 新增工具必须手动登记 |
| 证据结构 | `agent/state.py:77-100` | `EvidenceItem` 字段清晰，适合作为证据载体 | 无证据强度/来源可信度字段 |
| 证据审查校验 | `agent/nodes.py:312-430` | 后端确定性校验完整：结构、枚举、证据 ID、success、confirmed 支持证据 | 只校验 LLM 结果，不生成审查结果 |
| 证据 Reducer | `agent/state.py:251-252` | 追加式证据列表，不覆盖历史 | 无上限控制 |
| Skill 注册表 | `core/skill_registry.py:39-146` | 显式白名单、不可变声明、依赖工具声明 | 无版本字段（与 HD-04 一致） |
| Skill 执行器 | `core/skill_executor.py:88-189` | 依赖工具检查、异常结构化、上下文传递 | 不执行工具本身 |
| 运行时存储 | `runtime/sqlite_store.py:120-346`、`runtime/uow.py:26-181`、`runtime/migrations.py:82-258`、`runtime/leases.py:63-337` | 独立 DB、显式事务、迁移校验和、租约/fencing | 本轮未运行验证，全部 `NOT PROVEN` |
| 运行时表结构 | `runtime/migrations/001_init.sql:9-80` | `tasks`、`task_steps`、`task_leases`、`audit_events` 已定义 | 没有 Repository 实现，生产代码不写入 |

### 2.2 需要小幅调整

| 模块 | 路径:行号 | 需要的调整 | 风险 |
|---|---|---|---|
| 诊断图 | `agent/graph.py:32-79` | 增加“LLM 决策 → 有界工具循环 → 证据审查 → 最终报告”节点与条件边 | 直接改会影响现有图测试；建议新建图而非改旧图 |
| 诊断节点 | `agent/nodes.py:493-549` | 复用 `_run_tool` 的“执行结果 → EvidenceItem”适配；把固定三工具改为按决策调用 | `_run_tool` 是私有函数，建议提取为公开函数 |
| LLM 服务 | `llm_service.py:42-88` | 增加“工具选择”和“证据审查”接口；把 client 改为延迟创建 | 当前导入即读 `.env`、缺少 key 即抛错（`llm_service.py:8-13`），不能直接复用 |
| AgentState | `agent/state.py:236-261` | 增加工具调用记录、调用计数、证据充分性、最终报告字段 | `FinalReport` 已有，但当前无节点写入 |
| FastAPI 入口 | `main.py:182-226` | 增加 Agent 查询接口；避免导入时 `init_db()` 和 LLM key 校验 | `main.py:179-180` 导入即建表，直接改会影响根目录测试 |
| ToolSpec | `core/registry.py:46-122` | 可选增加参数 schema（类型、长度、枚举） | 改动会影响所有注册点；也可在新层单独校验，暂不改核心 |

### 2.3 暂时不需要

| 模块 | 路径:行号 | 原因 |
|---|---|---|
| 确定性 Planner | `core/planner.py:43-242` | 第一阶段需要 LLM 判断工具，而不是调用方指定 `skill_name` |
| TaskExecutor 审批编排 | `core/task_executor.py:98-301` | 第一阶段只读，不需要 Grant/审批中断 |
| ApprovalManager | `core/approval.py:241-629` | 只读工具不进入 write/destructive 分支（`core/executor.py:182-194`） |
| Checkpoint 内存存储 | `core/task_checkpoint.py:164-236` | 第一阶段可用图状态与内存审计，暂不引入任务 Checkpoint |
| 旧数据库模块 | `database.py:1-98` | 只用于写 `tickets` 表，与只读闭环无关 |
| 会话原型图 | `agent/session_graph.py:155-179` | 只做模拟回复，不接模型与工具 |
| LCJ 诊断 Skill 默认 runner | `skills/lcj_diagnosis.py:65-86` | 默认依赖旧节点，会触达 `.env`、旧 DB 和 DeepSeek |

### 2.4 存在风险，不建议复用

| 模块 | 路径:行号 | 风险 |
|---|---|---|
| `llm_service` 导入路径 | `llm_service.py:8-20` | 导入即 `load_dotenv()`、读取 key、创建 OpenAI client；缺 key 直接抛异常 |
| `main` 导入路径 | `main.py:179-180` | 导入即 `init_db()`，会创建/打开根目录 `enterprise_agent.db` |
| `skills/lcj_diagnosis` 默认 runner | `skills/lcj_diagnosis.py:65-86` | 默认 `build_graph` 使用默认节点，执行时导入 `main`、调用 DeepSeek、初始化旧 DB |
| 根目录测试 | `test_main.py:1-6`、`test_llm_service_manual.py:1-10`、`llm_test.py:46-53` | 导入/执行即可能读取 `.env`、写 `enterprise_agent.db`、调用 DeepSeek |
| 旧数据库写入 | `database.py:34-69` | `save_ticket` 直接 INSERT，不属于只读能力 |

---

## 3. 最小可运行闭环差距表

验收目标：用户问题 → LLM 判断是否需要工具 → 白名单只读工具 → Python 校验 → 最多 3 次 → 证据是否充分 → 无证据明确说明 → 异常安全终止 → 结构化报告 → 不执行写操作。

| 能力 | 当前状态 | 现有实现与位置 | 缺失内容 |
|---|---|---|---|
| 1. 接收任务 | 部分具备 | `main.py:182-226` 可接收 `Issue`；`agent/state.py:236-261` 定义 `AgentState` | 没有把 HTTP 请求转换为 `AgentState` 的入口；没有任务/会话 ID 传递 |
| 2. LLM 规划 | 缺失 | `llm_service.py:42-88` 只做单次分析；`core/planner.py:101-127` 只接受显式 `skill_name` | 没有“是否需要工具、调用哪个工具、参数是什么”的 LLM 决策接口 |
| 3. 工具选择 | 缺失 | `agent/nodes.py:519-537` 固定调用三个工具 | 选择逻辑硬编码；LLM 不参与 |
| 4. 工具参数校验 | 部分具备 | `core/executor.py:159-180` 校验必填/未知参数；`core/registry.py:92-122` 校验参数名 | 不校验参数类型、长度、枚举；没有针对 `question` 的 schema |
| 5. 工具执行 | 已有 | `core/executor.py:108-258`；`agent/nodes.py:192-249` | 无（只读工具可直接复用） |
| 6. 证据收集 | 已有 | `agent/nodes.py:192-249` 将工具结果转为 `EvidenceItem`；`agent/state.py:251-252` 追加 | 无全局证据上限；无证据去重 |
| 7. 证据审查 | 部分具备 | `agent/nodes.py:312-430` 有确定性校验；`agent/nodes.py:166-177` 默认审查器不可用 | 没有真实 LLM 证据审查；没有“证据是否充分”的独立判断节点 |
| 8. 最大调用次数 | 缺失 | `agent/nodes.py:525-537` 固定 3 次；`core/task_executor.py:44` 限制的是步骤数 | 没有通用工具调用计数器与 3 次硬上限；没有超限后的安全终止 |
| 9. 最终回答 | 缺失 | `agent/state.py:170-189` 定义 `FinalReport`；`agent/graph.py:73-77` 无报告节点 | 没有报告生成节点；没有“无证据时明确未确认”的输出模板 |
| 10. 执行记录 | 部分具备 | `core/audit.py:51-102` 内存审计；`runtime/migrations/001_init.sql:65-80` 有 `audit_events` 表 | 没有 Repository 把审计写入 SQLite；没有任务级执行记录查询 |
| 11. 错误处理 | 已有 | `core/executor.py:204-217` 捕获 handler 异常；`agent/nodes.py:240-249` 把异常转为失败证据；`agent/nodes.py:404-418` 审查失败转 `manual_review` | 没有“工具异常后有限重试或安全终止”的统一策略；没有 LLM 调用超时/重试上限 |

### 3.1 关键结论

- 工具执行与证据收集可以复用现有代码；
- **LLM 规划、工具选择、调用次数上限、最终报告、持久执行记录是主要缺口**；
- 现有图默认路径不可直接运行，必须注入 Fake 才能离线测试；
- 第一阶段的“诊断结论”如果只使用现有三个模拟工具，只能是演示级证据，不能宣称真实 LCJ 诊断。

---

## 4. 只读工具安全审查

### 4.1 三个现有工具的真实实现

| 工具 | 注册位置 | 实现位置 | 数据来源 | 是否读文件 | 是否连 DB | 是否调 API | 是否写数据 | 结论 |
|---|---|---|---|---|---|---|---|---|
| `query_logs` | `tools/registry.py:41-50` | `tools/log_tool.py:56-104` | 模块内 `_MOCK_LOGS`（`log_tool.py:34-53`） | 否 | 否 | 否 | 否 | 安全只读 |
| `query_live_data` | `tools/registry.py:51-59` | `tools/database_tool.py:57-105` | 模块内 `_MOCK_ROWS`（`database_tool.py:35-54`） | 否 | **否，不执行 SQL** | 否 | 否 | 安全只读 |
| `query_sync_records` | `tools/registry.py:61-69` | `tools/sync_tool.py:47-89` | 模块内 `_MOCK_RECORDS`（`sync_tool.py:31-44`） | 否 | 否 | 否 | 否 | 安全只读 |

补充说明：

- `tools/database_tool.py` 名称含“database”，但实现只遍历内存列表（`database_tool.py:71-94`），没有 `sqlite3`、没有连接、没有 SQL；
- 三个工具都只接受一个 `question: str`，空字符串会返回 `success=False`（`log_tool.py:67-68`、`database_tool.py:68-69`、`sync_tool.py:58-59`）；
- 三个工具都在模块顶层定义模拟数据，导入时不会发起任何外部调用。

### 4.2 ToolExecutor 的只读路径

`core/executor.py:108-258` 的流程：

1. 查找工具（`core/executor.py:129-140`）；
2. 校验 args 必须是 Mapping（`core/executor.py:143-154`）；
3. 校验必填/未知参数（`core/executor.py:159-180`）；
4. 风险等级不等于 `read` 时进入授权分支（`core/executor.py:182-194`）；
5. `read` 工具直接执行 handler（`core/executor.py:196-205`）；
6. 捕获异常并结构化返回（`core/executor.py:204-217`）；
7. 审计（`core/executor.py:241-249`）。

安全边界：

- 白名单来自 `ToolRegistry`，未注册工具无法执行（`core/executor.py:129-140`）；
- `read` 不要求 Grant；`write`/`destructive` 必须有 `ApprovalManager` 签发的 Grant（`core/executor.py:182-194`、`262-412`）；
- **参数校验只有“必填/未知”，没有类型、长度、格式校验**（`core/executor.py:159-180`）。LLM 生成的参数必须由 Python 额外校验。

### 4.3 不能当作只读的现有模块

| 模块 | 位置 | 实际副作用 |
|---|---|---|
| `main` 导入 | `main.py:179-180` | 导入即 `init_db()`，创建/打开 `enterprise_agent.db` |
| `POST /analyze` | `main.py:182-191` → `database.py:34-69` | 写 `tickets` 表 |
| `llm_service` 导入 | `llm_service.py:8-20` | 读取 `.env`、校验 key、创建 OpenAI client |
| `llm_service.analyze_with_llm` | `llm_service.py:42-88` | 调用 `https://api.deepseek.com` |
| `skills/lcj_diagnosis` 默认 runner | `skills/lcj_diagnosis.py:65-86` | 默认图会导入 `main`、调用 DeepSeek、初始化旧 DB |
| `llm_test.py` | `llm_test.py:46-53` | 模块级真实 API 调用 |
| `test_llm_service_manual.py` | `test_llm_service_manual.py:1-10` | 模块级真实 API 调用 |
| `test_main.py` | `test_main.py:1-6`、`45-64` | 导入 `main` 触发 `init_db`；`/analyze` 测试写 `enterprise_agent.db` |

### 4.4 只读结论

**现有三个工具可以安全运行，但它们只返回模拟数据。** 任何人把 `query_live_data` 当作“真实业务库查询”都是错误理解；它既不连接数据库，也不执行 SQL。

第一阶段的“只读”必须由三层共同保证：

1. **白名单**：只注册这三个工具（`tools/registry.py:25-71`）；
2. **执行器**：只允许 `risk_level="read"` 的工具进入 handler（`core/executor.py:182-194`）；
3. **参数校验**：Python 侧对工具名和参数做类型/长度/枚举校验，不信任 LLM 输出。

仅靠“函数名看起来像只读”不构成安全证明；也不存在 OS/容器级隔离。

---

## 5. 最小文件变更清单

> 本节只是设计清单，本轮不创建、不修改任何文件。
>
> 原则：**不改旧图、不改旧测试、不改旧 HTTP 入口的现有行为**；新增一条独立的只读链路。

### 5.1 预计新增文件

| 文件 | 职责 | 复用 | 依赖 | 对现有系统影响 |
|---|---|---|---|---|
| `agent/readonly_graph.py` | 第一阶段只读图：`START → decide → call_tool → check_evidence → report → END`；条件边控制“继续调查 / 生成报告 / 安全终止” | `agent/state.py`、`core/executor.py`、`tools/registry.py` | 无旧业务模块 | 新文件，不影响旧图 |
| `agent/readonly_nodes.py` | 图节点实现：决策节点、工具调用节点、证据检查节点、报告节点 | `agent/nodes.py:192-249` 的适配思路、`agent/nodes.py:312-430` 的校验 | `agent/readonly_graph.py`、`core/executor.py` | 新文件，不改旧节点 |
| `agent/tool_policy.py` | 工具白名单、参数 schema、调用计数（最多 3 次）、超限与非法参数的安全失败 | `core/registry.py:46-122` | 无 | 新文件，不改核心注册表 |
| `agent/llm_gateway.py` | 延迟初始化的 LLM 客户端；提供“工具决策”和“证据审查”两个严格 JSON 接口；超时与有限重试 | 复用 `llm_service.py:22-39` 的 prompt 思路 | `openai`、`.env`（仅在显式调用时读取） | 新文件；不修改 `llm_service.py`，避免导入副作用扩散 |
| `agent/readonly_report.py` | 结构化诊断报告：结论、证据引用、置信状态、未确认说明、建议 | `agent/state.py:170-189` 的 `FinalReport` | 无 | 新文件 |
| `agent/readonly_api.py` | FastAPI 子应用或独立入口：`POST /agent/query`，把请求转为 `AgentState` 并调用只读图 | `main.py:16-20` 的 `Issue` 模型思路 | `agent/readonly_graph.py` | 新文件；不修改 `main.py` 现有接口 |
| `tests/test_readonly_agent.py` | 离线测试：Fake LLM、Fake 工具、调用上限、无证据、异常、参数非法、报告结构 | `tests/test_agent_graph.py`、`tests/test_investigation_tools.py` 的注入模式 | `tests/` 现有风格 | 新测试，不影响旧测试 |

### 5.2 预计修改文件

| 文件 | 修改内容 | 是否必要 | 风险 |
|---|---|---|---|
| `agent/state.py:236-261` | 在 `AgentState` 增加 `tool_decisions`、`tool_call_count`、`evidence_sufficient`、`termination_reason` 等字段 | 必要 | 只增字段；现有测试只检查 SessionState 与 AgentState 不互相污染，不会受影响 |
| `agent/nodes.py:192-249` | 把 `_run_tool` 提取为公开的 `run_tool_as_evidence`（或在新模块复制最小适配逻辑） | 可选 | 若只在新模块复制，则无需改旧文件；推荐“新模块复制 + 后续统一”以避免改旧测试 |
| `llm_service.py:8-20` | 若选择复用现有客户端，需要改为延迟初始化 | 不必要（推荐新建 `agent/llm_gateway.py`） | 改动会影响根目录测试与所有导入方 |
| `main.py:179-180` | 若选择在旧入口增加 Agent 接口，需要把 `init_db()` 移出导入时 | 不必要（推荐独立 `agent/readonly_api.py`） | 改动会改变现有启动行为与根目录测试 |

### 5.3 明确不修改

| 文件 | 原因 |
|---|---|
| `agent/graph.py` | 旧诊断图及其测试保持不变；新链路单独建图 |
| `agent/session_graph.py` | 会话原型与只读诊断无关 |
| `core/executor.py` | 只读/写授权逻辑已经完整，直接复用 |
| `core/registry.py` | 白名单机制已满足第一阶段；参数 schema 放到新层 |
| `core/approval.py`、`core/task_executor.py`、`core/task_checkpoint.py` | 第一阶段只读，不引入审批/任务 Checkpoint |
| `database.py`、`enterprise_agent.db` | 不属于只读闭环 |
| `skills/lcj_diagnosis.py` | 默认 runner 不安全；第一阶段不使用 |
| `tests/` 现有测试 | 不修改既有测试 |
| 根目录 `test_main.py`、`test_database.py`、`test_llm_service_manual.py`、`llm_test.py` | 有 `.env`/DB/API 副作用；不修改、不运行 |

### 5.4 依赖关系

```text
agent/readonly_api.py
  → agent/readonly_graph.py
      → agent/readonly_nodes.py
          → agent/tool_policy.py
              → core/registry.py（只读查询）
          → agent/llm_gateway.py（决策 / 审查）
          → core/executor.py（工具执行）
              → tools/registry.py（三个只读工具）
          → agent/readonly_report.py
      → agent/state.py（状态字段）
```

关键约束：

- `readonly_nodes.py` 不导入 `main`、`database`、`llm_service`、`skills`；
- 只允许通过 `build_default_registry()` 获取三个只读工具（`tools/registry.py:25-71`）；
- LLM 只输出“决策 JSON”，不直接执行任何函数；
- 工具名必须经过 `ToolRegistry.get()` 校验（`core/registry.py:143-153`）；
- 参数必须经过 `tool_policy.py` 校验后再交给 `ToolExecutor`（`core/executor.py:159-180` 仍会二次校验）。

### 5.5 对现有系统的影响

| 维度 | 影响 |
|---|---|
| 现有 HTTP 接口 | 不变；`/analyze` 仍写库，`/analyze-ai` 仍调模型 |
| 现有 LangGraph 图 | 不变；旧图测试不受影响 |
| 现有测试 | 不修改；新增测试独立运行 |
| 数据库 | 第一阶段不新增表、不写 `enterprise_agent.db`、不接 `agent_runtime.db` |
| 外部 API | 仅在 P2 显式启用真实 LLM 时调用；P1 使用 Fake |
| 依赖 | 若复用 `openai`，不新增包；若引入 LangGraph checkpoint，不新增依赖 |
| 安全边界 | 只读由白名单 + 执行器 + 参数校验共同保证，不是 OS 沙箱 |

---

## 6. P1～P4 实施顺序

> 以下阶段是“最小可运行只读 Agent”的实施顺序，**不是 TASK-012-2B / 2C 的编码许可**。2B/2C 仍未开始。

### P1：离线骨架（不接真实 LLM）

目标：证明“有界只读循环”本身可运行、可测试。

- 新增 `agent/readonly_graph.py`、`agent/readonly_nodes.py`、`agent/tool_policy.py`、`agent/readonly_report.py`；
- 使用 Fake LLM 决策器（测试注入），真实调用三个只读工具；
- 实现最多 3 次工具调用、非法工具/参数拒绝、无证据明确输出；
- 新增 `tests/test_readonly_agent.py`；
- **不接 FastAPI、不读 `.env`、不连数据库、不调外部 API**。

验收：离线测试覆盖决策、调用、上限、异常、无证据、报告结构。

### P2：真实 LLM 决策

目标：让 LLM 只负责“是否需要工具 / 调用哪个工具 / 参数是什么”，Python 负责校验与执行。

- 新增 `agent/llm_gateway.py`，延迟读取 `.env`；
- 定义严格 JSON 协议：`{"action": "call_tool" | "answer", "tool_name": ..., "arguments": {...}, "reason": ...}`；
- Python 校验工具名必须存在于白名单、参数必须通过 `tool_policy.py`、最多 3 次；
- LLM 输出不合法时安全终止，不执行任何工具；
- 设置调用超时与最多一次重试；
- 仍不执行写工具。

验收：真实问题可以触发 0～3 次只读工具调用；非法输出被拒绝；超限安全终止。

### P3：证据审查与报告

目标：让“证据是否充分”成为独立、可校验的步骤。

- 复用 `agent/nodes.py:312-430` 的确定性校验思路；
- LLM 只输出审查 JSON；后端校验证据 ID 存在、采集成功、`confirmed` 至少一条支持证据；
- 无证据或证据不足时，报告明确写“未确认”，不得编造根因；
- 报告引用 `EvidenceItem.evidence_id`，形成证据链。

验收：无证据场景输出“未确认”；伪造证据 ID 被拒绝；报告可追溯到证据。

### P4：HTTP 入口与执行记录

目标：形成用户可用的最小闭环。

- 新增 `agent/readonly_api.py`，提供 `POST /agent/query`；
- 请求模型复用 `Issue` 的字段约束（`main.py:16-20`）；
- 记录任务 ID、问题、工具调用、证据、审查、最终报告；
- P4 可先使用内存记录；是否写入 `agent_runtime.db` 必须另行决策，不得默认开启；
- 接入现有审计思路（`core/audit.py:51-102`），但审计失败不得导致未授权执行。

验收：端到端请求返回结构化报告；执行记录可查询；写操作仍为 0。

---

## 7. 风险和未确认事项

| 编号 | 风险/未确认项 | 证据 | 影响 | 状态 |
|---|---|---|---|---|
| R-01 | 根目录测试可能调用外部 API、写旧数据库 | `test_main.py:1-6` 导入 `main`；`main.py:179-180` 导入即 `init_db()`；`test_llm_service_manual.py:1-10` 模块级真实调用；`llm_test.py:46-53` 真实调用 | 直接运行根目录 pytest 可能产生外部请求和 DB 写入 | `READ` |
| R-02 | `llm_service` 导入副作用 | `llm_service.py:8-20` | 任何导入方都会读 `.env`、创建 client；缺 key 即失败 | `READ` |
| R-03 | 当前无依赖锁文件 | 仓库根目录未发现 `requirements*.txt`、`pyproject.toml`、`uv.lock`、`poetry.lock`、`Pipfile` | 依赖不可复现；与 HD-05 相关 | `READ`（文件系统检索） |
| R-04 | 默认 LCJ Skill 不安全 | `skills/lcj_diagnosis.py:65-86`、`agent/nodes.py:119-163` | 执行默认 Skill 可能触达旧 DB、`.env`、DeepSeek | `READ` |
| R-05 | 无 Agent HTTP 入口 | `main.py:182-226` 无 `agent.graph` 引用 | 用户无法通过 API 使用 LangGraph 诊断 | `READ` |
| R-06 | 多处本地 naive 时间 | `core/task_executor.py:47-48`、`core/task_models.py:191-192`、`core/planner.py:191`、`core/audit.py:86`、`core/approval.py:275` | 与 2A 的 UTC 要求冲突；跨时区/排序可能错误 | `READ` |
| R-07 | 运行时持久化层未运行验证 | `runtime/*`；本轮未执行测试 | 不能宣称迁移、租约、UoW 已可用 | `NOT PROVEN` |
| R-08 | LangGraph 版本与 API 未验证 | 仅静态阅读 `agent/graph.py:16-29` | 条件边、状态 Reducer 行为需实际验证 | `NOT PROVEN` |
| R-09 | DeepSeek 模型名与可用性未验证 | `llm_service.py:46` 使用 `deepseek-flash` | 真实调用可能失败；本轮未调用 | `NOT PROVEN` |
| R-10 | 无 `conftest.py` | 全仓库未发现 `conftest.py` | 测试隔离依赖各文件手工注入，没有全局兜底 | `READ` |
| R-11 | “只读”只是应用层白名单 | `tools/registry.py:25-71`、`core/executor.py:182-194` | 没有 OS/容器级隔离；新增工具若误标 `read`，执行器会直接执行 | `READ` |
| R-12 | 证据来源全部是模拟数据 | `log_tool.py:34-53`、`database_tool.py:35-54`、`sync_tool.py:31-44` | 第一阶段报告只能是演示级，不是真实 LCJ 诊断 | `READ` |
| R-13 | 旧数据库文件已存在 | 根目录 `enterprise_agent.db`（12,288 字节） | 任何导入 `main` 的操作都可能打开它；本轮未读取其内容 | `READ`（仅文件存在） |
| R-14 | `.env` 文件已存在 | 根目录 `.env`（52 字节） | 任何导入 `llm_service` 的操作都会读取它；本轮未读取内容 | `READ`（仅文件存在） |
| R-15 | 工具参数无类型/长度 schema | `core/executor.py:159-180` | LLM 可传入超长或非字符串参数；必须在 Python 侧新增校验 | `READ` |

### 7.1 必须在实施前确认的问题

1. 第一阶段是否允许调用真实 DeepSeek？若允许，密钥由谁提供、如何避免写入日志？
2. 第一阶段的“证据”是否接受模拟数据？若不接受，需要接入哪种真实只读数据源（日志文件、数据库只读账号、监控 API）？
3. 是否允许在 P4 写入 `agent_runtime.db`？若允许，属于 2A 持久化范围，必须先确认 2A 决策。
4. 是否接受“只读靠白名单 + 执行器 + 参数校验”，而不引入 OS 级隔离？
5. 根目录测试是否永久不运行？还是需要先把 `test_main.py`、`test_llm_service_manual.py`、`llm_test.py` 隔离？
6. 现有 `enterprise_agent.db` 是否包含真实数据？本轮未读取，不能判断。
7. LangGraph 与 Python 的实际版本是什么？本轮未运行版本查询。

---

## 8. 第一阶段验收标准

| 编号 | 验收项 | 设计对应 | 验证方式 |
|---|---|---|---|
| AC-01 | 用户提交问题 | `agent/readonly_api.py` 接收 `Issue`；`agent/state.py` `AgentState` | HTTP 测试或直接构造 State |
| AC-02 | LLM 判断是否需要工具 | `agent/llm_gateway.py` 返回严格 JSON；`agent/readonly_nodes.py` 决策节点 | Fake LLM + 真实 LLM 两种测试 |
| AC-03 | Agent 调用白名单只读工具 | `agent/tool_policy.py` 校验工具名；`core/executor.py:129-140` 二次校验 | 非法工具名必须拒绝且不执行 |
| AC-04 | Python 校验工具名称和参数 | `agent/tool_policy.py`；`core/executor.py:159-180` | 非法参数、超长参数、错误类型必须拒绝 |
| AC-05 | 单任务最多调用工具 3 次 | `agent/tool_policy.py` 计数器；决策节点检查 | 第 4 次决策必须终止或强制回答 |
| AC-06 | Agent 检查证据是否充分 | `agent/readonly_nodes.py` 证据检查节点；复用 `agent/nodes.py:312-430` 校验 | 无证据/证据不足/证据冲突分别测试 |
| AC-07 | 无证据时明确说明，不得编造 | `agent/readonly_report.py` 的 `confirmed=false` 与“未确认”字段 | 无证据场景报告不得出现根因结论 |
| AC-08 | 工具异常时安全终止或有限重试 | `core/executor.py:204-217`；`agent/readonly_nodes.py` 异常分支 | 注入异常工具，验证不崩溃、不重放写操作 |
| AC-09 | 输出结构化诊断报告 | `agent/readonly_report.py`；`agent/state.py:170-189` `FinalReport` | 报告字段完整性、证据引用有效性 |
| AC-10 | 不执行任何写操作 | 白名单仅三个 `read` 工具；`core/executor.py:182-194` | 测试断言无 write/destructive 调用、无 DB 写入 |

补充验收约束：

- 不允许把“没有调用工具”写成“已经检查”；
- 不允许把模拟数据写成真实 LCJ 证据；
- 不允许在没有证据时输出 `confirmed=true`；
- 不允许用“后续实施时再处理”掩盖 R-01～R-15 中的安全问题；
- 第一阶段测试必须可以离线运行，不依赖 `.env`、不依赖 DeepSeek、不依赖 `enterprise_agent.db`；
- 若引入真实 LLM，测试必须通过依赖注入替换，不得在测试中真实调用外部 API。

---

## 9. 最终状态

```text
CODING PERMISSION: NOT GRANTED
DATABASE ACCESS: NOT GRANTED
EXTERNAL API ACCESS: NOT GRANTED
LCJ ACCESS: NOT GRANTED
FINAL STATUS: P0 READ-ONLY ARCHITECTURE REVIEW
```

本文件是只读盘点报告，不构成设计批准、不构成实施许可，也不代表任何 TASK 已获负责人确认。
