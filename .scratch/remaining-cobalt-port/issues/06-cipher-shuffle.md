# 06: TLS cipher shuffling

Status: done (2026-12-19)

**Mode:** [new concept] full mentoring format, the owner writes the code (ADR 0036)

**Parent:** `../spec.md`

**What to build:** cobalt reshuffles the top 8 TLS ciphers every 30 minutes (`misc/randomize-ciphers.js`) so its outgoing client has no fixed fingerprint. Decide whether Python's `ssl.SSLContext.set_ciphers` on the shared httpx client can do the same, and do it if it can.

**Blocked by:** None

## Acceptance criteria

- [x] [ADR 0047](../../../docs/adr/0047-keep-default-tls-cipher-order.md) records the decision to skip cipher shuffling.
- [x] If done: the shared client is built with a shuffled list, reshuffled every 30 minutes without breaking open connections. This criterion does not apply to the decision to skip.
- [x] If done: the shuffle never produces the original order twice in a row (like cobalt's `do ... while`). This criterion does not apply to the decision to skip.
- [x] Ruff lint, Ruff formatting, and strict mypy passed. The ticket changed only documentation, so there were no affected pytest files to run.
