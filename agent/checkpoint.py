"""诊断图的 Checkpoint 持久化。

两个要点（面试常考）：
1. checkpointer 在每个节点执行完后存一次状态快照，不是只在最后存一次；
   所以图跑到一半断了，也能从最后一个节点接着跑，而不是重跑。
2. 快照的 key 是 thread_id：同一个 thread_id 的多次调用共享同一份状态，
   不同 thread_id 互相隔离。本项目用 task_id 当 thread_id，一次诊断一个线程。

跟 /chat 的 sessions/<thread_id>.json 不是一套东西：
- sessions/*.json 是我们自己写的“把整段对话历史读出来、拼进提示词、再存回去”，
  只解决“下次带上历史”，不能从中断处继续执行；
- checkpointer 是 LangGraph 自带的机制，存的是图的完整状态（走到了哪个节点、
  每个通道的值），能从断点继续，这才是 Human-in-the-loop 的基础。

用法（SqliteSaver 是上下文管理器，用完就关连接）：

    with build_checkpointer() as saver:
        agent = ReadonlyAgent(gateway, checkpointer=saver)
        report = agent.run({...}, task_id=task_id)

    # 之后（哪怕是新进程）再打开同一个文件，状态还在：
    with build_checkpointer() as saver:
        saved = load_saved_state(saver, task_id)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from langgraph.checkpoint.sqlite import SqliteSaver

# 默认落盘位置：项目根目录。Railway 上每次重新部署文件会丢，
# 真正生产要换 PostgresSaver；这里先学会机制。
DEFAULT_CHECKPOINT_PATH = (
    Path(__file__).resolve().parent.parent / "checkpoints.sqlite"
)


def checkpoint_config(thread_id: str) -> dict[str, Any]:
    """把 thread_id 包成 LangGraph 运行配置。

    传给 graph.invoke(config=...) 之后，checkpointer 就用这个 thread_id
    当快照的 key。本项目传 task_id，一个诊断就是一个线程。
    """

    return {"configurable": {"thread_id": thread_id}}


def build_checkpointer(path: str | Path | None = None):
    """建一个 SqliteSaver（上下文管理器）。

    只能用 with 语句打开：退出时自动建表、关连接。
    path 不传就用默认的 checkpoints.sqlite。
    """

    target = Path(path) if path is not None else DEFAULT_CHECKPOINT_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    return SqliteSaver.from_conn_string(str(target))


def load_saved_state(
    checkpointer: SqliteSaver | None, thread_id: str
) -> dict[str, Any] | None:
    """按 thread_id 读回落盘的状态快照，读不到返回 None。

    这就是“断点续跑”的读口：图跑完后状态在文件里，换一个 Saver、
    换一个进程打开同一个文件，第一次留下的状态还在。
    checkpointer 为 None（图没接持久化）时直接返回 None。
    """

    if checkpointer is None:
        return None

    checkpoint = checkpointer.get(checkpoint_config(thread_id))
    if checkpoint is None:
        return None

    values = checkpoint.get("channel_values") or {}
    return dict(values)


__all__ = [
    "DEFAULT_CHECKPOINT_PATH",
    "build_checkpointer",
    "checkpoint_config",
    "load_saved_state",
]
