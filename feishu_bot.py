"""飞书机器人接入（第一版：明文事件 + Verification Token 校验）。

链路：飞书事件订阅把消息 POST 到 /feishu/event → 本模块解析、去重、
判断是否需要响应 → 复用现有聊天逻辑生成回复 → 调飞书发送消息 API 发回。

设计约束：
- 不引入新依赖，HTTP 用标准库 urllib（与 tools/rag_tool.py 一致）。
- 未配置 App ID / Secret 时发送降级为记录日志，绝不抛异常到回调。
- 事件加密（Encrypt Key 解密）第一版不支持：回调层会明确报错提示关闭加密；
  这里只做可选的签名校验（X-Lark-Signature），防伪造请求。
"""

import hashlib
import hmac
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from collections.abc import Callable

logger = logging.getLogger(__name__)

FEISHU_API_BASE = "https://open.feishu.cn/open-apis"
HTTP_TIMEOUT_SECONDS = 10
MAX_REPLY_CHARS = 4000
NON_TEXT_REPLY = "抱歉，我现在只能处理文本消息，请把问题用文字发给我。"

# ── 消息去重（内存版，带上限清理）──────────────────────────────
# 飞书在回调超时/失败时会重试同一事件，message_id 相同。
# 内存去重只防同一进程内的重试；多实例部署需换 Redis 等共享存储。
_MAX_SEEN_MESSAGES = 1000
_seen_message_ids: OrderedDict[str, None] = OrderedDict()
_seen_lock = threading.Lock()


def mark_message_seen(message_id: str) -> bool:
    """登记 message_id。首次返回 True，重复返回 False。"""
    if not message_id:
        return True
    with _seen_lock:
        if message_id in _seen_message_ids:
            return False
        _seen_message_ids[message_id] = None
        while len(_seen_message_ids) > _MAX_SEEN_MESSAGES:
            _seen_message_ids.popitem(last=False)
        return True


def clear_seen_messages() -> None:
    """清空去重记录（测试用）。"""
    with _seen_lock:
        _seen_message_ids.clear()


# ── 签名校验（可选，配置了 FEISHU_ENCRYPT_KEY 时）──────────────

def verify_signature(
    timestamp: str, nonce: str, raw_body: bytes, signature: str
) -> bool:
    """校验 X-Lark-Signature。

    飞书算法：SHA256(timestamp + nonce + encrypt_key + 原始请求体) 的十六进制。
    必须用原始字节算，不能先 json 解析再拼回去。
    """
    encrypt_key = os.getenv("FEISHU_ENCRYPT_KEY", "").strip()
    if not encrypt_key:
        return True  # 未配置加密密钥时不做签名校验，靠 Verification Token 把关
    if not (timestamp and nonce and signature):
        return False
    digest = hashlib.sha256(
        timestamp.encode("utf-8")
        + nonce.encode("utf-8")
        + encrypt_key.encode("utf-8")
        + raw_body
    ).hexdigest()
    return hmac.compare_digest(digest, signature)


# ── 发送消息（tenant_access_token 缓存 + 降级）─────────────────

_token_cache: dict = {"value": "", "expires_at": 0.0}
_token_lock = threading.Lock()


def _post_json(url: str, payload: dict, headers: dict | None = None) -> dict:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8", **(headers or {})},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


def _get_tenant_access_token() -> str:
    """换取并缓存 tenant_access_token，过期前 60 秒刷新。失败返回空串。"""
    now = time.time()
    with _token_lock:
        if _token_cache["value"] and _token_cache["expires_at"] - 60 > now:
            return _token_cache["value"]

    app_id = os.getenv("FEISHU_APP_ID", "").strip()
    app_secret = os.getenv("FEISHU_APP_SECRET", "").strip()
    if not app_id or not app_secret:
        logger.warning(
            "飞书未配置 FEISHU_APP_ID / FEISHU_APP_SECRET，无法发送回复，"
            "请在部署环境变量里填写后重新部署"
        )
        return ""

    try:
        data = _post_json(
            f"{FEISHU_API_BASE}/auth/v3/tenant_access_token/internal",
            {"app_id": app_id, "app_secret": app_secret},
        )
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        logger.warning("飞书换取 tenant_access_token 失败：%s", exc)
        return ""

    token = str(data.get("tenant_access_token") or "")
    if not token:
        logger.warning(
            "飞书换取 tenant_access_token 未返回令牌，code=%s msg=%s",
            data.get("code"),
            data.get("msg"),
        )
        return ""

    expire = data.get("expire") or 7200
    with _token_lock:
        _token_cache["value"] = token
        _token_cache["expires_at"] = now + float(expire)
    return token


