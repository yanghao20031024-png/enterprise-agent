"""真实模型的会话节点。

为什么不直接改 session_graph.py：
那个模块明确承诺"不读取 .env、不调用任何外部模型 API"，
它要能被离线测试。真实模型节点单独放，用依赖注入接进去。

用法：
    from agent.llm_chat import make_llm_chat_node
    from agent.session_graph import chat

    chat("SESSION-1", "我叫杨浩", node=make_llm_chat_node())
"""

import os

from agent.session_graph import (
    _find_last_user_message,
    _new_conversation_id,
    _now_iso,
    _read_thread_id,
)

MODEL = "deepseek-chat"

_client = None


def _get_client():
    """第一次调用时才读 .env、建客户端。"""
    global _client

    if _client is None:
        from dotenv import load_dotenv
        from openai import OpenAI

        load_dotenv()

        api_key = os.getenv("DEEPSEEK_API_KEY")
        if not api_key:
            raise ValueError("没有读取到 DEEPSEEK_API_KEY，请检查 .env")

        _client = OpenAI(api_key=api_key, base_url="https://api.deepseek.com")

    return _client


SYSTEM_PROMPT = "你是一个企业系统故障处理助手。回答简洁，必要时引用之前对话里的信息。"


def _ask(messages: list[dict]) -> str:
    """把完整历史发给模型，返回回复文本。"""
    payload = [{"role": "system", "content": SYSTEM_PROMPT}]

    for item in messages:
        role = item.get("role")
        content = item.get("content")
        if role in {"user", "assistant"} and isinstance(content, str):
            payload.append({"role": role, "content": content})

    response = _get_client().chat.completions.create(
        model=MODEL,
        messages=payload,
        temperature=0,
    )

    return (response.choices[0].message.content or "").strip()


def make_llm_chat_node():
    """创建真实模型的 chat 节点。

    和 make_chat_node 的唯一区别就是：回复不是 echo，而是让模型读完整段历史。
    """

    def chat_node(state, config=None) -> dict:
        messages = [
            item
            for item in (state.get("messages") or [])
            if isinstance(item, dict)
        ]

        now = _now_iso()

        conversation_id = (
            state.get("conversation_id")
            or _read_thread_id(config)
            or _new_conversation_id()
        )
        created_at = state.get("created_at") or now

        last_user = _find_last_user_message(messages)

        if last_user is None:
            reply = "请先告诉我你想处理的问题。"
        else:
            reply = _ask(messages)

        return {
            "conversation_id": conversation_id,
            "created_at": created_at,
            "updated_at": now,
            "messages": [
                {"role": "assistant", "content": reply, "created_at": now}
            ],
        }

    chat_node.__name__ = "llm_chat_node"
    return chat_node
