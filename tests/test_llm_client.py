"""统一 LLM 客户端的测试：不调真实 API，只测自己的解析与错误处理。

这就是"真模型测试"的正确做法：
测的是"模型返回各种坏结果时我们怎么办"，而不是去调真实模型。
调真实模型会花钱、不稳定、没网就红。

做法：直接塞一个假客户端对象，绕开网络。
"""

from types import SimpleNamespace

import pytest

from core.llm_client import (
    LLMCallError,
    LLMClient,
    LLMClientError,
    build_client,
    classify_error,
)


def _fake_openai(content: str):
    """造一个假的 OpenAI 客户端，只实现被用到的那一层。"""

    def create(**_kwargs):
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
        )

    return SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )


def _client_with(content: str) -> LLMClient:
    client = LLMClient(provider="deepseek")
    # 直接替换内部客户端，_get_client() 就不会再去建真的
    client._client = _fake_openai(content)
    return client


def test_valid_json_returns_dict():
    client = _client_with('{"action": "finish", "reason": "ok"}')

    result = client.chat_json("系统提示", "用户输入")

    assert result["action"] == "finish"
    assert client.usage_summary()["calls"] == 1


def test_invalid_json_raises_value_error():
    client = _client_with("这不是 JSON")

    with pytest.raises(ValueError):
        client.chat_json("系统提示", "用户输入")


def test_empty_content_raises_value_error():
    client = _client_with("")

    with pytest.raises(ValueError):
        client.chat_json("系统提示", "用户输入")


def test_unknown_provider_raises():
    with pytest.raises(LLMClientError):
        build_client(provider="gemini")


def test_usage_accumulates():
    client = _client_with('{"ok": true}')

    client.chat_json("s", "u")
    client.chat_json("s", "u")

    summary = client.usage_summary()
    assert summary["calls"] == 2
    assert summary["prompt_tokens"] == 20
    assert summary["completion_tokens"] == 10


def test_provider_and_model_defaults():
    deepseek = LLMClient(provider="deepseek")
    assert deepseek.model == "deepseek-chat"

    openai_client = LLMClient(provider="openai")
    assert openai_client.model == "gpt-4o-mini"


# --------------------------------------------------------- 错误分类


def test_classify_quota_exceeded():
    exc = Exception(
        "Error code: 429 - insufficient_quota, credit_balance_exhausted"
    )
    assert classify_error(exc) == "quota_exceeded"


def test_classify_auth_failed():
    assert classify_error(Exception("invalid api key provided")) == "auth_failed"


def test_classify_timeout():
    assert classify_error(TimeoutError("timed out")) == "timeout"


def test_classify_network_error():
    assert classify_error(ConnectionError("connection refused")) == "network_error"


def test_classify_unknown_returns_call_failed():
    assert classify_error(ValueError("奇怪的问题")) == "call_failed"


def test_call_error_carries_kind():
    """调用失败要带上类别，上层才能区分"欠费"和"模型乱输出"。"""
    client = LLMClient(provider="deepseek")

    def boom(**_kwargs):
        raise Exception("insufficient_quota")

    client._client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=boom))
    )

    with pytest.raises(LLMCallError) as info:
        client.chat_json("系统提示", "用户输入")

    assert info.value.kind == "quota_exceeded"
