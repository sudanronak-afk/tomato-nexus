#!/usr/bin/env bash
# One command for every check: `make test`. Needs PostgreSQL with pgvector on 5432 and Redis on 6379
# (`make services` starts both in Docker). The database nexus_test is erased; no real provider is ever called.
set -euo pipefail
cd "$(dirname "$0")/../backend"
command -v uv >/dev/null || { echo "uv is required: pip install uv"; exit 1; }
uv sync --frozen -q
bash ../scripts/fetch_model.sh models/all-MiniLM-L6-v2 .venv/bin/python
.venv/bin/ruff check nexus tests migrations ../scripts
.venv/bin/python - <<'P'
import os, psycopg
url = os.getenv("TEST_DATABASE_URL", "postgresql+asyncpg://nexus:nexus@localhost:5432/nexus_test").replace("+asyncpg", "")
base, name = url.rsplit("/", 1)
with psycopg.connect(base + "/postgres", autocommit=True) as c:
    if not c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
        c.execute(f'CREATE DATABASE "{name}"')
P
.venv/bin/pytest -q "$@"
