import json
from llm_service import analyze_with_llm

result = analyze_with_llm(
    system_name="LCJ",
    content="日历跨天后直播数据不显示，但前一天的数据正常",
)

print("===== 模型服务测试成功 =====")
print(json.dumps(result, ensure_ascii=False, indent=2))
