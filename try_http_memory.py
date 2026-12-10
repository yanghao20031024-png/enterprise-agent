"""通过 HTTP 验证记忆：同一个 thread_id 连续对话。

前提：服务已启动（python -m uvicorn main:app --port 8000）

用法：
    python try_http_memory.py "我叫杨浩"
    python try_http_memory.py "我叫什么名字"
"""

import json
import sys
import urllib.request

BASE = "http://127.0.0.1:8000"
THREAD_ID = "demo"


def post(message: str) -> dict:
    payload = json.dumps(
        {"thread_id": THREAD_ID, "message": message}, ensure_ascii=False
    ).encode("utf-8")

    request = urllib.request.Request(
        f"{BASE}/chat",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


message = sys.argv[1] if len(sys.argv) > 1 else "你好"

result = post(message)

print(f"我说：{message}")
print(f"消息总数：{result['message_count']}")
print(f"回复：{result['reply']}")
