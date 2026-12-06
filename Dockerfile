FROM python:3.13-slim

WORKDIR /app

# 系统依赖（httpx/uvicorn 纯 Python，无需编译；保留以防万一）
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 复制全部代码与预热缓存（data/cache 让评委首屏示例零额度、毫秒响应）
COPY . .

# 演示期延长缓存至 7 天
ENV ZHIHU_CACHE_TTL_HOURS=168
ENV PYTHONUNBUFFERED=1

# Hugging Face Spaces 约定监听 7860；Render/Railway 会注入自己的 PORT
ARG PORT=7860
ENV PORT=${PORT}
EXPOSE 7860

CMD uvicorn server:app --host 0.0.0.0 --port ${PORT}
