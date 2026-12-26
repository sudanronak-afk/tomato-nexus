# Failure scenarios

"Tested" means the automated suite covers it. "Rehearsed" means we did it by hand on the Compose stack or a local copy.

| Failure | What happens | Evidence |
|---|---|---|
| Provider returns 429 | The model cools down for the time the provider asks. Another model answers | Tested |
| Provider returns 5xx or times out | One retry with a growing, random delay, then the next model | Tested |
| Provider keeps failing | Its circuit opens for 30 seconds, then one probe checks recovery | Tested |
| Provider key is wrong | Another provider answers. The caller is not blamed | Tested |
| Provider dies in the middle of a stream | The stream ends with a `stream_interrupted` error. Tokens already produced are charged | Tested |
| Every provider fails | 503 with a clear code. The reserved money is released | Tested |
| Provider returns invalid JSON | One repair attempt, then 422 | Tested |
| Many requests hit a nearly empty budget | Only what the budget covers goes through | Tested |
| Redis stops | Requests continue. Rate limits become local to each process, so the total can exceed the limit. Traces are dropped and counted | Tested |
| PostgreSQL stops | 503 `ledger_unavailable`. Service returns by itself when the database does | Rehearsed |
| Worker stops | Traces wait in Redis, up to about 100,000 events | Worker crash rehearsed |
| Bad trace event | Moved to `dead_letters`. Later events continue | Tested |
| Gateway process is killed | Docker restarted it, and it was healthy again within 12 seconds. Open streams are cut. Reserved money is released after three minutes | Restart rehearsed |
| New release is unhealthy | `deploy/release.sh` returns to the previous version. Database changes are not undone, so migrations must stay compatible with the previous version | Rehearsed with a gateway that could not start |
| Free host puts the service to sleep | Queued traces are stored first. The next visitor waits while it starts. Regular visits to `/health` keep it awake outside the nightly pause | Tested |
| Free database drops idle connections | Each connection is checked before use, so requests succeed | Rehearsed |
| Machine is lost | Start a new one and restore the latest backup copy. See [deployment](deployment.md) | Database restore rehearsed |
