import json
import os
from dotenv import load_dotenv
from openai import OpenAI

# 读取项目根目录中的 .env
load_dotenv()

api_key = os.getenv("DEEPSEEK_API_KEY")

if not api_key:
    raise ValueError("未读取到 DEEPSEEK_API_KEY，请检查 .env 文件")

# 创建 DeepSeek API 客户端
client = OpenAI(
    api_key=api_key,
    base_url="https://api.deepseek.com",
)


system_prompt = """
你是企业软件系统问题分析助手。

请分析用户提供的系统问题，并且只返回合法的 JSON。
不要使用 Markdown 代码块，不要在 JSON 前后添加解释文字。

JSON 必须包含以下字段：
- problem_summary：问题现象总结，字符串
- possible_modules：可能涉及的模块，字符串数组
- possible_causes：可能原因，字符串数组
- troubleshooting_steps：排查建议，字符串数组
- confirmed：布尔值；如果没有日志、数据库或其他证据证明原因，
  必须为 false

要求：
1. 只提供合理的可能原因，不得编造已执行的检查。
2. 排查建议必须具体、可执行。
3. 没有证据时，不能把推测写成已确认事实。
"""

user_problem = """
系统：LCJ
问题：日历跨天后直播数据不显示，但前一天的数据正常。
"""

response = client.chat.completions.create(
    model="deepseek-flash",
    messages=[
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_problem},
    ],
    stream=False,
)

answer = response.choices[0].message.content

# 将模型文本解析为 Python 字典
try:
    data = json.loads(answer)

    # 检查必要字段是否存在
    required_fields = [
        "problem_summary",
        "possible_modules",
        "possible_causes",
        "troubleshooting_steps",
        "confirmed",
    ]

    for field in required_fields:
        if field not in data:
            raise ValueError(f"缺少必要字段：{field}")

    if not isinstance(data["confirmed"], bool):
        raise ValueError("confirmed 必须是布尔值")

    print("===== 结构化分析结果 =====")
    print(json.dumps(data, ensure_ascii=False, indent=2))

except (json.JSONDecodeError, ValueError) as exc:
    print("模型输出不符合要求：", exc)
    print("原始模型输出：", answer)
