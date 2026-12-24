#!/usr/bin/env bash
# Creates .env with strong random secrets. Existing values are never changed, so it is safe to run again.
# Provider keys and the site address are taken from the environment when present.
set -euo pipefail
cd "$(dirname "$0")/.."
touch .env && chmod 600 .env
put() { grep -q "^$1=" .env || printf '%s=%s\n' "$1" "$2" >> .env; }
force() { [ -z "$2" ] && return 0; grep -v "^$1=" .env > .env.tmp || true; printf '%s=%s\n' "$1" "$2" >> .env.tmp; chmod 600 .env.tmp; mv .env.tmp .env; }
rnd() { openssl rand -hex "${1:-32}"; }
put POSTGRES_PASSWORD "$(rnd 24)"; put KEY_PEPPER "$(rnd)"; put JWT_SECRET "$(rnd)"
put INTERNAL_API_KEY "tmt_sys_$(rnd 24)"; put DEMO_API_KEY "tmt_sys_$(rnd 24)"; put MCP_TOKEN "mcp_$(rnd 24)"
put ADMIN_EMAIL "admin@tomato.local"; put ADMIN_PASSWORD "$(rnd 12)"
put TOMATO_EVAL_HOOKS_ENABLED true; put PUBLIC_DEMO_ENABLED true
force GEMINI_API_KEY "${GEMINI_API_KEY:-}"; force GROQ_API_KEY "${GROQ_API_KEY:-}"
force SITE_ADDRESS "${SITE_ADDRESS:-}"; force ACME_EMAIL "${ACME_EMAIL:-}"
force IMAGE_PREFIX "${IMAGE_PREFIX:-}"; force IMAGE_TAG "${IMAGE_TAG:-}"
echo ".env is ready. The administrator password is in that file, on this machine only."
