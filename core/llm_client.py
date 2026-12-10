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
    """客户端配置或调用失败。"""


class LLMClient:
    """一个厂商的最小封装：只做"给我一段 JSON"这一件事。"""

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
                f"没有读取到 {self._env_key}，请检查 .env。"
                f"当前厂商：{self.provider}"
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

    # ---------------------------------------------------------------- 接口

    def chat_json(self, system_prompt: str, user_prompt: str) -> dict:
        """要求模型返回 JSON 对象并解析。

        解析失败抛 ValueError —— 由调用方决定怎么处理（重试或降级），
        客户端不做"尽力修复"，那会把错误藏起来。
        """
        import json

        start = time.perf_counter()

        response = self._get_client().chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            response_format={"type": "json_object"},
            temperature=0,
        )

        latency_ms = (time.perf_counter() - start) * 1000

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

        content = response.choices[0].message.content or ""

        if not content.strip():
            raise ValueError("模型返回空内容")

        try:
            return json.loads(content)
        except json.JSONDecodeError as exc:
            raise ValueError(f"模型输出不是合法 JSON：{exc}") from exc

    def chat_text(self, messages: list[dict], system_prompt: str | None = None) -> str:
        """普通文本对话（多轮历史用这个，不要 JSON 模式）。"""
        start = time.perf_counter()

        payload: list[dict] = []
        if system_prompt:
            payload.append({"role": "system", "content": system_prompt})
        payload.extend(messages)

        response = self._get_client().chat.completions.create(
            model=self.model,
            messages=payload,
            temperature=0,
        )

        latency_ms = (time.perf_counter() - start) * 1000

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
