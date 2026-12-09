"""人工审批与一次性授权（TASK-010）。

核心原则：
    注册不等于授权，批准不等于永久授权，授权只能用于被批准的那一次具体操作。

流程严格分离：
    create_request() 只创建申请，不执行工具
    approve()        只生成 Grant，不执行工具
    deny()           只记录拒绝，不执行工具
    validate_and_consume() 只校验并核销 Grant，不执行工具
    真正执行发生在 ToolExecutor 中，且必须在 handler 之前完成授权校验。

安全要点：
1. ApprovalGrant 只能由 ApprovalManager 签发；管理器按对象身份校验，
   调用方自建的相同字段 Grant（含 dataclasses.replace 复制）都会被拒绝；
2. Grant 绑定 tool_name / args_digest / task_id / step_id / risk_level；
3. Grant 一次性消费，消费动作在锁内完成，保证并发下只有一个线程成功；
4. 全部为内存实现，不持久化、不接数据库。
"""

import hashlib
import json
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from threading import RLock
from typing import Any

from core.audit import AuditLogger
from core.registry import RiskLevel, ToolRegistry

# 只有写类操作需要审批
_APPROVAL_REQUIRED_RISKS = {"write", "destructive"}

_ALLOWED_REQUEST_STATUSES = {
    "pending",
    "approved",
    "denied",
    "expired",
    "consumed",
}


class ApprovalError(Exception):
    """审批相关错误的基类。"""


class InvalidApprovalRequestError(ApprovalError, ValueError):
    """审批请求参数不合法。"""


class ApprovalNotFoundError(ApprovalError, LookupError):
    """审批请求不存在。"""


class ApprovalStateError(ApprovalError):
    """审批请求状态不允许当前操作。"""


class ApprovalExpiredError(ApprovalError):
    """审批请求或授权已过期。"""


class GrantError(ApprovalError):
    """授权凭证相关错误。"""


class InvalidGrantError(GrantError):
    """凭证伪造，或不是由当前 ApprovalManager 签发。"""


class GrantConsumedError(GrantError):
    """凭证已被消费。"""


class GrantExpiredError(GrantError):
    """凭证已过期。"""


class GrantMismatchError(GrantError):
    """凭证与本次执行的操作不匹配。"""


def compute_args_digest(args: Mapping[str, Any]) -> str:
    """对执行参数生成稳定的 SHA-256 摘要。

    使用 sort_keys + 紧凑分隔符，保证同一字典不同插入顺序得到同一摘要；
    非 JSON 原生值用 str() 兜底，避免因为不可序列化而无法申请审批。
    摘要只用于绑定与比对，不保存原始参数。
    """

    payload = json.dumps(
        dict(args),
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def _iso(value: datetime) -> str:
    return value.isoformat()


def _parse_iso(value: str) -> datetime | None:
    """解析 ISO 时间；非法返回 None（由调用方决定如何处理）。"""

    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class ApprovalRequest:
    """一条待审批操作。

    frozen=True：外部拿到请求对象后无法直接改 status 来“自我批准”；
    状态变化只能通过 ApprovalManager 的 replace 完成，并且状态变化本身
    不会执行任何工具。
    """

    request_id: str
    tool_name: str
    risk_level: RiskLevel
    args_digest: str
    summary: str
    task_id: str = ""
    step_id: str = ""
    status: str = "pending"
    created_at: str = ""
    expires_at: str = ""
    decided_at: str = ""
    approver_id: str = ""
    decision_reason: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.request_id, str) or not self.request_id:
            raise InvalidApprovalRequestError("审批 ID 不能为空")

        if not isinstance(self.tool_name, str) or not self.tool_name:
            raise InvalidApprovalRequestError("工具名称不能为空")

        if self.risk_level not in _APPROVAL_REQUIRED_RISKS:
            raise InvalidApprovalRequestError(
                f"只有 write / destructive 工具需要审批，"
                f"当前为：{self.risk_level}"
            )

        if not isinstance(self.args_digest, str) or not self.args_digest:
            raise InvalidApprovalRequestError("参数摘要不能为空")

        if not isinstance(self.summary, str) or not self.summary.strip():
            raise InvalidApprovalRequestError("审批说明不能为空")

        if self.status not in _ALLOWED_REQUEST_STATUSES:
            raise InvalidApprovalRequestError(f"非法的审批状态：{self.status}")

        for label, value in (
            ("created_at", self.created_at),
            ("expires_at", self.expires_at),
            ("decided_at", self.decided_at),
        ):
            if value and _parse_iso(value) is None:
                raise InvalidApprovalRequestError(
                    f"{label} 不是合法的 ISO 8601 时间：{value}"
                )


