"""P1-A Mock LLM 最小只读 Agent。

流程：

    START → decide → (execute_tool → decide)* → review → report → END

边界：
- 独立 ReadonlyState，不修改 AgentState；
- 只有图节点写 State；
- 工具调用必须先通过 ToolPolicy；
- 最多 4 次工具调用；
- 证据状态由 Python 确定性规则决定；
- 报告只使用确定性结论，LLM 仅提供解释。
"""

from __future__ import annotations

import copy
import re
import uuid
from datetime import datetime, timezone
from threading import Lock
from typing import Any, Literal, Mapping, Sequence, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from agent.llm_gateway import (
    LLMGateway,
    LLMProtocolError,
    ReviewExplanation,
    ToolDecision,
    validate_tool_decision,
)
from agent.state import EvidenceItem
from agent.tool_policy import (
    MAX_TOOL_CALLS,
    ExecutorLike,
    ToolCallOutcome,
    ToolCallRecord,
    ToolPolicy,
    ToolPolicyError,
)
from core.registry import ToolRegistry
from tools.registry import build_default_registry

ANALYSIS_GOAL = "基于只读证据判断问题原因，不执行修复"
DEFAULT_MAX_STEPS = 8
CONFIRMATION_SCOPE_LOCAL_MOCK = "local_mock_only"

EvidenceStatus = Literal[
    "supported",
    "insufficient",
    "conflicting",
    "tool_failure",
    "budget_exhausted",
]

ExecutionStatus = Literal[
    "completed",
    "completed_without_evidence",
    "stopped_tool_failure",
    "stopped_tool_timeout",
    "stopped_budget_exhausted",
    "stopped_invalid_llm_output",
    # 模型调用本身失败（余额/key/网络/限流），要跟"模型输出不合法"分开
    "stopped_llm_error",
]


class ReadonlyEvidence(EvidenceItem):
    """EvidenceItem 的只读扩展，增加工具名与确定性 facts。"""

    tool_name: str
    facts: dict[str, Any]


class SimilarPastDiagnosis(TypedDict):
    """注入 decide 的一条历史相似诊断。

    它是情景记忆，只供模型参考排查方向，不是本轮证据；
    review 仍只认本轮工具结果生成的 evidence ID。
    """

    task_id: str
    question: str
    diagnosis_conclusion: str
    evidence_status: str


class ReadonlyState(TypedDict, total=False):
    task_id: str
    user_input: dict[str, Any]
    analysis_goal: str
    similar_past_diagnoses: list[SimilarPastDiagnosis]
    tool_calls: list[ToolCallRecord]
    query_results: list[dict[str, Any]]
    evidence: list[ReadonlyEvidence]
    step_count: int
    decision: ToolDecision
    # 模型经 submit_conclusion 提交的候选结论与证据引用。
    # 只是提议：review 的确定性校验通过前不算结论。
    submitted_conclusion: str
    submitted_evidence_ids: list[str]
    evidence_status: EvidenceStatus
    execution_status: ExecutionStatus
    final_report: ReadonlyReport
    review: dict[str, Any]
    termination_reason: str
    error: str | None


class ReadonlyReport(TypedDict):
    """P1-A 只读报告。

    验证范围固定为本地 Mock 环境；`confirmed` 仅为兼容字段。
    """

    task_id: str
    question: str
    analysis_goal: str
    similar_past_diagnoses: list[SimilarPastDiagnosis]
    tool_calls: list[ToolCallRecord]
    query_results: list[dict[str, Any]]
    evidence: list[ReadonlyEvidence]
    evidence_status: EvidenceStatus
    diagnosis_conclusion: str
    diagnosis_evidence_refs: list[str]
    recommendations: list[str]
    unconfirmed_items: list[str]
    evidence_supports_candidate: bool
    real_environment_verified: bool
    manual_handling_allowed: bool
    confirmation_scope: str
    # deprecated: 兼容旧调用方；等价于 evidence_supports_candidate，
    # 不代表真实环境已确认。
    confirmed: bool
    execution_status: ExecutionStatus
    generated_at: str


