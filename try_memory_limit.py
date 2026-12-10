"""实验：长上下文里，关键信息放在不同位置，模型还记不记得。

做法：
- 先告诉模型一句关键信息（"我叫杨浩"）
- 中间塞 N 轮无关闲聊
- 最后问"我叫什么名字"

对比三种位置：
1. 关键信息在最前面（离问题远）
2. 关键信息在中间
3. 关键信息在最后（离问题最近）

观察：位置越远，模型越容易漏掉。
"""

import os

from dotenv import load_dotenv
from openai import OpenAI

MODEL = "deepseek-chat"
KEY = "我叫杨浩，请记住我的名字。"

load_dotenv()
client = OpenAI(
    api_key=os.getenv("DEEPSEEK_API_KEY"),
    base_url="https://api.deepseek.com",
)


def make_filler(rounds: int) -> list[dict]:
    """造 N 轮无关闲聊，模拟长对话。"""
    topics = [
        ("今天天气怎么样", "今天多云，气温 18 到 25 度。"),
        ("推荐一部电影", "可以看《肖申克的救赎》，评分很高。"),
        ("怎么学英语", "每天背十个单词，坚持三个月。"),
        ("程序员要注意什么", "注意休息，别久坐。"),
        ("晚饭吃什么好", "可以吃点清淡的，比如青菜豆腐。"),
    ]

    messages: list[dict] = []
    for index in range(rounds):
        question, answer = topics[index % len(topics)]
        messages.append({"role": "user", "content": f"{question}（第 {index + 1} 次问）"})
        messages.append({"role": "assistant", "content": answer})

    return messages


def ask(messages: list[dict]) -> str:
    response = client.chat.completions.create(
        model=MODEL,
        messages=[
            {"role": "system", "content": "请用一句简短的中文回答。"},
            *messages,
        ],
        temperature=0,
    )
    return (response.choices[0].message.content or "").strip()


FILLER_ROUNDS = 10
QUESTION = {"role": "user", "content": "我叫什么名字？"}
KEY_MSG = {"role": "user", "content": KEY}

filler = make_filler(FILLER_ROUNDS)

cases = {
    "关键信息在最前面": [KEY_MSG, *filler, QUESTION],
    "关键信息在中间": [*filler[: len(filler) // 2], KEY_MSG, *filler[len(filler) // 2 :], QUESTION],
    "关键信息在最后面": [*filler, KEY_MSG, QUESTION],
    "没有关键信息（对照）": [*filler, QUESTION],
}

print(f"每组夹带 {FILLER_ROUNDS} 轮无关闲聊（共 {len(filler)} 条消息）\n")

for label, messages in cases.items():
    answer = ask(messages)
    hit = "杨浩" in answer
    print(f"【{label}】")
    print(f"  消息条数：{len(messages)}")
    print(f"  模型回答：{answer}")
    print(f"  是否记得：{'记得' if hit else '不记得'}")
    print()
