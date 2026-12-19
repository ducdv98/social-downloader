# 01: Parity table against cobalt

Status: done (2026-12-19)

**Mode:** [known pattern] Claude writes it, the owner reviews (ADR 0036)

**Parent:** `../spec.md`

**What to build:** A table in `docs/cobalt-notes.md` (or a new doc linked from it) with one row per cobalt behaviour: request schema, URL pipeline, 21 services, action decider, tunnels, internal tunnel, ops, anti-blocking. Each row says `match`, `deviates on purpose (ADR n)` or `missing (ticket n)`. Built by reading `~/projects/cobalt/api/src`, not from memory.

**Blocked by:** None

## Acceptance criteria

- [x] Every cobalt service in `service-config.js` has a row (21 ported, none missing)
- [x] Every row for a gap names the ticket in this folder that closes it
- [x] Every deviation row cites its ADR
- [x] `docs/cobalt-notes.md` links to the table
- [x] The ROADMAP gets a new "Phase 13: parity" section listing tickets 02 to 08
