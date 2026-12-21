# 企业业务故障诊断 Agent（LangGraph）

一个面向企业业务系统故障排查的**只读**诊断 Agent：用 ReAct 循环决定下一步查什么，用后端确定性规则决定最终能得出什么结论。

![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-1.2-1C3C3C)
![FastAPI](https://img.shields.io/badge/FastAPI-0.143-009688?logo=fastapi&logoColor=white)
![Tests](https://img.shields.io/badge/tests-295%20collected-brightgreen)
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
| 工具调用预算 | 3 次 | `termination_reason = budget_exhausted` |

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

### 4. 完全离线可测

所有外部依赖（LLM、工具、证据审查器）都通过工厂函数注入。测试注入 Fake 实现后，整套图可以在没有网络、没有 API Key、没有数据库的情况下跑完。

```text
$ pytest -q
294 passed in 37s
```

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
# POST /analyze     规则分析
# POST /analyze-ai  LLM 分析（需在 .env 配置 DEEPSEEK_API_KEY）
```

---

## 项目结构

```text
agent/      LangGraph 图、State 定义、LLM 网关、工具策略
core/       工具注册表、统一执行器、审批、审计、规划器、任务编排
runtime/    SQLite 存储、UnitOfWork、租约、迁移脚本
tools/      7 个只读工具：日志 / 业务库 / 同步记录 / 知识库检索 / 订单 / 物流 / 库存
skills/     技能注册与执行
tests/      295 项测试
docs/       设计与决策文档
```

分层原则：`runtime` 是唯一允许碰 `sqlite3` 的包；`core` 不感知具体业务；`agent` 只做编排与校验。

---

---

## 飞书机器人接入

把 Agent 接进飞书：单聊直接问，群聊 @ 机器人问。第一版支持明文事件 +
Verification Token 校验，**事件加密暂不支持，请关闭**。

### 1. 飞书开放平台建应用

1. 打开飞书开放平台（open.feishu.cn），创建**企业自建应用**，记下 App ID 和 App Secret。
2. 在「应用能力」里开通**机器人**能力。
3. 在「权限管理」申请：接收消息 `im:message`、以机器人身份发送消息 `im:message:send_as_bot`。
4. 在「事件与回调」里订阅事件 `im.message.receive_v1`（接收消息），
   请求地址填 `https://你的域名/feishu/event`，**关闭事件加密**，
   记下 Verification Token。保存时飞书会发地址验证请求，服务会自动返回 challenge。
5. 在「版本管理与发布」发布版本（改完配置必发布，不然不生效），可用范围至少包含你自己。

### 2. 部署环境变量（Railway）

在 Railway 服务的 Variables 里填写（密钥不要写进代码或提交到 GitHub）：

| 变量 | 说明 |
|---|---|
| `FEISHU_APP_ID` | 应用 App ID |
| `FEISHU_APP_SECRET` | 应用 App Secret |
| `FEISHU_VERIFICATION_TOKEN` | 事件订阅的 Verification Token，未填时回调返回 503 |
| `FEISHU_ENCRYPT_KEY` | 可选，填了会校验事件签名；第一版请关闭事件加密 |
| `FEISHU_BOT_OPEN_ID` | 可选，机器人 open_id，填了群聊只响应精确 @ 机器人的消息 |

填完重新部署，再回飞书后台保存回调地址。

### 3. 验收

1. 飞书里搜索你的应用，单聊发一条文本消息，应收到 Agent 回复。
2. 把机器人拉进群，@ 机器人发消息，应收到回复；不 @ 的群消息机器人不插嘴。
3. 同一会话连发两条，回复应能延续上下文（会话记忆按飞书 chat_id 派生）。

已知边界：只处理文本消息；消息去重为进程内内存版；未配置 App ID/Secret 时
只记录日志不回复。

## 当前限制

这个项目是**分阶段推进**的，以下几点是已知的、有意保留的边界：

| 限制 | 说明 |
|---|---|
| LLM 网关为 Mock | `DeepSeekGateway` 目前是占位实现，抛 `LLMNotAuthorizedError`。真实模型接入是下一步（见 Roadmap） |
| 工具数据为模拟 | 7 个工具（日志/业务库/同步记录/知识库检索/订单/物流/库存）返回本地构造的模拟数据，未连接真实业务库 |
| 执行记录在进程内 | `InMemoryReadonlyExecutionStore` 进程退出即丢失 |
| 一条测试依赖执行顺序 | `test_import_isolation_in_process` 全量运行时会被其他测试的 import 影响，需用子进程隔离 |

---

## Roadmap

- [ ] 实现 `DeepSeekGateway`：把 Mock 换成真实模型调用，同时保留现有 schema 校验
- [ ] 接入真实只读数据源（日志服务 / 业务库只读账号）
- [ ] 结构化 trace：把每个节点的输入输出落盘，支持失败复现
- [ ] 证据链可视化：从结论反查到原始日志行

---

## 技术栈

`Python 3.11` · `LangGraph` · `FastAPI` · `Pydantic` · `SQLite` · `pytest`

## License

MIT
