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

## Evaluation on real models

Run on 2026-12-26 on the earlier Render deployment with the labelled refund dataset. Each variant answered the same 14 items at temperature 0. Accuracy comes from fixed rules, not from another model.

| Prompt | Model | Correct | Metered cost | p50 latency |
|---|---|---|---|---|
| v1 | Gemini 3.1 Flash-Lite | 13 of 14 | ₹0.064 | 692 ms |
| v2 | Gemini 3.1 Flash-Lite | 14 of 14 | ₹0.092 | 3,426 ms |
| v1 | GPT-OSS 20B on Groq | 12 of 14 | ₹0.066 | 511 ms |
| v2 | GPT-OSS 20B on Groq | 14 of 14 | ₹0.087 | 503 ms |

Prompt v2 made no mistake on either model and cost 30 to 45% more, because it is longer. With only 14 items, a difference of one or two answers may be chance. Gemini was overloaded during part of the run, which explains its slow answers and made the run pause and resume. The dashboard under **Prompt & Model Tests** shows the second run below.

The same comparison ran again on 2026-12-26 on the AWS server. Every variant got the same number right and cost the same. The p50 latency was 653 and 654 ms on Gemini, and 282 and 283 ms on Groq.

## The live server on AWS

Run on 2026-12-26 on the server that hosts the live site: an EC2 t3.small with 2 shared cores and 1.9 GB of memory in Sydney (ap-southeast-2), with 2 gateway containers behind Caddy. `scripts/bench-server.sh` started a separate copy with an empty database and simulated providers. The live site, the simulated providers and the load generator shared the same 2 cores, so a real visitor should see somewhat better numbers. **One and five users meet the target. Fifty do not.**

| Clients | Duration | Requests | Errors | p50 | p95 | p99 |
|---|---|---|---|---|---|---|
| 1, older version | 25 s | 34 | 0 | 11.6 ms | **27.3 ms** | 103.7 ms |
| 5, older version | 25 s | 197 | 0 | 13.5 ms | **46.0 ms** | 172.1 ms |
| 5, current version | 30 s | 235 | 0 | 10.1 ms | **44.3 ms** | 104.6 ms |
| 50, older version | 40 s | 1,306 | 0 | 424.8 ms | 1,073.3 ms | 2,241.6 ms |
| 50, current version | 30 s | 1,199 | 0 | 230.0 ms | 798.7 ms | 1,285.7 ms |

With 50 clients requests wait for a free core, and here the load generator and the simulated providers use the same cores.

### What the current version changed

The two versions were also compared on a 4-core development machine, with the platform limited to 2 cores and the load generator and simulated providers on the other 2. Each run had 50 clients for 25 seconds and no errors.

| Version | p95 |
|---|---|
| Older version, 2 gateway processes | 101.5 ms |
| Less work per request: shared health snapshot, embeddings only when a similar question arrives, database engine built once, fewer garbage collections | 43.4 ms |
| Requests go to the least busy gateway | 42.8 ms |
| Traces stored in batches by a low-priority worker | **31.5 ms** |

So two cores of that machine meet the target when nothing else uses them. The live server's two cores are shared and weaker, and it has not met the target with 50 clients.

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

One process is not enough for 50 streams on this machine, because it uses a whole core. With 2 processes that version missed the target. The run at 30.3 ms lasted 20 seconds. We report the longer run at 41.7 ms as the result.

## Repeat it

```bash
# simulated providers
cd backend && PYTHONPATH=.:../scripts .venv/bin/uvicorn fake_upstream:app --port 9900
# start the services with GEMINI_BASE_URL=http://127.0.0.1:9900/v1beta
#                     and GROQ_BASE_URL=http://127.0.0.1:9900/openai/v1
.venv/bin/python ../scripts/loadtest.py --concurrency 50 --seconds 40 --out ../docs/benchmarks/run.json
```