def send_text_message(chat_id: str, text: str) -> bool:
    """以机器人身份往 chat_id 发一条文本消息。失败只记日志，返回 False。"""
    if not chat_id or not text:
        return False
    token = _get_tenant_access_token()
    if not token:
        return False
    try:
        data = _post_json(
            f"{FEISHU_API_BASE}/im/v1/messages?receive_id_type=chat_id",
            {
                "receive_id": chat_id,
                "msg_type": "text",
                "content": json.dumps(
                    {"text": text[:MAX_REPLY_CHARS]}, ensure_ascii=False
                ),
            },
            headers={"Authorization": f"Bearer {token}"},
        )
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        logger.warning("飞书发送消息失败，chat_id=%s，原因：%s", chat_id, exc)
        return False
    if data.get("code") != 0:
        logger.warning(
            "飞书发送消息被拒绝，chat_id=%s，code=%s msg=%s",
            chat_id,
            data.get("code"),
            data.get("msg"),
        )
        return False
    return True


# ── 事件解析与处理 ─────────────────────────────────────────────

def _strip_mentions(text: str, mentions: list) -> str:
    """去掉群聊 @ 占位文本，如 @_user_1。"""
    cleaned = text
    for mention in mentions:
        if isinstance(mention, dict):
            key = str(mention.get("key") or "")
            if key:
                cleaned = cleaned.replace(key, " ")
    cleaned = re.sub(r"@_user_\d+", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _mentions_bot(mentions: list) -> bool:
    """群聊是否 @ 了机器人。

    配置了 FEISHU_BOT_OPEN_ID 时精确匹配；没配置时无法确认被 @ 的是谁，
    退化为 mentions 非空才处理（第一版取舍，README 有说明）。
    """
    if not mentions:
        return False
    bot_open_id = os.getenv("FEISHU_BOT_OPEN_ID", "").strip()
    if not bot_open_id:
        return True
    for mention in mentions:
        if isinstance(mention, dict):
            mention_id = mention.get("id") or {}
            if isinstance(mention_id, dict) and mention_id.get("open_id") == bot_open_id:
                return True
    return False


def process_message_event(
    event: dict,
    *,
    chat_reply: Callable[[str, str], str],
    send: Callable[[str, str], bool] = send_text_message,
) -> None:
    """处理一条 im.message.receive_v1 事件（在后台任务里跑）。

    chat_reply(thread_id, message) -> 回复文本，复用现有 /chat 会话逻辑。
    本函数不抛异常：任何失败都降级为日志或兜底回复。
    """
    try:
        message = event.get("message") or {}
        chat_id = str(message.get("chat_id") or "")
        chat_type = str(message.get("chat_type") or "")
        message_type = str(message.get("message_type") or "")
        mentions = message.get("mentions") or []
        if not isinstance(mentions, list):
            mentions = []

        if not chat_id:
            logger.warning("飞书消息事件缺少 chat_id，已忽略")
            return

        # 群聊只响应 @ 机器人，避免机器人对群里每句话都插嘴
        if chat_type == "group" and not _mentions_bot(mentions):
            logger.info("飞书群聊消息未 @ 机器人，已忽略，chat_id=%s", chat_id)
            return

        if message_type != "text":
            logger.info(
                "飞书收到非文本消息（%s），回复暂不支持，chat_id=%s",
                message_type,
                chat_id,
            )
            send(chat_id, NON_TEXT_REPLY)
            return

        try:
            content = json.loads(message.get("content") or "{}")
        except (ValueError, TypeError):
            logger.warning("飞书文本消息 content 不是合法 JSON，已忽略")
            return
        text = _strip_mentions(str(content.get("text") or ""), mentions)
        if not text:
            send(chat_id, "你好，请把问题用文字发给我，我来帮你看。")
            return

        # thread_id 用 chat_id 派生：同一飞书会话延续同一段聊天记忆
        thread_id = f"feishu-{chat_id}"
        try:
            reply = chat_reply(thread_id, text)
        except Exception:
            logger.exception("飞书消息聊天处理失败，chat_id=%s", chat_id)
            reply = "抱歉，我这边处理时出了点问题，请稍后再发一次。"
        if reply:
            send(chat_id, reply)
    except Exception:
        logger.exception("飞书消息事件处理异常，已降级忽略")
