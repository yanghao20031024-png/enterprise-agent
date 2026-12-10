"""最简长期记忆：把某个会话的消息存成文件，下次读回来。

为什么先自己写一遍，而不是直接用 LangGraph 的 Checkpointer：
记忆的本质只有三件事——存什么、存哪、什么时候存。
自己写一遍，你就知道 Checkpointer 帮你做了什么、又限制了什么。

四个函数：
    load(thread_id)             读回历史
    save(thread_id, messages)   写回历史
    append(thread_id, message)  追加一条
    clear(thread_id)            清空（测试用）
"""

import json
from pathlib import Path

# 记忆存在哪。生产环境这里应该换成数据库。
DEFAULT_ROOT = Path("sessions")


def _path_for(thread_id: str, root: Path) -> Path:
    """把 thread_id 映射成文件路径。

    必须过滤非法字符：thread_id 来自外部，可能含 / 或 ..，
    直接拼进路径会造成"路径穿越"（写到预期之外的目录）。
    """
    safe = "".join(char for char in thread_id if char.isalnum() or char in "-_")

    if not safe:
        raise ValueError(f"非法的 thread_id：{thread_id!r}")

    return root / f"{safe}.json"


def load(thread_id: str, root: Path = DEFAULT_ROOT) -> list[dict]:
    """读回这个会话的历史消息；没有就返回空列表。"""
    path = _path_for(thread_id, root)

    if not path.exists():
        return []

    data = json.loads(path.read_text(encoding="utf-8"))

    if not isinstance(data, list):
        raise ValueError(f"记忆文件格式错误：{path}")

    return data


def save(thread_id: str, messages: list[dict], root: Path = DEFAULT_ROOT) -> None:
    """把整个消息列表写回磁盘。"""
    path = _path_for(thread_id, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(messages, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def append(thread_id: str, message: dict, root: Path = DEFAULT_ROOT) -> list[dict]:
    """追加一条消息并保存，返回追加后的完整列表。"""
    messages = load(thread_id, root)
    messages.append(message)
    save(thread_id, messages, root)
    return messages


def clear(thread_id: str, root: Path = DEFAULT_ROOT) -> None:
    """清空某个会话的记忆。"""
    path = _path_for(thread_id, root)
    path.unlink(missing_ok=True)
