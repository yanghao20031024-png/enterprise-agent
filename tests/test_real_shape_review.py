"""真实模型形状的 review 回归测试。

背景：mock 测评成功率 80%，真实 DeepSeek 只有 30%。
排查确认确定性判定本身是 supported（真实工具 handler 产出的
facts 形状没问题、ID 对齐没问题），降级发生在 review 引用校验：
mock 假模型永远只引用 success=True 的证据 ID，真实模型会
- 提交结论但 evidence_ids 留空；
- 把失败的 query_knowledge 证据和成功证据一起引用；
- 只引用失败证据。
旧逻辑对这三种情况一律整单降级为 insufficient，结论被替换。

修复原则：
- 编造不存在的证据 ID → 仍降级（防幻觉防线不破）；
- 引用了失败/历史参考证据 → 剔除该引用，保留有效引用；
- 没引用或只引用失败证据、但后端确定性事实已支持 →
  回退到后端算出的成功证据 ID（结论仍由后端规则定）。
"""

from agent.readonly_agent import ReadonlyAgent
from tools.registry import build_default_registry


class _ScriptGateway:
    """按脚本返回决策，模拟真实模型的提交形态。"""

    def __init__(self, decisions):
        self._decisions = list(decisions)

    def decide(self, context):
        if self._decisions:
            return self._decisions.pop(0)
        return {
            "action": "finish",
            "tool_name": "",
            "arguments": {},
            "reason": "脚本耗尽",
            "candidate_root_cause": "",
            "supporting_evidence_ids": [],
        }

    def explain_review(self, context):
        return {
            "reason": "解释阶段不提供根因",
            "candidate_root_cause": "",
            "supporting_evidence_ids": [],
            "contradicting_evidence_ids": [],
            "missing_information": [],
        }


def _call(tool_name, question="q"):
    return {
        "action": "call_tool",
        "tool_name": tool_name,
        "arguments": {"question": question},
        "reason": "查",
    }


def _submit(conclusion, evidence_ids):
    return {
        "action": "finish",
        "tool_name": "",
        "arguments": {},
        "reason": "提交",
        "candidate_root_cause": conclusion,
        "supporting_evidence_ids": evidence_ids,
    }


def _failing_knowledge(question):
    # 与 tools/rag_tool.py 服务不可用时返回的形状一致。
    return {
        "success": False,
        "source": "知识库（故障处理手册）",
        "summary": "知识库服务不可用，已跳过该工具：timed out",
        "records": [],
        "error": "service_unavailable",
    }


LOW_STOCK_Q = "白色运动鞋 42 码 SKU-SHOE-WHT-42 库存还剩多少？够不够卖？"
ORDER_Q = "订单 ORD-20261210-001 付了 4 天还没发货，是什么原因？"


def test_empty_citation_falls_back_to_deterministic_evidence():
    # 真实模型提交了结论但 evidence_ids 留空：后端事实已支持，
    # 不应整单降级，回退到确定性成功证据。
    agent = ReadonlyAgent(
        _ScriptGateway(
            [
                _call("query_inventory", LOW_STOCK_Q),
                _submit("库存仅剩 3 件，低库存预警", []),
            ]
        )
    )
    report = agent.run({"system_name": "电商后台", "content": LOW_STOCK_Q})
    assert report["evidence_status"] == "supported"
    assert "库存" in report["diagnosis_conclusion"]
    assert report["diagnosis_evidence_refs"] == ["E-0001"]


def test_failed_knowledge_citation_is_dropped_not_fatal():
    # 模型把失败的 query_knowledge 和成功证据一起引用：
    # 剔除失败引用即可，不应连带否掉订单+库存证据。
    agent = ReadonlyAgent(
        _ScriptGateway(
            [
                _call("query_orders", ORDER_Q),
                _call("query_inventory", ORDER_Q),
                _call("query_knowledge", ORDER_Q),
                _submit("库存为 0 导致未发货", ["E-0001", "E-0002", "E-0003"]),
            ]
        ),
        registry=build_default_registry(knowledge_tool=_failing_knowledge),
    )
    report = agent.run({"system_name": "电商后台", "content": ORDER_Q})
    assert report["evidence_status"] == "supported"
    assert "库存" in report["diagnosis_conclusion"]
    assert report["diagnosis_evidence_refs"] == ["E-0001", "E-0002"]


