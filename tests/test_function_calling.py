"""Function Calling 改造的测试：不调真实 API。

覆盖三层：
1. 工具清单生成（描述来自注册表，不另写一份）；
2. tool_calls 翻译回决策协议（普通工具 / submit_conclusion / 非法返回）；
3. 统一客户端 chat_tools 的透传与参数解析；
4. 端到端：模型提交结论后，review 的确定性校验仍然把关——
   引用真实证据 ID 才确认，引用不存在的 ID 降级为证据不足。
"""

from types import SimpleNamespace

import pytest

from agent.llm_gateway import (
    SUBMIT_CONCLUSION_TOOL,
    DeepSeekGateway,
    LLMProtocolError,
    build_decide_tools,
    decision_from_tool_calls,
)
from agent.readonly_agent import ReadonlyAgent
from core.llm_client import LLMClient
from tools.registry import build_default_registry

QUESTION = "跨天 日历 直播 数据 同步异常，请排查"


def _allowed_tools_from_registry() -> list[dict]:
    registry = build_default_registry()
    return [
        {
            "name": spec.name,
            "description": spec.description,
            "required_args": list(spec.required_args),
        }
        for spec in registry.list_tools()
    ]


# ---------------------------------------------------------- 工具清单生成


def test_tool_schemas_come_from_registry():
    registry = build_default_registry()
    tools = build_decide_tools(_allowed_tools_from_registry())

    # 7 个只读工具 + submit_conclusion
    assert len(tools) == 8
    by_name = {tool["function"]["name"]: tool["function"] for tool in tools}

    for spec in registry.list_tools():
        function = by_name[spec.name]
        # 描述与注册表逐字一致，没有第二份手写描述
        assert function["description"] == spec.description
        params = function["parameters"]
        assert params["type"] == "object"
        assert params["properties"]["question"]["type"] == "string"
        assert params["required"] == ["question", "reason"]
        assert params["additionalProperties"] is False

    submit = by_name[SUBMIT_CONCLUSION_TOOL]
    assert submit["parameters"]["required"] == [
        "conclusion",
        "evidence_ids",
        "reason",
    ]
    assert (
        submit["parameters"]["properties"]["evidence_ids"]["type"]
        == "array"
    )


# --------------------------------------------------- tool_calls 翻译为决策


def test_plain_tool_call_becomes_call_tool_decision():
    decision = decision_from_tool_calls(
        [
            {
                "id": "call_1",
                "name": "query_logs",
                "arguments": {"question": QUESTION, "reason": "先看日志"},
            }
        ]
    )

    assert decision["action"] == "call_tool"
    assert decision["tool_name"] == "query_logs"
    # reason 被摘出，不会传给工具 handler（ToolPolicy 只接受 question）
    assert decision["arguments"] == {"question": QUESTION}
    assert decision["reason"] == "先看日志"


def test_submit_conclusion_becomes_finish_decision():
    decision = decision_from_tool_calls(
        [
            {
                "id": "call_9",
                "name": SUBMIT_CONCLUSION_TOOL,
                "arguments": {
                    "conclusion": "跨天汇总任务失败",
                    "evidence_ids": ["E-0001", "E-0002"],
                    "reason": "三项证据一致",
                },
            }
        ]
    )

    assert decision["action"] == "finish"
    assert decision["tool_name"] == ""
    assert decision["arguments"] == {}
    assert decision["candidate_root_cause"] == "跨天汇总任务失败"
    assert decision["supporting_evidence_ids"] == ["E-0001", "E-0002"]
    assert decision["reason"] == "三项证据一致"


def test_no_tool_calls_is_protocol_error():
    with pytest.raises(LLMProtocolError):
        decision_from_tool_calls([])
    with pytest.raises(LLMProtocolError):
        decision_from_tool_calls(None)


def test_multiple_tool_calls_is_protocol_error():
    call = {
        "name": "query_logs",
        "arguments": {"question": QUESTION, "reason": "r"},
    }
    with pytest.raises(LLMProtocolError):
        decision_from_tool_calls([call, dict(call)])


def test_submit_conclusion_bad_arguments_is_protocol_error():
    with pytest.raises(LLMProtocolError):
        decision_from_tool_calls(
            [
                {
                    "name": SUBMIT_CONCLUSION_TOOL,
                    "arguments": {
                        "conclusion": "x",
                        "evidence_ids": "E-0001",  # 应为数组
                        "reason": "r",
                    },
                }
            ]
        )
    with pytest.raises(LLMProtocolError):
        decision_from_tool_calls(
            [
                {
                    "name": "query_logs",
                    "arguments": {"question": QUESTION},  # 缺 reason
                }
            ]
        )


# ------------------------------------------------------ 客户端 chat_tools


def _fake_openai_with_tool_call(captured: dict):
    def create(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content=None,
                        tool_calls=[
                            SimpleNamespace(
                                id="call_1",
                                function=SimpleNamespace(
                                    name="query_logs",
                                    arguments=(
                                        '{"question": "同步失败",'
                                        ' "reason": "先看日志"}'
                                    ),
                                ),
                            )
                        ],
                    )
                )
            ],
            usage=SimpleNamespace(prompt_tokens=20, completion_tokens=8),
        )

    return SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )


