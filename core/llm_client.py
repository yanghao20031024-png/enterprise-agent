"""统一的 LLM 客户端：一个地方管厂商、模型名、超时、重试、用量。

为什么现在才做这一层：
之前只有 DeepSeek 一个厂商，建抽象是多余的。
现在要支持 OpenAI —— 出现第二个实现，才是抽象的时机。

支持的厂商（按 LLM_PROVIDER 环境变量切换）：
    deepseek  -> DEEPSEEK_API_KEY  -> deepseek-chat
    openai    -> OPENAI_API_KEY    -> gpt-4o-mini

两个厂商都兼容 OpenAI SDK，只是 base_url 和模型名不同。
"""

import os
import time
from pathlib import Path

# .env 的路径显式给定，不依赖 load_dotenv() 的调用栈查找。
# 原因：不传参数的 load_dotenv() 会去猜 .env 在哪（靠调用栈 + 向上遍历），
# 在 uvicorn 这类多线程/多入口环境里猜错就拿不到 key，
# 表现为"本地能跑、服务里报 key 缺失"。
PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = PROJECT_ROOT / ".env"

PROVIDERS: dict[str, dict[str, str]] = {
    "deepseek": {
        "base_url": "https://api.deepseek.com",
        "env_key": "DEEPSEEK_API_KEY",
        "default_model": "deepseek-chat",
    },
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "env_key": "OPENAI_API_KEY",
        "default_model": "gpt-4o-mini",
    },
}

DEFAULT_PROVIDER = "deepseek"


class LLMClientError(Exception):
    """客户端配置或调用失败。

    kind 用来区分"哪一类失败"——这一步很关键：
    余额不足、key 无效、网络不通、模型乱输出，处理方式完全不同，
    如果都归成一句"模型输出不合法"，排查会被彻底带偏。
    """

    def __init__(self, message: str, kind: str = "config_error") -> None:
        super().__init__(message)
        self.kind = kind


class LLMCallError(LLMClientError):
    """调用模型时失败（网络、鉴权、余额、限流都会落到这里）。"""


def classify_error(exc: Exception) -> str:
    """把底层异常翻译成可读的错误类别。"""
    text = str(exc).lower()
    name = type(exc).__name__.lower()
    status = getattr(exc, "status_code", None)

    # 余额不足：OpenAI 会返回 429 + insufficient_quota
    if (
        "insufficient_quota" in text
        or "credit_balance" in text
        or "no credits" in text
        or "exceeded your current quota" in text
    ):
        return "quota_exceeded"

    if status in (401, 403) or "invalid api key" in text or "unauthorized" in text:
        return "auth_failed"

    if status == 429 or "rate limit" in text:
        return "rate_limited"

    if "timeout" in name or "timed out" in text:
        return "timeout"

    if "connection" in name or "connect" in text or "network" in text:
        return "network_error"

    return "call_failed"


