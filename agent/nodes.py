"""LCJ 企业系统智能故障诊断 Agent 的节点实现（TASK-002 / TASK-003）。

设计约束：
1. 模块导入阶段不导入 main / llm_service，避免触发数据库初始化、.env 读取
   和 API Key 校验等副作用；
2. 真正调用旧代码的适配函数只在节点执行时延迟导入；
3. 节点通过工厂函数支持注入分析函数与调查工具，测试可以完全隔离外部依赖；
4. 节点只读取 AgentState，不直接访问数据库，也不执行任何数据库修改；
5. 调查工具第一版全部使用模拟数据，不连接真实业务库。
"""

import json
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Protocol

from agent.state import (
    AgentState,
    EvidenceItem,
    EvidenceKind,
    EvidenceReview,
    LLMAnalysis,
    RuleAnalysis,
)
from core.executor import ToolExecutor
from tools.database_tool import DATABASE_SOURCE
from tools.log_tool import LOG_SOURCE
from tools.registry import (
    QUERY_LIVE_DATA_TOOL,
    QUERY_LOGS_TOOL,
    QUERY_SYNC_RECORDS_TOOL,
    build_default_registry,
)
from tools.sync_tool import SYNC_SOURCE

# 默认最大重试次数；当前最小工作流不会真正重试，仅写入 workflow 供后续扩展
DEFAULT_MAX_RETRIES = 2

# 证据审查允许的最终状态与下一步动作
_ALLOWED_REVIEW_STATUSES = {
    "confirmed",
    "insufficient",
    "conflicting",
    "invalid",
}
_ALLOWED_REVIEW_NEXT_ACTIONS = {
    "generate_report",
    "investigate_more",
    "manual_review",
}

# investigate_more 在当前阶段统一转人工复核的原因
_INVESTIGATE_MORE_NOTE = (
    "当前尚未实现新的定向调查策略，避免重复查询相同模拟数据。"
)


class RuleAnalyzer(Protocol):
    """规则分析函数协议，输出字段与现有 analyze_problem 的结果对齐。"""

    def __call__(self, system_name: str, content: str) -> RuleAnalysis:
        ...


class LLMAnalyzer(Protocol):
    """LLM 分析函数协议，输出字段与现有 analyze_with_llm 的结果对齐。"""

    def __call__(self, system_name: str, content: str) -> LLMAnalysis:
        ...


class InvestigationTool(Protocol):
    """调查工具协议，接收用户问题并返回结构化结果字典。"""

    def __call__(self, question: str) -> dict:
        ...


class EvidenceReviewer(Protocol):
    """证据审查协议，接收结构化审查输入并返回 LLM 原始结果。"""

    def __call__(self, payload: dict) -> dict:
        ...


def _read_issue(state: AgentState) -> tuple[str, str]:
    """从 State 中取出系统名与问题内容，缺少必要数据时给出明确错误。"""

    issue = state.get("issue")
    if not issue:
        raise ValueError("AgentState 缺少 issue，节点无法执行")

    system_name = issue.get("system_name", "")
    content = issue.get("content", "")

    if not content:
        raise ValueError("issue.content 为空，节点无法执行")

    return system_name, content


def _build_workflow(
    state: AgentState,
    *,
    stage: str,
    current_node: str,
) -> dict:
    """在保留已有 workflow 字段的基础上更新阶段与当前节点。"""

    workflow = dict(state.get("workflow") or {})
    workflow["stage"] = stage
    workflow["current_node"] = current_node
    workflow.setdefault("retry_count", 0)
    workflow.setdefault("max_retries", DEFAULT_MAX_RETRIES)
    return workflow