def test_only_failed_citation_falls_back():
    agent = ReadonlyAgent(
        _ScriptGateway(
            [
                _call("query_orders", ORDER_Q),
                _call("query_inventory", ORDER_Q),
                _call("query_knowledge", ORDER_Q),
                _submit("库存为 0 导致未发货", ["E-0003"]),
            ]
        ),
        registry=build_default_registry(knowledge_tool=_failing_knowledge),
    )
    report = agent.run({"system_name": "电商后台", "content": ORDER_Q})
    assert report["evidence_status"] == "supported"
    assert report["diagnosis_evidence_refs"] == ["E-0001", "E-0002"]


def test_fabricated_citation_still_downgraded():
    # 编造不存在的证据 ID 仍必须降级，防幻觉防线不破。
    agent = ReadonlyAgent(
        _ScriptGateway(
            [
                _call("query_inventory", LOW_STOCK_Q),
                _submit("库存仅剩 3 件", ["E-9999"]),
            ]
        )
    )
    report = agent.run({"system_name": "电商后台", "content": LOW_STOCK_Q})
    assert report["evidence_status"] == "insufficient"
    assert "库存仅剩" not in report["diagnosis_conclusion"]


def test_nonexistent_order_still_insufficient_with_citation():
    # 负样本：确定性事实不对齐时，即使模型引用了成功证据也不放行。
    question = "订单 ORD-99999999-999 为什么还没发货？"
    agent = ReadonlyAgent(
        _ScriptGateway(
            [
                _call("query_orders", question),
                _submit("库存为 0 导致未发货", ["E-0001"]),
            ]
        )
    )
    report = agent.run({"system_name": "电商后台", "content": question})
    assert report["evidence_status"] == "insufficient"


def test_repeated_unavailable_tool_is_blocked():
    # manual-knowledge 用例：query_knowledge 服务不可用，
    # 模型连调 4 次烧光预算和 66 秒。后端拦截同工具重复调用。
    question = "手册里说订单已付款但长时间未发货应该怎么处理？"
    agent = ReadonlyAgent(
        _ScriptGateway(
            [
                _call("query_knowledge", question),
                _call("query_knowledge", question),
                _call("query_knowledge", question),
                _call("query_knowledge", question),
            ]
        ),
        registry=build_default_registry(knowledge_tool=_failing_knowledge),
    )
    report = agent.run({"system_name": "电商后台", "content": question})
    assert [c["tool_name"] for c in report["tool_calls"]] == [
        "query_knowledge"
    ]
    assert report["evidence_status"] == "tool_failure"
    assert report["termination_reason"] == "failed_tool_repeat_blocked"


def test_no_result_tool_retry_is_allowed():
    # 知识库无结果（no_result）时换个问法重试可能命中，不拦截。
    calls = {"count": 0}

    def flaky_knowledge(question):
        calls["count"] += 1
        if calls["count"] == 1:
            return {
                "success": False,
                "source": "知识库（故障处理手册）",
                "summary": "知识库里没有检索到相关条目。",
                "records": [],
                "error": "no_result",
            }
        return {
            "success": True,
            "source": "知识库（故障处理手册）",
            "summary": "知识库命中 1 条：订单未发货处理",
            "records": [{"title": "订单未发货处理"}],
            "error": None,
        }

    question = "手册里说订单已付款但长时间未发货应该怎么处理？"
    agent = ReadonlyAgent(
        _ScriptGateway(
            [
                _call("query_knowledge", question),
                _call("query_knowledge", "未发货处理办法"),
                _submit("", []),
            ]
        ),
        registry=build_default_registry(knowledge_tool=flaky_knowledge),
    )
    report = agent.run({"system_name": "电商后台", "content": question})
    assert len(report["tool_calls"]) == 2
    assert report["tool_calls"][1]["success"] is True
