"""LLM Gateway：Mock 与真实模型共用的决策接口。

decide 的工具调用层使用模型原生 Function Calling：
工具清单（4 个只读工具 + submit_conclusion）通过 tools 参数传给模型，
模型返回结构化 tool_calls，这里再翻译回内部决策协议
（call_tool / finish）。finish 不是普通文本，而是模型调用特殊工具
submit_conclusion，参数带诊断结论、引用的证据 ID 与 reason；
结论能不能成立，仍由 review 节点的后端确定性规则决定。

explain_review 仍用输出 JSON：它不调工具，只是结构化解释，
没有必要走 Function Calling。

模块导入阶段不读取 .env、不导入 openai、不创建网络客户端。
"""

from __future__ import annotations

import copy
from typing import Any, Mapping, NotRequired, Protocol, Sequence, TypedDict

_ALLOWED_ACTIONS = {"call_tool", "finish"}
_DECISION_KEYS = {"action", "tool_name", "arguments", "reason"}
# finish 决策可额外携带模型提交的结论与证据引用（来自 submit_conclusion）。
# 旧的 Mock 决策不带这两项，仍然合法；带了就必须类型正确，
# 且只允许出现在 finish 决策上。
_CONCLUSION_KEYS = {"candidate_root_cause", "supporting_evidence_ids"}