def _default_rule_analyzer(system_name: str, content: str) -> RuleAnalysis:
    """默认规则分析适配器：延迟导入 main，复用 analyze_problem。

    注意：导入 main 会执行 init_db()（幂等建表）并加载 llm_service 的 .env
    配置。该导入只发生在节点真正执行时，测试通过注入 Fake 完全避开。
    """

    import main

    result = main.analyze_problem(
        main.Issue(system_name=system_name, content=content)
    )

    return {
        "module": result["module"],
        "issue_type": result["issue_type"],
        "priority": result["priority"],
        "priority_reason": result["priority_reason"],
        "suggestion": result["suggestion"],
        "troubleshooting_steps": list(result["troubleshooting_steps"]),
        "source": result["source"],
    }


def _default_llm_analyzer(system_name: str, content: str) -> LLMAnalysis:
    """默认 LLM 分析适配器：延迟导入 llm_service，复用 analyze_with_llm。

    导入 llm_service 会读取 .env 并校验 API Key；调用会真实请求 DeepSeek。
    测试必须注入 Fake，禁止触发该默认实现。
    """

    import llm_service

    result = llm_service.analyze_with_llm(
        system_name=system_name,
        content=content,
    )

    return {
        "problem_summary": result["problem_summary"],
        "possible_modules": list(result["possible_modules"]),
        "possible_causes": list(result["possible_causes"]),
        "troubleshooting_steps": list(result["troubleshooting_steps"]),
        "confirmed": result["confirmed"],
    }


def _default_evidence_reviewer(payload: dict) -> dict:
    """默认证据审查适配器（当前尚不可用）。

    llm_service 目前只提供 analyze_with_llm(system_name, content)，没有证据
    审查接口。这里不凭空调用不存在的方法，而是明确抛出错误；调用方会把该
    错误转换为 status="invalid"、next_action="manual_review" 的审查结果。
    """

    raise NotImplementedError(
        "llm_service 尚未提供证据审查接口（预期为 review_evidence）；"
        "请先扩展 llm_service，或通过 build_graph(evidence_reviewer=...) 注入实现。"
    )


def _new_evidence_id() -> str:
    """生成唯一证据编号，例如 E-1A2B3C4D。"""

    return f"E-{uuid.uuid4().hex[:8].upper()}"


def _now_iso() -> str:
    """返回 ISO 8601 格式的当前时间（UTC）。"""

    return datetime.now(timezone.utc).isoformat()


def _run_tool(
    *,
    kind: EvidenceKind,
    executor: ToolExecutor,
    tool_name: str,
    question: str,
    default_source: str,
) -> EvidenceItem:
    """通过统一 Executor 执行单个调查工具，并转换为一条 EvidenceItem。

    工具查找、参数校验、权限检查和异常捕获都由 Executor 负责；
    这里只做“执行结果 → 证据结构”的适配，保证：
    - 旧工具返回字段（success/source/summary/error）语义不变；
    - 任何异常或异常结果都会转成 success=False 的证据，
      单个工具失败不会影响其他调查结果。
    """

    try:
        outcome = executor.execute(tool_name, {"question": question})

        payload = outcome.get("result")
        if not isinstance(payload, dict):
            payload = {}

        result = payload
        success = bool(outcome.get("success")) and bool(result.get("success"))
        source = str(result.get("source") or default_source)
        summary = str(result.get("summary") or "").strip()
        error = result.get("error") or outcome.get("error")

        # success=True 但没有任何摘要，视为异常结果，不能伪装成功
        if success and not summary:
            success = False
            summary = "调查失败：工具返回成功但缺少结果摘要。"
            error = error or "missing summary"

        if not summary:
            summary = f"调查失败：{error or '未提供失败原因'}"

        return {
            "evidence_id": _new_evidence_id(),
            "kind": kind,
            "source": source,
            "summary": summary,
            "success": success,
            "collected_at": _now_iso(),
        }

    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        return {
            "evidence_id": _new_evidence_id(),
            "kind": kind,
            "source": default_source,
            "summary": f"调查失败：{message}",
            "success": False,
            "collected_at": _now_iso(),
        }