@dataclass(frozen=True)
class ApprovalGrant:
    """一次性授权凭证。

    只能由 ApprovalManager 签发。字段全部冻结，且管理器按对象身份校验，
    因此复制字段或构造新实例都无法通过验证。
    """

    grant_id: str
    request_id: str
    tool_name: str
    args_digest: str
    risk_level: RiskLevel
    task_id: str = ""
    step_id: str = ""
    approver_id: str = ""
    issued_at: str = ""
    expires_at: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.grant_id, str) or not self.grant_id:
            raise GrantError("授权 ID 不能为空")

        if not isinstance(self.request_id, str) or not self.request_id:
            raise GrantError("授权必须关联审批请求")

        if self.risk_level not in _APPROVAL_REQUIRED_RISKS:
            raise GrantError(f"非法的授权风险等级：{self.risk_level}")

        if not self.tool_name or not self.args_digest:
            raise GrantError("授权必须绑定工具与参数摘要")

        for label, value in (
            ("issued_at", self.issued_at),
            ("expires_at", self.expires_at),
        ):
            if not value or _parse_iso(value) is None:
                raise GrantError(f"{label} 必须是合法的 ISO 8601 时间")


class ApprovalRequiredError(ApprovalError):
    """执行被暂停，需要人工审批的明确信号。

    这不是普通执行失败：上层任务编排必须保存进度并进入 waiting_approval，
    而不是把本次调用当作失败步骤直接继续或重试。

    注意：本异常只携带“已创建的审批申请”，不代表已经获得任何权限。
    """

    def __init__(
        self,
        request: ApprovalRequest,
        *,
        task_id: str = "",
        step_id: str = "",
    ) -> None:
        self.request = request
        self.request_id = request.request_id
        self.tool_name = request.tool_name
        self.risk_level = request.risk_level
        self.args_digest = request.args_digest
        self.task_id = task_id or request.task_id
        self.step_id = step_id or request.step_id
        super().__init__(
            f"操作需要人工审批：{self.tool_name}（审批请求 {self.request_id}）"
        )


