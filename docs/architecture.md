# Architecture

## Services

| Service | Responsibility | If it stops |
|---|---|---|
| Gateway | `/v1/chat/completions`, evaluator hooks, routing, budgets, cache, privacy | No model traffic. Run several copies: all shared state is in PostgreSQL and Redis |
| Control plane | Admin API, evaluations, experiments, MCP server | The dashboard stops. The gateway keeps serving |
| Worker | Stores traces, runs shadow requests, releases expired reservations, cleans old data | Traces wait in Redis. Requests are unaffected |
| Refund agent | Reference application. Its container has no provider keys | Only the demo application stops |
| Caddy | HTTPS, dashboard files, one public address | Nothing is reachable from outside |
| PostgreSQL | Teams, ledger, prompts, traces, cache vectors | The gateway answers 503, because it cannot check a budget |
| Redis | Rate limits, circuit states, live metrics, trace stream | Limits and circuits become local to each process, and traces are dropped and counted |

The free deployment runs all of them in one process, `nexus/allinone.py`, because its host allows one small container.

All Python services share one package, `backend/nexus`, and one image. This keeps a clear split of responsibilities without duplicating models or releases.

## A request

```mermaid
sequenceDiagram
  participant C as Client
  participant G as Gateway
  participant DB as PostgreSQL
  participant P as Provider
  participant W as Worker
  C->>G: POST /v1/chat/completions
  G->>G: Authenticate, check rate limit
  G->>G: Resolve prompt, redact PII, check blocked topics
  G->>DB: Look up cache (eligible requests only)
  G->>G: Reject unsuitable models, score the rest
  G->>DB: Reserve the estimated cost
  G->>P: Call the best model
  P--xG: 429, 5xx or timeout
  G->>P: Retry, then the next model
  P-->>G: First tokens
  G-->>C: Stream
  G->>DB: Settle to actual usage, release the rest
  G--)W: Trace event through a Redis stream
```

Redaction comes before anything that stores or forwards text. Fallback is possible only until the first token reaches the client. After that a failure is reported inside the stream, because joining two models' answers would corrupt the text.

## Routing

1. **Hard limits** remove models that are disabled, have no key, lack a needed capability, have too small a context, have an open circuit, are cooling down after a 429, have used their quota, or cost more than the team has left.
2. **Scoring** ranks the rest. Cost and latency are scaled between the cheapest and dearest eligible model.

`score = quality·w + reliability·w + headroom·w − cost·w − latency·w`

| Policy | Quality | Reliability | Headroom | Cost | Latency |
|---|---|---|---|---|---|
| CHEAPEST | 0.02 | 0.10 | 0.02 | 0.84 | 0.02 |
| FASTEST | 0.02 | 0.10 | 0.02 | 0.02 | 0.84 |
| BEST_QUALITY | 0.82 | 0.10 | 0.04 | 0.02 | 0.02 |
| BALANCED | 0.30 | 0.25 | 0.10 | 0.20 | 0.15 |

Teams can override the weights. Live latency and success gain full weight after 50 requests, and latency can move at most four times from its starting value. An evaluation can move a model's quality by at most 0.10, and each change is written to the audit log. The starting values are assumptions, not measurements, and the dashboard marks them as such.

## Resilience

Each model has its own circuit breaker, shared by all gateway processes through Redis. It opens when at least 5 requests in 60 seconds were made and half failed. After 30 seconds one probe is allowed, and two successes close it. A 429 starts a cooldown instead, because a busy provider is not a broken one. A chaos test never changes real health.

## Budgets

Before a call, `nexus_reserve` checks the monthly, daily and token limits and holds the estimated cost in one database call. Afterwards `nexus_settle` writes the ledger entry and releases the difference. Settling twice has no effect. If a gateway dies in between, the worker releases the hold after three minutes. Costs use versioned prices and exchange rates, so old entries keep the price of their day.

## Semantic cache

A request is eligible only if it is a single question with no tools, personal data, personal wording or time-sensitive words. The lookup is limited to the same team, prompt version, system prompt, settings and output schema. Then two checks must both pass:

- embedding similarity above the team's threshold (default 0.72)
- the same content words, kind of question ("how do I" is not "can I"), numbers and negations, after folding a short list of synonyms

The second check does most of the work, because we measured opposite questions with high similarity: "open/closed on Sunday" 0.94, "Sunday/Monday" 0.93. On our list of 24 paraphrases and 34 look-alike questions, 19 paraphrases hit and no look-alike does. An unrecognised paraphrase is only a miss, which is safe. The embedding model is all-MiniLM-L6-v2, quantised to int8 and run inside the gateway, so no question is sent to an embedding service.

The embedding is made only when a question with the same content words first arrives. Until then the entry keeps the question's text, which has already passed the personal-data check, and the text is cleared once the embedding exists.

## Traces

`gateway memory queue → Redis Stream → worker → PostgreSQL`

The gateway never waits. Delivery is **at most once** up to Redis and **at least once** after it. If Redis is down or the queue is full, events are dropped and counted in `nexus_trace_events_dropped`. We chose losing a trace over slowing a customer. Spending is never lost this way, because the ledger is written directly. The worker ignores duplicates, retries failures, stores traces in small batches, and moves events it cannot store to `dead_letters`. Traces hold no message text.

## Data model

| Area | Tables |
|---|---|
| Tenants | `teams`, `api_keys`, `audit_log` |
| Providers | `provider_models`, `model_prices`, `fx_rates`, `health_events` |
| Money | `budget_periods`, `reservations`, `ledger` |
| Operations | `traces`, `dead_letters`, `cache_entries`, `platform_meta` |
| Prompts | `prompts`, `prompt_versions`, `prompt_activations`, `prompt_permissions` |
| Quality | `datasets`, `dataset_versions`, `eval_runs`, `eval_results`, `experiments`, `shadow_results` |
| Refund agent | `orders`, `refund_policies`, `agent_sessions`, `agent_messages`, `refund_confirmations`, `refunds` |

## What breaks first at ten times the traffic

1. **Provider quotas.** The free limits run out long before our software does. The answer is a paid tier or more providers.
2. **Gateway CPU.** One process saturated a core at about 60 requests a second in our test. Add processes, then machines. No code change is needed.
3. **PostgreSQL writes.** Each request makes a reservation and a settlement. A single busy team queues on its own budget row. Next steps: a larger database, a connection pooler, then budgets split into shards for very large teams.
4. **Traces table.** Partition it by day and move old days to cheaper storage.