def _parse_review_result(raw_result: object) -> tuple[dict, list[str]]:
    """把 LLM 输出规范化为字典；无法解析时返回空字典和结构错误。"""

    if isinstance(raw_result, str):
        try:
            raw_result = json.loads(raw_result)
        except json.JSONDecodeError as exc:
            return {}, [f"LLM 返回内容无法解析为 JSON：{exc}"]

    if not isinstance(raw_result, dict):
        return {}, [
            "LLM 返回结构错误：期望 dict，"
            f"实际为 {type(raw_result).__name__}"
        ]

    return raw_result, []


def _read_review_string(
    data: dict,
    field: str,
    errors: list[str],
) -> str:
    """读取必需字符串字段，缺失或类型错误时记录问题。"""

    if field not in data:
        errors.append(f"缺少字段：{field}")
        return ""

    value = data[field]
    if not isinstance(value, str):
        errors.append(f"字段类型错误：{field} 必须是字符串")
        return ""

    return value


def _read_review_string_list(
    data: dict,
    field: str,
    errors: list[str],
) -> list[str]:
    """读取必需字符串数组字段，缺失或类型错误时记录问题。"""

    if field not in data:
        errors.append(f"缺少字段：{field}")
        return []

    value = data[field]
    if not isinstance(value, list):
        errors.append(f"字段类型错误：{field} 必须是字符串数组")
        return []

    if not all(isinstance(item, str) for item in value):
        errors.append(f"字段类型错误：{field} 必须全部是字符串")
        return []

    return list(value)


def validate_evidence_review(
    raw_result: object,
    evidence: list[EvidenceItem],
) -> EvidenceReview:
    """对 LLM 证据审查结果执行后端确定性校验。

    校验项：
    1. 返回结构、字段类型是否完整；
    2. status 与 next_action 是否在允许枚举内；
    3. 引用的证据 ID 是否真实存在；
    4. 支持/反向证据是否都采集成功（success=True）；
    5. confirmed 是否至少有一条有效支持证据。

    任何一项不通过，最终 status 都强制为 invalid，next_action 强制为
    manual_review，不会接受 LLM 的 confirmed 结论。
    """

    validation_errors: list[str] = []
    data, structure_errors = _parse_review_result(raw_result)
    validation_errors.extend(structure_errors)

    llm_status = ""
    candidate_root_cause = ""
    supporting_ids: list[str] = []
    contradicting_ids: list[str] = []
    missing_information: list[str] = []
    reason = ""
    raw_next_action = ""

    if not structure_errors:
        llm_status = _read_review_string(data, "status", validation_errors)
        candidate_root_cause = _read_review_string(
            data, "candidate_root_cause", validation_errors
        )
        supporting_ids = _read_review_string_list(
            data, "supporting_evidence_ids", validation_errors
        )
        contradicting_ids = _read_review_string_list(
            data, "contradicting_evidence_ids", validation_errors
        )
        missing_information = _read_review_string_list(
            data, "missing_information", validation_errors
        )
        reason = _read_review_string(data, "reason", validation_errors)
        raw_next_action = _read_review_string(
            data, "next_action", validation_errors
        )

    if llm_status and llm_status not in _ALLOWED_REVIEW_STATUSES:
        validation_errors.append(f"非法 status：{llm_status}")

    if (
        raw_next_action
        and raw_next_action not in _ALLOWED_REVIEW_NEXT_ACTIONS
    ):
        validation_errors.append(
            f"非法 next_action：{raw_next_action}"
        )

    evidence_by_id: dict[str, EvidenceItem] = {}
    for item in evidence:
        if not isinstance(item, dict):
            continue
        evidence_id = item.get("evidence_id")
        if isinstance(evidence_id, str) and evidence_id:
            evidence_by_id[evidence_id] = item

    def _valid_ids(ids: list[str], label: str) -> list[str]:
        valid: list[str] = []
        for evidence_id in ids:
            item = evidence_by_id.get(evidence_id)
            if item is None:
                validation_errors.append(
                    f"{label}引用了不存在的证据：{evidence_id}"
                )
                continue
            if item.get("success") is not True:
                validation_errors.append(
                    f"{label}引用了未成功采集的证据：{evidence_id}"
                )
                continue
            valid.append(evidence_id)
        return valid

    valid_supporting_ids = _valid_ids(supporting_ids, "支持证据")
    _valid_ids(contradicting_ids, "反向证据")

    if llm_status == "confirmed" and not valid_supporting_ids:
        validation_errors.append(
            "confirmed 状态至少需要一条有效支持证据。"
        )

    if validation_errors:
        final_status = "invalid"
        final_next_action = "manual_review"
        # 未通过校验时，不向下游传播未经证实的候选根因
        candidate_root_cause = ""
    else:
        final_status = llm_status
        final_next_action = raw_next_action

    if final_next_action == "investigate_more":
        final_next_action = "manual_review"
        reason = f"{reason} {_INVESTIGATE_MORE_NOTE}".strip()

    if final_status == "invalid":
        final_next_action = "manual_review"

    return {
        "status": final_status,
        "llm_status": llm_status,
        "candidate_root_cause": candidate_root_cause,
        "supporting_evidence_ids": supporting_ids,
        "contradicting_evidence_ids": contradicting_ids,
        "missing_information": missing_information,
        "reason": reason,
        "next_action": final_next_action,
        "validation_errors": validation_errors,
    }


