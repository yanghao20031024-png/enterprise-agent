# 企业业务故障诊断 Agent（LangGraph）

一个面向企业业务系统故障排查的**只读**诊断 Agent：用 ReAct 循环决定下一步查什么，用后端确定性规则决定最终能得出什么结论。真实模型已接通（DeepSeek），已接入飞书企业群使用，本地可完整演示。

![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-1.2-1C3C3C)
![FastAPI](https://img.shields.io/badge/FastAPI-0.143-009688?logo=fastapi&logoColor=white)
![Tests](https://img.shields.io/badge/tests-299%20passed-brightgreen)
![License](https://img.shields.io/badge/license-MIT-blue)

---

## 为什么做这个

企业故障排查场景里，最危险的不是"查不到"，而是**模型把"可能原因"说成"已确认根因"**。一个只会调 API 的 Agent 会给出看起来很专业、但经不起追问的结论，然后被人拿去当依据。

所以这个项目的核心不是"让它能查"，而是**约束它不能乱说**：

- 查什么由模型决定，但**能得出什么结论由代码决定**；
- 写操作必须先拿授权，且授权与执行严格分离；
- 证据不足时，宁可降级转人工，也不输出确定性结论。

---

## 核心设计

### 1. 有边界的 ReAct 循环

```text
START → decide ─┬─ call_tool → execute_tool ─┐
                │                            │
                └──────────────←─────────────┘
                │
                └─ finish ──→ review → report → END
```

`decide` 节点同时受两道闸门约束，任一触发即安全结束：

| 闸门 | 默认值 | 触发后 |
|---|---|---|
| 最大决策步数 | 8 | `termination_reason = step_limit` |
| 工具调用预算 | 4 次 | `termination_reason = budget_exhausted` |

避免模型在两个工具之间反复横跳、把成本烧穿。

### 2. 授权与执行分离

写操作（`write` / `destructive` 风险等级）**在 handler 执行之前**就必须拿到由 `ApprovalManager` 签发的、绑定本次工具/参数/任务/步骤的**一次性 Grant**。没有 Grant、Grant 过期、已消费或参数不匹配，handler 根本不会执行。

`ToolExecutor` 只做校验和核销，**不批准、不签发**。这个边界保证了"审批"不是一个可以被业务代码绕过的装饰。

### 3. 不采信模型结论

LLM 的证据审查结果回来之后，还要过一遍 **后端确定性校验**：

- `status` / `next_action` 必须在白名单枚举内；
- 引用的证据 ID 必须真实存在，且对应证据 `success = True`；
- 声明 `confirmed` 时，**至少有一条成功采集的支持证据**；
- 任何一项不通过 → 强制 `status = invalid`、`next_action = manual_review`，并清空未经证实的候选根因。

模型可以给解释，但不能给结论。

### 4. 真实模型已接通

`DeepSeekGateway` 通过统一客户端 `core/llm_client.py` 真实调用 DeepSeek（`deepseek-chat`），输出 JSON + `response_format={"type": "json_object"}`，再过严格结构校验，不合规直接拒绝，不做"尽力修复"。`MockLLMGateway` 仍保留，用于无网络、无 Key 的测试。

一次线上诊断实测：4 次模型调用、2977 tokens、约 0.008 元。

### 5. 完全离线可测

所有外部依赖（LLM、工具、证据审查器）都通过工厂函数注入。测试注入 Fake 实现后，整套图可以在没有网络、没有 API Key、没有数据库的情况下跑完。

```text
$ pytest -q
299 passed
```

---

## 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/diagnose` | 完整诊断，返回报告 + token 用量 + 估算成本 |
| `GET` | `/diagnose/{task_id}` | 查询一次诊断记录 |
| `GET` | `/diagnoses` | 最近诊断列表 |
| `POST` | `/chat` | 会话对话（`thread_id` 会话记忆） |
| `POST` | `/analyze` | 规则分析 |
| `POST` | `/analyze-ai` | LLM 分析 |

```bash
curl -X POST http://127.0.0.1:8000/diagnose \
  -H "Content-Type: application/json" \
  -d '{"system_name": "业务系统", "content": "系统同步失败怎么办，数据同步任务失败了"}'
```

返回 `report`（结论、证据、建议、未确认项）与 `usage`（调用次数、token 数、估算费用）。每次诊断都写入 SQLite 审计表，可按 `task_id` 追溯。

---

## 工具（4 个只读）

| 工具 | 说明 |
|---|---|
| `query_logs` | 查模拟日志，定位报错 |
| `query_live_data` | 查模拟业务数据，核对实时状态 |
| `query_sync_records` | 查模拟同步记录，确认同步任务是否失败 |
| `query_knowledge` | 调独立 RAG 服务查历史故障手册，返回的是**历史参考**，不是当前环境的事实证据，不能单独作为根因 |

全部显式注册在 `tools/registry.py` 白名单里，不在名单里的工具调不到；全部 `risk_level = read`，只读不写。工具失败会降级返回 `success=False`，不拖垮整次诊断。

---

## 快速开始

```bash
git clone https://github.com/yanghao20031024-png/enterprise-agent.git
cd enterprise-agent

python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
```

### 跑一次诊断（Mock LLM，无需 API Key）

```python
from agent.llm_gateway import MockLLMGateway
from agent.readonly_agent import ReadonlyAgent

gateway = MockLLMGateway(
    decisions=[
        {
            "action": "call_tool",
            "tool_name": "query_logs",
            "arguments": {"question": "直播结束后日历没有显示当天数据"},
            "reason": "先确认服务端是否报错",
        },
        {
            "action": "finish",
            "tool_name": "",
            "arguments": {},
            "reason": "证据已足够定位方向",
        },
    ]
)

agent = ReadonlyAgent(gateway=gateway)
report = agent.run(
    {
        "system_name": "LCJ",
        "content": "直播结束后日历没有显示当天数据",
    }
)

print(report["evidence_status"])       # supported / insufficient / conflicting
print(report["diagnosis_conclusion"])
print(report["unconfirmed_items"])     # 明确列出"还不能确认"的部分
```

### 跑测试

```bash
pytest -q
```

### 跑 HTTP 服务

```bash
uvicorn main:app --reload
# 需在 .env 配置 DEEPSEEK_API_KEY
# POST /diagnose    完整诊断
# POST /chat        会话对话
# POST /analyze     规则分析
# POST /analyze-ai  LLM 分析
```

---

## 部署

支持云端、本地与内网部署：FastAPI 服务提供 `GET /health`、`/ui` 聊天+诊断前端，工具预算 4 次、工具超时 30 秒。已接入飞书企业群，群内 @ 机器人即可触发诊断；本地运行配合内网穿透也可完成联调。生产部署需加鉴权后再对外开放。

---

## 项目结构

```text
agent/      LangGraph 图、State 定义、LLM 网关、工具策略
core/       工具注册表、统一执行器、审批、审计、规划器、任务编排
runtime/    SQLite 存储、UnitOfWork、租约、迁移脚本
tools/      四个只读工具：日志查询 / 业务库查询 / 同步记录查询 / RAG 知识检索
skills/     技能注册与执行
tests/      299 项测试
docs/       设计与决策文档
```

分层原则：`runtime` 是唯一允许碰 `sqlite3` 的包；`core` 不感知具体业务；`agent` 只做编排与校验。

---

## 当前限制

这个项目是**分阶段推进**的，以下几点是已知的、有意保留的边界：

| 限制 | 说明 |
|---|---|
| 工具数据为模拟 | 三个调查工具返回本地构造的日志/记录，未连接真实业务库；`query_knowledge` 调的是独立 RAG 服务 |
| 执行记录在进程内 | `InMemoryReadonlyExecutionStore` 进程退出即丢失（审计表为 SQLite 持久化） |
| 会话记忆无管控 | `/chat` 的 `sessions/<thread_id>.json` 无过期、条数上限、脱敏与鉴权 |
| 一条测试依赖执行顺序 | `test_import_isolation_in_process` 全量运行时会被其他测试的 import 影响，需用子进程隔离 |

---

## 进行中（分支，待合入 main）

| 分支 | 内容 |
|---|---|
| `wire/rag-railway` | RAG 线上联调、`/ui` 前端、Railway 部署、工具预算 4 次 |
| `feat/checkpoint` | SqliteSaver 断点续跑，`task_id` 作 `thread_id` |
| `feat/diagnosis-memory` | 相似历史诊断召回，供报告参考 |
| `feat/context-slim` | `decide` 只收工具摘要，省 token |
| `feat/audit-evidence` | 审计表存证据内容，`GET /diagnose/{task_id}` 可返回 |
| `feat/function-calling` | Function Calling 工具调用协议迁移，真实 DeepSeek 验证 |
| `feat/ecommerce-tools` | 电商订单/物流/库存只读工具 |
| `feat/agent-eval` | Agent 评测集，含负样本，工具选择与拒答量化 |
| `feat/feishu-bot` | 飞书事件回调、验签、去重、群聊 @ 触发 |

---

## Roadmap

- [x] 实现 `DeepSeekGateway`：把 Mock 换成真实模型调用，同时保留现有 schema 校验
- [ ] 合并上述分支到 `main`
- [ ] 接入真实只读数据源（日志服务 / 业务库只读账号）
- [ ] 结构化 trace：把每个节点的输入输出落盘，支持失败复现
- [ ] 证据链可视化：从结论反查到原始日志行

---

## 技术栈

`Python 3.11` · `LangGraph` · `FastAPI` · `Pydantic` · `SQLite` · `pytest`

## License

MIT
