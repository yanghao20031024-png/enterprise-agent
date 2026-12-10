"""验证审计链路：跑一次诊断，然后用 task_id 把它查回来。

这就是"一条诊断的完整证据链存在哪、怎么查"的演示。

前提：服务已启动（python -m uvicorn main:app --port 8000）
"""

import json
import urllib.request

BASE = "http://127.0.0.1:8000"
QUESTION = "上传图片时提示格式不支持"


def post(path: str, payload: dict) -> dict:
    request = urllib.request.Request(
        f"{BASE}{path}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=180) as response:
        return json.loads(response.read().decode("utf-8"))


def get(path: str) -> dict:
    with urllib.request.urlopen(f"{BASE}{path}", timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


print("① 跑一次诊断…")
result = post("/diagnose", {"system_name": "LCJ", "content": QUESTION})

task_id = result["report"]["task_id"]
print(f"   task_id = {task_id}")
print(f"   证据状态 = {result['report']['evidence_status']}")
print(f"   结论 = {result['report']['diagnosis_conclusion']}")

print("\n② 用 task_id 把这条链路查回来…")
record = get(f"/diagnose/{task_id}")

print(f"   记录时间 = {record['created_at']}")
print(f"   系统     = {record['system_name']}")
print(f"   问题     = {record['question']}")
print(f"   证据状态 = {record['evidence_status']}")
print(f"   执行状态 = {record['execution_status']}")
print(f"   终止原因 = {record.get('termination_reason')}")
print(f"   失败详情 = {record.get('error')}")
print(f"   证据引用 = {record['evidence_refs']}")

print("\n   工具调用（这就是「当时做了什么」）：")
for index, call in enumerate(record["tool_calls"], start=1):
    print(f"     {index}. {call.get('tool_name')} → {call.get('status')}")

print("\n   用量：")
for key, value in record["usage"].items():
    print(f"     {key}: {value}")

print("\n③ 最近的诊断列表：")
for item in get("/diagnoses?limit=5")["items"]:
    print(f"   {item['created_at'][:19]}  {item['task_id']}  {item['evidence_status']}")
