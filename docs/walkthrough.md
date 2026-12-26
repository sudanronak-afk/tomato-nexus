# Walkthrough questions

Short answers, with the place in the code to open.

## Where does the hot path end?

When the last byte of the answer is sent and the ledger entry is written. Everything in `Gateway.prepare`, `route`, `_failover` and the final `budget.settle` is on the path ([pipeline.py](../backend/nexus/gateway/pipeline.py)). Traces, cache writes, health statistics and shadow requests start on the path but are never waited for. The trace goes into a memory queue, then a Redis Stream, and a separate worker writes it to PostgreSQL.

Money is on the path on purpose: a lost trace is acceptable, a lost charge is not.

## How does the circuit breaker open and close?

Each model has one circuit in Redis, shared by all gateway processes ([breaker.py](../backend/nexus/resilience/breaker.py)).

1. **Closed.** It opens when at least 5 requests were made in 60 seconds and half of them failed.
2. **Open.** The model is skipped for 30 seconds without being called.
3. **Half open.** One probe at a time is let through. Two successes close the circuit. One failure opens it again.

Each step is one Lua script, so two processes cannot both send a probe. A 429 does not count as a failure: it starts a cooldown, because a busy provider is not a broken one. The `X-Tomato-Chaos` header fails a provider for one request only and never changes its circuit. To watch a full cycle, use **Run a circuit drill** on the Provider Intelligence page. It runs the same scripts on a throwaway key.

## How do you stop the cache from serving a wrong answer?

Three gates, all of which must pass ([policy.py](../backend/nexus/cache/policy.py)):

1. **Eligibility.** Personal data, personal wording ("my order"), order numbers, time words ("today"), tools and images are never cached.
2. **Scope.** The team, system prompt, prompt version, model choice, schema, token limit and sampling settings must be identical.
3. **Meaning.** The embedding must be similar, and the content words, kind of question, numbers and negations must match. Similarity alone fails: "open on Sunday" and "closed on Sunday" score 0.94.

The price of this is a lower hit rate. A question worded in an unexpected way is a miss, which costs one provider call and is never wrong.

## What breaks first at ten times the traffic?

The free provider quotas, long before our own code. After that, the gateway's CPU: JSON work, routing and sometimes the embedding model share the processor with streaming. On the live server with 2 shared cores, 5 streams add 44 ms at p95 and 50 streams add about 0.8 seconds, with the load generator on the same cores. A 4-core machine met the 50 ms target at 50 streams. Gateways hold no state, so the fix is more of them. The next limit is one row lock per team in the budget table. See [architecture](architecture.md#what-breaks-first-at-ten-times-the-traffic) and [benchmark results](benchmark-results.md).
