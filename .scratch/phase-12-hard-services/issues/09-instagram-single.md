# 09: Instagram: single posts and reels

**Mode:** [new concept] full mentoring format, the owner writes the code (ADR 0036)

**What to build:** An Instagram post or reel link with one video or photo returns the media, trying several fallback methods in order when one fails.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] Config, patterns and share-link aliases
- [ ] A fallback chain: each method returns a result or a typed failure, and the next one is tried
- [ ] Cookies from the cookie file (Phase 11.3) are used where cobalt uses them; a missing login gives the same error cobalt gives
- [ ] Tests with recorded responses for each method succeeding, falling through, and all failing
- [ ] Tests are green, ruff and mypy are clean
- [ ] The roadmap item is ticked, a PROGRESS entry is added, and an ADR is written if a real decision or a deviation from cobalt was made