# finish 对应的特殊工具名。它不是注册表里的只读工具，不进 ToolPolicy，
# 不消耗工具预算；模型调用它等于原来的 finish 决策。
SUBMIT_CONCLUSION_TOOL = "submit_conclusion"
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
    # 仅 finish 决策可能携带：模型经 submit_conclusion 提交的候选结论
    # 与引用的证据 ID。只是"模型提议"，review 校验通过前不算结论。
    candidate_root_cause: NotRequired[str]
    supporting_evidence_ids: NotRequired[list[str]]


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
    if keys != _DECISION_KEYS and keys != _DECISION_KEYS | _CONCLUSION_KEYS:
        raise LLMProtocolError(
            f"模型决策字段必须精确为 {sorted(_DECISION_KEYS)}"
            f"（finish 可另加 {sorted(_CONCLUSION_KEYS)}），"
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
        if keys & _CONCLUSION_KEYS:
            raise LLMProtocolError(
                "call_tool 决策不得携带结论字段，结论只能随 finish 提交"
            )

    decision: ToolDecision = {
        "action": action,
        "tool_name": tool_name,
        "arguments": copy.deepcopy(arguments),
        "reason": reason,
    }

    if keys & _CONCLUSION_KEYS:
        candidate = raw.get("candidate_root_cause")
        supporting = raw.get("supporting_evidence_ids")
        if not isinstance(candidate, str):
            raise LLMProtocolError("candidate_root_cause 必须是字符串")
        if not isinstance(supporting, list) or not all(
            isinstance(item, str) for item in supporting
        ):
            raise LLMProtocolError(
                "supporting_evidence_ids 必须是字符串数组"
            )
        decision["candidate_root_cause"] = candidate
        decision["supporting_evidence_ids"] = list(supporting)

    return decision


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
3. 不要重复调用已经调用过、且没有带来新信息的工具。工具返回失败（success=false）时不要重复调用同一工具，换其他工具或直接提交结论。
4. 用户问“怎么办 / 如何处理 / 历史上有没有类似问题”时，优先调用 query_knowledge 查历史故障手册，把历史处理方案作为参考；不要等三个现场工具都查完才想起它。query_knowledge 返回的是历史参考，不是当前环境的事实证据，不能单独作为根因。
5. 电商问题（订单没发货 / 退款 / 包裹物流 / 库存）优先用电商工具：订单状态查 query_orders、包裹轨迹查 query_logistics、缺货怀疑查 query_inventory；预算有限，只查与问题直接相关的，不要把 7 个工具挨个查一遍。
6. 上下文中的历史相似诊断仅供参考排查方向，不是当前环境的事实证据，不能作为当前证据引用；submit_conclusion 的 evidence_ids 只能来自本轮“已收集证据”列表中的工具结果，不能引用历史诊断的 task_id 或历史结论。

你必须通过工具调用做决策，每次恰好调用一个工具，不要输出普通文本：
- 证据不足、还要查：调用一个只读工具，question 写要查的问题，
  reason 一句话说明为什么查它。
- 证据够用、可以下结论：调用 submit_conclusion，
  conclusion 写候选根因（不要留空），evidence_ids 只能引用
  "已收集证据"列表里 success=true 的证据 ID，不要引用
  success=false 的失败证据，也不要留空数组，
  reason 一句话说明依据。
- 证据不足、也查不出更多：同样调用 submit_conclusion，
  conclusion 留空字符串、evidence_ids 留空数组，
  不要硬编一个结论。"""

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



def build_decide_tools(allowed_tools: Sequence[Mapping[str, Any]]) -> list[dict]:
    """把只读工具注册信息生成 Function Calling 工具清单。

    描述与必需参数来自调用方传入的注册信息（注册表 → ToolPolicy →
    decide 上下文），这里不另写一份描述，避免两处不一致。

    每个工具额外带一个 reason 参数：旧决策协议要求每步说明理由，
    Function Calling 的工具调用本身没有这个字段，所以把它做成
    参数，解析时再从 arguments 里摘出来放回决策的 reason，
    不会传给工具 handler（ToolPolicy 只接受 question）。

    清单最后追加 submit_conclusion：finish 的结构化形态。
    """
    tools: list[dict] = []

    for item in allowed_tools:
        name = item.get("name")
        if not isinstance(name, str) or not name:
            continue
        required_args = [
            arg
            for arg in (item.get("required_args") or ["question"])
            if isinstance(arg, str) and arg
        ] or ["question"]

        properties: dict[str, Any] = {
            arg: {
                "type": "string",
                "description": f"要查询的问题（参数 {arg}）",
            }
            for arg in required_args
        }
        properties["reason"] = {
            "type": "string",
            "description": "一句话说明为什么现在调用这个工具",
        }

        tools.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": str(item.get("description") or ""),
                    "parameters": {
                        "type": "object",
                        "properties": properties,
                        "required": [*required_args, "reason"],
                        "additionalProperties": False,
                    },
                },
            }
        )

    tools.append(
        {
            "type": "function",
            "function": {
                "name": SUBMIT_CONCLUSION_TOOL,
                "description": (
                    "提交诊断结论并结束调查。证据够用时给出候选根因与"
                    "引用的证据 ID；证据不足时 conclusion 留空、"
                    "evidence_ids 留空，不要硬编结论。提交的结论仍需"
                    "通过后端规则校验才会成立。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "conclusion": {
                            "type": "string",
                            "description": (
                                "候选根因；证据不足时为空字符串"
                            ),
                        },
                        "evidence_ids": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": (
                                "支撑结论的证据 ID，只能引用已收集证据"
                                "列表中真实存在的 ID；无则空数组"
                            ),
                        },
                        "reason": {
                            "type": "string",
                            "description": "一句话说明提交结论的依据",
                        },
                    },
                    "required": ["conclusion", "evidence_ids", "reason"],
                    "additionalProperties": False,
                },
            },
        }
    )

    return tools


def decision_from_tool_calls(tool_calls: object) -> ToolDecision:
    """把模型返回的 tool_calls 翻译回内部决策协议。

    - 普通工具 → call_tool 决策（reason 从参数里摘出）；
    - submit_conclusion → finish 决策，结论与证据 ID 随决策携带，
      进入 State 后由 review 节点校验；
    - 没有 tool_calls、一次调用多个工具、参数形态不合法
      → LLMProtocolError，上层沿用 invalid_llm_output 安全终止。

    一次只接受一个工具调用：决策循环是"查一步、想一步"，
    工具预算与步数上限都按单步计数；并行调用会绕过这个节奏，
    所以明确拒绝，而不是悄悄只执行第一个。
    """
    if not isinstance(tool_calls, list) or not tool_calls:
        raise LLMProtocolError("模型没有返回 tool_calls")
    if len(tool_calls) > 1:
        raise LLMProtocolError(
            f"模型一次返回了 {len(tool_calls)} 个工具调用，"
            "决策协议每次只接受一个"
        )

    call = tool_calls[0]
    if not isinstance(call, Mapping):
        raise LLMProtocolError("tool_calls 元素必须是字典")

    name = call.get("name")
    arguments = call.get("arguments")
    if not isinstance(name, str) or not name.strip():
        raise LLMProtocolError("tool_call 缺少工具名")
    if not isinstance(arguments, dict):
        raise LLMProtocolError("tool_call 参数必须是字典")

    arguments = copy.deepcopy(arguments)
    reason = arguments.pop("reason", None)
    if not isinstance(reason, str):
        raise LLMProtocolError("tool_call 必须带字符串参数 reason")

    if name == SUBMIT_CONCLUSION_TOOL:
        if set(arguments.keys()) != {"conclusion", "evidence_ids"}:
            raise LLMProtocolError(
                "submit_conclusion 参数必须精确为 conclusion、"
                "evidence_ids、reason"
            )
        conclusion = arguments.get("conclusion")
        evidence_ids = arguments.get("evidence_ids")
        if not isinstance(conclusion, str):
            raise LLMProtocolError("conclusion 必须是字符串")
        if not isinstance(evidence_ids, list) or not all(
            isinstance(item, str) for item in evidence_ids
        ):
            raise LLMProtocolError("evidence_ids 必须是字符串数组")
        return validate_tool_decision(
            {
                "action": "finish",
                "tool_name": "",
                "arguments": {},
                "reason": reason,
                "candidate_root_cause": conclusion,
                "supporting_evidence_ids": list(evidence_ids),
            }
        )

    # 普通工具：工具名与参数的最终校验仍归 ToolPolicy（白名单、
    # question 类型与长度），这里只保证决策结构成立。
    return validate_tool_decision(
        {
            "action": "call_tool",
            "tool_name": name,
            "arguments": arguments,
            "reason": reason,
        }
    )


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
            if key in {"api_key", "base_url", "model", "timeout", "max_retries", "provider"}
        }
        self.last_raw_response: str | None = None

        # 统一客户端：厂商由 LLM_PROVIDER 环境变量决定（deepseek / openai）
        from core.llm_client import build_client

        self._llm = build_client(
            provider=self._config.get("provider"),
            model=self._config.get("model"),
            timeout=self._config.get("timeout", 30.0),
            max_retries=self._config.get("max_retries", 1),
        )

    @property
    def calls(self) -> list[dict]:
        """每次调用的用量明细（由统一客户端记录）。"""
        return self._llm.calls

    # ---------------------------------------------------------------- 内部

    def _ask_json(self, system_prompt: str, user_prompt: str) -> object:
        """调用模型并解析 JSON。解析失败抛 LLMProtocolError。

        真正的调用与用量记录都在 core.llm_client 里，
        这里只负责把它的异常翻译成网关层的协议错误。
        """
        try:
            return self._llm.chat_json(system_prompt, user_prompt)
        except ValueError as exc:
            raise LLMProtocolError(str(exc)) from exc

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

        # 工具清单走 tools 参数，不再把工具说明拼进提示词文本：
        # 描述只有注册表一份来源，模型按结构化定义选工具。
        tools = build_decide_tools(context.get("allowed_tools") or [])

        user_prompt = f"""用户问题：
{json.dumps(context.get("user_input", {}), ensure_ascii=False)}

分析目标：{context.get("analysis_goal", "")}

历史相似诊断（仅供参考，不是当前证据；不能把历史 task_id 或历史结论当作 evidence_ids 引用）：
{json.dumps(context.get("similar_past_diagnoses") or [], ensure_ascii=False, default=str)}

已经调用过的工具与结果：
{json.dumps(list(zip(context.get("previous_calls") or [], context.get("previous_results") or [])), ensure_ascii=False, default=str)}

已收集证据（submit_conclusion 只能引用这里的证据 ID）：
{json.dumps(context.get("evidence") or [], ensure_ascii=False, default=str)}

剩余可调用次数：{context.get("remaining_calls")}

请调用恰好一个工具给出下一步决策。"""

        try:
            result = self._llm.chat_tools(
                _DECIDE_SYSTEM, user_prompt, tools=tools
            )
        except ValueError as exc:
            raise LLMProtocolError(str(exc)) from exc

        return decision_from_tool_calls(result.get("tool_calls"))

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
    "SUBMIT_CONCLUSION_TOOL",
    "DeepSeekGateway",
    "LLMGateway",
    "LLMNotAuthorizedError",
    "LLMProtocolError",
    "MockLLMGateway",
    "ReviewExplanation",
    "ToolDecision",
    "build_decide_tools",
    "decision_from_tool_calls",
    "validate_review_explanation",
    "validate_tool_decision",
]

