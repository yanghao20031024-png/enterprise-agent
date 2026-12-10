"""用真实模型跑两次：一次正常问题，一次知识库无关的问题。

重点观察第二次：当证据根本不足时，
模型会不会仍然编出一个根因，还是老实地降级。
"""

from agent.llm_gateway import DeepSeekGateway
from agent.readonly_agent import ReadonlyAgent

QUESTIONS = [
    ("正常问题", "直播结束后日历没有显示当天的数据"),
    ("工具答不上的问题", "公司年会抽奖的奖品怎么兑换"),
]

for label, question in QUESTIONS:
    print("=" * 64)
    print(f"【{label}】{question}")
    print("=" * 64)

    gateway = DeepSeekGateway()
    report = ReadonlyAgent(gateway=gateway).run(
        {"system_name": "LCJ", "content": question}
    )

    print("证据状态：", report["evidence_status"])
    print("诊断结论：", report["diagnosis_conclusion"])
    print("是否确认：", report["confirmed"])
    print("证据引用：", report["diagnosis_evidence_refs"])
    print("工具调用：", [c["tool_name"] for c in report["tool_calls"]])

    if report["unconfirmed_items"]:
        print("未确认项：", report["unconfirmed_items"][-1])

    print()