class LLMClient:
    """一个厂商的最小封装：JSON、纯文本、Function Calling 三种调用方式。

    三种方式共用同一套厂商选择、超时、重试与用量记录，
    区别只在"要求模型以什么形态返回"。
    """

    def __init__(
        self,
        provider: str | None = None,
        model: str | None = None,
        timeout: float = 30.0,
        max_retries: int = 1,
    ) -> None:
        resolved = (provider or os.getenv("LLM_PROVIDER") or DEFAULT_PROVIDER).lower()

        if resolved not in PROVIDERS:
            raise LLMClientError(
                f"不支持的厂商：{resolved}，可选：{sorted(PROVIDERS)}"
            )

        config = PROVIDERS[resolved]

        self.provider = resolved
        self.model = model or os.getenv("LLM_MODEL") or config["default_model"]
        self.base_url = config["base_url"]
        self._env_key = config["env_key"]
        self._timeout = timeout
        self._max_retries = max_retries

        self._client = None
        self.calls: list[dict] = []

    # ---------------------------------------------------------------- 内部

    def _api_key(self) -> str:
        """第一次真正调用时才读 .env 和 key。"""
        from dotenv import load_dotenv

        # 显式传路径：找得到就是找得到，找不到就是没配，不要靠猜
        load_dotenv(ENV_PATH)

        key = os.getenv(self._env_key)

        if not key:
            raise LLMClientError(
                f"没有读取到 {self._env_key}，请检查 {ENV_PATH}。"
                f"当前厂商：{self.provider}",
                kind="missing_key",
            )

        return key

    def _get_client(self):
        if self._client is None:
            from openai import OpenAI

            self._client = OpenAI(
                api_key=self._api_key(),
                base_url=self.base_url,
                timeout=self._timeout,
                max_retries=self._max_retries,
            )

        return self._client

    def _record_usage(self, response, latency_ms: float) -> None:
        usage = getattr(response, "usage", None)
        self.calls.append(
            {
                "provider": self.provider,
                "model": self.model,
                "prompt_tokens": int(getattr(usage, "prompt_tokens", 0) or 0),
                "completion_tokens": int(getattr(usage, "completion_tokens", 0) or 0),
                "latency_ms": round(latency_ms, 1),
            }
        )

    # ---------------------------------------------------------------- 接口

    def chat_json(self, system_prompt: str, user_prompt: str) -> dict:
        """要求模型返回 JSON 对象并解析。

        解析失败抛 ValueError —— 由调用方决定怎么处理（重试或降级），
        客户端不做"尽力修复"，那会把错误藏起来。
        """
        import json

        start = time.perf_counter()

        try:
            response = self._get_client().chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                response_format={"type": "json_object"},
                temperature=0,
            )
        except Exception as exc:
            raise LLMCallError(str(exc), kind=classify_error(exc)) from exc

        latency_ms = (time.perf_counter() - start) * 1000

        self._record_usage(response, latency_ms)

        content = response.choices[0].message.content or ""

        if not content.strip():
            raise ValueError("模型返回空内容")

        try:
            return json.loads(content)
        except json.JSONDecodeError as exc:
            raise ValueError(f"模型输出不是合法 JSON：{exc}") from exc

    def chat_tools(
        self,
        system_prompt: str,
        user_prompt: str,
        tools: list[dict],
        tool_choice: str = "auto",
    ) -> dict:
        """Function Calling 调用：把工具清单传给模型，返回结构化 tool_calls。

        tools 是 OpenAI 格式的工具定义清单：
            [{"type": "function",
              "function": {"name": ..., "description": ...,
                           "parameters": {JSON Schema}}}]
        DeepSeek 兼容 OpenAI 格式，同一份清单两个厂商都能用。

        返回 {"content": 模型附带的文本或 None,
              "tool_calls": [{"id": ..., "name": ..., "arguments": {...}}]}

        arguments 在 SDK 里是 JSON 字符串，这里解析成 dict 再返回，
        调用方不用再碰字符串。解析失败或参数不是 JSON 对象时抛
        ValueError——和 chat_json 一样，客户端不做"尽力修复"，
        由调用方决定降级方式。

        注意这里不设 response_format=json_object：工具调用模式下
        模型返回的是 tool_calls 而不是 JSON 文本，两者不要混用。
        """
        import json

        start = time.perf_counter()

        try:
            response = self._get_client().chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                tools=tools,
                tool_choice=tool_choice,
                temperature=0,
            )
        except Exception as exc:
            raise LLMCallError(str(exc), kind=classify_error(exc)) from exc

        latency_ms = (time.perf_counter() - start) * 1000
        self._record_usage(response, latency_ms)

        message = response.choices[0].message
        tool_calls: list[dict] = []

        for call in getattr(message, "tool_calls", None) or []:
            function = (
                call.get("function") if isinstance(call, dict)
                else getattr(call, "function", None)
            )
            if isinstance(function, dict):
                name = function.get("name")
                raw_arguments = function.get("arguments")
            else:
                name = getattr(function, "name", None)
                raw_arguments = getattr(function, "arguments", None)
            call_id = (
                call.get("id") if isinstance(call, dict)
                else getattr(call, "id", None)
            )

            if isinstance(raw_arguments, dict):
                arguments = raw_arguments
            elif isinstance(raw_arguments, str) and raw_arguments.strip():
                try:
                    arguments = json.loads(raw_arguments)
                except json.JSONDecodeError as exc:
                    raise ValueError(
                        f"工具 {name} 的参数不是合法 JSON：{exc}"
                    ) from exc
            elif raw_arguments in (None, ""):
                arguments = {}
            else:
                raise ValueError(f"工具 {name} 的参数形态不合法")

            if not isinstance(arguments, dict):
                raise ValueError(f"工具 {name} 的参数必须是 JSON 对象")

            tool_calls.append(
                {"id": call_id, "name": name, "arguments": arguments}
            )

        return {
            "content": getattr(message, "content", None),
            "tool_calls": tool_calls,
        }

    def chat_text(self, messages: list[dict], system_prompt: str | None = None) -> str:
        """普通文本对话（多轮历史用这个，不要 JSON 模式）。"""
        start = time.perf_counter()

        payload: list[dict] = []
        if system_prompt:
            payload.append({"role": "system", "content": system_prompt})
        payload.extend(messages)

        response = None
        try:
            response = self._get_client().chat.completions.create(
                model=self.model,
                messages=payload,
                temperature=0,
            )
        except Exception as exc:
            raise LLMCallError(str(exc), kind=classify_error(exc)) from exc

        latency_ms = (time.perf_counter() - start) * 1000

        self._record_usage(response, latency_ms)

        return (response.choices[0].message.content or "").strip()

    def usage_summary(self) -> dict:
        prompt_tokens = sum(item["prompt_tokens"] for item in self.calls)
        completion_tokens = sum(item["completion_tokens"] for item in self.calls)

        return {
            "provider": self.provider,
            "model": self.model,
            "calls": len(self.calls),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
            "latency_ms": round(sum(item["latency_ms"] for item in self.calls), 1),
        }


def build_client(**kwargs) -> LLMClient:
    """工厂函数：调用方不用关心厂商怎么选。"""
    return LLMClient(**kwargs)
