"""P1-A LLM Gateway。

本模块只实现：
1. 统一 Gateway 协议；
2. 可脚本化的 MockLLMGateway；
3. P1-B 真实模型的占位类（本轮明确不调用外部 API）。

模块导入阶段不读取 .env、不导入 openai、不创建网络客户端。
"""

from __future__ import annotations

import copy
from typing import Any, Mapping, Protocol, Sequence, TypedDict

_ALLOWED_ACTIONS = {"call_tool", "finish"}
_DECISION_KEYS = {"action", "tool_name", "arguments", "reason"}
_REVIEW_KEYS = {
    "reason",
    "candidate_root_cause",
    "supporting_evidence_ids",
    "contradicting_evidence_ids",
    "missing_information",
}


class LLMProtocolError(Exception):
    """模型输出不符合严格结构。"""


class LLMNotAuthorizedError(Exception):
    """P1-B 真实模型调用未获授权。"""


class ToolDecision(TypedDict):
    action: str  # call_tool / finish
    tool_name: str
    arguments: dict[str, Any]
    reason: str


class ReviewExplanation(TypedDict):
    reason: str
    candidate_root_cause: str
    supporting_evidence_ids: list[str]
    contradicting_evidence_ids: list[str]
    missing_information: list[str]


class LLMGateway(Protocol):
    """Mock 与真实模型共用的统一接口。"""

    def decide(self, context: Mapping[str, Any]) -> ToolDecision: ...

    def explain_review(self, context: Mapping[str, Any]) -> ReviewExplanation: ...


def validate_tool_decision(raw: object) -> ToolDecision:
    """严格校验模型决策；失败抛 LLMProtocolError。"""

    if not isinstance(raw, Mapping):
        raise LLMProtocolError("模型决策必须是字典")

    keys = set(raw.keys())
    if keys != _DECISION_KEYS:
        raise LLMProtocolError(
            f"模型决策字段必须精确为 {sorted(_DECISION_KEYS)}，"
            f"实际为 {sorted(keys)}"
        )

    action = raw.get("action")
    if not isinstance(action, str) or action not in _ALLOWED_ACTIONS:
        raise LLMProtocolError("action 必须是 call_tool 或 finish")

    tool_name = raw.get("tool_name")
    arguments = raw.get("arguments")
    reason = raw.get("reason")

    if not isinstance(tool_name, str):
        raise LLMProtocolError("tool_name 必须是字符串")
    if not isinstance(arguments, dict):
        raise LLMProtocolError("arguments 必须是字典")
    if not isinstance(reason, str):
        raise LLMProtocolError("reason 必须是字符串")

    if action == "finish":
        if tool_name != "":
            raise LLMProtocolError("finish 决策的 tool_name 必须为空字符串")
        if arguments:
            raise LLMProtocolError("finish 决策的 arguments 必须为空字典")
    else:
        if not tool_name.strip():
            raise LLMProtocolError("call_tool 决策的 tool_name 不能为空")

    return {
        "action": action,
        "tool_name": tool_name,
        "arguments": copy.deepcopy(arguments),
        "reason": reason,
    }


def validate_review_explanation(raw: object) -> ReviewExplanation:
    """严格校验 LLM 解释结构；不校验证据 ID 是否真实存在。"""

    if not isinstance(raw, Mapping):
        raise LLMProtocolError("证据解释必须是字典")

    keys = set(raw.keys())
    if keys != _REVIEW_KEYS:
        raise LLMProtocolError(
            f"证据解释字段必须精确为 {sorted(_REVIEW_KEYS)}，"
            f"实际为 {sorted(keys)}"
        )

    reason = raw.get("reason")
    candidate = raw.get("candidate_root_cause")
    supporting = raw.get("supporting_evidence_ids")
    contradicting = raw.get("contradicting_evidence_ids")
    missing = raw.get("missing_information")

    if not isinstance(reason, str):
        raise LLMProtocolError("reason 必须是字符串")
    if not isinstance(candidate, str):
        raise LLMProtocolError("candidate_root_cause 必须是字符串")

    for label, value in (
        ("supporting_evidence_ids", supporting),
        ("contradicting_evidence_ids", contradicting),
        ("missing_information", missing),
    ):
        if not isinstance(value, list) or not all(
            isinstance(item, str) for item in value
        ):
            raise LLMProtocolError(f"{label} 必须是字符串数组")

    return {
        "reason": reason,
        "candidate_root_cause": candidate,
        "supporting_evidence_ids": list(supporting),
        "contradicting_evidence_ids": list(contradicting),
        "missing_information": list(missing),
    }


