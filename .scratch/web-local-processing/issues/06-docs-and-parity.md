# 06: Docs and parity

Status: done (2026-12-21)

**Parent:** `../spec.md`

**What to build:** The project's records match what now exists. The CSP amendment to the web security ADR (ADR 0035) lists the worker and WebAssembly directives and why each is no wider than needed. The parity table row for the web client's local processing changes from missing to match, with the single-threaded deviation pointing at its ADR. The roadmap gets a new phase after Phase 13, ticked item by item. `PROGRESS.md` gets the session entry: what was done, what was learned, and the open questions (for example cobalt's threaded converter, converter asset size, and whether `FORCE_LOCAL_PROCESSING` should now be advertised in the deployment docs).

**Blocked by:** 04, 05

## Acceptance criteria

- [x] The ADR 0035 amendment names each new CSP directive and the reason for it
- [x] The parity table row is updated and links the ADRs
- [x] The roadmap has the new phase with every item ticked
- [x] The `PROGRESS.md` entry has done, learned, questions and next step
- [x] No open question carried the `FORCE_LOCAL_PROCESSING` caveat, so there was nothing to drop; the parity table now lists the web client as handling it
- [x] No other doc still says the web client does not support local processing
