# Deployment runbook

Everything runs on one Linux machine with Docker Compose. Use at least 2 cores and 4 GB of memory, and 4 cores to repeat the benchmark.

## First installation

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

## What runs without you

| Task | How |
|---|---|
| Restart after a crash or reboot | `restart: unless-stopped` on every service |
| Restart of a hung service | Health checks and `autoheal` |
| HTTPS certificates | Caddy obtains and renews them |
| Database backup | Every night at 02:30 India time, kept for 7 days in `backups/` |
| Trace clean-up | Worker removes traces older than 45 days |
| Log size | At most 30 MB for each service |
| Outage alert | The **Uptime** workflow checks every 30 minutes. GitHub emails the owner when it fails |

## Common tasks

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
