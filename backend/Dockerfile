FROM python:3.12-slim AS build
RUN pip install --no-cache-dir "uv>=0.8,<1"
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY backend/pyproject.toml backend/uv.lock ./
# Dev tools are needed only to quantise the embedding model; the final environment leaves them out.
RUN uv sync --frozen --no-install-project
COPY scripts/fetch_model.sh /tmp/
RUN bash /tmp/fetch_model.sh /app/models/all-MiniLM-L6-v2 /app/.venv/bin/python
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/alembic.ini ./
COPY backend/migrations migrations
COPY backend/nexus nexus

FROM python:3.12-slim
RUN useradd --uid 10001 --no-create-home app
WORKDIR /app
COPY --from=build --chown=root:root /app /app
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER app
CMD ["uvicorn", "nexus.gateway.app:app", "--host", "0.0.0.0", "--port", "8000"]
