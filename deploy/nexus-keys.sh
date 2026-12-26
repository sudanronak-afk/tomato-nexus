#!/usr/bin/env bash
# Sets the provider keys on the server without showing them, then restarts the services that use them.
set -euo pipefail
[ "$(id -u)" = 0 ] || exec sudo "$0"
cd /opt/tomato-nexus
ask() {  # the key is not shown and does not reach the shell history
  local v
  while :; do
    read -rsp "Paste the $1 key and press Enter (nothing will appear): " v; echo >&2
    v="${v//[[:space:]]/}"
    [[ "$v" =~ $2 ]] && break
    echo "That does not look like a $1 key. Try again." >&2
  done
  printf %s "$v"
}
gemini=$(ask Gemini '^(AIza|AQ\.)[A-Za-z0-9._-]{20,}$')
groq=$(ask Groq '^gsk_[A-Za-z0-9]{20,}$')
GEMINI_API_KEY="$gemini" GROQ_API_KEY="$groq" ./deploy/setup.sh
grep -q '^FIRST_EVALUATION=' .env || echo 'FIRST_EVALUATION=true' >> .env  # the reference comparison, once
echo "Keys saved. Restarting, which takes about a minute."
docker compose up -d --no-build --wait --wait-timeout 300 web gateway control agent worker backup autoheal
echo "DONE. Both providers are set."
