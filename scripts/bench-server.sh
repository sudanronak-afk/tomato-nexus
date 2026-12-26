#!/usr/bin/env bash
# Load test on a deployed server: a throwaway copy of the platform with its own empty database and simulated providers.
# It never touches the live database or the provider quota, but it shares the CPU, so the live site is slower meanwhile.
#   sudo ./scripts/bench-server.sh [clients] [seconds] [gateway processes] > run.json
set -euo pipefail
clients=${1:-50}; seconds=${2:-40}; workers=${3:-2}; region=${REGION:-not stated}
cd "$(dirname "$0")/.."
image=${IMAGE_PREFIX:-tomato-nexus}/backend:${IMAGE_TAG:-local}; web=${IMAGE_PREFIX:-tomato-nexus}/web:${IMAGE_TAG:-local}
names=(bench-load bench-web bench-control bench-worker bench-fake bench-redis bench-pg)
for i in $(seq "$workers"); do names+=("bench-gateway-$i"); done
clean() { docker rm -fv "${names[@]}" >/dev/null 2>&1 || true; docker network rm bench >/dev/null 2>&1 || true; }
trap clean EXIT; clean
s() { openssl rand -hex 24; }
env=(-e ENVIRONMENT=production -e DATABASE_URL=postgresql+asyncpg://nexus:bench@bench-pg:5432/nexus -e REDIS_URL=redis://bench-redis:6379/0
  -e GATEWAY_URL=http://bench-web -e CONTROL_URL=http://bench-control:8001 -e AGENT_URL=http://bench-control:8001
  -e GEMINI_BASE_URL=http://bench-fake:9900/v1beta -e GROQ_BASE_URL=http://bench-fake:9900/openai/v1 -e GEMINI_API_KEY=x -e GROQ_API_KEY=x
  -e KEY_PEPPER="$(s)" -e JWT_SECRET="$(s)" -e INTERNAL_API_KEY="tmt_sys_$(s)" -e DEMO_API_KEY="tmt_sys_$(s)" -e MCP_TOKEN="$(s)"
  -e ADMIN_EMAIL=admin@tomato.local -e ADMIN_PASSWORD="$(s)" -e WEB_CONCURRENCY="$workers"
  -e FAKE_FIRST_TOKEN_S=0.4 -e FAKE_TOKEN_GAP_S=0.03 -e FAKE_RECORD=0 -e PYTHONPATH=/app:/bench/scripts -v "$PWD/scripts:/bench/scripts:ro")
run() { docker run --network bench "${env[@]}" "$@"; }
{
  docker network create bench
  docker run -d --name bench-pg --network bench -e POSTGRES_USER=nexus -e POSTGRES_PASSWORD=bench pgvector/pgvector:pg16 postgres -c max_connections=200 -c shared_buffers=256MB
  docker run -d --name bench-redis --network bench redis:8-alpine redis-server --appendonly yes
  for _ in $(seq 60); do docker exec bench-pg pg_isready -h localhost -U nexus && break; sleep 1; done
  run --rm "$image" sh -c "alembic upgrade head && python -m nexus.seed"
  run -d --name bench-fake "$image" uvicorn fake_upstream:app --host 0.0.0.0 --port 9900 --no-access-log
  for i in $(seq "$workers"); do run -d --name "bench-gateway-$i" --network-alias bench-gateway "$image" uvicorn nexus.gateway.app:app --host 0.0.0.0 --port 8000 --no-access-log; done
  docker run -d --name bench-web --network bench -e SITE_ADDRESS=http://bench-web -e GATEWAY_HOST=bench-gateway "$web"
  run -d --name bench-control "$image" uvicorn nexus.control.app:app --host 0.0.0.0 --port 8001 --no-access-log
  run -d --name bench-worker --cpu-shares 256 "$image" python -m nexus.tracing.worker
  for u in web/health control:8001/api/admin/health; do
    for _ in $(seq 60); do docker exec bench-control python -c "import urllib.request as u; u.urlopen('http://bench-$u', timeout=4)" 2>/dev/null && break; sleep 1; done
  done
} >&2
run --rm --name bench-load "$image" python /bench/scripts/loadtest.py --concurrency "$clients" --seconds "$seconds" --region "$region"
