# API reference

FastAPI also serves an interactive reference for the gateway at `/docs`.

## POST /v1/chat/completions

Follows the OpenAI Chat Completions format. Send `Authorization: Bearer <team key>`.

Supported fields: `model`, `messages` (text and `data:` images), `stream`, `stream_options`, `tools`, `tool_choice`, `parallel_tool_calls`, `response_format`, `temperature`, `top_p`, `max_tokens`, `max_completion_tokens`, `stop`, `seed`, `reasoning_effort`, `user`. Only `n=1` is supported. Unknown fields are ignored.

**Model.** `auto` and any unknown name use the team's routing policy. A registered model name is tried first, and other models are used if it fails.

**Registry prompt (extension).** `"prompt": {"name": "refund_resolution", "variables": {"customer_id": "CUST-1"}}` adds the active version as the system message. Set `version` to use a fixed one.

**JSON schema.** The output is validated. If it is invalid, one repair request is sent under the same budget and privacy rules. If that also fails, the reply is a 422. Streams with a schema are sent after validation.

### Request headers

| Header | Effect |
|---|---|
| `X-Tomato-Chaos: fail-provider=<name>` | Treats that provider as failed for this request only |
| `X-Tomato-Cache: no-store` | Skips the cache |
| `X-Tomato-PII-Restore: true` | Puts the caller's own identifiers back into the reply. They are still hidden from the provider |

### Response headers

| Header | Meaning |
|---|---|
| `X-Request-Id` | Finds the request in Trace Explorer |
| `X-Tomato-Provider`, `X-Tomato-Model` | Who answered |
| `X-Tomato-Policy` | Routing policy used |
| `X-Tomato-Cache` | Cache result |
| `X-Tomato-Fallback` | Whether another model had to take over |
| `X-Tomato-PII-Redacted` | Number of identifiers replaced |
| `X-Tomato-Cost-INR` | Cost of a non-streaming request |
| `X-Tomato-Simulated-Upstream` | Present when a test server answered |

### Errors

```json
{"error": {"message": "...", "type": "insufficient_quota", "param": null, "code": "budget_exceeded", "request_id": "req_..."}}
```

| Status | Code | Cause |
|---|---|---|
| 400 | `invalid_request` | Malformed request |
| 400 | `content_policy_violation` | The team blocks this topic |
| 400 | `provider_rejected_request` | Every provider called the request invalid |
| 401 | `invalid_api_key` | Missing, wrong or revoked key |
| 404 | `prompt_not_found` | Prompt missing, inactive or not granted to the team |
| 413 | `request_too_large` | Body above 1 MB |
| 422 | `schema_validation_failed` | Output still invalid after one repair |
| 429 | `rate_limit_exceeded` | Too many requests a minute. See `Retry-After` |
| 429 | `budget_exceeded` | Money or token budget cannot cover the request |
| 502 | `stream_interrupted` | Provider failed after output began. Sent as a stream event |
| 503 | `no_provider_available` | No model can serve this request now |
| 503 | `provider_quota_exhausted` | Every provider is rate limited |
| 503 | `all_providers_failed` | Every attempt failed |
| 503 | `ledger_unavailable` | The database is down, so spending cannot be checked |

## Evaluator hooks

Available only when `TOMATO_EVAL_HOOKS_ENABLED=true`.

`POST /api/eval/team` creates a team and key. The body is optional.

```json
{"rpm": 60, "budget_inr": 100, "blocked_topics": ["restricted_topic"]}
```
```json
{"api_key": "tmt_live_..."}
```

`GET /api/eval/providers`

```json
{"providers": ["gemini", "groq"]}
```

## Other gateway routes

`GET /v1/models` lists models. `GET /health` shows the process is alive. Inside the private network, `GET /ready` checks PostgreSQL and Redis, and `GET /metrics` returns counters.

## Refund agent

| Route | Purpose |
|---|---|
| `GET /api/agent/scenarios` | Sample orders |
| `POST /api/agent/sessions` | Start a conversation |
| `GET /api/agent/sessions/{id}` | Conversation history |
| `POST /api/agent/sessions/{id}/messages` | Send a message. Replies as an event stream |
| `POST /api/agent/sessions/{id}/confirm` | Confirm or decline a refund with the token from the `confirmation` event |

## MCP server

Streamable HTTP at `/mcp/` with `Authorization: Bearer <MCP_TOKEN>`. All tools are read-only.

| Tool | Returns |
|---|---|
| `get_team_spending(date)` | Spending per team on a day |
| `get_provider_health()` | Circuit, latency and success rate per model |
| `get_team_budget_status(team_id)` | Used, reserved and remaining budget |
| `get_top_expensive_requests(date)` | The most expensive requests |
| `get_cache_hit_rate(team_id)` | Cache hit rate |

## Control plane

`/api/admin/*` serves the dashboard. It uses an httpOnly session cookie, and every write also needs the header `X-Requested-With: nexus`. Demo users can read but not write. The routes are defined in `backend/nexus/control/app.py`.
