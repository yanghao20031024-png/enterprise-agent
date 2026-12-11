# 企业诊断 Agent：可部署的镜像
# 只含 agent 依赖（langgraph / fastapi），不含 RAG 的 torch 依赖。
# RAG 是独立服务，通过 RAG_SERVICE_URL 调它，不装进这个镜像。
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8080

# Railway 会注入 $PORT；本地没设 PORT 时默认 8080
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080}"]
