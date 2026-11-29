FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# 非 root 运行；运行时目录挂载到卷
RUN useradd --create-home whale \
    && mkdir -p /app/agent/.runtime \
    && chown -R whale:whale /app
USER whale

EXPOSE 8787

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/health', timeout=3)"

# 默认起完整 Agent（QQ + 控制台）。只想要控制台时用 compose 覆盖为 python -m agent.admin
CMD ["python", "-m", "agent"]
