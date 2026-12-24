# Contributing

1. Install Python 3.12, Node.js 22, Docker and `uv`.
2. Run `make services`, then `make test`. Run `make frontend-check` for dashboard changes.
3. Keep a change small, add a test that fails without it, and describe the reason in the commit message.

Rules that must not be broken:

- Applications, including the refund agent, reach models only through the gateway.
- Redaction runs before anything that stores or forwards text.
- No message text goes into logs or traces.
- Results from simulated providers are labelled as simulated.
- Migrations must work with the previous release, because a rollback does not undo them.
- `/v1/chat/completions`, `/api/eval/*` and `X-Tomato-Chaos` are fixed contracts.

| Folder | Content |
|---|---|
| `backend/nexus/gateway` | Request path |
| `backend/nexus/providers` | One adapter for each vendor |
| `backend/nexus/control`, `mcp` | Admin API and MCP server |
| `backend/nexus/agent` | Refund agent |
| `frontend/app/(console)` | One folder for each dashboard page |
| `scripts` | Tests, smoke test, load test and simulated providers |