def _default_finish_decision() -> ToolDecision:
    return {
        "action": "finish",
        "tool_name": "",
        "arguments": {},
        "reason": "Mock 决策已耗尽，安全结束",
    }


def _default_explanation() -> ReviewExplanation:
    return {
        "reason": "Mock 解释：仅复述已收集证据",
        "candidate_root_cause": "",
        "supporting_evidence_ids": [],
        "contradicting_evidence_ids": [],
        "missing_information": [],
    }


class MockLLMGateway:
    """按脚本返回决策的 Mock LLM。

    决策耗尽后返回 finish，保证不会无限循环。
    """

    def __init__(
        self,
        decisions: Sequence[Mapping[str, Any]] | None = None,
        explanations: Sequence[Mapping[str, Any]] | None = None,
    ) -> None:
        self._decisions = [copy.deepcopy(dict(item)) for item in (decisions or [])]
        self._explanations = [
            copy.deepcopy(dict(item)) for item in (explanations or [])
        ]
        self._decision_index = 0
        self._explanation_index = 0
        self.contexts: list[dict[str, Any]] = []
        self.review_contexts: list[dict[str, Any]] = []

    @property
    def decision_calls(self) -> int:
        return self._decision_index

    def decide(self, context: Mapping[str, Any]) -> ToolDecision:
        self.contexts.append(copy.deepcopy(dict(context)))

        if self._decision_index >= len(self._decisions):
            return _default_finish_decision()

        raw = self._decisions[self._decision_index]
        self._decision_index += 1
        return validate_tool_decision(raw)

    def explain_review(self, context: Mapping[str, Any]) -> ReviewExplanation:
        self.review_contexts.append(copy.deepcopy(dict(context)))

        if self._explanation_index >= len(self._explanations):
            return _default_explanation()

        raw = self._explanations[self._explanation_index]
        self._explanation_index += 1
        return validate_review_explanation(raw)


_DECIDE_SYSTEM = """你是企业故障诊断 Agent 的决策器，只能使用只读工具。

决策规则：
1. 如果证据还不足以判断原因，且还有剩余调用次数，就调用一个工具。
2. 如果证据已经够用，或者没有剩余次数，就结束。
3. 不要重复调用已经调用过、且没有带来新信息的工具。

只输出 JSON，且必须只有以下四个字段，不能多也不能少：
{
  "action": "call_tool" 或 "finish",
  "tool_name": "工具名；action 为 finish 时必须为空字符串",
  "arguments": {"question": "要查的问题"} 或 空字典 {},
  "reason": "一句话说明为什么做这个决定"
}

不要输出 JSON 以外的任何内容。"""

_REVIEW_SYSTEM = """你是故障诊断的证据解释员。

后端已经根据确定性规则得出了 draft_status。你不参与判断结论，只负责说明理由。
supporting_evidence_ids 和 contradicting_evidence_ids 只能引用证据列表中真实存在的 evidence_id。

只输出 JSON，且必须只有以下五个字段，不能多也不能少：
{
  "reason": "一句话理由",
  "candidate_root_cause": "候选根因；证据不足时为空字符串",
  "supporting_evidence_ids": ["证据ID"],
  "contradicting_evidence_ids": ["证据ID"],
  "missing_information": ["缺失的信息"]
}

不要输出 JSON 以外的任何内容。"""


# 单价示例值，请按 DeepSeek 官方价目表更新。单位：元 / 百万 tokens。
# 单独列成常量是因为：价格会变，但代码逻辑不该跟着变。
PRICE_INPUT_PER_MTOK = 2.0
PRICE_OUTPUT_PER_MTOK = 8.0


