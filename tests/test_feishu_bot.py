"""飞书机器人接入测试：回调校验、单聊/群聊、去重、非文本、发送降级。

全部离线：聊天逻辑与发送函数用 monkeypatch 替换，不碰真实飞书与模型。
"""

import json
import os

# main.py import 时 llm_service 要求有 key；测试只用假值，不发真实请求
os.environ.setdefault("DEEPSEEK_API_KEY", "test-only-not-a-real-key")

import pytest
from fastapi.testclient import TestClient

import feishu_bot
import main

TOKEN = "test-verification-token"


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("FEISHU_VERIFICATION_TOKEN", TOKEN)
    monkeypatch.delenv("FEISHU_ENCRYPT_KEY", raising=False)
    monkeypatch.delenv("FEISHU_BOT_OPEN_ID", raising=False)
    feishu_bot.clear_seen_messages()
    return TestClient(main.app)


@pytest.fixture()
def sent(monkeypatch):
    """记录发送调用，并把聊天逻辑换成确定性假回复。"""
    calls = []
    monkeypatch.setattr(
        feishu_bot,
        "send_text_message",
        lambda chat_id, text: calls.append((chat_id, text)) or True,
    )
    monkeypatch.setattr(
        main, "_run_chat_reply", lambda thread_id, text: f"回复[{thread_id}]:{text}"
    )
    return calls


def _message_payload(
    *,
    text="你好",
    chat_type="p2p",
    message_type="text",
    message_id="om_test_1",
    chat_id="oc_test_chat",
    mentions=None,
    token=TOKEN,
):
    message = {
        "message_id": message_id,
        "chat_id": chat_id,
        "chat_type": chat_type,
        "message_type": message_type,
        "content": json.dumps({"text": text}, ensure_ascii=False),
    }
    if mentions is not None:
        message["mentions"] = mentions
    return {
        "schema": "2.0",
        "header": {"event_type": "im.message.receive_v1", "token": token},
        "event": {
            "sender": {"sender_id": {"open_id": "ou_user"}},
            "message": message,
        },
    }


# ── url_verification ──────────────────────────────────────────


def test_url_verification_success(client):
    resp = client.post(
        "/feishu/event",
        json={"type": "url_verification", "challenge": "abc123", "token": TOKEN},
    )
    assert resp.status_code == 200
    assert resp.json() == {"challenge": "abc123"}


def test_url_verification_wrong_token(client):
    resp = client.post(
        "/feishu/event",
        json={"type": "url_verification", "challenge": "abc123", "token": "wrong"},
    )
    assert resp.status_code == 401


def test_unconfigured_token_fail_closed(client, monkeypatch):
    monkeypatch.delenv("FEISHU_VERIFICATION_TOKEN", raising=False)
    resp = client.post(
        "/feishu/event",
        json={"type": "url_verification", "challenge": "abc123", "token": TOKEN},
    )
    assert resp.status_code == 503
    assert "FEISHU_VERIFICATION_TOKEN" in resp.json()["detail"]


def test_encrypted_payload_rejected_with_hint(client):
    resp = client.post("/feishu/event", json={"encrypt": "ciphertext"})
    assert resp.status_code == 400
    assert "关闭事件加密" in resp.json()["detail"]


# ── 单聊 / 群聊 ───────────────────────────────────────────────


def test_p2p_text_message_triggers_reply(client, sent):
    resp = client.post("/feishu/event", json=_message_payload(text="订单为什么没发货"))
    assert resp.status_code == 200
    assert sent == [("oc_test_chat", "回复[feishu-oc_test_chat]:订单为什么没发货")]


def test_group_without_mention_ignored(client, sent):
    resp = client.post(
        "/feishu/event",
        json=_message_payload(chat_type="group", mentions=[]),
    )
    assert resp.status_code == 200
    assert sent == []


def test_group_with_mention_processed_and_at_stripped(client, sent):
    mentions = [{"key": "@_user_1", "id": {"open_id": "ou_bot"}, "name": "诊断助手"}]
    resp = client.post(
        "/feishu/event",
        json=_message_payload(
            text="@_user_1 帮我查一下库存",
            chat_type="group",
            mentions=mentions,
        ),
    )
    assert resp.status_code == 200
    assert sent == [("oc_test_chat", "回复[feishu-oc_test_chat]:帮我查一下库存")]


def test_group_mention_other_person_ignored_when_bot_id_configured(
    client, sent, monkeypatch
):
    monkeypatch.setenv("FEISHU_BOT_OPEN_ID", "ou_bot")
    mentions = [{"key": "@_user_1", "id": {"open_id": "ou_someone_else"}}]
    resp = client.post(
        "/feishu/event",
        json=_message_payload(chat_type="group", mentions=mentions),
    )
    assert resp.status_code == 200
    assert sent == []


# ── 去重 / 非文本 / 降级 ──────────────────────────────────────


def test_duplicate_message_id_processed_once(client, sent):
    payload = _message_payload(message_id="om_dup")
    assert client.post("/feishu/event", json=payload).status_code == 200
    assert client.post("/feishu/event", json=payload).status_code == 200
    assert len(sent) == 1


def test_non_text_message_polite_reply_no_crash(client, sent):
    resp = client.post(
        "/feishu/event", json=_message_payload(message_type="image")
    )
    assert resp.status_code == 200
    assert len(sent) == 1
    assert "文本消息" in sent[0][1]


def test_send_without_app_credentials_degrades(monkeypatch):
    monkeypatch.delenv("FEISHU_APP_ID", raising=False)
    monkeypatch.delenv("FEISHU_APP_SECRET", raising=False)
    feishu_bot._token_cache.update({"value": "", "expires_at": 0.0})
    assert feishu_bot.send_text_message("oc_test_chat", "你好") is False


def test_wrong_token_event_rejected(client, sent):
    resp = client.post("/feishu/event", json=_message_payload(token="wrong"))
    assert resp.status_code == 401
    assert sent == []
