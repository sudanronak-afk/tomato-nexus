# Benchmark results

**Gateway overhead** is the total request time minus time spent waiting for a provider. The gateway measures it, and the script reads it from the traces.

**The providers in this test were simulated.** Fifty live streams would use up a free daily quota within seconds. The results show the speed of our code, not of Gemini or Groq.

## Result

| | |
|---|---|
| Date | 2026-12-24 |
| Clients | 50, each opening a new stream as soon as the last one ended |
| Duration | 40 seconds after a 5-second warm-up |
| Machine | 4 cores of an Intel Xeon at 2.30 GHz, 15.7 GB memory |
| Region | A development container. All services and the load generator shared the machine |
| Gateway processes | 3 |
| Simulated provider | First token after 0.4 s, then one every 30 ms |
| Requests | 60% chat, 15% with personal data, 10% FAQ, 10% tools, 5% JSON schema |

| Requests | Per second | Errors | p50 | p95 | p99 |
|---|---|---|---|---|---|
| 3,112 | 77.8 | 0 | 12.9 ms | **41.7 ms** | 77.8 ms |

The target was p95 below 50 ms, and this run met it. The client saw its first token after 419 ms at p50 and 461 ms at p95, including the simulated 400 ms.

| Stage | p50 ms | p95 ms |
|---|---|---|
| Authentication and tenant | 0.65 | 3.13 |
| Rate limit | 0.62 | 3.31 |
| PII redaction | 0.05 | 0.11 |
| Cache lookup | 3.56 | 12.64 |
| Routing | 3.78 | 15.84 |
| Budget reservation | 2.64 | 9.39 |
| Usage settlement | 3.05 | 10.51 |
| Trace enqueue | 0.00 | 0.00 |

Raw data: [2026-12-24-dev-50-streams.json](benchmarks/2026-12-24-dev-50-streams.json)

## The free no-card deployment

This test ran the single container from `deploy/free` with its real limits, 0.1 CPU and 512 MB, on the same machine. **It misses the target at 50 streams.**

| Clients | Duration | Requests | Errors | p50 | p95 |
|---|---|---|---|---|---|
| 1, with a 1-second pause | 20 s | 11 | 0 | 11.6 ms | 78.3 ms |
| 50 | 30 s | 120 | 0 | 5,495 ms | 16,396 ms |

One user gets quick answers. Fifty at once wait several seconds, although no request failed. With only 11 requests, the p95 of the first row is simply the slowest one. The 0.1 CPU figure comes from a third-party comparison, because Render's own pages do not state it.

Raw data: [1 client](benchmarks/2026-12-24-free-1-stream.json), [50 clients](benchmarks/2026-12-24-free-50-streams.json)

## Runs that missed the target

These shorter runs led to the current design.

| Version | Processes | p95 |
|---|---|---|
| Budget logic in several database round trips | 1 | 485.9 ms |
| Budget logic in one database function | 1 | 307.4 ms |
| Same | 3 | 59.7 ms |
| Smaller embedding model | 3 | 66.1 ms |
| Same | 2 | 249.1 ms |
| Embedding skipped when no stored question has the same words | 3 | 30.3 ms |

One process is not enough for 50 streams on this machine, because it uses a whole core. With 2 processes the target was missed, so a server with 2 cores will probably miss it too. The run at 30.3 ms lasted 20 seconds. We report the longer run at 41.7 ms as the result.

## Repeat it

```bash
# simulated providers
cd backend && PYTHONPATH=.:../scripts .venv/bin/uvicorn fake_upstream:app --port 9900
# start the services with GEMINI_BASE_URL=http://127.0.0.1:9900/v1beta
#                     and GROQ_BASE_URL=http://127.0.0.1:9900/openai/v1
.venv/bin/python ../scripts/loadtest.py --concurrency 50 --seconds 40 --out ../docs/benchmarks/run.json
```
