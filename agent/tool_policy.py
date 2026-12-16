"""P1-A 只读工具策略。

职责：
1. 固定只读工具白名单（现有 7 个），拒绝动态注册；
2. 在进入 ToolExecutor 之前校验工具名与参数；
3. 每个任务最多执行 4 次工具调用；
4. 用“等待超时”包装执行，超时只记录 unknown，不声称终止 handler；
5. 为证据审查提供确定性 facts。

本模块不导入 main / llm_service / database，也不读取 .env。
"""

from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock
from typing import Any, Mapping, Protocol, TypedDict

from core.registry import ToolRegistry

# 固定白名单：与 tools/registry.py 的工具常量保持一致。
ALLOWED_TOOLS: tuple[str, ...] = (
    "query_logs",
    "query_live_data",
    "query_sync_records",
    "query_knowledge",
    "query_orders",
    "query_logistics",
    "query_inventory",
)

# 注意：工具种类已扩到 7 个，预算仍是 4：不是每个工具都要查，
# 模型必须按问题挑最相关的查（如订单没发货：查订单 + 查库存即可）。
# 预算曾是 3，模型先把 3 个现场工具查完就耗尽预算，轮不到 query_knowledge，
# 诊断报告里就没有任何知识库引用；提到 4 是为了给知识库留一个位置。
# 仍不允许无节制调用——不要重复查同一工具（见 decide 提示词第 3 条）。
MAX_TOOL_CALLS = 4
MAX_QUESTION_LENGTH = 2000
MIN_QUESTION_LENGTH = 1
DEFAULT_TOOL_TIMEOUT_SECONDS = 30.0


