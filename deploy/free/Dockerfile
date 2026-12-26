# The whole platform in one container, for a free host. See docs/deployment.md.
FROM node:22-alpine AS web
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend ./
ENV NEXT_TELEMETRY_DISABLED=1
RUN npm run build

FROM python:3.12-slim AS build
RUN pip install --no-cache-dir "uv>=0.8,<1"
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-install-project
COPY scripts/fetch_model.sh /tmp/
RUN bash /tmp/fetch_model.sh /app/models/all-MiniLM-L6-v2 /app/.venv/bin/python
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/alembic.ini ./
COPY backend/migrations migrations
COPY backend/nexus nexus
RUN python -m compileall -q nexus

FROM redis:8 AS redis

FROM python:3.12-slim
RUN useradd --uid 10001 --no-create-home app
WORKDIR /app
COPY --from=redis /usr/local/bin/redis-server /usr/local/bin/
COPY --from=build /app /app
COPY --from=web /app/out /srv
COPY deploy/free/start.sh /start.sh
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 MALLOC_ARENA_MAX=2 \
    ENVIRONMENT=production REDIS_URL=unix:///tmp/redis.sock?db=0 PORT=10000 \
    ALLOW_DB_SLEEP=true DB_POOL_SIZE=5 \
    FIRST_EVALUATION=true KEEP_AWAKE_UNTIL=2027-02-01 KEEP_AWAKE_PAUSE_UTC=20:30-00:30
USER app
CMD ["sh", "/start.sh"]
