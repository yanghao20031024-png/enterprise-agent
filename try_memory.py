"""演示：用自己实现的 memory 模块，实现跨进程记忆。

用法：
    python try_memory.py 我叫杨浩
    python try_memory.py 我叫什么名字
    python try_memory.py --clear        # 清空记忆

两次是独立进程。第二次应该能看到第一次说过的话。
"""

import sys

from agent import memory
from agent.session_graph import build_session_graph

THREAD_ID = "SESSION-DEMO"

args = sys.argv[1:]

if args and args[0] == "--clear":
    memory.clear(THREAD_ID)
    print("已清空记忆")
    raise SystemExit(0)

text = args[0] if args else "你好"

# ① 调用前：读回历史
history = memory.load(THREAD_ID)
print(f"读回历史：{len(history)} 条")

# ② 把「历史 + 本次输入」一起送进图
incoming = list(history) + [{"role": "user", "content": text}]

graph = build_session_graph()  # 不传 checkpointer，状态完全由我们手动喂进去
result = graph.invoke({"messages": incoming})

# ③ 调用后：写回磁盘
messages = result.get("messages", [])
memory.save(THREAD_ID, messages)

print(f"本轮输入：{text}")
print(f"保存后共 {len(messages)} 条消息：")
for item in messages:
    print(f"  [{item['role']:<9}] {str(item['content'])[:46]}")

remembered = any("杨浩" in str(item.get("content", "")) for item in history)
print(f"\n历史里是否记得「杨浩」：{'记得' if remembered else '不记得'}")
