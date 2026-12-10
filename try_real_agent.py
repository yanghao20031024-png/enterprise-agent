"""用真实模型跑两次，并统计每次诊断的成本。

观察重点：
1. 正常问题 vs 无关问题，调用次数差多少；
2. 输入 token 和输出 token 哪个是大头；
3. 一次诊断大约花多少钱、耗时多久。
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

    usage = gateway.usage_summary()
    print("\n逐次调用（看输入 token 是不是在涨）：")
    for index, call in enumerate(gateway.calls, start=1):
        print(
            f"  第 {index} 次：输入 {call['prompt_tokens']:>5}  "
            f"输出 {call['completion_tokens']:>3}  "
            f"耗时 {call['latency_ms'] / 1000:.1f}s"
        )

    print("\n成本：")
    print(f"  模型调用次数   {usage['calls']}")
    print(f"  输入 tokens    {usage['prompt_tokens']}")
    print(f"  输出 tokens    {usage['completion_tokens']}")
    print(f"  总 tokens      {usage['total_tokens']}")
    print(f"  累计耗时       {usage['latency_ms'] / 1000:.1f} 秒")
    print(f"  估算费用       ￥{usage['estimated_cost_cny']:.6f}")
    print()
