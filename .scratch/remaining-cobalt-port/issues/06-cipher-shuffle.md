# 06: TLS cipher shuffling

Status: ready-for-agent

**Mode:** [new concept] full mentoring format, the owner writes the code (ADR 0036)

**Parent:** `../spec.md`

**What to build:** cobalt reshuffles the top 8 TLS ciphers every 30 minutes (`misc/randomize-ciphers.js`) so its outgoing client has no fixed fingerprint. Decide whether Python's `ssl.SSLContext.set_ciphers` on the shared httpx client can do the same, and do it if it can.

**Blocked by:** None

## Acceptance criteria

- [ ] An ADR with the decision (do it or skip it, and why)
- [ ] If done: the shared client is built with a shuffled list, reshuffled every 30 minutes without breaking open connections
- [ ] If done: the shuffle never produces the original order twice in a row (like cobalt's `do ... while`)
- [ ] Tests, ruff and mypy are green
