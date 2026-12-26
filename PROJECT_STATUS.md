# Project status

Updated 2026-12-26.

## Summary

The platform is live at https://tomato-nexus.onrender.com and passed 23 of 23 checks there with the real Gemini and Groq services. The first evaluation on real models is complete.

| Phase | Status |
|---|---|
| 1 Architecture and infrastructure | Done |
| 2 Database, teams and keys | Done |
| 3 Gateway and providers | Done. Both providers checked live |
| 4 Streaming and tool calls | Done. Tool calls checked live on both providers, streaming on Groq |
| 5 Routing, resilience and chaos | Done |
| 6 Budgets and FinOps | Done |
| 7 Privacy, guardrails and cache | Done |
| 8 Prompts and evaluations | Done. [Evaluated on real models](docs/benchmark-results.md#evaluation-on-real-models) |
| 9 Traces and dashboards | Done |
| 10 Refund agent | Done. A full refund checked live, answered by Groq models |
| 11 MCP, A/B routing, shadow traffic, Hindi PII | Done |
| 12 Dashboard | Done. 14 pages |
| 13 Tests and load test | Done. Load test uses simulated providers |
| 14 Deployment | Live on Render with a Neon database, both free. Awake from 6 AM to 2 AM India time |

## Test results

| Check | Result |
|---|---|
| Backend suite, `make test` | 117 passed |
| Dashboard type check and build | Passed |
| Compose stack and `scripts/smoke.py` | Passed. The empty-budget check was skipped because no provider key was set |
| Crash restart, backup and restore, release rollback | Rehearsed on the Compose stack |
| 50 streams, overhead p95 | 41.7 ms with simulated providers. Target 50 ms |
| [Live site check](https://github.com/sudanronak-afk/tomato-nexus/actions/runs/51799702890) | 23 of 23 passed on 2026-12-25, with real providers |
| Gateway overhead on the live site | p95 116 ms over 16 stored requests, one at a time. Above the 50 ms target. Too few requests for a benchmark |
| Evaluation, 14 items per variant | Prompt v2 14 of 14 on both models. Prompt v1 13 of 14 on Gemini and 12 of 14 on Groq |
| GitHub Actions, CI | Passed |
| Live provider check workflow (Compose stack) | Not run. Needs provider keys as repository secrets |

## Pending

1. Set `TOMATO_EVAL_HOOKS_ENABLED=false` after the project has been assessed.
2. Move to a server that never sleeps, using `compose.yaml`.

## Known limits

- Starting quality and latency values are assumptions until evaluations and live traffic replace them.
- With 2 gateway processes the overhead target was missed on the test machine (p95 249 ms).
- The free deployment sleeps from 2 AM to 6 AM India time, has no nightly backup and misses the 50-stream target (p95 16.4 s).
- Rolling back a release does not undo its database migrations.
