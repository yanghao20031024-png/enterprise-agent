"""验证：记忆是否真的被模型"用上"了。

三个实验，同一个会话：
1. 告诉模型名字（存进记忆）
2. 带记忆问名字  → 应该答得出
3. 不带记忆问名字 → 应该答不出

这就是"存下来"和"用起来"的区别。
"""

import os

from dotenv import load_dotenv
from openai import OpenAI

from agent import memory

THREAD_ID = "SESSION-REAL"
MODEL = "deepseek-chat"

load_dotenv()

client = OpenAI(
    api_key=os.getenv("DEEPSEEK_API_KEY"),
    base_url="https://api.deepseek.com",
)


def ask(question: str, *, use_memory: bool) -> str:
    """问模型一个问题；use_memory 决定是否把历史带上。"""
    history = memory.load(THREAD_ID) if use_memory else []

    messages = [
        {"role": "system", "content": "你是一个简洁的助手，请用一句中文回答。"},
        *history,
        {"role": "user", "content": question},
    ]

    response = client.chat.completions.create(
        model=MODEL,
        messages=messages,
        temperature=0,
    )

    return (response.choices[0].message.content or "").strip()


def remember(question: str, answer: str) -> None:
    """把这一轮对话写进记忆。"""
    messages = memory.load(THREAD_ID)
    messages.append({"role": "user", "content": question})
    messages.append({"role": "assistant", "content": answer})
    memory.save(THREAD_ID, messages)


# ---------------------------------------------------------------- 实验开始

memory.clear(THREAD_ID)
print("已清空记忆\n")

print("【第 1 步】告诉模型名字（会写进记忆）")
answer = ask("我叫杨浩，请记住", use_memory=True)
remember("我叫杨浩，请记住", answer)
print("模型回答：", answer)
print(f"当前记忆条数：{len(memory.load(THREAD_ID))}\n")

print("【第 2 步】带着记忆问名字")
answer_with = ask("我叫什么名字", use_memory=True)
print("模型回答：", answer_with, "\n")

print("【第 3 步】不带记忆问同一个问题")
answer_without = ask("我叫什么名字", use_memory=False)
print("模型回答：", answer_without, "\n")

print("=" * 60)
print(f"带记忆：{answer_with}")
print(f"不带记忆：{answer_without}")
print("=" * 60)
