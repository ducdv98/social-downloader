# 05: IPv6 freebind

Status: done (2026-12-19)

**Mode:** [new concept] full mentoring format, the owner writes the code (ADR 0036)

**Parent:** `../spec.md`

**What to build:** Setting for an IPv6 prefix; each `POST /` picks a random address in it, stores it in the tunnel record (ADR 0012 left `requestIP` out), and the outbound requests of that download bind it as their source address (cobalt `FREEBIND_CIDR`, `processing/match.js`, `stream/manage.js`). Needs Linux `IP_FREEBIND` and a local-address option in httpx. Research first; if it cannot be done safely, the ADR records the decision to skip it and the ticket ends there.

**Blocked by:** None

## Acceptance criteria

- [x] Setting it together with an outbound proxy is refused at startup, like cobalt (`env.js:174`)
- [x] A short research note and an ADR with the decision (do it or skip it, and why)
- [x] If done: setting off by default; never applied to `127.0.0.1` internal-tunnel calls (inapplicable because binding was skipped)
- [x] If done: a test shows two requests use two different source addresses (inapplicable because binding was skipped)
- [x] Tests, ruff and mypy are green

## Research note

Cobalt picks an address in `processing/match.js:45–46`, stores it as `requestIP`
in `stream/manage.js:34`, and recreates its connection manager for remote media
in `stream/manage.js:142–145`. The pinned async HTTP stack binds and connects
before applying socket options. Linux freebind needs the option before binding,
and yt-dlp has a separate socket path for YouTube. The decision to skip source
rotation and reject a copied `FREEBIND_CIDR` setting is recorded in
[ADR 0049](../../../docs/adr/0049-skip-ipv6-freebind.md).
