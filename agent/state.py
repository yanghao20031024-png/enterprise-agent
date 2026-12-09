"""LCJ 企业系统智能故障诊断 Agent 的状态定义（TASK-001）。

设计约束：
1. 仅使用 TypedDict 描述 LangGraph 状态，不使用 Pydantic BaseModel；
2. 状态中的全部值必须可序列化（JSON 友好），以便后续接入 Checkpoint；
3. 时间统一使用 ISO 8601 字符串；
4. 禁止存放 API Key、密码、Token、数据库连接、OpenAI Client 等敏感信息或运行时对象。
"""

import operator
from typing import Annotated, Literal, NotRequired, TypedDict

# 证据类型：log=日志，db_query=数据库查询，metric=监控指标，config=配置项，manual=人工补充
EvidenceKind = Literal["log", "db_query", "metric", "config", "manual"]


class IssueInfo(TypedDict):
    """用户提交的问题信息。"""

    # 工单编号（ISSUE-XXXXXXXX），同时用作 LangGraph 的 thread_id
    ticket_id: str

    # 问题所属系统名称，例如 LCJ
    system_name: str

    # 用户提交的原始问题描述
    content: str

    # 问题提交时间，ISO 8601 字符串
    submitted_at: str


class RuleAnalysis(TypedDict):
    """基于关键词规则的初步分析结果，字段与现有 analyze_problem 输出保持一致。"""

    # 规则识别出的所属模块，未识别时为“暂未识别”
    module: str

    # 问题类型，例如登录问题、权限问题、数据异常
    issue_type: str

    # 处理优先级：高、普通、低
    priority: str

    # 优先级判定原因
    priority_reason: str

    # 处理建议
    suggestion: str

    # 初步排查步骤
    troubleshooting_steps: list[str]

    # 分析来源，例如“系统问题分析 Agent”
    source: str


class LLMAnalysis(TypedDict):
    """大模型结构化分析结果，字段与 llm_service.analyze_with_llm 的输出保持一致。"""

    # 问题现象总结
    problem_summary: str

    # 可能涉及的模块
    possible_modules: list[str]

    # 可能原因列表（属于推测，不等于已确认结论）
    possible_causes: list[str]

    # 模型给出的排查建议
    troubleshooting_steps: list[str]

    # 是否已有证据确认原因；无日志/数据库/监控证据时必须为 False
    confirmed: bool


class EvidenceItem(TypedDict):
    """一条调查证据。

    证据通过 AgentState.evidence 的 Reducer 累积追加，不允许覆盖已有证据。
    """

    # 证据编号，例如 E-0001，供 final_report.evidence_refs 引用
    evidence_id: str

    # 证据类型：log、db_query、metric、config、manual
    kind: EvidenceKind

    # 证据来源，例如日志文件、数据库名、监控系统
    source: str

    # 证据摘要，用于 LLM 判断和报告引用，应避免存放超长原文
    summary: str

    # 证据采集是否成功；失败时摘要中应说明原因
    success: bool

    # 证据采集时间，ISO 8601 字符串
    collected_at: NotRequired[str]


# 证据审查的最终状态：confirmed=证据充分，insufficient=证据不足，
# conflicting=证据存在冲突，invalid=LLM 结果未通过后端校验
EvidenceReviewStatus = Literal[
    "confirmed",
    "insufficient",
    "conflicting",
    "invalid",
]

# 证据审查后的下一步动作：生成报告、继续调查、人工复核
EvidenceReviewNextAction = Literal[
    "generate_report",
    "investigate_more",
    "manual_review",
]


class EvidenceReview(TypedDict):
    """证据审查结果。

    status 是后端最终认可的状态，不是 LLM 原始判断的直接拷贝：
    只有通过证据存在性、采集成功性等确定性校验后，才可能为 confirmed。
    """

    # 后端最终认可的审查状态
    status: EvidenceReviewStatus

    # LLM 原始判断状态，仅用于审计；可能为空或非法值
    llm_status: str

    # 候选根因；非 confirmed 时仅为候选，不代表结论
    candidate_root_cause: str

    # 支持候选根因的证据 ID
    supporting_evidence_ids: list[str]

    # 与候选根因冲突的证据 ID
    contradicting_evidence_ids: list[str]

    # 缺失的信息，用于后续定向调查
    missing_information: list[str]

    # 审查理由
    reason: str

    # 建议的下一步动作
    next_action: EvidenceReviewNextAction

    # 后端确定性校验发现的问题
    validation_errors: list[str]


