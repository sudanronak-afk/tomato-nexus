#!/usr/bin/env bash
# Runs on the server. Backs up the database, starts the new version and goes back to the previous one if it is unhealthy.
set -euo pipefail
previous=$(sed -n 's/^IMAGE_TAG=//p' .env 2>/dev/null || true)
./deploy/setup.sh
if docker compose ps --status running --services 2>/dev/null | grep -qx backup; then
  docker compose exec -T backup bash /backup.sh now </dev/null
fi
if docker compose up -d --no-build --wait --wait-timeout 180 web gateway control agent worker backup autoheal </dev/null; then
  docker image prune -af --filter "until=168h" >/dev/null </dev/null
  echo "Release $IMAGE_TAG is running."
else
  docker compose logs --tail 40 </dev/null || true
  if [ -n "$previous" ]; then
    echo "The new version is unhealthy. Returning to $previous."
    IMAGE_TAG="$previous" ./deploy/setup.sh
    IMAGE_TAG="$previous" docker compose up -d --no-build --wait web gateway control agent worker </dev/null
  fi
  exit 1
fi
