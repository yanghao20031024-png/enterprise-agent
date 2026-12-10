"""直接验证统一客户端：provider / 模型 / 调用是否成功，失败时打印真实原因。"""

from core.llm_client import build_client

client = build_client()
print("provider =", client.provider, "| model =", client.model)

try:
    result = client.chat_json(
        "你只输出 JSON，不要输出别的。",
        '请返回一个 JSON：{"ok": true}',
    )
    print("调用成功:", result)
except Exception as exc:
    print("失败类型:", type(exc).__name__)
    print("失败信息:", str(exc)[:800])
