# 部署 Agent 到 Railway

Agent 和 RAG 是两个独立服务：RAG 已经在 Railway 上跑着了
（`https://rag-practice-production.up.railway.app`），这次把 Agent 也部署上去，
两个服务通过公开域名互通。

## 部署步骤

1. Railway 里 New Project → Deploy from GitHub repo → 选
   `yanghao20031024-png/enterprise-agent`，分支选 `wire/rag-railway`
   （先别合进 main，等验证通过再合）。
2. 在 Service → Variables 里加两个变量：
   - `DEEPSEEK_API_KEY`：你的 DeepSeek Key（必须填，没有它服务起不来，
     `llm_service.py` 在 import 时就会报错退出）。
   - `RAG_SERVICE_URL`：`https://rag-practice-production.up.railway.app`
     （代码默认值已经是这个地址，显式设置一遍更保险；以后换 RAG 地址只改这里，不用改代码）。
   - `PORT` 不用手动加，Railway 会注入；没设时默认 8080。
3. 等构建变 ACTIVE / Online。
4. Settings → Networking → Generate Domain，生成公开域名，例如
   `https://enterprise-agent-production.up.railway.app`。生成时端口填 `8080`。
5. 验证健康检查：
   `curl https://<你的域名>/health`，应返回 `{"status":"ok"}`。

## 验证诊断真的走了 RAG

```bash
curl -X POST https://<你的域名>/diagnose \
  -H 'Content-Type: application/json' \
  -d '{"system_name": "测试系统", "content": "系统同步失败怎么办"}'
```

报告里出现 `query_knowledge` 的调用记录、且摘要里带知识库命中的标题，
才算接通；如果只有 `service_unavailable` 的降级记录，说明 Agent 连不上
RAG 服务，先检查 `RAG_SERVICE_URL` 和 RAG 服务本身的 `/health`。

## 注意

- 目前服务没有鉴权，域名不要公开，只给自己和 Agent 用；后续要加鉴权/限流。
- Railway 试用额度有限（30 天或 $5），不用时可以在 Railway 里把服务停掉。
- 本地跑：复制 `.env.example` 成 `.env` 填好 key，
  `uvicorn main:app --reload --port 8000`，再打开 `http://127.0.0.1:8000/docs`。
