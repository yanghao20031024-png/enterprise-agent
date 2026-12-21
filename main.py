import hmac
import json
import logging
import os
from pathlib import Path

from dotenv import load_dotenv

# 必须在任何项目 import 之前加载 .env：tools/rag_tool.py 在 import 时
# 一次性读取 RAG_SERVICE_URL，晚了 .env 里的值就读不到。
# Railway 上变量由平台直接注入，本地没有 .env 时这行什么也不做。
load_dotenv(Path(__file__).resolve().parent / ".env")

import uuid
from contextlib import asynccontextmanager

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ConfigDict
from starlette.concurrency import run_in_threadpool

from agent import chat
from agent.llm_chat import make_llm_chat_node
from agent.llm_gateway import DeepSeekGateway
from agent.readonly_agent import ReadonlyAgent
import feishu_bot
from core import diagnosis_store
from llm_service import analyze_with_llm

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    """服务启动时预热 RAG 索引。

    为什么要预热：建索引要加载 Embedding 和 Reranker 模型，需要十几秒；
    而工具执行有 30 秒超时。不预热的话，第一个用户必然等不到结果。
    这是"冷启动 vs 超时"的经典问题——解法是提前付这笔时间，不是放大超时。
    """
    try:
        from tools.rag_tool import warmup

        blocks = warmup()
        logger.info("RAG 服务在线，知识库共 %d 块", blocks)
    except Exception:
        logger.warning(
            "RAG 服务未就绪（query_knowledge 工具会降级为不可用），"
            "RAG 服务地址（RAG_SERVICE_URL）：https://rag-practice-production.up.railway.app"
        )

    diagnosis_store.init_db()

    yield


app = FastAPI(
    title="企业系统问题处理 Agent",
    version="1.0.1",
    lifespan=_lifespan,
)

# 极简前端：static/index.html，手机能用，同源调 POST /diagnose。
# 挂在 /ui，GET /、/health、/docs 都保持不变。
app.mount("/ui", StaticFiles(directory=Path(__file__).resolve().parent / "static", html=True), name="ui")


