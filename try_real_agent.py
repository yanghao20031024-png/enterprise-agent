"""用真实 DeepSeek 模型跑一次只读 Agent 诊断。

这是第一次让真实模型参与决策。重点观察：
1. 模型会不会按契约输出（字段精确匹配）；
2. 如果不按契约，系统是崩溃还是安全降级。
"""

from agent.llm_gateway import DeepSeekGateway
from agent.readonly_agent import ReadonlyAgent

QUESTION = "直播结束后日历没有显示当天的数据"

gateway = DeepSeekGateway()
agent = ReadonlyAgent(gateway=gateway)

print("=" * 64)
print("问题：", QUESTION)
print("=" * 64)

report = agent.run({"system_name": "LCJ", "content": QUESTION})

print("证据状态：", report["evidence_status"])
print("执行状态：", report["execution_status"])
print("诊断结论：", report["diagnosis_conclusion"])
print("证据引用：", report["diagnosis_evidence_refs"])

print("\n工具调用记录：")
for call in report["tool_calls"]:
    print(f"  {call['call_index']}. {call['tool_name']}  {call['status']}")

print("\n未确认项：")
for item in report["unconfirmed_items"]:
    print("  -", item)

raw = getattr(gateway, "last_raw_response", None)
if raw:
    print("\n模型最后一次原始输出（前 300 字）：")
    print(raw[:300])
