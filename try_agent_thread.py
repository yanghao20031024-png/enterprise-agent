"""在线程里跑一次诊断，复现 HTTP 的调用环境。

HTTP 请求是在线程池里执行的，和主线程可能有区别（比如环境变量、
dotenv 查找路径、sqlite 连接线程限制）。这里直接在线程里跑，把真实异常打出来。
"""

from concurrent.futures import ThreadPoolExecutor


def diagnose() -> dict:
    from agent.llm_gateway import DeepSeekGateway
    from agent.readonly_agent import ReadonlyAgent

    gateway = DeepSeekGateway()
    agent = ReadonlyAgent(gateway=gateway)

    report = agent.run(
        {"system_name": "LCJ", "content": "上传图片时提示格式不支持"}
    )

    report["_calls"] = len(gateway.calls)
    return report


with ThreadPoolExecutor(max_workers=1) as pool:
    result = pool.submit(diagnose).result()

print("执行状态：", result["execution_status"])
print("证据状态：", result["evidence_status"])
print("工具调用：", [item["tool_name"] for item in result["tool_calls"]])
print("模型调用：", result["_calls"])
print("error   ：", result.get("error"))
print("termination_reason：", result.get("termination_reason"))
