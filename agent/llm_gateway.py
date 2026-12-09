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


class DeepSeekGateway:
    """P1-B 真实模型占位类。

    本轮未授权真实 API 调用，因此不导入 openai、不读取 .env、不创建客户端。
    """

    def __init__(self, **config: Any) -> None:
        self._config = {
            key: value
            for key, value in config.items()
            if key in {"api_key", "base_url", "model", "timeout", "max_retries"}
        }

    def decide(self, context: Mapping[str, Any]) -> ToolDecision:
        raise LLMNotAuthorizedError("P1-B 真实模型调用未授权")

    def explain_review(self, context: Mapping[str, Any]) -> ReviewExplanation:
        raise LLMNotAuthorizedError("P1-B 真实模型调用未授权")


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
