"""通过 HTTP 调 /diagnose，跑一次完整诊断。

前提：服务已启动（python -m uvicorn main:app --port 8000）

用法：
    python try_http_diagnose.py
    python try_http_diagnose.py "订单提交后没有反应"
"""

import json
import sys
import urllib.request

BASE = "http://127.0.0.1:8000"

content = sys.argv[1] if len(sys.argv) > 1 else "直播结束后日历没有显示当天的数据"

payload = json.dumps(
    {"system_name": "LCJ", "content": content}, ensure_ascii=False
).encode("utf-8")

request = urllib.request.Request(
    f"{BASE}/diagnose",
    data=payload,
    headers={"Content-Type": "application/json"},
    method="POST",
)

with urllib.request.urlopen(request, timeout=180) as response:
    result = json.loads(response.read().decode("utf-8"))

report = result["report"]
usage = result["usage"]

print("问题：", content)
print("=" * 56)
print("证据状态：", report["evidence_status"])
print("执行状态：", report["execution_status"])
print("诊断结论：", report["diagnosis_conclusion"])
print("证据引用：", report["diagnosis_evidence_refs"])
print("是否确认：", report["confirmed"])
print("工具调用：", [item["tool_name"] for item in report["tool_calls"]])

print("\n未确认项：")
for item in report["unconfirmed_items"]:
    print("  -", item)

print("\n处理建议：")
for item in report["recommendations"]:
    print("  -", item)

print("\n本次成本：")
print(f"  模型调用 {usage['calls']} 次")
print(f"  输入 {usage['prompt_tokens']} tokens / 输出 {usage['completion_tokens']} tokens")
print(f"  耗时 {usage['latency_ms'] / 1000:.1f} 秒")
print(f"  估算 ￥{usage['estimated_cost_cny']:.6f}")
