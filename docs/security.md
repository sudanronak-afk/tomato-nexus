# Security

## Personal data

The gateway replaces Indian phone numbers, emails, Aadhaar numbers and PANs with placeholders such as `[PHONE_1]`. This happens before the cache, routing, provider call and trace, in messages, tool arguments and tool results.

- It understands Hindi digits, numbers spelled out in Hindi, English or Hinglish, and forms such as "name at example dot com".
- A 12-digit number formatted like an Aadhaar is redacted even if its checksum fails. A false alarm is safer than a leak.
- The map back to real values stays in memory for one request. It is never stored, so there is nothing to encrypt or steal later.
- The reply keeps its placeholders unless the caller asks for restoration.
- Traces record how many identifiers were found and their types, never the values or any message text.

Not covered: names, postal addresses, other identity documents and text inside images.

Requests with personal data are never cached. An answer to a request without any may be cached even if it mentions an email or phone number, because that is a public contact such as a help desk. Answers with an Aadhaar number or PAN are never cached.

## Keys and access

- Team keys are random, shown once, and stored only as an HMAC-SHA256 hash with a secret pepper. They can be revoked.
- Every query for team data filters by the team that owns the key. Cache entries and prompts are also limited by team.
- Provider keys come from the environment. They are sent in request headers, never in URLs, and appear in no response, log or trace. In the Compose deployment, the agent and worker containers do not receive them. In the free single-container deployment they share a process, so there the separation is only in the code.
- Administrator sessions use an httpOnly, SameSite=strict cookie. Repeated failed sign-ins are throttled. Changes are written to an audit log.
- In production, services refuse to start with development secrets.

## Refund agent

The customer identity is fixed by the server and cannot be changed by the model. Tools check the rules themselves. A refund needs a one-time token that goes to the browser and never to the model. Another customer's order gives the same answer as an order that does not exist. The code that recalculates the amount runs again at confirmation.

Prompt injection can change what the model says. It cannot change who the customer is, what a tool allows or whether a refund starts.

## Network and containers

Only Caddy publishes ports. Backend containers run as an unprivileged user with a read-only file system and no Linux capabilities. Caddy adds HTTPS, a content security policy and other protective headers, and overwrites the client address header so callers cannot fake it.

`autoheal` can control Docker through its socket, which is powerful. It has no network access. Remove that service if you prefer to restart hung containers by hand.

## Evaluator hooks

`POST /api/eval/team` creates teams without a sign-in, as the evaluation contract requires. It is limited to 60 teams an hour from one address, and new teams have a budget of ₹100. **Set `TOMATO_EVAL_HOOKS_ENABLED=false` after the evaluation.** Provider keys with no billing attached make a surprise bill impossible.

## Reporting a problem

Use GitHub's private vulnerability reporting on this repository. Please do not open a public issue.