class DeepSeekGateway:
    """真实 DeepSeek 网关。

    两条硬约束：
    1. 模块导入阶段不读 .env、不导入 openai、不建客户端——全部延迟到第一次调用；
    2. 模型输出的每个结构都要过 validate_* 校验，不合规直接抛 LLMProtocolError，
       不做"尽力修复"。宁可报错，不可猜测。
    """

    DEFAULT_MODEL = "deepseek-chat"
    DEFAULT_BASE_URL = "https://api.deepseek.com"

    def __init__(self, **config: Any) -> None:
        self._config = {
            key: value
            for key, value in config.items()
            if key in {"api_key", "base_url", "model", "timeout", "max_retries"}
        }
        self._client = None
        self.last_raw_response: str | None = None
        self.calls: list[dict] = []

    # ---------------------------------------------------------------- 内部

    def _get_client(self):
        """第一次调用时才读 .env、建客户端。"""
        if self._client is None:
            import os

            from dotenv import load_dotenv
            from openai import OpenAI

            load_dotenv()

            api_key = self._config.get("api_key") or os.getenv("DEEPSEEK_API_KEY")
            if not api_key:
                raise ValueError("没有读取到 DEEPSEEK_API_KEY，请检查 .env")

            self._client = OpenAI(
                api_key=api_key,
                base_url=self._config.get("base_url", self.DEFAULT_BASE_URL),
                timeout=self._config.get("timeout", 30.0),
                max_retries=self._config.get("max_retries", 1),
            )

        return self._client

    def _ask_json(self, system_prompt: str, user_prompt: str) -> object:
        """调用模型，返回解析后的 JSON。原始文本与用量都留一份。"""
        import json
        import time

        start = time.perf_counter()

        response = self._get_client().chat.completions.create(
            model=self._config.get("model", self.DEFAULT_MODEL),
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
                "prompt_tokens": int(getattr(usage, "prompt_tokens", 0) or 0),
                "completion_tokens": int(getattr(usage, "completion_tokens", 0) or 0),
                "latency_ms": round(latency_ms, 1),
            }
        )

        content = response.choices[0].message.content or ""
        self.last_raw_response = content

        if not content.strip():
            raise LLMProtocolError("模型返回空内容")

        try:
            return json.loads(content)
        except json.JSONDecodeError as exc:
            raise LLMProtocolError(f"模型输出不是合法 JSON：{exc}") from exc

    def usage_summary(self) -> dict:
        """汇总本次网关生命周期内的调用成本。

        返回：
        {
            "calls": 调用次数,
            "prompt_tokens": 输入 token,
            "completion_tokens": 输出 token,
            "total_tokens": 总 token,
            "latency_ms": 累计耗时（毫秒）,
            "estimated_cost_cny": 估算费用（元，按上方常量计算）,
        }
        """
        prompt_tokens = sum(item["prompt_tokens"] for item in self.calls)
        completion_tokens = sum(item["completion_tokens"] for item in self.calls)
        latency_ms = sum(item["latency_ms"] for item in self.calls)

        cost = (
            prompt_tokens / 1_000_000 * PRICE_INPUT_PER_MTOK
            + completion_tokens / 1_000_000 * PRICE_OUTPUT_PER_MTOK
        )

        return {
            "calls": len(self.calls),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
            "latency_ms": round(latency_ms, 1),
            "estimated_cost_cny": round(cost, 6),
        }

    # ---------------------------------------------------------------- 接口

    def decide(self, context: Mapping[str, Any]) -> ToolDecision:
        import json

        tools = context.get("allowed_tools") or []
        tool_lines = "\n".join(
            f"- {item.get('name')}：{item.get('description')}，"
            f"必需参数 {item.get('required_args')}"
            for item in tools
        ) or "（无可用工具）"

        user_prompt = f"""用户问题：
{json.dumps(context.get("user_input", {}), ensure_ascii=False)}

分析目标：{context.get("analysis_goal", "")}

可用工具：
{tool_lines}

已经调用过的工具与结果：
{json.dumps(list(zip(context.get("previous_calls") or [], context.get("previous_results") or [])), ensure_ascii=False, default=str)}

剩余可调用次数：{context.get("remaining_calls")}

请给出下一步决策。"""

        raw = self._ask_json(_DECIDE_SYSTEM, user_prompt)
        return validate_tool_decision(raw)

    def explain_review(self, context: Mapping[str, Any]) -> ReviewExplanation:
        import json

        user_prompt = f"""用户问题：
{json.dumps(context.get("user_input", {}), ensure_ascii=False)}

后端草稿状态：{context.get("draft_status", "")}

证据列表：
{json.dumps(context.get("evidence") or [], ensure_ascii=False, default=str)}

请解释这个结论的依据。"""

        raw = self._ask_json(_REVIEW_SYSTEM, user_prompt)
        return validate_review_explanation(raw)


__all__ = [
    "DeepSeekGateway",
    "LLMGateway",
    "LLMNotAuthorizedError",
    "LLMProtocolError",
    "MockLLMGateway",
    "ReviewExplanation",
    "ToolDecision",
    "validate_review_explanation",
    "validate_tool_decision",
]