class ApprovalManager:
    """进程内审批管理器。

    参数：
    - tool_registry：可选；提供时以注册表的 risk_level 为准，调用方无法
      通过伪造 risk_level 把 read 工具包装成待审批的写操作；
    - now_fn：时钟注入，便于测试过期逻辑；
    - request_ttl_seconds：审批请求有效期；
    - grant_ttl_seconds：授权凭证有效期；
    - audit_logger：可选审计日志。
    """

    def __init__(
        self,
        *,
        tool_registry: ToolRegistry | None = None,
        now_fn: Callable[[], datetime] | None = None,
        request_ttl_seconds: int = 300,
        grant_ttl_seconds: int = 300,
        audit_logger: AuditLogger | None = None,
    ) -> None:
        if tool_registry is not None and not isinstance(
            tool_registry, ToolRegistry
        ):
            raise TypeError("tool_registry 必须是 ToolRegistry 实例")

        for value, label in (
            (request_ttl_seconds, "request_ttl_seconds"),
            (grant_ttl_seconds, "grant_ttl_seconds"),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{label} 必须是非负整数")

        self._tool_registry = tool_registry
        self._now_fn = now_fn or datetime.now
        self._request_ttl = request_ttl_seconds
        self._grant_ttl = grant_ttl_seconds
        self._audit = audit_logger

        self._requests: dict[str, ApprovalRequest] = {}
        self._grants: dict[str, ApprovalGrant] = {}
        self._consumed: set[str] = set()

        # 保护一次性的“检查 + 核销”动作
        self._lock = RLock()

    # ------------------------------------------------------------ 查询

    def get_request(self, request_id: str) -> ApprovalRequest:
        """按 ID 查询审批请求（返回不可变对象）。"""

        with self._lock:
            request = self._requests.get(request_id)

        if request is None:
            raise ApprovalNotFoundError(f"审批请求不存在：{request_id}")

        return request

    def list_pending(self) -> list[ApprovalRequest]:
        """返回仍处于 pending 的请求（按创建顺序）。"""

        with self._lock:
            return [
                request
                for request in self._requests.values()
                if request.status == "pending"
            ]

    def is_consumed(self, grant: ApprovalGrant) -> bool:
        """只读查询：该 Grant 是否已经被核销。

        供任务编排判断“授权是否已消费但执行结果不明确”，
        不提供任何恢复或重放授权的能力。
        """

        if not isinstance(grant, ApprovalGrant):
            return False

        with self._lock:
            return grant.grant_id in self._consumed

    # ------------------------------------------------------ 创建 / 决定

    def create_request(
        self,
        tool_name: str,
        args: Mapping[str, Any],
        *,
        summary: str,
        risk_level: RiskLevel | None = None,
        task_id: str = "",
        step_id: str = "",
        ttl_seconds: int | None = None,
    ) -> ApprovalRequest:
        """创建审批申请；不会执行任何工具。"""

        resolved_risk = self._resolve_risk(tool_name, risk_level)

        if not isinstance(args, Mapping):
            raise InvalidApprovalRequestError("args 必须是字典")

        if not isinstance(summary, str) or not summary.strip():
            raise InvalidApprovalRequestError("审批说明不能为空")

        ttl = self._request_ttl if ttl_seconds is None else ttl_seconds
        if isinstance(ttl, bool) or not isinstance(ttl, int) or ttl < 0:
            raise InvalidApprovalRequestError("ttl_seconds 必须是非负整数")

        now = self._now_fn()
        request = ApprovalRequest(
            request_id=f"APR-{uuid.uuid4().hex[:8].upper()}",
            tool_name=tool_name,
            risk_level=resolved_risk,
            args_digest=compute_args_digest(args),
            summary=summary,
            task_id=str(task_id or ""),
            step_id=str(step_id or ""),
            status="pending",
            created_at=_iso(now),
            expires_at=_iso(now + timedelta(seconds=ttl)),
        )

        with self._lock:
            self._requests[request.request_id] = request

        self._audit_event(
            "approval_requested",
            request_id=request.request_id,
            tool_name=request.tool_name,
            task_id=request.task_id,
            step_id=request.step_id,
            risk_level=request.risk_level,
            status="pending",
        )

        return request

    def approve(self, request_id: str, approver_id: str) -> ApprovalGrant:
        """批准请求并签发一次性 Grant；不会执行任何工具。"""

        self._require_approver(approver_id)

        with self._lock:
            request = self._get_locked(request_id)

            if request.status != "pending":
                raise ApprovalStateError(
                    f"审批请求状态为 {request.status}，不能批准"
                )

            now = self._now_fn()
            if self._is_expired(request.expires_at, now):
                self._requests[request_id] = replace(
                    request,
                    status="expired",
                    decided_at=_iso(now),
                )
                self._audit_event(
                    "approval_expired",
                    request_id=request_id,
                    tool_name=request.tool_name,
                    risk_level=request.risk_level,
                    status="expired",
                )
                raise ApprovalExpiredError(
                    f"审批请求已过期：{request_id}"
                )

            grant = ApprovalGrant(
                grant_id=f"GRT-{uuid.uuid4().hex[:8].upper()}",
                request_id=request.request_id,
                tool_name=request.tool_name,
                args_digest=request.args_digest,
                risk_level=request.risk_level,
                task_id=request.task_id,
                step_id=request.step_id,
                approver_id=approver_id,
                issued_at=_iso(now),
                expires_at=_iso(now + timedelta(seconds=self._grant_ttl)),
            )

            self._requests[request_id] = replace(
                request,
                status="approved",
                decided_at=_iso(now),
                approver_id=approver_id,
            )
            self._grants[grant.grant_id] = grant

            self._audit_event(
                "approval_approved",
                request_id=request_id,
                grant_id=grant.grant_id,
                tool_name=grant.tool_name,
                task_id=grant.task_id,
                step_id=grant.step_id,
                risk_level=grant.risk_level,
                actor=approver_id,
                status="approved",
            )

        return grant

    def deny(
        self,
        request_id: str,
        approver_id: str,
        reason: str = "",
    ) -> ApprovalRequest:
        """拒绝请求；不会生成 Grant，也不会执行工具。"""

        self._require_approver(approver_id)

        with self._lock:
            request = self._get_locked(request_id)

            if request.status != "pending":
                raise ApprovalStateError(
                    f"审批请求状态为 {request.status}，不能拒绝"
                )

            now = self._now_fn()
            if self._is_expired(request.expires_at, now):
                self._requests[request_id] = replace(
                    request,
                    status="expired",
                    decided_at=_iso(now),
                )
                self._audit_event(
                    "approval_expired",
                    request_id=request_id,
                    tool_name=request.tool_name,
                    risk_level=request.risk_level,
                    status="expired",
                )
                raise ApprovalExpiredError(
                    f"审批请求已过期：{request_id}"
                )

            denied = replace(
                request,
                status="denied",
                decided_at=_iso(now),
                approver_id=approver_id,
                decision_reason=str(reason or ""),
            )
            self._requests[request_id] = denied

            self._audit_event(
                "approval_denied",
                request_id=request_id,
                tool_name=request.tool_name,
                task_id=request.task_id,
                step_id=request.step_id,
                risk_level=request.risk_level,
                actor=approver_id,
                status="denied",
                error=str(reason or "") or None,
            )

        return denied

    # ------------------------------------------------------------ 核销

    def validate_and_consume(
        self,
        grant: ApprovalGrant,
        tool_name: str,
        args: Mapping[str, Any],
        task_id: str | None = None,
        step_id: str | None = None,
        risk_level: RiskLevel | None = None,
    ) -> ApprovalGrant:
        """校验并原子核销 Grant；只做校验，不执行工具。"""

        if not isinstance(grant, ApprovalGrant):
            raise InvalidGrantError("授权凭证类型错误，必须是 ApprovalGrant")

        expected_task = str(task_id or "")
        expected_step = str(step_id or "")

        with self._lock:
            issued = self._grants.get(grant.grant_id)
            # 对象身份校验：复制字段或自建实例都视为伪造
            if issued is None or issued is not grant:
                raise InvalidGrantError(
                    "授权凭证无效：不是由当前审批管理器签发"
                )

            if grant.grant_id in self._consumed:
                raise GrantConsumedError(
                    f"授权凭证已被消费：{grant.grant_id}"
                )

            now = self._now_fn()
            if self._is_expired(grant.expires_at, now):
                raise GrantExpiredError(f"授权凭证已过期：{grant.grant_id}")

            if grant.tool_name != tool_name:
                raise GrantMismatchError(
                    f"授权工具不匹配：授权 {grant.tool_name}，"
                    f"请求 {tool_name}"
                )

            if grant.args_digest != compute_args_digest(args):
                raise GrantMismatchError("授权参数与本次执行参数不一致")

            if grant.task_id != expected_task:
                raise GrantMismatchError("授权与任务 ID 不匹配")

            if grant.step_id != expected_step:
                raise GrantMismatchError("授权与步骤 ID 不匹配")

            if risk_level is not None and grant.risk_level != risk_level:
                raise GrantMismatchError(
                    f"授权风险等级不匹配：授权 {grant.risk_level}，"
                    f"请求 {risk_level}"
                )

            # 检查全部通过后才核销，且只核销一次
            self._consumed.add(grant.grant_id)

        return grant

    # ------------------------------------------------------------ 内部

    def _resolve_risk(
        self,
        tool_name: str,
        risk_level: RiskLevel | None,
    ) -> RiskLevel:
        """确定工具风险等级；有注册表时以注册表为准。"""

        if self._tool_registry is not None:
            try:
                spec = self._tool_registry.get(tool_name)
            except Exception as exc:
                raise InvalidApprovalRequestError(
                    f"未注册的工具不能申请审批：{tool_name}"
                ) from exc

            if risk_level is not None and risk_level != spec.risk_level:
                raise InvalidApprovalRequestError(
                    "声明的风险等级与工具注册信息不一致"
                )

            resolved: RiskLevel = spec.risk_level
        else:
            if risk_level is None:
                raise InvalidApprovalRequestError(
                    "未提供工具注册表时必须显式声明 risk_level"
                )
            resolved = risk_level

        if resolved not in _APPROVAL_REQUIRED_RISKS:
            raise InvalidApprovalRequestError(
                f"只有 write / destructive 工具需要审批，当前为：{resolved}"
            )

        return resolved

    def _require_approver(self, approver_id: str) -> None:
        if not isinstance(approver_id, str) or not approver_id.strip():
            raise InvalidApprovalRequestError("approver_id 不能为空")

    def _get_locked(self, request_id: str) -> ApprovalRequest:
        request = self._requests.get(request_id)
        if request is None:
            raise ApprovalNotFoundError(f"审批请求不存在：{request_id}")
        return request

    def _is_expired(self, expires_at: str, now: datetime) -> bool:
        parsed = _parse_iso(expires_at)
        if parsed is None:
            return True
        return now > parsed

    def _audit_event(self, event_type: str, **kwargs: Any) -> None:
        """审计失败不能影响业务流程。"""

        if self._audit is None:
            return

        try:
            self._audit.record(event_type, **kwargs)  # type: ignore[arg-type]
        except Exception:
            pass


__all__ = [
    "ApprovalError",
    "ApprovalExpiredError",
    "ApprovalGrant",
    "ApprovalManager",
    "ApprovalNotFoundError",
    "ApprovalRequest",
    "ApprovalRequiredError",
    "ApprovalStateError",
    "GrantConsumedError",
    "GrantError",
    "GrantExpiredError",
    "GrantMismatchError",
    "InvalidApprovalRequestError",
    "InvalidGrantError",
    "compute_args_digest",
]
