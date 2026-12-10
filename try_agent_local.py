"""本地跑一次完整诊断，绕开 HTTP，定位问题是出在链路还是出在服务层。"""

from agent.llm_gateway import DeepSeekGateway
from agent.readonly_agent import ReadonlyAgent

gateway = DeepSeekGateway()
agent = ReadonlyAgent(gateway=gateway)

report = agent.run(
    {"system_name": "LCJ", "content": "上传图片时提示格式不支持"}
)

print("证据状态：", report["evidence_status"])
print("执行状态：", report["execution_status"])
print("诊断结论：", report["diagnosis_conclusion"])
print("工具调用：", [item["tool_name"] for item in report["tool_calls"]])
print("模型调用次数：", len(gateway.calls))
print("用量：", gateway.usage_summary())
