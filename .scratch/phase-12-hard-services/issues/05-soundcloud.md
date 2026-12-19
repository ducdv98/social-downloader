# 05: SoundCloud

**Mode:** [pattern] known pattern: short context, Claude writes code and tests, the owner reviews (ADR 0036)

**What to build:** A SoundCloud track link returns audio, using the client id fetched from the site and cached.

**Blocked by:** 02

**Status:** done (2026-12-19)

- [x] Config, patterns, client-id discovery with caching, and the extractor (progressive or HLS, choosing the best)
- [x] Short links and private (secret-token) tracks
- [x] Tests with recorded responses, including a stale client id that is refreshed once
- [x] Tests are green, ruff and mypy are clean
- [x] The roadmap item is ticked, a PROGRESS entry is added, and an ADR is written if a real decision or a deviation from cobalt was made
