# Tomato Nexus

**One gateway. Multiple models. Zero vendor dependency. Complete control.**

Tomato Nexus is an OpenAI-compatible AI gateway for a company with many product teams. Teams send every model request to one address. The gateway chooses a provider, switches when one fails, keeps each team inside its budget, removes personal data before it leaves, and records what happened.

| | |
|---|---|
| Live deployment | [tomato-ai-strategy.32-237-35-164.sslip.io](https://tomato-ai-strategy.32-237-35-164.sslip.io), always on. Choose **Open the demo**, no password needed. [Live check with real Gemini and Groq](https://github.com/sudanronak-afk/tomato-nexus/actions/runs/51990812168): all 23 checks passed on 2026-12-26. |
| Providers | Google Gemini and Groq |
| Cost to run | ₹0. Free provider quotas and a server paid from AWS free-plan credit. Dashboard costs are metered at list price. |

![Overview page](docs/screenshots/overview.png)

*The screenshots show a development machine with simulated providers. The dashboard labels such traffic "Simulated" itself.*

## Test logins

| To try | Login |
|---|---|
| Dashboard, all 14 pages | None. Choose **Open the demo** on the [live site](https://tomato-ai-strategy.32-237-35-164.sslip.io). Settings are read-only |
| Refund agent | None. The demo is signed in as sample customer `CUST-1`. Orders `ORD-1001` to `ORD-1008` cover the scenarios, and `ORD-2001` belongs to another customer |
| Gateway API | Create your own team and key: `curl -X POST https://tomato-ai-strategy.32-237-35-164.sslip.io/api/eval/team` |
| Administrator | Not published, because it can change the live site. Locally, `deploy/setup.sh` creates one in `.env` |

## Feature status

| Feature | Status | Checked with real providers on the live site |
|---|---|---|
| OpenAI-compatible API, streaming, tool calls | Done | Yes |
| Routing policies, fallback, chaos header | Done | Yes |
| Circuit breaker | Done | Drill on the Provider Health page. Real outages only in automated tests |
| Budgets, rate limits, spend ledger | Done | Yes |
| Semantic cache | Done | Yes |
| PII redaction, blocked topics | Done | Yes |
| JSON-schema validation and one repair | Done | Validation yes. Repair only in automated tests |
| Prompt versions, promotion, rollback | Done | Promotion and rollback only in automated tests |
| Evaluations, prompt v1 and v2 on Gemini and Groq | Done | Yes |
| Asynchronous traces and dashboard | Done | Yes |
| Refund agent | Done | Yes |
| Bonus: MCP server, A/B routing, shadow traffic, Hindi PII | Done | Yes |
| 50 streams with p95 overhead under 50 ms | **Partly** | Met on a 4-core machine. Missed on the 2-core live server, see [Performance](#performance) |

[PROJECT_STATUS.md](PROJECT_STATUS.md) links the test runs.

## The problem

Forty teams call five providers on their own. Spending is unpredictable, one provider outage reaches customers, personal data ends up in logs, prompts live in code, and nobody can compare models or see the whole picture.

| Problem | What Nexus does |
|---|---|
| Unpredictable spending | Reserves money before each call, settles to actual usage, and refuses what a budget cannot cover |
| Provider outages | Retries, circuit breakers and automatic fallback to another provider |
| Personal data in logs | Replaces phone, email, Aadhaar and PAN numbers before routing, caching, tracing or any provider call |
| Prompts scattered in code | Versioned registry. Promotion and rollback need no deployment |
| No way to compare models | Evaluations against labelled data, A/B tests and shadow traffic |
| Paying twice for one answer | Semantic cache with an explicit rule for what may be reused |
| No visibility | A trace with a timeline for every request, and dashboards built only from stored data |

## Architecture

```mermaid
flowchart LR
  Teams["Team applications"] --> Caddy
  Browser --> Caddy["Caddy: HTTPS and dashboard files"]
  Caddy --> GW["Gateway :8000"]
  Caddy --> CP["Control plane and MCP :8001"]
  Caddy --> AG["Refund agent :8002"]
  AG --> GW
  CP --> GW
  GW --> Gemini
  GW --> Groq
  GW <--> PG[("PostgreSQL + pgvector")]
  GW <--> R[("Redis")]
  R -- "trace stream" --> W["Worker"]
  W --> PG
  CP --> PG
  AG --> PG
```

[ARCHITECTURE.md](ARCHITECTURE.md) explains each service, the request path, the data model and the trade-offs.

## Technology

Python 3.12, FastAPI, Pydantic, SQLAlchemy, Alembic and httpx. PostgreSQL 16 with pgvector. Redis 8 with Streams. Next.js 16, React 19, TypeScript, Tailwind CSS, Recharts and Lucide. Caddy and Docker Compose.

## What is different

- **Money is safe under concurrency.** Reserve and settle are single PostgreSQL functions, so parallel requests cannot overspend a budget. A test fires simultaneous requests at a nearly empty budget to prove it.
- **The cache does not trust similarity.** Embeddings score "open on Sunday" and "closed on Sunday" at 0.94. Nexus also requires the same content words, numbers and negations, and never caches personal or live answers.
- **Every routing choice is explained.** The trace shows each model considered, why it was rejected, and its score.
- **The agent cannot approve a refund.** The model only talks and calls tools. Code checks the rules, and only the customer's click starts a refund.
- **Simulated data is labelled.** Anything answered by a test server is marked in traces, response headers and dashboards.

## Run it locally

You need Docker, and free keys from [Google AI Studio](https://aistudio.google.com/apikey) and [Groq](https://console.groq.com/keys).

```bash
GEMINI_API_KEY=... GROQ_API_KEY=... ./deploy/setup.sh   # writes .env with random secrets
docker compose up -d --build
python3 scripts/smoke.py http://localhost               # add --live for about 15 real requests
```

Open http://localhost. **Open the demo** gives a read-only view. The administrator email and password are in `.env`.

Create the Gemini key in a project **without billing**, so usage can never be charged.

### Settings

| Variable | Purpose |
|---|---|
| `GEMINI_API_KEY`, `GROQ_API_KEY` | Provider keys. Read only by the gateway and the control plane |
| `POSTGRES_PASSWORD`, `KEY_PEPPER`, `JWT_SECRET` | Generated by `deploy/setup.sh` |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | Dashboard administrator |
| `INTERNAL_API_KEY`, `DEMO_API_KEY`, `MCP_TOKEN` | Generated keys for evaluations, the agent and MCP |
| `TOMATO_EVAL_HOOKS_ENABLED` | `true` exposes `/api/eval/*`. `false` removes those routes |
| `PUBLIC_DEMO_ENABLED` | Allows the read-only demo sign-in |
| `SITE_ADDRESS` | Host name for automatic HTTPS |
| `GATEWAY_WORKERS` | Gateway containers, one process each. Each request goes to the least busy one. Use one per CPU core |
| `USD_INR_RATE` | First exchange rate. Later changes are made in the dashboard |

`backend/nexus/config.py` lists every setting, including timeouts and circuit-breaker limits.

## Use the API

Any OpenAI client works. Change the base URL and key.

```python
from openai import OpenAI

client = OpenAI(base_url="http://localhost/v1", api_key="tmt_live_...")
stream = client.chat.completions.create(
    model="auto",
    messages=[{"role": "user", "content": "Explain surge pricing in one line"}],
    stream=True,
)
```

Make one provider fail for a single request:

```bash
KEY=$(curl -s -X POST http://localhost/api/eval/team | jq -r .api_key)
curl -i http://localhost/v1/chat/completions \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -H "X-Tomato-Chaos: fail-provider=gemini" \
  -d '{"model":"auto","messages":[{"role":"user","content":"Hello"}]}'
```

The `X-Tomato-Provider` response header shows who answered. See the [API reference](docs/api-reference.md).

## Add a provider

Write an adapter in `backend/nexus/providers/` that turns the shared request into the vendor's format and its reply back. Register it in `registry.py`, then add its models and prices to `seed.py`. Routing, budgets, tracing and the dashboard need no change.

## Tests

```bash
make services   # PostgreSQL and Redis in Docker
make test       # lint and the full backend suite
```

Against a running site: `python3 scripts/acceptance.py https://your-site` checks each requirement with real providers, and `node scripts/pages.js https://your-site` opens every page.

The suite starts the real services as separate processes and calls them over HTTP. Providers are replaced by servers that speak the Gemini and Groq wire formats, so tests are free and repeatable. The **Live provider check** workflow runs the same stack against the real providers. **Live site check** tests the public deployment, including a full refund conversation.

## Performance

50 simultaneous streams for 40 seconds, with simulated providers on one 4-core machine that also ran the database and the load generator:

| Requests | Errors | Overhead p50 | Overhead p95 | Overhead p99 |
|---|---|---|---|---|
| 3,112 | 0 | 12.9 ms | **41.7 ms** (target 50) | 77.8 ms |

[Benchmark results](docs/benchmark-results.md) gives the conditions, the runs that missed the target and the limits of this test.

## More screenshots

| Routing decision | Spending |
|---|---|
| ![Routing](docs/screenshots/routing.png) | ![FinOps](docs/screenshots/finops.png) |

| Providers | Refund agent |
|---|---|
| ![Providers](docs/screenshots/providers.png) | ![Agent](docs/screenshots/agent.png) |

## AI usage log

This project was built with an AI coding assistant, Claude Code with the Claude Opus 5.6 model. Every commit names it as co-author.

| Date | What the AI did | What the project owner did |
|---|---|---|
| 24 December | Evaluated the brief and compared hosting. Wrote the gateway, control plane, worker, refund agent, dashboard, tests, containers and documentation | Provided the requirements and set the limits: no cost and no payment card |
| 25 December | Prepared the first deployment and the live checks | Created the provider and hosting accounts, entered the keys and deployed |
| 26 December | Moved the site to AWS, tested it against the brief, and fixed the semantic cache and the gateway speed | Chose to move hosts, opened the AWS account, entered the keys, asked for the full test and the speed work, and requested simpler page names |

- AI-written code was checked by automated tests, by acceptance tests on the live site and by load tests. Failures are recorded in [PROJECT_STATUS.md](PROJECT_STATUS.md) and [benchmark results](docs/benchmark-results.md).
- API keys were typed by the owner directly on the servers and were never given to the AI.
- The running product uses Gemini and Groq models, and a local MiniLM model for embeddings.

## Limits and next steps

- Free provider quotas are small, about 100 requests a day for each Groq model. The gateway handles 50 streams at once, but the free providers will not.
- The live server has 2 shared cores. It meets the 50 ms target with 5 streams at once and misses it with 50 (p95 799 ms with the load generator on the same cores, no errors). See [benchmarks](docs/benchmark-results.md#the-live-server-on-aws).
- The Compose deployment runs on one machine. If that machine stops, the service stops.
- PII detection covers four identifier types in English, Hindi and Hinglish. It does not find names or postal addresses.
- The cache's word check misses some true paraphrases. A miss costs a little money, while a wrong answer costs trust.
- Next steps: a managed database with a replica, several gateway machines behind a load balancer, single sign-on and more providers.

## Documentation

[Architecture](ARCHITECTURE.md) · [API reference](docs/api-reference.md) · [Deployment](docs/deployment.md) · [Security](docs/security.md) · [Failure scenarios](docs/failure-scenarios.md) · [Benchmarks](docs/benchmark-results.md) · [Contributing](docs/contributing.md) · [Walkthrough questions](docs/walkthrough.md) · [Status](PROJECT_STATUS.md)