def make_triage_node(
    rule_analyzer: RuleAnalyzer | None = None,
) -> Callable[[AgentState], dict]:
    """创建 triage 节点。

    节点行为：
    1. 从 issue 读取 system_name 与 content；
    2. 调用规则分析（默认复用 main.analyze_problem）；
    3. 写入 rule_analysis，并更新 workflow.stage / current_node。
    """

    analyzer = rule_analyzer or _default_rule_analyzer

    def triage_node(state: AgentState) -> dict:
        system_name, content = _read_issue(state)
        rule_analysis = analyzer(system_name, content)

        return {
            "rule_analysis": rule_analysis,
            "workflow": _build_workflow(
                state,
                stage="triaged",
                current_node="triage",
            ),
        }

    triage_node.__name__ = "triage_node"
    return triage_node


def make_llm_analyze_node(
    llm_analyzer: LLMAnalyzer | None = None,
) -> Callable[[AgentState], dict]:
    """创建 llm_analyze 节点。

    节点行为：
    1. 从 issue 读取 system_name 与 content；
    2. 调用 DeepSeek 分析（默认复用 llm_service.analyze_with_llm）；
    3. 写入 llm_analysis，并更新 workflow.stage / current_node。
    """

    analyzer = llm_analyzer or _default_llm_analyzer

    def llm_analyze_node(state: AgentState) -> dict:
        system_name, content = _read_issue(state)
        llm_analysis = analyzer(system_name, content)

        return {
            "llm_analysis": llm_analysis,
            "workflow": _build_workflow(
                state,
                stage="analyzed",
                current_node="llm_analyze",
            ),
        }

    llm_analyze_node.__name__ = "llm_analyze_node"
    return llm_analyze_node