class Issue(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    system_name: str = Field(min_length=1, max_length=50)
    content: str = Field(min_length=5, max_length=2000)


@app.get("/")
async def home():
    return {
        "message": "企业系统问题处理 API 已启动",
        "status": "running"
    }


@app.get("/health")
async def health():
    """健康检查：Railway 用它确认服务在线。"""
    return {"status": "ok"}



def identify_module(content: str) -> str:
    """根据问题描述识别所属模块。"""

    modules = {
        "日历模块": ["日历", "跨天直播"],
        "视频模块": ["视频", "字幕", "切片"],
        "财务模块": ["发票", "财务", "手续费"],
        "权限模块": ["权限", "部门菜单", "看不到菜单"]
    }

    for module_name, keywords in modules.items():
        if any(keyword in content for keyword in keywords):
            return module_name

    return "暂未识别"

def classify_issue(content: str) -> dict:
    """根据问题关键词，初步判断问题类型和处理建议。"""

    rules = [
        {
            "keywords": ["登录", "密码", "验证码", "无法登陆"],
            "issue_type": "登录问题",
            "suggestion": "检查账号状态、登录凭证和验证码服务。"
        },
        {
            "keywords": ["权限", "无权", "访问被拒绝", "看不到菜单"],
            "issue_type": "权限问题",
            "suggestion": "检查用户角色、部门权限和接口访问权限。"
        },
        {
            "keywords": ["视频", "字幕", "切片", "上传失败"],
            "issue_type": "视频处理问题",
            "suggestion": "检查视频任务状态、文件上传和处理日志。"
        },
        {
            "keywords": ["数据", "日历", "跨天", "统计", "不显示"],
            "issue_type": "数据异常",
            "suggestion": "检查数据查询条件、日期范围和数据同步状态。"
        }
    ]

    for rule in rules:
        if any(keyword in content for keyword in rule["keywords"]):
            return {
                "issue_type": rule["issue_type"],
                "suggestion": rule["suggestion"]
            }

    return {
        "issue_type": "待进一步判断",
        "suggestion": "补充问题发生步骤、预期结果和实际结果。"
    }

def assess_priority(content: str) -> dict:
    """根据问题描述判断处理优先级。"""

    high_keywords = [
        "全部无法登录",
        "所有员工无法登录",
        "系统崩溃",
        "无法开播",
        "支付失败",
        "发票全部无法处理"
    ]

    low_keywords = [
        "错别字",
        "文字错误",
        "样式微调",
        "颜色调整"
    ]

    if any(keyword in content for keyword in high_keywords):
        return {
            "priority": "高",
            "reason": "问题可能影响核心业务，需要优先排查。"
        }

    if any(keyword in content for keyword in low_keywords):
        return {
            "priority": "低",
            "reason": "问题暂时归类为低优先级，可按正常流程处理。"
        }

    return {
        "priority": "普通",
        "reason": "暂未命中高优先级或低优先级规则。"
    }

def generate_steps(issue_type: str) -> list:
    """根据问题类型生成初步排查步骤。"""

    steps_by_type = {
        "登录问题": [
            "确认账号是否存在且处于正常状态",
            "检查登录凭证或验证码是否正确",
            "查看登录接口日志，确认是否存在报错"
        ],
        "权限问题": [
            "确认用户所属部门和角色",
            "检查菜单权限与接口权限配置",
            "查看权限校验日志，确认拒绝访问的原因"
        ],
        "视频处理问题": [
            "确认视频文件是否上传成功",
            "检查视频处理任务状态",
            "查看字幕或切片任务的后端日志"
        ],
        "数据异常": [
            "确认相关数据是否已成功同步",
            "检查查询条件和日期范围",
            "查看后端日志，确认接口返回的数据"
        ]
    }

    return steps_by_type.get(
        issue_type,
        [
            "补充问题发生的具体步骤",
            "记录预期结果与实际结果",
            "查看相关日志并进一步定位问题"
        ]
    )

def analyze_problem(issue: Issue) -> dict:
    """统一执行问题分析，并返回完整的分析结果。"""

    result = classify_issue(issue.content)
    module_name = identify_module(issue.content)
    priority_result = assess_priority(issue.content)
    steps = generate_steps(result["issue_type"])
    ticket_id = f"ISSUE-{uuid.uuid4().hex[:8].upper()}"
    return {
        "ticket_id": ticket_id,
        "system_name": issue.system_name,
        "original_issue": issue.content,
        "module": module_name,
        "issue_type": result["issue_type"],
        "suggestion": result["suggestion"],
        "priority": priority_result["priority"],
        "priority_reason": priority_result["reason"],
        "troubleshooting_steps": steps,
        "status": "待处理",
"source": "系统问题分析 Agent"
    }

from database import init_db, save_ticket
init_db()

@app.post("/analyze")
async def analyze_issue(issue: Issue):
    # 第一步：分析用户提交的问题
    result = analyze_problem(issue)

    # 第二步：将分析结果保存到数据库
    save_ticket(result)

    # 第三步：把分析结果返回给用户
    return result


@app.post("/analyze-ai")
async def analyze_ai(issue: Issue):
    logger.info(
        "AI分析请求开始，系统=%s",
        issue.system_name,
    )

    try:
        result = analyze_with_llm(
            system_name=issue.system_name,
            content=issue.content,
        )

        logger.info(
            "AI分析请求成功，系统=%s",
            issue.system_name,
        )

        return {
            "system_name": issue.system_name,
            "analysis_source": "DeepSeek",
            "analysis": result,
        }

    except Exception:
        logger.exception(
            "AI分析失败，系统=%s",
            issue.system_name,
        )
        raise HTTPException(
            status_code=502,
            detail="AI 分析服务暂时不可用或返回结果异常，请稍后重试",
        )


class ChatRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    thread_id: str = Field(min_length=1, max_length=50)
    message: str = Field(min_length=1, max_length=2000)


def _run_chat(thread_id: str, message: str) -> list:
    """跑一轮带记忆的聊天，返回完整消息列表。/chat 与飞书入口共用。"""
    return chat(thread_id, message, node=make_llm_chat_node())


def _run_chat_reply(thread_id: str, message: str) -> str:
    """跑一轮聊天，只取回复文本（飞书入口用）。"""
    messages = _run_chat(thread_id, message)
    return messages[-1]["content"] if messages else ""


@app.post("/chat")
async def chat_endpoint(request: ChatRequest):
    """带持久化记忆的多轮对话。

    同一个 thread_id 延续同一段对话；
    进程重启后历史仍在（保存在 sessions/ 目录）。
    """
    messages = _run_chat(request.thread_id, request.message)

    return {
        "thread_id": request.thread_id,
        "message_count": len(messages),
        "reply": messages[-1]["content"] if messages else "",
    }


@app.post("/feishu/event")
async def feishu_event(request: Request, background_tasks: BackgroundTasks):
    """飞书机器人事件回调。

    第一版支持明文事件 + Verification Token 校验；事件加密未支持，
    请在飞书开放平台关闭事件加密。回调先快速返回 200，
    聊天处理与回复发送放后台，避免飞书超时重试。
    """
    raw_body = await request.body()
    try:
        payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="请求体不是合法 JSON")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体格式不正确")

    if payload.get("encrypt"):
        raise HTTPException(
            status_code=400,
            detail="当前版本不支持飞书事件加密，请在飞书开放平台关闭事件加密后重试",
        )

    expected_token = os.getenv("FEISHU_VERIFICATION_TOKEN", "").strip()
    if not expected_token:
        raise HTTPException(
            status_code=503,
            detail="飞书接入未配置：请在部署环境变量中填写 FEISHU_VERIFICATION_TOKEN",
        )

    header = payload.get("header") if isinstance(payload.get("header"), dict) else {}
    provided_token = str(payload.get("token") or header.get("token") or "")
    if not hmac.compare_digest(provided_token, expected_token):
        raise HTTPException(status_code=401, detail="飞书 Verification Token 不匹配")

    if not feishu_bot.verify_signature(
        request.headers.get("x-lark-request-timestamp", ""),
        request.headers.get("x-lark-request-nonce", ""),
        raw_body,
        request.headers.get("x-lark-signature", ""),
    ):
        raise HTTPException(status_code=401, detail="飞书事件签名校验失败")

    # 地址验证：原样返回 challenge，飞书才允许保存回调地址
    if payload.get("type") == "url_verification":
        return {"challenge": payload.get("challenge", "")}

    event_type = str(header.get("event_type") or payload.get("type") or "")
    if event_type != "im.message.receive_v1":
        return {"code": 0, "msg": "ignored"}

    event = payload.get("event") if isinstance(payload.get("event"), dict) else {}
    message = event.get("message") if isinstance(event.get("message"), dict) else {}
    message_id = str(message.get("message_id") or "")
    if not feishu_bot.mark_message_seen(message_id):
        return {"code": 0, "msg": "duplicate"}

    background_tasks.add_task(
        feishu_bot.process_message_event,
        event,
        chat_reply=lambda thread_id, text: _run_chat_reply(thread_id, text),
        send=lambda chat_id, text: feishu_bot.send_text_message(chat_id, text),
    )
    return {"code": 0, "msg": "ok"}


class DiagnoseRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    system_name: str = Field(min_length=1, max_length=50)
    content: str = Field(min_length=5, max_length=2000)


def _run_diagnosis(system_name: str, content: str) -> dict:
    """跑一次只读诊断。

    这是同步函数：内部会发 HTTP 请求等模型返回，
    所以只能在线程池里调用，不能直接在 async 函数里跑。
    """
    gateway = DeepSeekGateway()
    agent = ReadonlyAgent(gateway=gateway)

    # 情景记忆在诊断开始、decide 循环之前检索一次，并注入 State。
    # 当前诊断尚未落库，天然不会检索到自己；预生成 task_id 后再
    # 显式 exclude，是为了同一 task_id 重跑/回放时也不自引用。
    task_id = f"RO-{uuid.uuid4().hex[:8].upper()}"
    similar_past_diagnoses = diagnosis_store.find_similar(
        content,
        limit=2,
        exclude_task_id=task_id,
    )

    report = agent.run(
        {"system_name": system_name, "content": content},
        task_id=task_id,
        similar_past_diagnoses=similar_past_diagnoses,
    )

    usage = gateway.usage_summary()

    # 落库：一次诊断一行，之后可以用 task_id 回查完整链路
    diagnosis_store.save(report=report, usage=usage, system_name=system_name)

    return {
        "report": report,
        "usage": usage,
    }


@app.post("/diagnose")
async def diagnose_endpoint(request: DiagnoseRequest):
    """只读故障诊断 Agent 的对外接口。

    走完整图：decide → (execute_tool → decide)* → review → report
    返回内容包含：证据状态、诊断结论、证据引用、未确认项、本次调用成本。
    """
    try:
        return await run_in_threadpool(
            _run_diagnosis, request.system_name, request.content
        )
    except Exception:
        logger.exception(
            "诊断失败，系统=%s",
            request.system_name,
        )
        raise HTTPException(
            status_code=502,
            detail="诊断服务暂时不可用或模型返回异常，请稍后重试",
        )


@app.get("/diagnose/{task_id}")
async def get_diagnosis(task_id: str):
    """按 task_id 回查一次诊断的完整链路。

    包含：问题、证据状态、结论、证据引用、每次工具调用、本次 token 用量。
    出问题时用它复盘"模型当时看到了什么、做了什么决策"。
    """
    record = diagnosis_store.load(task_id)

    if record is None:
        raise HTTPException(status_code=404, detail=f"没有找到诊断记录：{task_id}")

    return record


@app.get("/diagnoses")
async def list_diagnoses(limit: int = 20):
    """最近的诊断列表（不含大字段）。"""
    return {"items": diagnosis_store.list_recent(limit)}
