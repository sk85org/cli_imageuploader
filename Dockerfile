# syntax=docker/dockerfile:1
FROM ghcr.io/astral-sh/uv:0.9.20-python3.12-bookworm-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    PYTHONPATH=/app \
    HOME=/tmp

WORKDIR /app

# 依存関係を先にインストールしてレイヤーキャッシュを効かせる
COPY requirements.txt ./
RUN uv pip install --system --no-cache -r requirements.txt

# データ用ディレクトリを非 root (UID/GID 1000) で書き込めるようにする
RUN mkdir -p /images /db \
    && chown -R 1000:1000 /images /db

COPY --chown=1000:1000 app/ ./

USER 1000:1000

ENV PORT=8000
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "healthcheck.py"]

CMD ["gunicorn", "--config", "gunicorn.conf.py", "wsgi:app"]
