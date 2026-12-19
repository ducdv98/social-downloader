# 05: IPv6 freebind

Status: ready-for-agent

**Mode:** [new concept] full mentoring format, the owner writes the code (ADR 0036)

**Parent:** `../spec.md`

**What to build:** Setting for an IPv6 prefix; each `POST /` picks a random address in it, stores it in the tunnel record (ADR 0012 left `requestIP` out), and the outbound requests of that download bind it as their source address (cobalt `FREEBIND_CIDR`, `processing/match.js`, `stream/manage.js`). Needs Linux `IP_FREEBIND` and a local-address option in httpx. Research first; if it cannot be done safely, the ADR records the decision to skip it and the ticket ends there.

**Blocked by:** None

## Acceptance criteria

- [ ] Setting it together with an outbound proxy is refused at startup, like cobalt (`env.js:174`)
- [ ] A short research note and an ADR with the decision (do it or skip it, and why)
- [ ] If done: setting off by default; never applied to `127.0.0.1` internal-tunnel calls
- [ ] If done: a test shows two requests use two different source addresses (a fake transport is enough)
- [ ] Tests, ruff and mypy are green
