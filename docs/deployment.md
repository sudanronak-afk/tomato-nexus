# Deployment runbook

| | Free, no payment card | One server |
|---|---|---|
| Where | [Render](https://render.com) web service and [Neon](https://neon.com) database | Any Linux machine with Docker |
| Always on | No. Sleeps after 15 idle minutes unless `KEEP_AWAKE_UNTIL` is set | Yes |
| 50 streams under 50 ms overhead | No | Yes with 4 cores. No with 2 |
| Files | `render.yaml`, `deploy/free/` | `compose.yaml`, `deploy/` |

## Free, without a payment card

1. Sign up at [Neon](https://console.neon.tech/signup). Create a project in the Singapore region with PostgreSQL 16 or newer. Set the largest compute size to 0.25 CU, so the monthly allowance lasts longer.
2. Choose **Connect** and copy the connection string.
3. Sign up at [Render](https://dashboard.render.com/register) with GitHub.
4. Open `https://render.com/deploy?repo=<repository address>`. Fill in `DATABASE_URL`, `GEMINI_API_KEY` and `GROQ_API_KEY`. Render generates every other secret.
5. When the deploy is finished, run `python3 scripts/smoke.py https://<name>.onrender.com`, or start the **Live site check** workflow with that address. The workflow also uses about 15 real provider requests.

The administrator password is under **Environment** in Render, as `ADMIN_PASSWORD`. Each push to `main` deploys again. A release that does not become healthy never replaces the running one.

All services run in one process here (`nexus/allinone.py`) with a private Redis. They still call each other over HTTP, so the agent goes through the gateway.

| Limit | Effect |
|---|---|
| Render: sleeps after 15 minutes without visitors | With `KEEP_AWAKE_UNTIL` set, the site visits its own `/health` every 10 minutes, which prevents this until that date. Otherwise the next visitor waits about a minute. Once, after a day asleep, Render answered 502 for about 3 minutes first |
| Render: 750 running hours a month for the whole workspace | Shared with any other free service there. All of them stop when it is used up. The nightly pause in `KEEP_AWAKE_PAUSE_UTC` leaves about 120 hours a month for the others |
| Render: 512 MB of memory and a small share of a CPU | Memory peaks near 175 MB. Speed is the limit: see [benchmarks](benchmark-results.md) |
| Neon: 100 compute hours a month, or 400 hours at 0.25 CU | The database sleeps after 5 idle minutes. Background jobs stop about 5 minutes after the last request so that it can. If the allowance runs out, the platform answers 503 until the next month |
| Neon: 1 GB of storage | Far more than 45 days of demo traffic |
| Redis is inside the container | Rate limits and circuit states start again after a restart. Queued traces are stored before a normal stop, but a crash can lose the last few |
| No nightly backup | Neon can restore the last 6 hours. For a copy, run `pg_dump "<connection string>" -Fc -f nexus.dump` |

`KEEP_AWAKE_UNTIL` and `KEEP_AWAKE_PAUSE_UTC` in `deploy/free/Dockerfile` control the visits. Render [describes](https://render.com/articles/do-render-apps-sleep-or-have-cold-starts) this effect of regular traffic and its cost in hours. Keeping it awake is switched off now, because the live site runs on AWS.

## One server

Everything runs on one Linux machine with Docker Compose. Use at least 2 cores and 4 GB of memory, and 4 cores to repeat the benchmark.

### On AWS, as the live site runs

The live site is one EC2 t3.small in Sydney on the AWS free plan, where usage is taken from the free credit and nothing is charged.

1. Launch an instance with Ubuntu 26.04 (x86), type t3.small and a 25 GB gp3 disk. Allow HTTP and HTTPS from anywhere. Allow SSH only from the EC2 Instance Connect range of the region.
2. Under **Advanced details**, **User data**, enter:

   ```bash
   #!/bin/bash
   curl -fsSL https://raw.githubusercontent.com/sudanronak-afk/tomato-nexus/main/deploy/server-init.sh -o /root/server-init.sh
   bash /root/server-init.sh > /var/log/nexus-init.log 2>&1
   ```

3. Attach an Elastic IP address straight after the launch, so that the address survives a stop.
4. After about 5 minutes `/var/log/nexus-init.log` shows the address, `https://<ip-with-dashes>.sslip.io`. [sslip.io](https://sslip.io) is a free name service that turns such a name into the IP address.
5. Open EC2 Instance Connect and run `sudo nexus-keys`. It asks for the Gemini and Groq keys without showing them and restarts the services.

To update: `cd /opt/tomato-nexus && sudo git pull && sudo docker compose build && sudo docker compose up -d`. The administrator password: `sudo grep ADMIN_ /opt/tomato-nexus/.env`. To measure speed without touching the live data: `sudo ./scripts/bench-server.sh 50 40 2`.

### First installation on another machine

1. Create an Ubuntu 24.04 machine. Open ports 80 and 443 to everyone, and port 22 for SSH.
2. Point a host name at its address. A free one from [DuckDNS](https://www.duckdns.org) works.
3. Install Docker: `curl -fsSL https://get.docker.com | sudo sh && sudo usermod -aG docker $USER`, then sign in again.
4. Add these to the GitHub repository under Settings, Secrets and variables, Actions.

   | Name | Kind | Value |
   |---|---|---|
   | `GEMINI_API_KEY`, `GROQ_API_KEY` | Secret | Provider keys |
   | `VM_HOST`, `VM_USER` | Secret | Server address and user name |
   | `VM_SSH_KEY` | Secret | Private key made only for deployment |
   | `VM_KNOWN_HOSTS` | Secret | Output of `ssh-keyscan <server>` |
   | `SITE_ADDRESS` | Variable | Host name without `https://` |

5. Run the **Live provider check** workflow, then **Deploy**.

Deploy builds the images, copies them to the server, backs up the database, runs migrations, waits until all services are healthy and tests the public address. Without GitHub, clone the repository on the server and run `SITE_ADDRESS=... GEMINI_API_KEY=... GROQ_API_KEY=... ./deploy/setup.sh && docker compose up -d --build`.

The administrator password is generated on the server: `grep ADMIN_ ~/tomato-nexus/.env`.

### What runs without you

| Task | How |
|---|---|
| Restart after a crash or reboot | `restart: unless-stopped` on every service |
| Restart of a hung service | Health checks and `autoheal` |
| HTTPS certificates | Caddy obtains and renews them |
| Database backup | Every night at 02:30 India time, kept for 7 days in `backups/` |
| Trace clean-up | Worker removes traces older than 45 days |
| Log size | At most 30 MB for each service |
| Outage alert | The **Uptime** workflow checks every 30 minutes. GitHub emails the owner when it fails |

### Common tasks

```bash
docker compose ps                                        # status
docker compose logs -f gateway                           # logs
docker compose exec backup bash /backup.sh now           # backup now
docker compose exec gateway python -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8000/metrics').read().decode())"
```

**Return to an older version.** Run Deploy from the older commit, or on the server set `IMAGE_TAG` in `.env` to an earlier image and run `docker compose up -d --no-build`.

**Restore a backup.** This replaces the current database.

```bash
docker compose stop gateway control agent worker
docker compose exec backup sh -c 'pg_restore -h postgres -U nexus -d nexus --clean --if-exists /backups/<file>.dump'
docker compose up -d
```

**Change a provider key.** Update the GitHub secret and run Deploy.

**Change the administrator password.** Edit `ADMIN_PASSWORD` in `.env` and run `docker compose up -d`.

Backups live on the same machine. Copy them elsewhere regularly, for example `scp -r server:tomato-nexus/backups .`. Keep a copy of `.env` in a password manager, because without `KEY_PEPPER` every team key stops working.
