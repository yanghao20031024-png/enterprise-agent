
import json
import os

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

api_key = os.getenv("DEEPSEEK_API_KEY")

if not api_key:
    raise ValueError("未读取到 DEEPSEEK_API_KEY，请检查 .env 文件")

client = OpenAI(
    api_key=api_key,
    base_url="https://api.deepseek.com",
    timeout=30.0,
    max_retries=1,
)

SYSTEM_PROMPT = """
你是企业软件系统问题分析助手。

请只返回合法的 JSON，不要使用 Markdown 代码块。

必须包含以下字段：
- problem_summary：问题现象总结，字符串
- possible_modules：可能涉及的模块，字符串数组
- possible_causes：可能原因，字符串数组
- troubleshooting_steps：排查建议，字符串数组
- confirmed：布尔值

没有日志、数据库或其他证据证明原因时，
confirmed 必须为 false。

不得声称已经执行检查或修复。
排查建议必须具体、可执行。
"""


def analyze_with_llm(system_name: str, content: str) -> dict:
    """调用大模型分析企业系统问题，并校验返回结构。"""

    response = client.chat.completions.create(
        model="deepseek-flash",
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": f"系统：{system_name}\n问题：{content}",
            },
        ],
        stream=False,
    )

    answer = response.choices[0].message.content

    if not answer:
        raise ValueError("模型返回了空内容")

    data = json.loads(answer)

    required_fields = {
        "problem_summary": str,
        "possible_modules": list,
        "possible_causes": list,
        "troubleshooting_steps": list,
        "confirmed": bool,
    }

    for field, expected_type in required_fields.items():
        if field not in data:
            raise ValueError(f"模型输出缺少字段：{field}")

        # 使用 type 精确检查，避免 bool 被当成 int 等情况
        if type(data[field]) is not expected_type:
            raise ValueError(f"模型输出字段类型错误：{field}")

    for field in [
        "possible_modules",
        "possible_causes",
        "troubleshooting_steps",
    ]:
        if not all(isinstance(item, str) for item in data[field]):
            raise ValueError(f"{field} 必须是字符串数组")

    return data
