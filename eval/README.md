# Agent 测评（evaluation）

## 测评是干嘛的

给 Agent 准备一批标准用例，每次改 Prompt、换模型、加工具之后跑一遍，
用数字看它变好了还是变坏了，而不是手动试两个问题凭感觉。
这就是 Agent 版的回归测试：用例集相当于测试用例库，判分相当于断言。

这套脚手架测四个指标：

| 指标 | 含义 | 为什么重要 |
| --- | --- | --- |
| 任务成功率 | 三项判分全过的用例比例 | 整体好不好，一眼看清 |
| 工具准确率 | 期望工具都被调用的用例比例 | 该查订单时有没有查对，会不会乱调 |
| 拒答正确率 | 负样本里状态判对的比例 | 该说“不知道”时有没有老实拒绝，防幻觉的关键 |
| 平均 token / 耗时 | 一次诊断的成本和等待时间 | 效果再好，太贵太慢也不能上线 |

每例判三项：结论关键词是否全命中、期望工具是否都调用（多调不扣分但记录）、
`evidence_status` 是否符合期望。

## 怎么跑

在仓库根目录（`F:\enterprise-agent`）打开 PowerShell。

先跑 mock 模式，假模型、不花钱、不联网，验证脚手架本身能工作：

```powershell
git fetch origin
git checkout feat/agent-eval
.\.venv\Scripts\python.exe eval\run_eval.py --mock
```

再跑真实模式，调用 DeepSeek（需要 `.env` 里有 `DEEPSEEK_API_KEY`）：

```powershell
.\.venv\Scripts\python.exe eval\run_eval.py
```

没有 key 时脚本会给出中文提示并退出，不会抛堆栈。

判分函数本身的单元测试（假数据，不调模型）：

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_eval_scoring.py -v
```

## 怎么看报告

每个用例打印：通过/失败、实际调用的工具、状态、结论、token、耗时，
失败时逐条写明失败原因（缺哪个关键词、没调哪个工具、状态期望 vs 实际）。
最后是汇总四指标。

看报告的顺序建议：先看拒答正确率（防幻觉底线），再看任务成功率，
然后逐个看失败用例的失败原因，判断是模型问题、Prompt 问题还是后端规则问题。

注意 mock 模式的分数只验证脚手架能跑（假模型是按关键词规则选工具的），
不代表 Agent 真实能力。真实能力看真实模式的分数。

## 已知现象：电商用例状态可能判 insufficient

后端确定性规则 `_deterministic_status` 目前只对“同步失败 + 日志错误 +
直播数据零时长”这一种模式判 `supported`。电商工具（订单/物流/库存）
的确定性 facts 还没有参与状态判定，所以电商用例即使工具调对、结论说对，
`evidence_status` 也可能是 `insufficient`，状态判分会失败。

状态不放行时报告结论会被替换成“证据不足，无法确认故障原因”，
所以关键词判分会连带失败——两个失败其实是同一个根因。
这正是测评的价值：它把“结论对了但后端不放行”这个缺口量化暴露出来。
后续把电商 facts 接进 `_deterministic_status` 后，重跑测评，
任务成功率应该明显上升——这就是一次完整的“测评发现问题 → 修复 → 测评验证”。

同理，正常已签收订单用例也可能因同一原因状态判 `insufficient`。

## 查知识库用例的特殊说明

`manual-knowledge` 用例的 `query_knowledge` 工具通过 HTTP 调外部 RAG 服务。
本地跑时 RAG 不在线，工具会失败、状态降级，所以该用例 `expected_status`
写的是 `any`（不强求），只判工具有没有调对、结论有没有提到发货处理。
mock 模式下知识库工具被换成桩，不联网。

## 怎么加用例

编辑 `eval/cases.json`，照着现有格式加一条：

```json
{
  "id": "唯一英文标识",
  "input": "用户会问的问题",
  "expected_tools": ["期望调用的工具名"],
  "expected_keywords": ["结论必须包含的关键词"],
  "expected_status": "supported",
  "note": "为什么这么期望，依据的 mock 事实是什么"
}
```

要点：

- 期望必须和 mock 数据事实对得上，先看 `tools/` 下各工具的 `_MOCK_*` 数据再写。
- 关键词选结论里几乎必然出现的词（比如“库存”“退款”），不要选模型可能换说法的词。
- 负样本（期望 `insufficient`）一定要有：不存在的订单、无关问题，
  专门测它会不会编造结论。只测正常问题，测不出幻觉。
- `expected_status` 可写 `supported` / `insufficient` / `any`（不强求）。

7 个工具名：`query_logs`、`query_live_data`、`query_sync_records`、
`query_knowledge`、`query_orders`、`query_logistics`、`query_inventory`。

## 成本估算

真实模式 10 个用例全跑一遍：一次诊断约 3000 token（线上实测约 2977），
10 例约 3 万 token。按 DeepSeek 价格估算约几分钱人民币，
具体以 `gateway.usage_summary()` 打印的估算费用为准。
mock 模式零成本。
