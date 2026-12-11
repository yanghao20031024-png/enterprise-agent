"""知识库检索工具：通过 HTTP 调用独立的 RAG 服务。

为什么用 HTTP 而不是直接 import：
两个项目的依赖不相交（torch vs langgraph），装在一起会互相污染。
服务边界隔离依赖，同时让 RAG 模型常驻内存，不用每次加载。

服务地址由 RAG_SERVICE_URL 环境变量指定，默认 https://rag-practice-production.up.railway.app

失败处理很重要：RAG 服务挂了不能让整次诊断失败，
工具返回 success=False，Agent 降级继续用其它工具。
"""

import json
import os
import urllib.error
import urllib.request

RAG_SERVICE_URL = os.getenv("RAG_SERVICE_URL", "https://rag-practice-production.up.railway.app")
RAG_SOURCE = "知识库（故障处理手册）"

SEARCH_TIMEOUT_SECONDS = 15.0
HEALTH_TIMEOUT_SECONDS = 5.0


def _post(path: str, payload: dict) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    request = urllib.request.Request(
        f"{RAG_SERVICE_URL}{path}",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with urllib.request.urlopen(request, timeout=SEARCH_TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


def warmup() -> int:
    """健康检查：确认 RAG 服务在线，返回知识库块数。

    只做"能不能连上"的判断，不负责建索引——
    索引由 RAG 服务自己在启动时建好。
    """
    with urllib.request.urlopen(
        f"{RAG_SERVICE_URL}/health", timeout=HEALTH_TIMEOUT_SECONDS
    ) as response:
        data = json.loads(response.read().decode("utf-8"))

    return int(data.get("chunks", 0))


def query_knowledge(question: str) -> dict:
    """在历史故障处理手册里检索同类问题的处理方案与验证方式。

    返回结构与其它只读工具一致：success / source / summary / records。
    """
    try:
        data = _post("/search", {"query": question, "top_k": 2})
        results = data.get("results") or []

        if not results:
            return {
                "success": False,
                "source": RAG_SOURCE,
                "summary": "知识库里没有检索到相关条目。",
                "records": [],
                "error": "no_result",
            }

        titles = [item["title"] for item in results]
        summary = (
            f"知识库命中 {len(results)} 条："
            + "；".join(titles)
            + "（属于历史参考，不是当前故障的证据）"
        )

        return {
            "success": True,
            "source": RAG_SOURCE,
            "summary": summary,
            "records": results,
        }

    except urllib.error.URLError as exc:
        # 服务没起、端口不通、超时 —— 都归到这里
        return {
            "success": False,
            "source": RAG_SOURCE,
            "summary": f"知识库服务不可用，已跳过该工具：{exc}",
            "records": [],
            "error": "service_unavailable",
        }

    except Exception as exc:
        return {
            "success": False,
            "source": RAG_SOURCE,
            "summary": f"知识库检索失败：{type(exc).__name__}: {exc}",
            "records": [],
            "error": f"{type(exc).__name__}: {exc}",
        }