def make_investigate_node(
    log_tool: InvestigationTool | None = None,
    database_tool: InvestigationTool | None = None,
    sync_tool: InvestigationTool | None = None,
) -> Callable[[AgentState], dict]:
    """创建 investigate 节点。

    节点行为：
    1. 从 issue 读取问题内容；
    2. 通过 Tool Registry + Executor 调用日志、业务数据库、同步记录三个工具；
    3. 每个工具的结果转换为一条 EvidenceItem；
    4. 只返回本次新增的 evidence，由 Reducer 追加到历史证据之后；
    5. 任一工具失败时，仅该条证据 success=False，其他证据照常保留。

    注册表在节点工厂创建时构建一次，不会在每次调用时重复注册；
    log_tool / database_tool / sync_tool 仍然支持依赖注入，注入的 handler
    会替代注册表中的默认实现。
    """

    registry = build_default_registry(
        log_tool=log_tool,
        database_tool=database_tool,
        sync_tool=sync_tool,
    )
    executor = ToolExecutor(registry)

    investigations = (
        ("log", QUERY_LOGS_TOOL, LOG_SOURCE),
        ("db_query", QUERY_LIVE_DATA_TOOL, DATABASE_SOURCE),
        ("metric", QUERY_SYNC_RECORDS_TOOL, SYNC_SOURCE),
    )

    def investigate_node(state: AgentState) -> dict:
        _, content = _read_issue(state)

        new_evidence = [
            _run_tool(
                kind=kind,
                executor=executor,
                tool_name=tool_name,
                question=content,
                default_source=source,
            )
            for kind, tool_name, source in investigations
        ]

        return {
            "evidence": new_evidence,
            "workflow": _build_workflow(
                state,
                stage="investigated",
                current_node="investigate",
            ),
        }

    investigate_node.__name__ = "investigate_node"
    return investigate_node


def make_evidence_review_node(
    evidence_reviewer: EvidenceReviewer | None = None,
) -> Callable[[AgentState], dict]:
    """创建 evidence_review 节点。

    节点行为：
    1. 从 State 读取 issue、rule_analysis、llm_analysis、evidence；
    2. 调用证据审查函数，由 LLM 判断证据是否足以支持根因；
    3. 对 LLM 原始结果执行后端确定性校验；
    4. 写入 evidence_review，并更新 workflow.stage / current_node。

    审查函数异常或结果不合格时，不会中断图执行，而是产出
    status="invalid"、next_action="manual_review" 的审查结果。
    """

    reviewer = evidence_reviewer or _default_evidence_reviewer

    def evidence_review_node(state: AgentState) -> dict:
        _read_issue(state)

        evidence = [
            dict(item)
            for item in (state.get("evidence") or [])
            if isinstance(item, dict)
        ]

        payload = {
            "issue": dict(state.get("issue") or {}),
            "rule_analysis": dict(state.get("rule_analysis") or {}),
            "llm_analysis": dict(state.get("llm_analysis") or {}),
            "evidence": evidence,
        }

        reviewer_error: str | None = None
        try:
            raw_result = reviewer(payload)
        except Exception as exc:
            raw_result = {}
            reviewer_error = (
                f"证据审查服务调用失败：{type(exc).__name__}: {exc}"
            )

        review = validate_evidence_review(raw_result, evidence)

        if reviewer_error is not None:
            review["validation_errors"].insert(0, reviewer_error)
            review["status"] = "invalid"
            review["next_action"] = "manual_review"
            review["candidate_root_cause"] = ""
            if not review["reason"]:
                review["reason"] = (
                    "证据审查服务不可用，未接受任何结论。"
                )

        return {
            "evidence_review": review,
            "workflow": _build_workflow(
                state,
                stage="evidence_reviewed",
                current_node="evidence_review",
            ),
        }

    evidence_review_node.__name__ = "evidence_review_node"
    return evidence_review_node


# 默认节点实例：生产环境直接复用现有业务函数；测试请使用 make_* 注入 Fake
triage_node = make_triage_node()
llm_analyze_node = make_llm_analyze_node()
investigate_node = make_investigate_node()
evidence_review_node = make_evidence_review_node()


__all__ = [
    "EvidenceReviewer",
    "InvestigationTool",
    "LLMAnalyzer",
    "RuleAnalyzer",
    "evidence_review_node",
    "investigate_node",
    "llm_analyze_node",
    "make_evidence_review_node",
    "make_investigate_node",
    "make_llm_analyze_node",
    "make_triage_node",
    "triage_node",
    "validate_evidence_review",
]