class WorkflowState(TypedDict):
    """工作流运行状态。"""

    # 当前阶段，建议取值：created、triaged、analyzing、investigating、reporting、closed、failed
    stage: str

    # 当前或最近执行的 LangGraph 节点名
    current_node: str

    # 当前节点已重试次数
    retry_count: int

    # 允许的最大重试次数，用于防止无限循环
    max_retries: int


class FinalReport(TypedDict):
    """最终故障报告。"""

    # 报告标题
    title: str

    # 故障处理过程与结论摘要
    summary: str

    # 根因说明；证据不足时应明确写“未确认”
    root_cause: str

    # 支撑结论的 evidence_id 列表，形成证据链
    evidence_refs: list[str]

    # 后续改进与预防建议
    recommendations: list[str]

    # 结论是否已被证据确认
    confirmed: bool


# 会话消息角色；TASK-006 只区分用户与助手，工具/系统消息留待后续任务
SessionRole = Literal["user", "assistant"]


class SessionMessage(TypedDict):
    """一条会话消息。

    TASK-006 的消息结构刻意保持扁平、极简：
    只存放角色、文本和时间，不存放任何模型对象或敏感信息。
    """

    # 消息角色：user=用户，assistant=助手
    role: SessionRole

    # 消息文本
    content: str

    # 消息产生时间，ISO 8601 字符串
    created_at: str


class SessionState(TypedDict, total=False):
    """通用会话内核状态（TASK-006）。

    与 AgentState 相互独立：本类型不包含任何 LCJ 诊断字段，
    AgentState 也不包含任何会话字段，两者互不污染。

    messages 使用 operator.add 作为 Reducer：节点只返回本轮新增的消息，
    历史消息由 Checkpoint 中的旧状态与 Reducer 共同保留，不会被覆盖。
    """

    # 会话唯一 ID；默认取 LangGraph 的 thread_id，也可由调用方显式传入
    conversation_id: str

    # 多轮消息列表；只追加，不覆盖
    messages: Annotated[list[SessionMessage], operator.add]

    # 会话创建时间，ISO 8601 字符串；首轮写入后不再改变
    created_at: str

    # 会话最近一次更新时间，ISO 8601 字符串；每轮对话刷新
    updated_at: str


class AgentState(TypedDict, total=False):
    """LangGraph 故障诊断 Agent 第一版状态。

    total=False 表示各字段按工作流阶段逐步写入，尚未到达的阶段字段可以不存在。
    """

    # 问题信息，状态创建时写入
    issue: IssueInfo

    # 规则分析结果，由 triage 节点写入
    rule_analysis: RuleAnalysis

    # LLM 分析结果，由 llm_analyze 节点写入
    llm_analysis: LLMAnalysis

    # 调查证据列表；使用 operator.add 作为 Reducer，节点返回的新证据会追加到已有列表
    evidence: Annotated[list[EvidenceItem], operator.add]

    # 证据审查结果，由 evidence_review 节点写入
    evidence_review: EvidenceReview

    # 工作流状态，记录当前阶段、当前节点与重试信息
    workflow: WorkflowState

    # 最终报告，由 report 节点写入
    final_report: FinalReport


__all__ = [
    "AgentState",
    "EvidenceItem",
    "EvidenceKind",
    "EvidenceReview",
    "EvidenceReviewNextAction",
    "EvidenceReviewStatus",
    "FinalReport",
    "IssueInfo",
    "LLMAnalysis",
    "RuleAnalysis",
    "SessionMessage",
    "SessionRole",
    "SessionState",
    "WorkflowState",
]