class InMemoryReadonlyExecutionStore:
    """P1-A 进程内执行记录；不写数据库、不提供持久化。"""

    def __init__(self) -> None:
        self._records: dict[str, dict[str, Any]] = {}
        self._lock = Lock()

    def save(self, record: Mapping[str, Any]) -> None:
        task_id = record.get("task_id")
        if not isinstance(task_id, str) or not task_id:
            raise ValueError("执行记录缺少 task_id")
        with self._lock:
            self._records[task_id] = copy.deepcopy(dict(record))

    def get(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            record = self._records.get(task_id)
            return copy.deepcopy(record) if record is not None else None

    def list_task_ids(self) -> list[str]:
        with self._lock:
            return list(self._records.keys())


class ReadonlyAgent:
    """P1-A 只读 Agent 门面。"""

    def __init__(
        self,
        gateway: LLMGateway,
        *,
        registry: ToolRegistry | None = None,
        executor: ExecutorLike | None = None,
        timeout_seconds: float | None = 30.0,
        store: InMemoryReadonlyExecutionStore | None = None,
        max_steps: int = DEFAULT_MAX_STEPS,
    ) -> None:
        self._gateway = gateway
        self._registry = registry or build_default_registry()
        self._timeout_seconds = timeout_seconds
        self._store = store or InMemoryReadonlyExecutionStore()
        self._max_steps = max_steps

        if executor is None:
            from core.executor import ToolExecutor

            executor = ToolExecutor(self._registry)
        self._executor = executor

    @property
    def store(self) -> InMemoryReadonlyExecutionStore:
        return self._store

    def run(
        self,
        user_input: Mapping[str, Any] | str,
        *,
        task_id: str | None = None,
        similar_past_diagnoses: (
            Sequence[Mapping[str, Any]] | None
        ) = None,
    ) -> ReadonlyReport:
        normalized_input = _normalize_user_input(user_input)
        resolved_task_id = task_id or f"RO-{uuid.uuid4().hex[:8].upper()}"
        # 检索发生在图启动前、decide 循环外，只做一次；
        # 结果进入 State 后，每轮 decide 都能看到同一份历史参考。
        normalized_similar = _normalize_similar_past_diagnoses(
            similar_past_diagnoses
        )

        policy = ToolPolicy(
            self._registry,
            executor=self._executor,
            timeout_seconds=self._timeout_seconds,
        )
        graph = build_readonly_graph(
            self._gateway,
            policy,
            max_steps=self._max_steps,
        )

        initial_state: ReadonlyState = {
            "task_id": resolved_task_id,
            "user_input": normalized_input,
            "analysis_goal": ANALYSIS_GOAL,
            "similar_past_diagnoses": normalized_similar,
            "tool_calls": [],
            "query_results": [],
            "evidence": [],
            "step_count": 0,
            "submitted_conclusion": "",
            "submitted_evidence_ids": [],
            "termination_reason": "",
            "error": None,
        }

        final_state = graph.invoke(initial_state)
        report = final_state.get("final_report")
        if not isinstance(report, dict):
            raise RuntimeError("只读 Agent 未生成最终报告")

        self._store.save(
            {
                "task_id": resolved_task_id,
                "user_input": copy.deepcopy(normalized_input),
                "analysis_goal": ANALYSIS_GOAL,
                "similar_past_diagnoses": copy.deepcopy(
                    final_state.get("similar_past_diagnoses", [])
                ),
                "tool_calls": copy.deepcopy(final_state.get("tool_calls", [])),
                "query_results": copy.deepcopy(
                    final_state.get("query_results", [])
                ),
                "evidence": copy.deepcopy(final_state.get("evidence", [])),
                "review": copy.deepcopy(final_state.get("review", {})),
                "report": copy.deepcopy(report),
                "created_at": _utc_now(),
                "finished_at": _utc_now(),
            }
        )

        return copy.deepcopy(report)

    def get_execution(self, task_id: str) -> dict[str, Any] | None:
        return self._store.get(task_id)


def build_readonly_graph(
    gateway: LLMGateway,
    policy: ToolPolicy,
    *,
    max_steps: int = DEFAULT_MAX_STEPS,
) -> CompiledStateGraph:
    """创建只读 Agent 图。"""

    graph = StateGraph(ReadonlyState)
    graph.add_node("decide", _make_decide_node(gateway, policy, max_steps))
    graph.add_node("execute_tool", _make_execute_tool_node(policy))
    graph.add_node("review", _make_review_node(gateway))
    graph.add_node("report", _make_report_node())

    graph.add_edge(START, "decide")
    graph.add_conditional_edges(
        "decide",
        _route_after_decide,
        {
            "execute_tool": "execute_tool",
            "review": "review",
        },
    )
    graph.add_edge("execute_tool", "decide")
    graph.add_edge("review", "report")
    graph.add_edge("report", END)

    return graph.compile()


def _make_decide_node(
    gateway: LLMGateway,
    policy: ToolPolicy,
    max_steps: int,
):
    def decide_node(state: ReadonlyState) -> dict[str, Any]:
        step_count = int(state.get("step_count", 0)) + 1

        if step_count > max_steps:
            return {
                "step_count": step_count,
                "decision": _finish_decision("超过最大决策步数，安全结束"),
                "termination_reason": "step_limit",
                "error": "step_limit",
            }

        if policy.budget.remaining <= 0:
            return {
                "step_count": step_count,
                "decision": _finish_decision("已达到最大工具调用次数"),
                "termination_reason": "budget_exhausted",
                "error": None,
            }

        context = {
            "user_input": copy.deepcopy(state.get("user_input", {})),
            "analysis_goal": state.get("analysis_goal", ANALYSIS_GOAL),
            "allowed_tools": [
                {
                    "name": name,
                    "description": policy.tool_descriptions().get(name, ""),
                    "required_args": ["question"],
                }
                for name in policy.allowed_tools
            ],
            # 历史相似诊断只给问题与结论摘要，并显式标 reference_only。
            # 不把历史 task_id 放进 decide 上下文，避免模型误把它当作
            # 本轮 evidence ID；完整记录保留在 State / 报告中供回查。
            "similar_past_diagnoses": [
                {
                    "question": item.get("question", ""),
                    "diagnosis_conclusion": item.get(
                        "diagnosis_conclusion", ""
                    ),
                    "evidence_status": item.get("evidence_status", ""),
                    "reference_only": True,
                }
                for item in state.get("similar_past_diagnoses", [])
            ],
            "previous_calls": copy.deepcopy(state.get("tool_calls", [])),
            "previous_results": copy.deepcopy(
                state.get("query_results", [])
            ),
            # 只给证据的 ID / 工具 / 成功与否 / 摘要：
            # 模型提交结论时只能引用这里真实存在的 ID，
            # 全文结果已在 previous_results 里，不重复塞。
            "evidence": [
                {
                    "evidence_id": item.get("evidence_id"),
                    "tool_name": item.get("tool_name"),
                    "success": item.get("success"),
                    "summary": item.get("summary"),
                }
                for item in state.get("evidence", [])
            ],
            "remaining_calls": policy.budget.remaining,
        }

        try:
            decision = validate_tool_decision(gateway.decide(context))
        except Exception as exc:
            # 区分两类失败：
            # - 模型输出不合法（LLMProtocolError，没有 kind）→ invalid_llm_output
            # - 模型调用失败（有 kind：quota / auth / network …）→ llm_<kind>
            # 这两类的排查方向完全不同，混成一句话会把人事带偏。
            kind = getattr(exc, "kind", None)
            called_ok = isinstance(kind, str) and bool(kind)

            return {
                "step_count": step_count,
                "decision": _finish_decision(
                    "模型调用失败，安全结束"
                    if called_ok
                    else "模型输出不合法，安全结束"
                ),
                "termination_reason": (
                    f"llm_{kind}" if called_ok else "invalid_llm_output"
                ),
                "error": f"{type(exc).__name__}: {exc}",
            }

        # 后端拦截重复调用已不可用的工具：提示词规则 3 已要求
        # 不要重复，但真实模型在 RAG 超时时仍连调 query_knowledge
        # 4 次烧光预算（测评 manual-knowledge 用例耗时 66 秒）。
        # 只拦“服务不可用/等待超时”这类重试也不会变好的失败；
        # no_result、参数不合法等换个问法可能成功的失败不拦。
        if decision.get("action") == "call_tool" and _is_unavailable_repeat(
            decision.get("tool_name", ""),
            list(state.get("tool_calls", [])),
        ):
            return {
                "step_count": step_count,
                "decision": _finish_decision(
                    "同一工具已因服务不可用失败，"
                    "后端拦截重复调用，安全结束"
                ),
                "submitted_conclusion": "",
                "submitted_evidence_ids": [],
                "termination_reason": "failed_tool_repeat_blocked",
                "error": None,
            }

        return {
            "step_count": step_count,
            "decision": decision,
            "submitted_conclusion": decision.get(
                "candidate_root_cause", ""
            ),
            "submitted_evidence_ids": list(
                decision.get("supporting_evidence_ids", [])
            ),
            "termination_reason": "",
            "error": None,
        }

    decide_node.__name__ = "decide_node"
    return decide_node


def _make_execute_tool_node(policy: ToolPolicy):
    def execute_tool_node(state: ReadonlyState) -> dict[str, Any]:
        decision = state.get("decision") or {}
        tool_name = decision.get("tool_name")
        arguments = decision.get("arguments")

        tool_calls = list(state.get("tool_calls", []))
        query_results = list(state.get("query_results", []))
        evidence = list(state.get("evidence", []))

        try:
            outcome = policy.execute_call(tool_name, arguments)
        except ToolPolicyError as exc:
            record = _rejected_record(
                call_index=len(tool_calls) + 1,
                tool_name=tool_name if isinstance(tool_name, str) else "",
                arguments=arguments,
                error=exc.message,
            )
            tool_calls.append(record)
            query_results.append(
                {
                    "call_index": record["call_index"],
                    "tool_name": record["tool_name"],
                    "success": False,
                    "result_known": True,
                    "result": None,
                    "error": exc.message,
                }
            )
            return {
                "tool_calls": tool_calls,
                "query_results": query_results,
                "evidence": evidence,
                "error": exc.message,
            }

        tool_calls.append(outcome.record)
        query_results.append(
            {
                "call_index": outcome.record["call_index"],
                "tool_name": outcome.record["tool_name"],
                "success": outcome.record["success"],
                "result_known": outcome.record["result_known"],
                "result": copy.deepcopy(outcome.result),
                "error": outcome.record["error"],
            }
        )

        evidence.append(_to_evidence(outcome, len(evidence) + 1))

        return {
            "tool_calls": tool_calls,
            "query_results": query_results,
            "evidence": evidence,
            "error": outcome.record["error"],
        }

    execute_tool_node.__name__ = "execute_tool_node"
    return execute_tool_node


def _make_review_node(gateway: LLMGateway):
    def review_node(state: ReadonlyState) -> dict[str, Any]:
        evidence = list(state.get("evidence", []))
        tool_calls = list(state.get("tool_calls", []))
        termination_reason = state.get("termination_reason", "")

        status, supporting_ids, contradicting_ids = _deterministic_status(
            evidence=evidence,
            tool_calls=tool_calls,
            termination_reason=termination_reason,
            question=_question_of(state),
        )

        explanation = _safe_explanation(gateway, state, status)

        # 结论来自模型，但必须过后端校验：
        # - 模型没给出候选根因 → 不能确认，降级为证据不足
        # - 模型引用的证据 ID → 先经 _sanitize_supporting_ids 清洗，
        #   再由 validate_evidence_review 做结构校验。
        # 真实测评发现：确定性判定已 supported 时，真实模型常把
        # evidence_ids 留空、或把失败的 query_knowledge 一起引用，
        # 旧逻辑整单降级。清洗规则：编造不存在的 ID 仍降级；
        # 失败/历史参考引用剔除；无有效引用时回退后端确定性证据。
        candidate = ""
        citation_notes: list[str] = []
        if status == "supported":
            deterministic_ids = list(supporting_ids)
            submitted = (state.get("submitted_conclusion") or "").strip()
            if submitted:
                # 模型经 submit_conclusion 提交的结论是权威提议，
                # 证据引用只认它提交的那一组，不与解释阶段的引用混用：
                # 结论 A 配引用 B 通过校验，等于没校验。
                candidate = submitted
                supporting_ids, citation_notes = (
                    _sanitize_supporting_ids(
                        list(state.get("submitted_evidence_ids") or []),
                        evidence,
                        deterministic_ids,
                    )
                )
            else:
                # 没有提交结论（如预算耗尽被动结束、旧 Mock 决策）：
                # 沿用改造前路径，候选根因来自证据解释阶段。
                candidate = (
                    explanation.get("candidate_root_cause") or ""
                ).strip()

                model_supporting = (
                    explanation.get("supporting_evidence_ids") or []
                )
                if model_supporting:
                    supporting_ids, citation_notes = (
                        _sanitize_supporting_ids(
                            list(model_supporting),
                            evidence,
                            deterministic_ids,
                        )
                    )

            if not candidate:
                status = "insufficient"
                supporting_ids = []
                contradicting_ids = []

        missing = _missing_information(status)
        reason = _review_reason(status)

        raw_review = {
            "status": "confirmed" if status == "supported" else "insufficient",
            "candidate_root_cause": candidate,
            "supporting_evidence_ids": supporting_ids,
            "contradicting_evidence_ids": contradicting_ids,
            "missing_information": missing,
            "reason": reason,
            "next_action": (
                "generate_report" if status == "supported" else "manual_review"
            ),
        }

        validation_errors = _validate_with_existing(
            raw_review, evidence
        )

        # 确定性规则优先；校验失败时不得确认结论。
        if status == "supported" and validation_errors:
            status = "insufficient"
            supporting_ids = []
            contradicting_ids = []
            candidate = ""
            missing = list(missing) + ["证据引用未通过后端校验"]
            reason = "证据引用未通过后端校验，降级为证据不足。"

        review = {
            "status": status,
            "candidate_root_cause": candidate,
            "supporting_evidence_ids": list(supporting_ids),
            "contradicting_evidence_ids": list(contradicting_ids),
            "missing_information": list(missing),
            "reason": reason,
            "next_action": (
                "generate_report" if status == "supported" else "manual_review"
            ),
            "validation_errors": validation_errors,
            # 引用清洗记录：剔除了什么、是否回退确定性证据，
            # 测评和排查时能直接看到降级/放行的原因。
            "citation_notes": citation_notes,
            "llm_reason": explanation.get("reason", ""),
        }

        return {
            "review": review,
            "evidence_status": status,
        }

    review_node.__name__ = "review_node"
    return review_node


def _make_report_node():
    def report_node(state: ReadonlyState) -> dict[str, Any]:
        status = state.get("evidence_status", "insufficient")
        review = state.get("review", {})
        execution_status = _resolve_execution_status(
            status=status,
            tool_calls=list(state.get("tool_calls", [])),
            termination_reason=state.get("termination_reason", ""),
        )

        refs: list[str] = []
        if status == "supported":
            refs = list(review.get("supporting_evidence_ids", []))
        elif status == "conflicting":
            refs = list(review.get("contradicting_evidence_ids", []))

        report: ReadonlyReport = {
            "task_id": state.get("task_id", ""),
            "question": _question_of(state),
            "analysis_goal": state.get("analysis_goal", ANALYSIS_GOAL),
            "similar_past_diagnoses": copy.deepcopy(
                state.get("similar_past_diagnoses", [])
            ),
            "tool_calls": copy.deepcopy(state.get("tool_calls", [])),
            "query_results": copy.deepcopy(state.get("query_results", [])),
            "evidence": copy.deepcopy(state.get("evidence", [])),
            "evidence_status": status,
            "diagnosis_conclusion": _conclusion(
                status, str(review.get("candidate_root_cause", "") or "")
            ),
            "diagnosis_evidence_refs": refs,
            "recommendations": _recommendations(
                status, list(state.get("evidence") or [])
            ),
            "unconfirmed_items": _unconfirmed_items(status),
            "evidence_supports_candidate": status == "supported",
            "real_environment_verified": False,
            # P1-A 只读：任何生成的报告都只允许人工复核，不允许自动处理。
            "manual_handling_allowed": True,
            "confirmation_scope": CONFIRMATION_SCOPE_LOCAL_MOCK,
            # deprecated: 兼容旧调用方；仅表示本地证据规则支持。
            "confirmed": status == "supported",
            "execution_status": execution_status,
            # 失败原因必须进报告：否则出了问题只能看到"失败了"，看不到"为什么"
            "error": state.get("error"),
            "termination_reason": state.get("termination_reason", ""),
            "generated_at": _utc_now(),
        }

        return {
            "final_report": report,
            "execution_status": execution_status,
        }

    report_node.__name__ = "report_node"
    return report_node


def _route_after_decide(state: ReadonlyState) -> str:
    if state.get("termination_reason"):
        return "review"

    decision = state.get("decision") or {}
    if decision.get("action") == "call_tool":
        return "execute_tool"
    return "review"


def _sanitize_supporting_ids(
    submitted_ids: list[str],
    evidence: list[ReadonlyEvidence],
    deterministic_ids: list[str],
) -> tuple[list[str], list[str]]:
    """清洗模型提交的证据引用，返回 (可用引用, 清洗记录)。

    规则（后端规则定结论，引用只是模型提议）：
    - 引用了不存在的证据 ID（编造）→ 原样返回，交给
      validate_evidence_review 报错并降级，防幻觉防线不破；
    - 引用了失败证据或 query_knowledge 历史参考 → 剔除该引用，
      其余有效引用保留，不连带否掉整单；
    - 没有任何有效引用（留空或只引用失败证据）→ 回退到后端
      确定性判定算出的成功证据（不含知识库历史参考）。
    """

    evidence_by_id = {
        str(item.get("evidence_id")): item
        for item in evidence
        if item.get("evidence_id")
    }

    notes: list[str] = []
    valid: list[str] = []
    seen: set[str] = set()
    for evidence_id in submitted_ids:
        if not isinstance(evidence_id, str) or evidence_id in seen:
            continue
        seen.add(evidence_id)
        item = evidence_by_id.get(evidence_id)
        if item is None:
            # 编造引用：不清洗，原样交给校验降级。
            return list(submitted_ids), [
                f"引用了不存在的证据 {evidence_id}，按编造处理"
            ]
        if item.get("tool_name") == "query_knowledge":
            notes.append(
                f"剔除历史参考引用 {evidence_id}"
                "（知识库不是当前事实证据）"
            )
            continue
        if item.get("success") is not True:
            notes.append(f"剔除失败证据引用 {evidence_id}")
            continue
        valid.append(evidence_id)

    if valid:
        return valid, notes

    fallback = [
        evidence_id
        for evidence_id in deterministic_ids
        if evidence_id in evidence_by_id
        and evidence_by_id[evidence_id].get("success") is True
        and evidence_by_id[evidence_id].get("tool_name")
        != "query_knowledge"
    ]
    if fallback:
        notes.append(
            "模型未提供有效引用，回退后端确定性证据 "
            + ", ".join(fallback)
        )
        return fallback, notes

    return [], notes


def _is_unavailable_repeat(
    tool_name: str,
    tool_calls: list[ToolCallRecord],
) -> bool:
    """同一工具是否已因服务不可用/超时失败过。

    这类失败重试也不会变好（RAG 服务挂了、等待超时），
    后端直接拦截重复调用，省预算和时间。
    no_result、参数不合法等换个问法可能成功的失败不拦。
    """

    if not tool_name:
        return False
    for record in tool_calls:
        if record.get("tool_name") != tool_name:
            continue
        if record.get("success") is True:
            continue
        if record.get("status") == "unknown":
            return True
        error = str(record.get("error") or "")
        if error in {"service_unavailable", "wait_timeout"}:
            return True
    return False


def _deterministic_status(
    *,
    evidence: list[ReadonlyEvidence],
    tool_calls: list[ToolCallRecord],
    termination_reason: str,
    question: str = "",
) -> tuple[EvidenceStatus, list[str], list[str]]:
    if not tool_calls:
        return "insufficient", [], []

    if all(record.get("success") is not True for record in tool_calls):
        return "tool_failure", [], []

    facts = _aggregate_facts(evidence)
    log_facts = facts.get("query_logs", {})
    db_facts = facts.get("query_live_data", {})
    sync_facts = facts.get("query_sync_records", {})

    has_error = log_facts.get("has_error") is True
    zero_count = db_facts.get("zero_duration_count", 0)
    try:
        zero_count = int(zero_count)
    except (TypeError, ValueError):
        zero_count = 0
    sync_status = sync_facts.get("latest_sync_status", "")

    successful_ids = [
        str(item.get("evidence_id"))
        for item in evidence
        if item.get("success") is True and item.get("evidence_id")
    ]

    if sync_status == "success" and has_error and zero_count > 0:
        conflicts = [
            str(item.get("evidence_id"))
            for item in evidence
            if item.get("success") is True
            and item.get("tool_name") in {"query_logs", "query_sync_records"}
            and item.get("evidence_id")
        ]
        return "conflicting", [], conflicts

    if sync_status == "failed" and has_error and zero_count > 0:
        return "supported", successful_ids, []

    # 电商确定性事实参与判定（测评发现的缺口）：
    # 订单待发货超时 / 退款超时 / 物流停滞 / 派送异常 /
    # 零库存仍有待发货单 / 低库存预警，任一明确异常事实
    # 与用户问题对齐，即可支持候选结论。
    # 模型结论仍须在 review 里带本轮 success=True 的证据 ID，
    # 这里只决定证据状态，不替模型写结论。
    if _ecommerce_facts_support(facts, question):
        return "supported", successful_ids, []

    if termination_reason == "budget_exhausted":
        return "budget_exhausted", [], []

    return "insufficient", successful_ids, []


def _ecommerce_facts_support(
    facts: dict[str, dict[str, Any]],
    question: str,
) -> bool:
    """电商确定性事实是否支持候选结论。

    工具返回的是全量记录，异常事实几乎总存在；判定必须把异常
    对齐到用户问的那一单，否则问不存在的订单也会被判有证据：
    - 问题里带订单号 / 运单号 / SKU：异常 ID 必须命中它；
    - 问题没带具体 ID：异常计数 > 0 且问题关键词相关才算；
    - 已签收是正常状态，只在问题明确问到该订单时支持
      “已签收”这类结论，不作异常证据泛化使用。
    """

    order_facts = facts.get("query_orders", {})
    logistics_facts = facts.get("query_logistics", {})
    inventory_facts = facts.get("query_inventory", {})

    mentioned_orders = set(re.findall(r"ORD-[\w-]+", question))
    mentioned_skus = set(re.findall(r"SKU-[\w-]+", question))
    mentioned_waybills = set(re.findall(r"\b[A-Z]{2}\d{8,}\b", question))

    def _ids(source: Mapping[str, Any], key: str) -> set[str]:
        values = source.get(key)
        if isinstance(values, list):
            return {str(v) for v in values if v}
        return set()

    def _count(source: Mapping[str, Any], key: str) -> int:
        try:
            return int(source.get(key, 0))
        except (TypeError, ValueError):
            return 0

    # 订单异常：待发货超时 / 退款超时
    stuck_ids = _ids(order_facts, "stuck_order_ids")
    refund_ids = _ids(order_facts, "refund_timeout_order_ids")
    if mentioned_orders & (stuck_ids | refund_ids):
        return True
    if not mentioned_orders:
        if stuck_ids and any(
            kw in question for kw in ("发货", "订单", "没发")
        ):
            return True
        if refund_ids and "退款" in question:
            return True

    # 已签收：证据支持“该订单已签收”的正常结论
    if mentioned_orders & _ids(order_facts, "signed_order_ids"):
        return True

    # 物流异常：停滞 / 派送异常
    stalled_nos = _ids(logistics_facts, "stalled_waybill_nos")
    failed_nos = _ids(logistics_facts, "delivery_failed_waybill_nos")
    if mentioned_waybills & (stalled_nos | failed_nos):
        return True
    if not mentioned_waybills:
        if stalled_nos and any(
            kw in question
            for kw in ("物流", "包裹", "运单", "没更新", "停")
        ):
            return True
        if failed_nos and "派送" in question:
            return True

    # 库存异常：零库存仍有待发货单 / 低库存预警
    out_skus = _ids(inventory_facts, "out_of_stock_skus")
    low_skus = _ids(inventory_facts, "low_stock_skus")
    if mentioned_skus & (out_skus | low_skus):
        return True
    if not mentioned_skus and "库存" in question:
        if _count(inventory_facts, "out_of_stock_with_pending_count") > 0:
            return True
        if _count(inventory_facts, "low_stock_count") > 0:
            return True

    return False


def _aggregate_facts(
    evidence: list[ReadonlyEvidence],
) -> dict[str, dict[str, Any]]:
    aggregated: dict[str, dict[str, Any]] = {}
    for item in evidence:
        if item.get("success") is not True:
            continue
        tool_name = item.get("tool_name")
        facts = item.get("facts")
        if isinstance(tool_name, str) and isinstance(facts, dict):
            aggregated[tool_name] = copy.deepcopy(facts)
    return aggregated


def _safe_explanation(
    gateway: LLMGateway,
    state: ReadonlyState,
    status: EvidenceStatus,
) -> ReviewExplanation:
    context = {
        "user_input": copy.deepcopy(state.get("user_input", {})),
        "evidence": [
            {
                "evidence_id": item.get("evidence_id"),
                "tool_name": item.get("tool_name"),
                "success": item.get("success"),
                "summary": item.get("summary"),
                "facts": copy.deepcopy(item.get("facts", {})),
            }
            for item in state.get("evidence", [])
        ],
        "tool_calls": copy.deepcopy(state.get("tool_calls", [])),
        "draft_status": status,
    }

    try:
        return gateway.explain_review(context)
    except LLMProtocolError as exc:
        return {
            "reason": f"LLM 解释结构非法：{exc}",
            "candidate_root_cause": "",
            "supporting_evidence_ids": [],
            "contradicting_evidence_ids": [],
            "missing_information": [],
        }
    except Exception:
        return {
            "reason": "LLM 解释不可用，仅使用确定性规则",
            "candidate_root_cause": "",
            "supporting_evidence_ids": [],
            "contradicting_evidence_ids": [],
            "missing_information": [],
        }


def _validate_with_existing(
    raw_review: Mapping[str, Any],
    evidence: list[ReadonlyEvidence],
) -> list[str]:
    """复用 agent.nodes.validate_evidence_review 做结构/证据 ID 校验。

    延迟导入，避免本模块顶层扩大导入面。
    """

    try:
        from agent.nodes import validate_evidence_review

        validated = validate_evidence_review(dict(raw_review), list(evidence))
        return list(validated.get("validation_errors", []))
    except Exception as exc:
        return [f"证据校验函数不可用：{type(exc).__name__}: {exc}"]


def _to_evidence(outcome: ToolCallOutcome, index: int) -> ReadonlyEvidence:
    record = outcome.record
    result = outcome.result or {}
    source = result.get("source")
    if not isinstance(source, str) or not source:
        source = record["tool_name"]

    return {
        "evidence_id": f"E-{index:04d}",
        "kind": _evidence_kind(record["tool_name"]),
        "source": source,
        "summary": record["summary"],
        "success": record["success"],
        "collected_at": record["executed_at"],
        "tool_name": record["tool_name"],
        "facts": copy.deepcopy(outcome.facts),
    }


def _evidence_kind(tool_name: str) -> str:
    if tool_name == "query_logs":
        return "log"
    if tool_name == "query_live_data":
        return "db_query"
    return "metric"


def _rejected_record(
    *,
    call_index: int,
    tool_name: str,
    arguments: object,
    error: str,
) -> ToolCallRecord:
    if isinstance(arguments, dict):
        safe_arguments = copy.deepcopy(arguments)
    else:
        safe_arguments = {}
    return {
        "call_index": call_index,
        "tool_name": tool_name,
        "arguments": safe_arguments,
        "status": "rejected",
        "success": False,
        "result_known": True,
        "summary": error,
        "error": error,
        "executed_at": _utc_now(),
    }


def _finish_decision(reason: str) -> ToolDecision:
    return {
        "action": "finish",
        "tool_name": "",
        "arguments": {},
        "reason": reason,
    }


def _resolve_execution_status(
    *,
    status: EvidenceStatus,
    tool_calls: list[ToolCallRecord],
    termination_reason: str,
) -> ExecutionStatus:
    if termination_reason == "invalid_llm_output":
        return "stopped_invalid_llm_output"
    if termination_reason.startswith("llm_"):
        return "stopped_llm_error"
    if any(record.get("status") == "unknown" for record in tool_calls):
        return "stopped_tool_timeout"
    if status == "tool_failure":
        return "stopped_tool_failure"
    if status == "budget_exhausted":
        return "stopped_budget_exhausted"
    if status == "supported":
        return "completed"
    return "completed_without_evidence"


def _missing_information(status: EvidenceStatus) -> list[str]:
    if status == "tool_failure":
        return ["工具执行失败或结果未知，无法获得完整证据"]
    if status == "budget_exhausted":
        return [f"已达到最大查询次数 {MAX_TOOL_CALLS} 次，证据仍不足"]
    if status == "conflicting":
        return ["同步记录与日志/业务数据相互矛盾，需要人工核对真实数据"]
    if status == "insufficient":
        return ["缺少与问题对应的确定性证据（日志/同步/订单/物流/库存）"]
    return ["当前证据来自本地模拟工具，未验证真实 LCJ 环境"]


def _review_reason(status: EvidenceStatus) -> str:
    if status == "supported":
        return "确定性证据与后端规则一致，支持候选结论。"
    if status == "conflicting":
        return "同步记录显示 success，但日志存在 ERROR 且直播时长为 0。"
    if status == "tool_failure":
        return "工具执行失败或结果未知，无法形成有效证据链。"
    if status == "budget_exhausted":
        return "已达到最大查询次数，证据仍不足以确认原因。"
    return "已有证据不足以确认故障原因。"


def _conclusion(status: EvidenceStatus, candidate: str = "") -> str:
    if status == "supported":
        # 结论不再写死，由模型给出；空字符串说明模型无法命名根因，
        # 此时 review_node 已把状态降级为 insufficient，正常走不到这里。
        if candidate:
            return f"基于当前只读证据，候选原因为{candidate}。"
        return "证据支持存在异常，但未能确定具体根因。"
    if status == "conflicting":
        return "证据冲突，无法确认故障原因。"
    if status == "tool_failure":
        return "工具执行失败或结果未知，无法确认故障原因。"
    if status == "budget_exhausted":
        return "已达到最大查询次数，证据不足，无法确认故障原因。"
    return "证据不足，无法确认故障原因。"


def _recommendations(
    status: EvidenceStatus,
    evidence: list[ReadonlyEvidence] | None = None,
) -> list[str]:
    base = [
        "检查 live_daily_summary 跨天汇总任务的调度与失败重试记录。",
        "核对 2026-11-12 直播统计的生成结果与上游事件。",
        "在真实 LCJ 环境中人工复核日志、数据库和同步记录。",
    ]

    # 知识库命中的是"历史处理方案"，不是当前故障的证据，
    # 所以不参与根因判定，只在建议里单独列出并明确标注来源性质。
    references: list[str] = []
    for item in evidence or []:
        if item.get("tool_name") == "query_knowledge" and item.get("success") is True:
            references.append(
                f"历史参考（{item.get('source')}）：{item.get('summary')}"
            )

    if status == "supported":
        return base + references

    return base + references + ["不要基于当前结果执行任何修复或写操作。"]


def _unconfirmed_items(status: EvidenceStatus) -> list[str]:
    items = [
        "当前证据来自本地模拟工具，不代表真实 LCJ 状态。",
        "未连接真实数据库，未读取真实日志文件。",
        "未执行任何修复、写入或迁移操作。",
    ]
    if status == "supported":
        items.append("真实 LCJ 环境尚未验证，候选原因仍需人工复核。")
    else:
        items.append("故障根因尚未确认。")
    return items


def _normalize_similar_past_diagnoses(
    similar_past_diagnoses: Sequence[Mapping[str, Any]] | None,
) -> list[SimilarPastDiagnosis]:
    """清洗注入的历史诊断：只保留已确认记录，最多两条。

    diagnosis_store.find_similar 已经只返回 supported 记录；
    这里再守一道边界，避免其他调用方把未确认结论塞进 decide，
    也避免异常结构或过长列表撑大每轮上下文。
    """
    if not similar_past_diagnoses:
        return []

    normalized: list[SimilarPastDiagnosis] = []
    for item in similar_past_diagnoses:
        if not isinstance(item, Mapping):
            continue
        if item.get("evidence_status") != "supported":
            continue

        question = item.get("question")
        conclusion = item.get("diagnosis_conclusion")
        if not isinstance(question, str) or not question.strip():
            continue
        if not isinstance(conclusion, str) or not conclusion.strip():
            continue

        task_id = item.get("task_id")
        normalized.append(
            {
                "task_id": task_id if isinstance(task_id, str) else "",
                "question": question.strip(),
                "diagnosis_conclusion": conclusion.strip(),
                "evidence_status": "supported",
            }
        )
        if len(normalized) >= 2:
            break

    return normalized


def _normalize_user_input(user_input: Mapping[str, Any] | str) -> dict[str, Any]:
    if isinstance(user_input, str):
        content = user_input.strip()
        if not content:
            raise ValueError("user_input 不能为空")
        return {"system_name": "LCJ", "content": content}

    if not isinstance(user_input, Mapping):
        raise TypeError("user_input 必须是字符串或字典")

    normalized = dict(user_input)
    content = normalized.get("content")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("user_input.content 不能为空")

    system_name = normalized.get("system_name", "LCJ")
    if not isinstance(system_name, str):
        system_name = "LCJ"

    return {
        "system_name": system_name,
        "content": content.strip(),
    }


def _question_of(state: ReadonlyState) -> str:
    user_input = state.get("user_input") or {}
    content = user_input.get("content")
    return content if isinstance(content, str) else ""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


__all__ = [
    "ANALYSIS_GOAL",
    "DEFAULT_MAX_STEPS",
    "ExecutionStatus",
    "EvidenceStatus",
    "InMemoryReadonlyExecutionStore",
    "ReadonlyAgent",
    "ReadonlyEvidence",
    "ReadonlyReport",
    "ReadonlyState",
    "SimilarPastDiagnosis",
    "build_readonly_graph",
]

