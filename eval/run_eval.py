"""Agent 测评脚手架：批量跑用例，自动判分，输出汇总。

测评是干嘛的：
    给 Agent 准备一批标准用例（eval/cases.json），每次改 Prompt、
    换模型、加工具之后跑一遍，用数字看它变好了还是变坏了，
    而不是靠手动试两个问题凭感觉。相当于 Agent 版的回归测试。

每例判三项：
    1. 关键词命中：结论里必须包含期望关键词（全部命中才算过）
    2. 工具命中：期望工具是否都被调用（多调不扣分，但会记录）
    3. 状态匹配：evidence_status 是否等于期望（supported / insufficient；
       期望写 "any" 表示不强求，比如依赖外部 RAG 的用例）

汇总指标：
    - 任务成功率：三项全过的用例比例
    - 工具准确率：工具命中通过的用例比例
    - 拒答正确率：负样本（期望 insufficient）里状态判对的比例
    - 平均 token / 平均耗时

用法（在仓库根目录）：
    python eval/run_eval.py --mock   # 假模型跑通判分逻辑，不花钱
    python eval/run_eval.py          # 真实模型，需要 DEEPSEEK_API_KEY
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Mapping

# 保证从仓库根目录外也能 import agent / tools 等项目包
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

CASES_PATH = Path(__file__).resolve().parent / "cases.json"


# ---------------------------------------------------------------- 判分函数
# 这三个函数是纯函数：只看输入输出，不调模型、不读文件，
# 所以 tests/test_eval_scoring.py 可以直接拿假数据测它们。


def score_keywords(conclusion: str, expected_keywords: list[str]) -> dict:
    """关键词判分：期望关键词全部出现在结论里才算过。

    期望为空列表时直接算过（负样本不要求结论包含什么，
    只要求它老实拒答，靠状态判分把关）。
    """
    missing = [kw for kw in expected_keywords if kw not in (conclusion or "")]
    return {"passed": not missing, "missing": missing}


def score_tools(actual_tools: list[str], expected_tools: list[str]) -> dict:
    """工具判分：期望工具是否都被调用过。

    多调工具不扣分（排查过程多看一眼可以接受），
    但会把多调的记下来，方便发现乱调工具的问题。
    """
    actual_set = set(actual_tools)
    missing = [t for t in expected_tools if t not in actual_set]
    extra = [t for t in actual_set if t not in set(expected_tools)]
    return {"passed": not missing, "missing": missing, "extra": sorted(extra)}


def score_status(actual_status: str, expected_status: str) -> dict:
    """状态判分：evidence_status 是否符合期望。

    期望为 "any" 时不强求（比如查知识库用例依赖外部 RAG 服务，
    RAG 不在线时状态会降级，这不该算 Agent 的错）。
    """
    if expected_status == "any":
        return {"passed": True, "tolerant": True}
    return {"passed": actual_status == expected_status, "tolerant": False}


def score_case(case: Mapping[str, Any], result: Mapping[str, Any]) -> dict:
    """给单个用例判分，返回三项结果和失败原因列表。"""
    keyword = score_keywords(
        result.get("conclusion", ""), list(case.get("expected_keywords") or [])
    )
    tool = score_tools(
        list(result.get("actual_tools") or []),
        list(case.get("expected_tools") or []),
    )
    status = score_status(
        result.get("evidence_status", ""), case.get("expected_status", "")
    )

    failures: list[str] = []
    if not keyword["passed"]:
        failures.append(f"结论缺关键词：{keyword['missing']}")
    if not tool["passed"]:
        failures.append(f"没调用期望工具：{tool['missing']}")
    if not status["passed"]:
        failures.append(
            f"状态不对：期望 {case.get('expected_status')}，"
            f"实际 {result.get('evidence_status')}"
        )

    return {
        "id": case.get("id", ""),
        "passed": not failures,
        "keyword_passed": keyword["passed"],
        "tool_passed": tool["passed"],
        "status_passed": status["passed"],
        "extra_tools": tool["extra"],
        "failures": failures,
    }


def summarize(cases: list[dict], results: list[dict], scores: list[dict]) -> dict:
    """汇总全部用例，算出四个核心指标。

    cases / results / scores 三个列表一一对应（同一顺序）。
    """
    total = len(cases)
    if total == 0:
        return {
            "total": 0,
            "task_success_rate": 0.0,
            "tool_accuracy": 0.0,
            "refusal_accuracy": 0.0,
            "avg_tokens": 0.0,
            "avg_latency_seconds": 0.0,
        }

    task_success = sum(1 for s in scores if s["passed"]) / total
    tool_accuracy = sum(1 for s in scores if s["tool_passed"]) / total

    # 拒答正确率只看负样本：期望 insufficient 的用例里，状态判对的比例。
    # 这是防幻觉的关键指标——该拒绝时有没有老实拒绝。
    negative_indexes = [
        i for i, c in enumerate(cases) if c.get("expected_status") == "insufficient"
    ]
    if negative_indexes:
        refusal_accuracy = sum(
            1 for i in negative_indexes if scores[i]["status_passed"]
        ) / len(negative_indexes)
    else:
        refusal_accuracy = 0.0

    avg_tokens = sum(r.get("total_tokens", 0) for r in results) / total
    avg_latency = sum(r.get("latency_seconds", 0.0) for r in results) / total

    return {
        "total": total,
        "task_success_rate": task_success,
        "tool_accuracy": tool_accuracy,
        "refusal_accuracy": refusal_accuracy,
        "negative_total": len(negative_indexes),
        "avg_tokens": avg_tokens,
        "avg_latency_seconds": avg_latency,
    }


# ---------------------------------------------------------------- 假模型
# --mock 模式用：一个按关键词规则选工具的假网关，不调真实 DeepSeek。
# 它的作用只是验证测评脚手架（跑用例、判分、汇总）本身能工作，
# 跑出来的分数不代表 Agent 的真实能力。


class FakeGateway:
    """规则版假模型：看问题里的关键词决定调哪个工具。

    接口和真实 DeepSeekGateway 一致（decide / explain_review），
    所以 Agent 图本身跑的是真代码，工具也是真工具（mock 数据），
    只有"模型决策"这一步是写死的规则。
    """

    # 关键词 → 工具。顺序即优先级，先匹配到的先调。
    _RULES: list[tuple[tuple[str, ...], str]] = [
        (("同步",), "query_sync_records"),
        (("手册", "知识库", "处理办法"), "query_knowledge"),
        (("物流", "包裹", "运单", "派送"), "query_logistics"),
        (("库存",), "query_inventory"),
        (("订单", "发货", "退款", "签收"), "query_orders"),
    ]

    def decide(self, context: Mapping[str, Any]) -> dict:
        question = str((context.get("user_input") or {}).get("content", ""))
        already_called = [
            call.get("tool_name") for call in context.get("previous_calls") or []
        ]

        # 同步故障要三路证据（同步记录+日志+直播数据）后端才判 supported，
        # 假模型按这个顺序把三件套调齐。
        if "同步" in question:
            for tool in ("query_sync_records", "query_logs", "query_live_data"):
                if tool not in already_called:
                    return self._call(tool, question)
            return self._finish(context)

        # 订单没发货要顺着查库存，模拟真实排查链。
        if "发货" in question and "手册" not in question:
            if "query_orders" not in already_called:
                return self._call("query_orders", question)
            if "query_inventory" not in already_called:
                return self._call("query_inventory", question)
            return self._finish(context)

        for keywords, tool in self._RULES:
            if any(kw in question for kw in keywords):
                if tool not in already_called:
                    return self._call(tool, question)
                return self._finish(context)

        # 没匹配到任何业务关键词（比如问天气）：不调工具，直接结束。
        return self._finish(context)

    def explain_review(self, context: Mapping[str, Any]) -> dict:
        # 假模型不做解释，返回空候选；结论走 submit_conclusion 那条路。
        return {
            "reason": "mock 模式：假模型不提供解释",
            "candidate_root_cause": "",
            "supporting_evidence_ids": [],
            "contradicting_evidence_ids": [],
            "missing_information": [],
        }

    @staticmethod
    def _call(tool_name: str, question: str) -> dict:
        return {
            "action": "call_tool",
            "tool_name": tool_name,
            "arguments": {"question": question},
            "reason": "mock 规则选工具",
        }

    @staticmethod
    def _finish(context: Mapping[str, Any]) -> dict:
        # 把成功证据的摘要拼成候选结论，并引用真实证据 ID，
        # 模拟模型 submit_conclusion 的行为。
        evidence = context.get("evidence") or []
        successful = [e for e in evidence if e.get("success") is True]
        if successful:
            conclusion = "；".join(
                str(e.get("summary", "")) for e in successful
            )
            evidence_ids = [str(e.get("evidence_id")) for e in successful]
        else:
            conclusion = "没有查到相关证据，无法确认原因"
            evidence_ids = []
        return {
            "action": "finish",
            "tool_name": "",
            "arguments": {},
            "reason": "mock 规则结束",
            "candidate_root_cause": conclusion,
            "supporting_evidence_ids": evidence_ids,
        }


# ---------------------------------------------------------------- 跑用例


def run_one_case(case: Mapping[str, Any], *, mock: bool) -> dict:
    """跑单个用例，返回实际工具、结论、状态、token、耗时。"""
    from agent.readonly_agent import ReadonlyAgent

    if mock:
        gateway: Any = FakeGateway()
        # mock 模式不连外部 RAG 服务：把知识库工具换成桩，
        # 保证离线、秒跑完。真实模式才走 HTTP 调 RAG。
        from tools.registry import build_default_registry

        def _stub_knowledge(question: str) -> dict:
            return {
                "success": True,
                "source": "知识库（mock 桩）",
                "summary": "手册建议：订单已付款长时间未发货，先核查库存与仓库发货队列，再联系仓库补货或改仓发货。",
                "records": [],
                "error": None,
            }

        agent = ReadonlyAgent(
            gateway=gateway,
            registry=build_default_registry(knowledge_tool=_stub_knowledge),
        )
    else:
        from agent.llm_gateway import DeepSeekGateway

        gateway = DeepSeekGateway()
        agent = ReadonlyAgent(gateway=gateway)

    started = time.time()
    report = agent.run(
        {"system_name": "电商后台", "content": case["input"]},
    )
    latency = time.time() - started

    # token 用量：真实网关有 usage_summary，假模型没有，记 0。
    total_tokens = 0
    if hasattr(gateway, "usage_summary"):
        total_tokens = int(gateway.usage_summary().get("total_tokens", 0))

    # 诊断信息：review 校验错误与引用清洗记录。
    # 真实模式失败时光看汇总分不清挂在哪一步，这两项直接给出降级原因。
    review = {}
    execution = agent.get_execution(report.get("task_id", ""))
    if execution:
        review = execution.get("review") or {}

    return {
        "actual_tools": [
            call.get("tool_name", "") for call in report.get("tool_calls") or []
        ],
        "conclusion": report.get("diagnosis_conclusion", ""),
        "evidence_status": report.get("evidence_status", ""),
        "total_tokens": total_tokens,
        "latency_seconds": latency,
        "termination_reason": report.get("termination_reason", ""),
        "validation_errors": list(review.get("validation_errors") or []),
        "citation_notes": list(review.get("citation_notes") or []),
    }


def load_cases() -> list[dict]:
    with open(CASES_PATH, encoding="utf-8") as f:
        return json.load(f)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Agent 测评：批量跑用例并判分")
    parser.add_argument(
        "--mock",
        action="store_true",
        help="用假模型跑通判分逻辑，不调用真实 DeepSeek、不花钱",
    )
    args = parser.parse_args(argv)

    if not args.mock:
        # 真实模式先检查 key，缺失时给中文提示，不要抛堆栈。
        # 顺便读一下项目根目录的 .env（和 main.py 的习惯一致）。
        try:
            from dotenv import load_dotenv

            load_dotenv(REPO_ROOT / ".env")
        except ImportError:
            pass
        if not os.environ.get("DEEPSEEK_API_KEY"):
            print("没有找到 DEEPSEEK_API_KEY，真实模式跑不了。")
            print("两种解决办法：")
            print("  1. 先跑 mock 模式验证脚手架：python eval/run_eval.py --mock")
            print("  2. 在项目根目录 .env 里填 DEEPSEEK_API_KEY=你的key 再跑")
            return 1

    cases = load_cases()
    mode = "mock（假模型，不花钱）" if args.mock else "真实模型（DeepSeek）"
    print(f"开始测评：{len(cases)} 个用例，模式：{mode}\n")

    results: list[dict] = []
    scores: list[dict] = []
    for case in cases:
        result = run_one_case(case, mock=args.mock)
        score = score_case(case, result)
        results.append(result)
        scores.append(score)

        mark = "✅ 通过" if score["passed"] else "❌ 失败"
        print(f"{mark} [{case['id']}] {case['input']}")
        print(f"    实际工具：{result['actual_tools'] or '（未调用）'}")
        print(f"    状态：{result['evidence_status']}（期望 {case['expected_status']}）")
        print(f"    结论：{result['conclusion']}")
        print(
            f"    token：{result['total_tokens']}，耗时：{result['latency_seconds']:.1f} 秒"
        )
        if score["extra_tools"]:
            print(f"    多调的工具（不扣分）：{score['extra_tools']}")
        if result.get("termination_reason"):
            print(f"    终止原因：{result['termination_reason']}")
        for error in result.get("validation_errors") or []:
            print(f"    引用校验错误：{error}")
        for note in result.get("citation_notes") or []:
            print(f"    引用清洗：{note}")
        for failure in score["failures"]:
            print(f"    失败原因：{failure}")
        print()

    summary = summarize(cases, results, scores)
    print("=" * 50)
    print("测评汇总")
    print(f"  用例总数：{summary['total']}")
    print(f"  任务成功率：{summary['task_success_rate']:.0%}")
    print(f"  工具准确率：{summary['tool_accuracy']:.0%}")
    print(
        f"  拒答正确率：{summary['refusal_accuracy']:.0%}"
        f"（负样本 {summary['negative_total']} 个）"
    )
    print(f"  平均 token：{summary['avg_tokens']:.0f}")
    print(f"  平均耗时：{summary['avg_latency_seconds']:.1f} 秒")
    if args.mock:
        print("\n提醒：mock 模式分数只验证脚手架能跑，不代表 Agent 真实能力。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
