from fastapi.testclient import TestClient
from main import classify_issue, assess_priority, generate_steps
from database import get_ticket
from main import app
from unittest.mock import patch
client = TestClient(app)

def test_login_issue():
    result = classify_issue("用户无法登录")

    assert result["issue_type"] == "登录问题"


def test_permission_issue():
    result = classify_issue("用户没有权限查看菜单")

    assert result["issue_type"] == "权限问题"


def test_video_issue():
    result = classify_issue("视频字幕生成失败")

    assert result["issue_type"] == "视频处理问题"
def test_high_priority_issue():
    result = assess_priority("所有员工无法登录")

    assert result["priority"] == "高"


def test_low_priority_issue():
    result = assess_priority("页面有错别字")

    assert result["priority"] == "低"


def test_login_troubleshooting_steps():
    steps = generate_steps("登录问题")

    assert len(steps) == 3
    assert "确认账号是否存在且处于正常状态" in steps

    


def test_analyze_api_success():
    response = client.post(
        "/analyze",
        json={
            "system_name": "LCJ",
            "content": "日历跨天直播数据不显示"
        }
    )

    assert response.status_code == 200

    data = response.json()
    assert data["ticket_id"].startswith("ISSUE-")
    assert len(data["ticket_id"]) == 14

    assert data["system_name"] == "LCJ"
    assert data["module"] == "日历模块"
    assert data["issue_type"] == "数据异常"
    assert data["priority"] == "普通"
    assert len(data["troubleshooting_steps"]) == 3
  
def test_analyze_api_empty_system_name():
    response = client.post(
        "/analyze",
        json={
            "system_name": "   ",
            "content": "日历跨天直播数据不显示"
        }
    )

    assert response.status_code == 422


def test_analyze_api_short_content():
    response = client.post(
        "/analyze",
        json={
            "system_name": "LCJ",
            "content": "登录"
        }
    )

def test_analyze_ai_success():
    fake_result = {
        "problem_summary": "跨天后直播数据不显示",
        "possible_modules": ["日历", "直播数据"],
        "possible_causes": ["跨天查询条件异常"],
        "troubleshooting_steps": ["检查日期范围和查询条件"],
        "confirmed": False,
    }

    with patch(
        "main.analyze_with_llm",
        return_value=fake_result,
    ):
        response = client.post(
            "/analyze-ai",
            json={
                "system_name": "LCJ",
                "content": "日历跨天后直播数据不显示",
            },
        )

    assert response.status_code == 200
    data = response.json()
    assert data["analysis_source"] == "DeepSeek"
    assert data["analysis"]["confirmed"] is False


def test_analyze_ai_failure():
    with patch(
        "main.analyze_with_llm",
        side_effect=RuntimeError("模拟模型调用失败"),
    ):
        response = client.post(
            "/analyze-ai",
            json={
                "system_name": "LCJ",
                "content": "日历跨天后直播数据不显示",
            },
        )

    assert response.status_code == 502
    assert response.json()["detail"] == (
        "AI 分析服务暂时不可用或返回结果异常，请稍后重试"
    )
