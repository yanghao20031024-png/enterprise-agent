"""直接复现 decide 的失败：用它真实的 context 调一次，打印真实异常。"""

from agent.llm_gateway import DeepSeekGateway
from agent.tool_policy import ToolPolicy
from tools.registry import build_default_registry

registry = build_default_registry()
policy = ToolPolicy(registry)
gateway = DeepSeekGateway()

context = {
    "user_input": {
        "system_name": "LCJ",
        "content": "上传图片时提示格式不支持",
    },
    "analysis_goal": "基于只读证据判断问题原因，不执行修复",
    "allowed_tools": [
        {
            "name": name,
            "description": policy.tool_descriptions().get(name, ""),
            "required_args": ["question"],
        }
        for name in policy.allowed_tools
    ],
    "previous_calls": [],
    "previous_results": [],
    "remaining_calls": 3,
}

print("可用工具：", [item["name"] for item in context["allowed_tools"]])
print()

try:
    decision = gateway.decide(context)
    print("成功：", decision)
except Exception as exc:
    print("失败类型：", type(exc).__name__)
    print("失败信息：", str(exc)[:1000])