def test_chat_tools_passes_tools_and_parses_arguments():
    captured: dict = {}
    client = LLMClient(provider="deepseek")
    client._client = _fake_openai_with_tool_call(captured)

    tools = build_decide_tools(_allowed_tools_from_registry())
    result = client.chat_tools("系统提示", "用户输入", tools=tools)

    # tools 清单原样透传给 SDK，且不混用 json_object 模式
    assert captured["tools"] == tools
    assert captured["tool_choice"] == "auto"
    assert "response_format" not in captured

    assert result["tool_calls"] == [
        {
            "id": "call_1",
            "name": "query_logs",
            "arguments": {"question": "同步失败", "reason": "先看日志"},
        }
    ]
    assert client.usage_summary()["calls"] == 1
    assert client.usage_summary()["total_tokens"] == 28


def test_chat_tools_invalid_arguments_json_raises():
    def create(**_kwargs):
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content=None,
                        tool_calls=[
                            SimpleNamespace(
                                id="call_1",
                                function=SimpleNamespace(
                                    name="query_logs",
                                    arguments="不是 JSON",
                                ),
                            )
                        ],
                    )
                )
            ],
            usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1),
        )

    client = LLMClient(provider="deepseek")
    client._client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )

    with pytest.raises(ValueError):
        client.chat_tools("s", "u", tools=[])


# ------------------------------------------------- 网关 decide 走 FC 路径


class _StubLLM:
    """替身统一客户端：按脚本返回 tool_calls，记录收到的工具清单。"""

    def __init__(self, tool_call_script: list[list[dict]]):
        self._script = list(tool_call_script)
        self.seen_tools: list[list[dict]] = []
        self.calls: list[dict] = []

    def chat_tools(self, system_prompt, user_prompt, tools, **_kwargs):
        self.seen_tools.append(tools)
        tool_calls = self._script.pop(0) if self._script else []
        return {"content": None, "tool_calls": tool_calls}

    def chat_json(self, system_prompt, user_prompt):
        # explain_review 路径：故意不给候选根因，
        # 证明结论只能来自 submit_conclusion 的提交。
        return {
            "reason": "解释阶段不提供根因",
            "candidate_root_cause": "",
            "supporting_evidence_ids": [],
            "contradicting_evidence_ids": [],
            "missing_information": [],
        }


def _gateway_with(script: list[list[dict]]) -> tuple[DeepSeekGateway, _StubLLM]:
    gateway = DeepSeekGateway()
    stub = _StubLLM(script)
    gateway._llm = stub
    return gateway, stub


def _decide_context() -> dict:
    return {
        "user_input": {"system_name": "LCJ", "content": QUESTION},
        "analysis_goal": "基于只读证据判断问题原因，不执行修复",
        "allowed_tools": _allowed_tools_from_registry(),
        "previous_calls": [],
        "previous_results": [],
        "evidence": [],
        "remaining_calls": 4,
    }


def test_gateway_decide_uses_function_calling():
    gateway, stub = _gateway_with(
        [
            [
                {
                    "name": "query_knowledge",
                    "arguments": {"question": QUESTION, "reason": "查手册"},
                }
            ]
        ]
    )

    decision = gateway.decide(_decide_context())

    assert decision["action"] == "call_tool"
    assert decision["tool_name"] == "query_knowledge"
    sent_names = [
        tool["function"]["name"] for tool in stub.seen_tools[0]
    ]
    assert SUBMIT_CONCLUSION_TOOL in sent_names
    assert "query_logs" in sent_names


def test_gateway_decide_no_tool_calls_is_protocol_error():
    gateway, _stub = _gateway_with([[]])

    with pytest.raises(LLMProtocolError):
        gateway.decide(_decide_context())


# ------------------------------------------- 端到端：提交结论仍过后端校验


def _tool_call(name: str, **arguments) -> dict:
    return {"name": name, "arguments": {"reason": "测试", **arguments}}


def _run_agent(submit_evidence_ids: list[str]):
    script = [
        [_tool_call("query_logs", question=QUESTION)],
        [_tool_call("query_live_data", question=QUESTION)],
        [_tool_call("query_sync_records", question=QUESTION)],
        [
            _tool_call(
                SUBMIT_CONCLUSION_TOOL,
                conclusion="跨天汇总任务失败导致直播统计数据未生成",
                evidence_ids=submit_evidence_ids,
            )
        ],
    ]
    gateway, _stub = _gateway_with(script)
    agent = ReadonlyAgent(gateway)
    return agent.run({"system_name": "LCJ", "content": QUESTION})


def test_submitted_conclusion_with_real_evidence_ids_is_confirmed():
    report = _run_agent(["E-0001", "E-0002", "E-0003"])

    assert report["evidence_status"] == "supported"
    assert report["confirmed"] is True
    assert "跨天汇总任务失败" in report["diagnosis_conclusion"]
    assert report["diagnosis_evidence_refs"] == [
        "E-0001",
        "E-0002",
        "E-0003",
    ]
    assert len(report["tool_calls"]) == 3


def test_submitted_conclusion_with_fake_evidence_id_is_downgraded():
    report = _run_agent(["E-9999"])

    # 模型提交了结论，但引用的证据不存在 → review 校验失败 → 降级
    assert report["evidence_status"] == "insufficient"
    assert report["confirmed"] is False
    assert "跨天汇总任务失败" not in report["diagnosis_conclusion"]
