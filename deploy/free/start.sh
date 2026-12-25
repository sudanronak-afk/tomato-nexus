#!/bin/sh
# Redis lives and dies with this container. It holds only limits, circuit states and traces that are about to be stored.
export HOME=/tmp
(while :; do redis-server --port 0 --unixsocket /tmp/redis.sock --unixsocketperm 700 --save "" --appendonly no --maxmemory 48mb --maxmemory-policy noeviction --loglevel warning; sleep 1; done) &
export GATEWAY_URL="http://127.0.0.1:${PORT:-10000}" AGENT_URL="http://127.0.0.1:${PORT:-10000}"
exec uvicorn nexus.allinone:app --host 0.0.0.0 --port "${PORT:-10000}" --no-access-log --timeout-graceful-shutdown 15
