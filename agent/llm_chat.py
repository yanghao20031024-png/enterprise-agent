"""真实模型的会话节点。

为什么不直接改 session_graph.py：
那个模块明确承诺"不读取 .env、不调用任何外部模型 API"，
它要能被离线测试。真实模型节点单独放，用依赖注入接进去。

厂商由 LLM_PROVIDER 环境变量决定（deepseek / openai），
具体调用委托给 core.llm_client，这里只管会话逻辑。

用法：
    from agent.llm_chat import make_llm_chat_node
    from agent.session_graph import chat

    chat("SESSION-1", "我叫杨浩", node=make_llm_chat_node())
"""

from agent.session_graph import (
    _find_last_user_message,
    _new_conversation_id,
    _now_iso,
    _read_thread_id,
)

SYSTEM_PROMPT = "你是一个通用 AI 助手，能回答各方面的问题：日常问答、写作、解释概念、查资料、出主意都可以。回答简洁准确，必要时引用之前对话里的信息；涉及企业系统故障时，再结合历史经验给出排查建议。"

_client = None


def _get_llm():
    """第一次调用时才建客户端（延迟到真正要用的时候）。"""
    global _client

    if _client is None:
        from core.llm_client import build_client

        _client = build_client()

    return _client


def _ask(messages: list[dict]) -> str:
    """把完整历史发给模型，返回回复文本。"""
    payload = []

    for item in messages:
        role = item.get("role")
        content = item.get("content")
        if role in {"user", "assistant"} and isinstance(content, str):
            payload.append({"role": role, "content": content})

    return _get_llm().chat_text(payload, SYSTEM_PROMPT)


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
