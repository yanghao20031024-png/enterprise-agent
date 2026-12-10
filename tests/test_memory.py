"""会话记忆的测试：累积、隔离、路径安全。

这些测试不用任何外部依赖（不连模型、不读 .env），
因为记忆的本质只是"存文件 / 读文件"，与模型无关。
"""

from agent import memory
from agent.session_graph import chat


def test_chat_accumulates_messages(tmp_path):
    """连续两轮，消息应该累积到 4 条。"""
    memory.clear("T-ACC", tmp_path)

    first = chat("T-ACC", "我叫杨浩", root=tmp_path)
    assert len(first) == 2

    second = chat("T-ACC", "我叫什么名字", root=tmp_path)
    assert len(second) == 4
    # 第一轮的话必须还在
    assert second[0]["content"] == "我叫杨浩"


def test_different_threads_are_isolated(tmp_path):
    """不同会话之间不能串味。"""
    memory.clear("T-A", tmp_path)
    memory.clear("T-B", tmp_path)

    chat("T-A", "A 的话", root=tmp_path)
    messages_b = chat("T-B", "B 的话", root=tmp_path)

    assert len(messages_b) == 2
    assert all("A 的话" != item["content"] for item in messages_b)


def test_path_traversal_blocked(tmp_path):
    """thread_id 含 ../ 时不能写到目录外面。"""
    memory.save("../../evil", [{"role": "user", "content": "x"}], tmp_path)

    files = list(tmp_path.glob("*.json"))
    assert len(files) == 1
    assert ".." not in files[0].name


def test_clear_removes_memory(tmp_path):
    memory.clear("T-C", tmp_path)
    chat("T-C", "记住我", root=tmp_path)
    assert len(memory.load("T-C", tmp_path)) == 2

    memory.clear("T-C", tmp_path)
    assert memory.load("T-C", tmp_path) == []