class ToolPolicyError(Exception):
    """工具策略拒绝调用。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ToolBudgetExhausted(ToolPolicyError):
    """每个任务最多执行 4 次工具调用。"""

    def __init__(self) -> None:
        super().__init__(
            "budget_exhausted",
            f"每个任务最多执行 {MAX_TOOL_CALLS} 次工具调用",
        )


class ExecutorLike(Protocol):
    """ToolExecutor 及测试替身需要满足的最小接口。"""

    def execute(
        self,
        tool_name: str,
        args: Mapping[str, Any] | None = None,
    ) -> Mapping[str, Any]: ...


class ToolCallRecord(TypedDict):
    """一次工具调用的完整记录。"""

    call_index: int
    tool_name: str
    arguments: dict[str, Any]
    status: str  # success / failed / rejected / unknown
    success: bool
    result_known: bool
    summary: str
    error: str | None
    executed_at: str


@dataclass(frozen=True)
class ValidatedToolCall:
    """通过策略校验的调用。"""

    tool_name: str
    arguments: dict[str, str]


@dataclass
class ToolCallOutcome:
    """一次执行尝试的结果。"""

    record: ToolCallRecord
    result: dict[str, Any] | None
    facts: dict[str, Any]


class ToolCallBudget:
    """每个任务独立的调用预算。"""

    def __init__(self, limit: int = MAX_TOOL_CALLS) -> None:
        if not isinstance(limit, int) or limit < 1:
            raise ValueError("limit 必须是正整数")
        self._limit = limit
        self._used = 0
        self._lock = Lock()

    @property
    def limit(self) -> int:
        return self._limit

    @property
    def used(self) -> int:
        with self._lock:
            return self._used

    @property
    def remaining(self) -> int:
        with self._lock:
            return max(0, self._limit - self._used)

    def consume(self) -> int:
        with self._lock:
            if self._used >= self._limit:
                raise ToolBudgetExhausted()
            self._used += 1
            return self._used


class ToolPolicy:
    """独立的只读工具权限检查与执行入口。"""

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        executor: ExecutorLike | None = None,
        timeout_seconds: float | None = DEFAULT_TOOL_TIMEOUT_SECONDS,
        max_calls: int = MAX_TOOL_CALLS,
    ) -> None:
        if not isinstance(registry, ToolRegistry):
            raise TypeError("ToolPolicy 需要 ToolRegistry 实例")

        self._registry = registry
        self._executor = executor
        self._timeout_seconds = timeout_seconds
        self._budget = ToolCallBudget(max_calls)

        if max_calls != MAX_TOOL_CALLS:
            raise ValueError(f"P1-A 固定每个任务最多 {MAX_TOOL_CALLS} 次工具调用")

        self._validate_registry()

    @property
    def budget(self) -> ToolCallBudget:
        return self._budget

    @property
    def allowed_tools(self) -> tuple[str, ...]:
        return ALLOWED_TOOLS

    def tool_descriptions(self) -> dict[str, str]:
        """返回白名单工具的真实描述。

        工具描述是给模型看的说明书：描述写不清，模型就不会正确选用工具。
        所以从注册表里取真实描述，而不是给个通用占位。
        """
        descriptions: dict[str, str] = {}

        for name in ALLOWED_TOOLS:
            try:
                descriptions[name] = self._registry.get(name).description
            except Exception:
                descriptions[name] = ""

        return descriptions

    def _validate_registry(self) -> None:
        """确认注册表里白名单工具都是 read 级且只接收 question。"""

        for name in ALLOWED_TOOLS:
            try:
                spec = self._registry.get(name)
            except Exception as exc:  # ToolNotFoundError 等
                raise ValueError(f"注册表缺少只读工具：{name}") from exc

            if spec.risk_level != "read":
                raise ValueError(f"工具 {name} 不是 read 级，拒绝纳入 P1-A")
            if spec.required_args != ("question",):
                raise ValueError(
                    f"工具 {name} 的参数必须是 ('question',)，"
                    f"实际为 {spec.required_args!r}"
                )

    def validate_call(
        self,
        tool_name: object,
        arguments: object,
    ) -> ValidatedToolCall:
        """校验工具名与参数；任何不合法都抛 ToolPolicyError。"""

        if not isinstance(tool_name, str) or tool_name not in ALLOWED_TOOLS:
            raise ToolPolicyError(
                "unknown_tool",
                f"工具不在 P1-A 只读白名单中：{tool_name!r}",
            )

        if not isinstance(arguments, dict):
            raise ToolPolicyError("invalid_arguments", "工具参数必须是字典")

        expected = {"question"}
        supplied = set(arguments.keys())

        unknown = supplied - expected
        if unknown:
            raise ToolPolicyError(
                "unknown_argument",
                f"工具 {tool_name} 不接受参数：{sorted(unknown)}",
            )

        missing = expected - supplied
        if missing:
            raise ToolPolicyError(
                "missing_argument",
                f"工具 {tool_name} 缺少参数：{sorted(missing)}",
            )

        value = arguments.get("question")
        if isinstance(value, bool) or not isinstance(value, str):
            raise ToolPolicyError(
                "invalid_argument_type",
                "参数 question 必须是字符串",
            )

        if "\x00" in value:
            raise ToolPolicyError(
                "invalid_argument_value",
                "参数 question 不得包含 NUL 字符",
            )

        normalized = value.strip()
        if len(normalized) < MIN_QUESTION_LENGTH:
            raise ToolPolicyError(
                "invalid_argument_value",
                "参数 question 去除首尾空白后不能为空",
            )
        if len(normalized) > MAX_QUESTION_LENGTH:
            raise ToolPolicyError(
                "invalid_argument_value",
                f"参数 question 长度不能超过 {MAX_QUESTION_LENGTH} 字符",
            )

        return ValidatedToolCall(
            tool_name=tool_name,
            arguments={"question": normalized},
        )

    def execute_call(
        self,
        tool_name: object,
        arguments: object,
        *,
        executor: ExecutorLike | None = None,
    ) -> ToolCallOutcome:
        """校验、消耗预算、执行，并返回可写入 State 的记录。

        拒绝发生在消耗预算与调用执行器之前；超时发生在预算消耗之后。
        """

        validated = self.validate_call(tool_name, arguments)
        call_index = self._budget.consume()

        target = executor or self._executor
        if target is None:
            raise ToolPolicyError(
                "executor_missing",
                "没有可用的 ToolExecutor",
            )

        result, timed_out, error = self._execute_with_guard(
            target,
            validated.tool_name,
            validated.arguments,
        )

        executed_at = _utc_now()
        if timed_out:
            # 只有“等待超时”，没有“执行终止”；不得读取迟到结果。
            return ToolCallOutcome(
                record=_record(
                    call_index=call_index,
                    tool_name=validated.tool_name,
                    arguments=validated.arguments,
                    status="unknown",
                    success=False,
                    result_known=False,
                    summary="等待超时，工具执行结果未知",
                    error="wait_timeout",
                    executed_at=executed_at,
                ),
                result=None,
                facts={},
            )

        if error is not None:
            return ToolCallOutcome(
                record=_record(
                    call_index=call_index,
                    tool_name=validated.tool_name,
                    arguments=validated.arguments,
                    status="failed",
                    success=False,
                    result_known=True,
                    summary=f"工具执行异常：{type(error).__name__}: {error}",
                    error=f"{type(error).__name__}: {error}",
                    executed_at=executed_at,
                ),
                result=None,
                facts={},
            )

        if not isinstance(result, Mapping):
            return ToolCallOutcome(
                record=_record(
                    call_index=call_index,
                    tool_name=validated.tool_name,
                    arguments=validated.arguments,
                    status="failed",
                    success=False,
                    result_known=True,
                    summary="工具返回非字典结果",
                    error="non_mapping_result",
                    executed_at=executed_at,
                ),
                result=None,
                facts={},
            )

        result_dict = dict(result)
        raw_result = result_dict.get("result")
        if not isinstance(raw_result, Mapping):
            raw_result = None

        success = bool(result_dict.get("success")) and result_dict.get("error") is None
        if not success:
            message = result_dict.get("error") or "工具执行失败"
            return ToolCallOutcome(
                record=_record(
                    call_index=call_index,
                    tool_name=validated.tool_name,
                    arguments=validated.arguments,
                    status="failed",
                    success=False,
                    result_known=True,
                    summary=str(message),
                    error=str(message),
                    executed_at=executed_at,
                ),
                result=None,
                facts={},
            )

        result_copy = copy.deepcopy(dict(raw_result)) if raw_result is not None else {}
        summary = ""
        if isinstance(raw_result, Mapping):
            raw_summary = raw_result.get("summary")
            if isinstance(raw_summary, str):
                summary = raw_summary

        facts = _extract_facts(validated.tool_name, result_copy)

        return ToolCallOutcome(
            record=_record(
                call_index=call_index,
                tool_name=validated.tool_name,
                arguments=validated.arguments,
                status="success",
                success=True,
                result_known=True,
                summary=summary or f"{validated.tool_name} 执行成功",
                error=None,
                executed_at=executed_at,
            ),
            result=result_copy,
            facts=copy.deepcopy(facts),
        )

    def _execute_with_guard(
        self,
        executor: ExecutorLike,
        tool_name: str,
        arguments: dict[str, str],
    ) -> tuple[Mapping[str, Any] | None, bool, Exception | None]:
        """执行工具。

        返回 (result, timed_out, error)。
        timed_out=True 只表示调用方停止等待，handler 可能仍在运行。
        """

        if self._timeout_seconds is None:
            try:
                return executor.execute(tool_name, arguments), False, None
            except Exception as exc:  # 注入的测试替身可能抛异常
                return None, False, exc

        pool = ThreadPoolExecutor(max_workers=1)
        future = pool.submit(executor.execute, tool_name, arguments)
        try:
            result = future.result(timeout=self._timeout_seconds)
            return result, False, None
        except FuturesTimeoutError:
            # 只停止等待；不终止线程，不读取迟到结果。
            future.cancel()
            return None, True, None
        except Exception as exc:
            return None, False, exc
        finally:
            pool.shutdown(wait=False, cancel_futures=True)


def _record(
    *,
    call_index: int,
    tool_name: str,
    arguments: dict[str, str],
    status: str,
    success: bool,
    result_known: bool,
    summary: str,
    error: str | None,
    executed_at: str,
) -> ToolCallRecord:
    return {
        "call_index": call_index,
        "tool_name": tool_name,
        "arguments": dict(arguments),
        "status": status,
        "success": success,
        "result_known": result_known,
        "summary": summary,
        "error": error,
        "executed_at": executed_at,
    }


def _extract_facts(tool_name: str, result: Mapping[str, Any]) -> dict[str, Any]:
    """从工具返回中确定性提取用于证据审查的事实。"""

    facts: dict[str, Any] = {}

    if tool_name == "query_logs":
        records = result.get("records")
        if isinstance(records, list):
            errors = [
                item
                for item in records
                if isinstance(item, Mapping) and item.get("level") == "ERROR"
            ]
            facts["has_error"] = bool(errors)
            facts["error_message"] = (
                str(errors[0].get("message", "")) if errors else ""
            )

    elif tool_name == "query_live_data":
        rows = result.get("rows")
        if isinstance(rows, list):
            facts["row_count"] = len(rows)
            facts["zero_duration_count"] = sum(
                1
                for row in rows
                if isinstance(row, Mapping) and row.get("duration_minutes") == 0
            )

    elif tool_name == "query_sync_records":
        records = result.get("records")
        if isinstance(records, list) and records:
            latest = records[0]
            if isinstance(latest, Mapping):
                facts["latest_sync_status"] = str(latest.get("status", ""))

    elif tool_name == "query_orders":
        records = result.get("records")
        if isinstance(records, list):
            stuck = [
                item
                for item in records
                if isinstance(item, Mapping)
                and item.get("status") == "待发货"
                and isinstance(item.get("waiting_days"), int)
                and item["waiting_days"] >= 2
            ]
            facts["stuck_pending_shipment_count"] = len(stuck)
            facts["stuck_order_ids"] = [
                str(item.get("order_id", "")) for item in stuck
            ]
            refund_timeout = [
                item
                for item in records
                if isinstance(item, Mapping)
                and item.get("status") == "退款中"
                and isinstance(item.get("waiting_days"), int)
                and item["waiting_days"] >= 7
            ]
            facts["refund_timeout_count"] = len(refund_timeout)
            # ID 列表供后端判定把异常对齐到用户问的那一单：
            # 工具返回全量记录，只看计数会把不存在的订单也误判成有证据。
            facts["refund_timeout_order_ids"] = [
                str(item.get("order_id", "")) for item in refund_timeout
            ]
            facts["signed_order_ids"] = [
                str(item.get("order_id", ""))
                for item in records
                if isinstance(item, Mapping)
                and item.get("status") == "已签收"
            ]

    elif tool_name == "query_logistics":
        records = result.get("records")
        if isinstance(records, list):
            stalled = [
                item
                for item in records
                if isinstance(item, Mapping)
                and item.get("status") == "运输中"
                and isinstance(item.get("days_without_update"), int)
                and item["days_without_update"] >= 3
            ]
            facts["stalled_waybill_count"] = len(stalled)
            facts["stalled_waybill_nos"] = [
                str(item.get("waybill_no", "")) for item in stalled
            ]
            delivery_failed = [
                item
                for item in records
                if isinstance(item, Mapping)
                and item.get("status") == "派送异常"
            ]
            facts["delivery_failed_count"] = len(delivery_failed)
            facts["delivery_failed_waybill_nos"] = [
                str(item.get("waybill_no", "")) for item in delivery_failed
            ]

    elif tool_name == "query_inventory":
        records = result.get("records")
        if isinstance(records, list):
            out = [
                item
                for item in records
                if isinstance(item, Mapping)
                and item.get("stock_quantity") == 0
                and isinstance(item.get("pending_order_count"), int)
                and item["pending_order_count"] > 0
            ]
            facts["out_of_stock_with_pending_count"] = len(out)
            facts["out_of_stock_skus"] = [
                str(item.get("sku", "")) for item in out
            ]
            # 低库存预警线与 tools/inventory_tool.py 的
            # LOW_STOCK_THRESHOLD=5 保持一致：0 < 库存 < 5。
            low = [
                item
                for item in records
                if isinstance(item, Mapping)
                and isinstance(item.get("stock_quantity"), int)
                and 0 < item["stock_quantity"] < 5
            ]
            facts["low_stock_count"] = len(low)
            facts["low_stock_skus"] = [
                str(item.get("sku", "")) for item in low
            ]

    return facts


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


__all__ = [
    "ALLOWED_TOOLS",
    "MAX_TOOL_CALLS",
    "MAX_QUESTION_LENGTH",
    "DEFAULT_TOOL_TIMEOUT_SECONDS",
    "ExecutorLike",
    "ToolBudgetExhausted",
    "ToolCallBudget",
    "ToolCallOutcome",
    "ToolCallRecord",
    "ToolPolicy",
    "ToolPolicyError",
    "ValidatedToolCall",
]

