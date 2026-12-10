"""通用 Agent 会话内核（TASK-006）。

本模块提供与 LCJ 诊断流程完全独立的会话图：

    START → chat → END

设计约束：
1. 只使用 SessionState，不引用 AgentState 的任何诊断字段；
2. 不导入 main / llm_service / database，不读取 .env，不调用任何外部模型 API；
3. chat 节点第一版为规则式模拟回复，用于验证会话与 Checkpoint 机制；
4. checkpointer 通过 build_session_graph(checkpointer=...) 依赖注入：
   - 传 None 时图仍可正常运行，只是不具备跨调用记忆；
   - 传 InMemorySaver 时，相同 thread_id 的多次 invoke 会复用同一会话状态。

注意：InMemorySaver 仅用于原型与测试，进程退出后状态即丢失，
不代表已经实现重启后的持久化恢复。
"""

import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from agent.state import SessionMessage, SessionState

# 模拟回复统一附带的说明，避免让调用方误以为已接入真实模型
MOCK_REPLY_NOTICE = "当前为会话内核原型，尚未接入大模型与业务工具。"

# 闲聊类输入，仅用于生成可预期的模拟回复
_GREETING_TEXTS = {"你好", "您好", "hi", "hello", "在吗"}


def _now_iso() -> str:
    """返回 ISO 8601 格式的当前时间（UTC）。"""

    return datetime.now(timezone.utc).isoformat()


def _new_conversation_id() -> str:
    """生成会话 ID，例如 CONV-1A2B3C4D。"""

    return f"CONV-{uuid.uuid4().hex[:8].upper()}"


def _read_thread_id(config: RunnableConfig | None) -> str:
    """从 LangGraph 运行配置中安全读取 thread_id。

    配置可能不存在、不是字典或缺少 configurable，因此逐层判空。
    """

    if not isinstance(config, dict):
        return ""

    configurable = config.get("configurable")
    if not isinstance(configurable, dict):
        return ""

    thread_id = configurable.get("thread_id")
    return thread_id if isinstance(thread_id, str) else ""


def _find_last_user_message(
    messages: list[SessionMessage],
) -> SessionMessage | None:
    """从消息列表中倒序查找最后一条用户消息。"""

    for message in reversed(messages):
        if message.get("role") == "user":
            return message

    return None


def build_mock_reply(content: str) -> str:
    """根据用户输入生成确定性的模拟回复。

    第一版不接入模型，回复只用于验证会话机制，不含任何业务能力。
    """

    text = content.strip()

    if not text:
        return f"请描述你想处理的问题。{MOCK_REPLY_NOTICE}"

    if text.lower() in _GREETING_TEXTS:
        return f"你好，我是个人 Agent 的会话内核。{MOCK_REPLY_NOTICE}"

    if "？" in text or "?" in text:
        return f"已记录你的问题：{text} {MOCK_REPLY_NOTICE}"

    return f"已收到：{text} {MOCK_REPLY_NOTICE}"


def make_chat_node() -> Callable[..., dict]:
    """创建 chat 节点。

    节点行为：
    1. 从 State 中读取本轮及历史消息；
    2. 取最后一条 user 消息，生成模拟回复；
    3. 只返回本轮新增的 assistant 消息，历史消息由 Reducer 保留；
    4. 首轮写入 conversation_id / created_at，每轮刷新 updated_at。

    conversation_id 的取值优先级：
    已有 State 值 → 调用方传入的 thread_id → 新生成 ID。
    这样相同 thread_id 的会话始终归属同一个 conversation_id。
    """

    def chat_node(
        state: SessionState,
        config: RunnableConfig | None = None,
    ) -> dict:
        messages = [
            message
            for message in (state.get("messages") or [])
            if isinstance(message, dict)
        ]

        now = _now_iso()

        conversation_id = (
            state.get("conversation_id")
            or _read_thread_id(config)
            or _new_conversation_id()
        )
        created_at = state.get("created_at") or now

        last_user_message = _find_last_user_message(messages)
        if last_user_message is None:
            reply = f"请先告诉我你想处理的问题。{MOCK_REPLY_NOTICE}"
        else:
            reply = build_mock_reply(str(last_user_message.get("content") or ""))

        assistant_message: SessionMessage = {
            "role": "assistant",
            "content": reply,
            "created_at": now,
        }

        return {
            "conversation_id": conversation_id,
            "created_at": created_at,
            "updated_at": now,
            # 只返回本轮新增消息；历史消息由 operator.add Reducer 保留
            "messages": [assistant_message],
        }

    chat_node.__name__ = "chat_node"
    return chat_node


def build_session_graph(
    checkpointer: Any | None = None,
    *,
    chat_node: Any | None = None,
) -> CompiledStateGraph:
    """创建并编译通用会话图。

    参数：
    - checkpointer：可选的 LangGraph Checkpointer；传 None 时图仍可运行，
      但不会跨 invoke 保留状态。原型与测试推荐注入 InMemorySaver。

    调用示例：

        saver = InMemorySaver()
        graph = build_session_graph(checkpointer=saver)
        graph.invoke(
            {"messages": [{"role": "user", "content": "你好", ...}]},
            config={"configurable": {"thread_id": "SESSION-1"}},
        )
    """

    graph = StateGraph(SessionState)
    # chat_node 可注入：默认是模拟回复（离线可测），
    # 传 agent.llm_chat.make_llm_chat_node() 就变成真实模型
    graph.add_node("chat", chat_node if chat_node is not None else make_chat_node())
    graph.add_edge(START, "chat")
    graph.add_edge("chat", END)

    return graph.compile(checkpointer=checkpointer)


def chat(
    thread_id: str,
    text: str,
    *,
    root=None,
    node=None,
) -> list[dict]:
    """带持久化记忆的一轮对话。

    这是会话记忆的对外入口，任何调用方（CLI / HTTP / Bot）都用它：
        读记忆 → 调图 → 写记忆

    参数：
    - thread_id：会话标识，相同 id 共享记忆
    - text：这一轮用户说的话
    - root：记忆存放目录，默认 sessions/（测试时传临时目录）

    返回：这一轮结束后的完整消息列表（含历史）
    """
    from agent import memory

    memory_root = root if root is not None else memory.DEFAULT_ROOT

    history = memory.load(thread_id, memory_root)
    incoming = list(history) + [
        {"role": "user", "content": text, "created_at": _now_iso()}
    ]

    graph = build_session_graph(chat_node=node)
    result = graph.invoke({"messages": incoming})

    messages = result.get("messages", [])
    memory.save(thread_id, messages, memory_root)

    return messages


__all__ = [
    "MOCK_REPLY_NOTICE",
    "build_mock_reply",
    "build_session_graph",
    "chat",
    "make_chat_node",
]
