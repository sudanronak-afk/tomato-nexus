# Project status

Updated 2026-12-24.

## Summary

The platform is built and passes its tests on a development machine. It is **not deployed**, and it has **not yet been tested with the real Gemini and Groq services**.

| Phase | Status |
|---|---|
| 1 Architecture and infrastructure | Done |
| 2 Database, teams and keys | Done |
| 3 Gateway and providers | Built. Tested with simulated providers |
| 4 Streaming and tool calls | Built. Tested with simulated providers |
| 5 Routing, resilience and chaos | Done |
| 6 Budgets and FinOps | Done |
| 7 Privacy, guardrails and cache | Done |
| 8 Prompts and evaluations | Built. No evaluation has been run on real models |
| 9 Traces and dashboards | Done |
| 10 Refund agent | Built. Tested with simulated providers |
| 11 MCP, A/B routing, shadow traffic, Hindi PII | Done |
| 12 Dashboard | Done. 14 pages |
| 13 Tests and load test | Done. Load test uses simulated providers |
| 14 Deployment | Free no-card version chosen. Tested locally under its memory and CPU limits. Not deployed |

## Test results

| Check | Result |
|---|---|
| Backend suite, `make test` | 117 passed |
| Dashboard type check and build | Passed |
| Compose stack and `scripts/smoke.py` | Passed. The empty-budget check was skipped because no provider key was set |
| Crash restart, backup and restore, release rollback | Rehearsed on the Compose stack |
| 50 streams, overhead p95 | 41.7 ms with simulated providers. Target 50 ms |
| Live provider check | Not run. Needs provider keys |
| GitHub Actions workflows | Not run. Need the GitHub repository |

## Pending

1. Publish the repository.
2. Add provider keys and run the live check.
3. Run the evaluations on real models and publish the results.
4. Deploy, then test the public address.

## Known limits

- Starting quality and latency values are assumptions until evaluations and live traffic replace them.
- With 2 gateway processes the overhead target was missed on the test machine (p95 249 ms).
- The free deployment sleeps when idle, has no nightly backup and misses the 50-stream target (p95 16.4 s).
- Rolling back a release does not undo its database migrations.
