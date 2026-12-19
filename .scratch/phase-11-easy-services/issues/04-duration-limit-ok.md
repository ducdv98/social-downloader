# 04: Duration limit, proven by OK

**Mode:** [mentor] new concept: full big picture and exact spec, the owner writes the code (ADR 0036)

**What to build:** A video longer than the configured limit is refused with content.too_long, and the error says the limit in minutes. The limit comes from the DURATION_LIMIT setting (default 10800 seconds, open question 47). A shared helper keeps unit handling in one place, since some services report seconds and others milliseconds. OK (ok.ru) is the first user, and it also returns content.video.live for a live stream and link.unsupported for a non-uploaded provider.

**Blocked by:** 02

**Status:** ready-for-agent

- [ ] `DURATION_LIMIT` is read from the environment with cobalt's default, and invalid values fall back to it
- [ ] The error context carries the limit in minutes, rounded to two decimals as cobalt does
- [ ] A shared check works for seconds and milliseconds sources, with tests at the boundary
- [ ] OK returns a redirect for a normal video with the requested quality (or the last one), a live stream and an over-limit video each return their error
- [ ] Open question 47 is closed
- [ ] Tests are green, ruff and mypy are clean
- [ ] The roadmap item is ticked, a PROGRESS entry is added, and an ADR is written if a real decision or a deviation from cobalt was made
