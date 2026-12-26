# Project status

Updated 2026-12-26.

## Summary

The platform is live at https://32-237-35-164.sslip.io on an AWS server and passed 23 of 23 checks there with the real Gemini and Groq services. The first evaluation on real models is complete.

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
| 14 Deployment | Live on an AWS free-plan server with the whole Compose stack. It does not sleep |

## Test results

| Check | Result |
|---|---|
| Backend suite, `make test` | Passed in CI |
| Dashboard type check and build | Passed |
| Compose stack and `scripts/smoke.py` | Passed. The empty-budget check was skipped because no provider key was set |
| Crash restart, backup and restore, release rollback | Rehearsed on the Compose stack |
| 50 streams, overhead p95 | 41.7 ms with simulated providers. Target 50 ms |
| [Live site check](https://github.com/sudanronak-afk/tomato-nexus/actions/runs/51990812168) | 23 of 23 passed on 2026-12-26, with real providers |
| Acceptance test on the live site, real providers | All checks pass on 2026-12-26. The [first run](https://github.com/sudanronak-afk/tomato-nexus/actions/runs/51991832172) had 3 failures: two were a real cache defect, now fixed and [retested](https://github.com/sudanronak-afk/tomato-nexus/actions/runs/51993645766), and one was an error in the test itself |
| A/B and shadow tests on the live site | [Both report real traffic](https://github.com/sudanronak-afk/tomato-nexus/actions/runs/51994481129), from 10 requests. That is too few to choose a winner |
| All 14 pages, on a computer and a phone screen | No script error, failed request or sideways scrolling |
| Search for secrets in the whole Git history and the public JavaScript | Nothing found |
| Only covered by automated tests, not on the live site | JSON repair, real provider outages, prompt promotion and rollback, Redis outage |
| Gateway overhead on the live site | p95 25.7 ms over the first 77 requests, few at a time. 202 ms over 155 requests, after the acceptance test sent bursts of 12 and 20 at once. Target 50 ms |
| Load test on the live server, simulated providers | p95 46 ms with 5 streams, 1,073 ms with 50. No errors |
| Evaluation, 14 items per variant | Prompt v2 14 of 14 on both models. Prompt v1 13 of 14 on Gemini and 12 of 14 on Groq |
| GitHub Actions, CI | Passed |
| Live provider check workflow (Compose stack) | Not run. Needs provider keys as repository secrets |

## Pending

1. Set `TOMATO_EVAL_HOOKS_ENABLED=false` after the project has been assessed.
2. Copy the nightly backups off the server regularly.

## Known limits

- Starting quality and latency values are assumptions until evaluations and live traffic replace them.
- With 2 gateway processes the overhead target was missed on the test machine (p95 249 ms).
- The live server has 2 shared cores and misses the 50-stream target (p95 1,073 ms). It meets it with 5 streams (p95 46 ms).
- The live site is one machine at one address. The AWS free plan ends in June 2027, or earlier if its credit is used up.
- The alternative on Render and Neon sleeps when idle, has no nightly backup and needs 16.4 s at p95 for 50 streams.
- Rolling back a release does not undo its database migrations.
