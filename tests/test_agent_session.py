"""TASK-006：通用会话内核与 Checkpoint 原型测试。

测试约束：
- 只使用 agent.session_graph 与 SessionState；
- 不调用真实 DeepSeek API，不读取 .env，不访问数据库；
- Checkpoint 使用 InMemorySaver（仅进程内有效，不代表持久化）。
"""

import os
import subprocess
import sys
from pathlib import Path
from typing import get_type_hints

from langgraph.checkpoint.memory import InMemorySaver

from agent.graph import build_graph
from agent.session_graph import MOCK_REPLY_NOTICE, build_session_graph
from agent.state import AgentState, SessionState

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# 会话图初始化时不应出现的 LCJ 业务节点
LCJ_NODES = {"triage", "llm_analyze", "investigate", "evidence_review"}


def user_message(
    content: str,
    created_at: str = "2026-11-12T10:00:00+08:00",
) -> dict:
    """构造一条用户消息。"""

    return {"role": "user", "content": content, "created_at": created_at}


def invoke_once(graph, content: str, thread_id: str | None = None, **kwargs):
    """按需携带 thread_id 调用会话图。"""

    payload = {"messages": [user_message(content, **kwargs)]}
    if thread_id is None:
        return graph.invoke(payload)

    return graph.invoke(
        payload,
        config={"configurable": {"thread_id": thread_id}},
    )


def roles(result: dict) -> list[str]:
    return [message["role"] for message in result["messages"]]


def contents(result: dict) -> list[str]:
    return [message["content"] for message in result["messages"]]


def test_session_graph_runs_without_checkpointer():
    """1. 不传 checkpointer 时，会话图仍可独立运行。"""

    graph = build_session_graph()
    result = invoke_once(graph, "你好")

    assert roles(result) == ["user", "assistant"]
    assert MOCK_REPLY_NOTICE in result["messages"][-1]["content"]
    assert result["conversation_id"].startswith("CONV-")
    assert result["created_at"] == result["updated_at"]


def test_session_graph_runs_with_inmemory_saver():
    """2. 注入 InMemorySaver 后，会话图可以正常运行。"""

    graph = build_session_graph(checkpointer=InMemorySaver())
    result = invoke_once(graph, "今天天气怎么样？", thread_id="SESSION-A")

    assert roles(result) == ["user", "assistant"]
    assert "已记录你的问题" in result["messages"][-1]["content"]
    # 显式传入 thread_id 时，会话 ID 与之一致，便于排查
    assert result["conversation_id"] == "SESSION-A"


def test_same_thread_keeps_history():
    """3. 相同 thread_id 连续两次调用，历史消息能够保留。"""

    graph = build_session_graph(checkpointer=InMemorySaver())

    first = invoke_once(graph, "你好", thread_id="SESSION-B")
    second = invoke_once(
        graph,
        "我想整理一下今天的任务",
        thread_id="SESSION-B",
        created_at="2026-11-12T10:01:00+08:00",
    )

    assert roles(first) == ["user", "assistant"]
    assert roles(second) == ["user", "assistant", "user", "assistant"]
    assert contents(second)[0] == "你好"
    assert contents(second)[2] == "我想整理一下今天的任务"

    # 会话元信息在第二轮保持稳定
    assert second["conversation_id"] == "SESSION-B"
    assert second["created_at"] == first["created_at"]
    assert second["updated_at"] >= first["updated_at"]


def test_different_threads_are_isolated():
    """4. 不同 thread_id 之间不能互相读取消息。"""

    graph = build_session_graph(checkpointer=InMemorySaver())

    invoke_once(graph, "我是会话一的用户", thread_id="SESSION-ONE")
    invoke_once(graph, "我是会话二的用户", thread_id="SESSION-TWO")

    one = graph.get_state(
        {"configurable": {"thread_id": "SESSION-ONE"}}
    ).values
    two = graph.get_state(
        {"configurable": {"thread_id": "SESSION-TWO"}}
    ).values

    assert len(one["messages"]) == 2
    assert len(two["messages"]) == 2
    assert contents(one)[0] == "我是会话一的用户"
    assert contents(two)[0] == "我是会话二的用户"
    assert "我是会话二的用户" not in contents(one)
    assert "我是会话一的用户" not in contents(two)
    assert one["conversation_id"] == "SESSION-ONE"
    assert two["conversation_id"] == "SESSION-TWO"


def test_messages_are_not_duplicated():
    """5. 多轮对话不会重复追加，也不覆盖历史消息。"""

    graph = build_session_graph(checkpointer=InMemorySaver())

    invoke_once(graph, "第一轮", thread_id="SESSION-C")
    invoke_once(
        graph,
        "第二轮",
        thread_id="SESSION-C",
        created_at="2026-11-12T10:02:00+08:00",
    )
    result = invoke_once(
        graph,
        "第三轮",
        thread_id="SESSION-C",
        created_at="2026-11-12T10:03:00+08:00",
    )

    assert len(result["messages"]) == 6
    assert roles(result) == [
        "user",
        "assistant",
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert contents(result)[0::2] == ["第一轮", "第二轮", "第三轮"]
    # 每条 assistant 回复各出现一次，没有被重复写入
    assistant_texts = contents(result)[1::2]
    assert len(assistant_texts) == len(set(assistant_texts)) == 3


def test_session_state_does_not_pollute_agent_state():
    """6. SessionState 与 AgentState 互不污染，独立图也互不依赖。"""

    agent_keys = set(get_type_hints(AgentState, include_extras=True))
    session_keys = set(get_type_hints(SessionState, include_extras=True))

    assert agent_keys.isdisjoint(
        {"conversation_id", "messages", "created_at", "updated_at"}
    )
    assert session_keys.isdisjoint(
        {"issue", "rule_analysis", "llm_analysis", "evidence", "evidence_review"}
    )

    session_nodes = set(build_session_graph().get_graph().nodes)
    assert LCJ_NODES.isdisjoint(session_nodes)
    assert "chat" in session_nodes

    # 原有诊断图仍可独立构建，节点集合不受会话内核影响
    lcj_graph = build_graph()
    lcj_nodes = set(lcj_graph.get_graph().nodes)
    assert LCJ_NODES <= lcj_nodes
    assert "chat" not in lcj_nodes


def test_session_graph_imports_no_business_modules_in_subprocess():
    """7. 导入并运行会话图不会加载 main / llm_service / database / openai。"""

    code = (
        "import sys; "
        "from agent.session_graph import build_session_graph; "
        "graph = build_session_graph(); "
        "graph.invoke({'messages': [{'role': 'user', 'content': '你好', "
        "'created_at': '2026-11-12T10:00:00+08:00'}]}); "
        "assert 'main' not in sys.modules; "
        "assert 'llm_service' not in sys.modules; "
        "assert 'database' not in sys.modules; "
        "assert 'openai' not in sys.modules"
    )

    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    subprocess.run(
        [sys.executable, "-c", code],
        cwd=PROJECT_ROOT,
        env=env,
        check=True,
    )


def test_chat_node_does_not_call_external_services():
    """8. chat 节点只做规则式模拟回复，不发起任何外部调用。"""

    graph = build_session_graph()
    result = invoke_once(graph, "帮我查一下昨天直播数据")

    reply = result["messages"][-1]["content"]
    assert result["messages"][-1]["role"] == "assistant"
    assert MOCK_REPLY_NOTICE in reply
    # 模拟回复明确声明未接入模型，且不回显任何密钥类内容
    assert "大模型" in reply
    assert "sk-" not in reply
