# 09: Instagram: single posts and reels

**Mode:** [new concept] full mentoring format, the owner writes the code (ADR 0036)

**What to build:** An Instagram post or reel link with one video or photo returns the media, trying several fallback methods in order when one fails.

**Blocked by:** None (can start immediately)

**Status:** done (2026-12-19)

- [x] Config, patterns and share-link aliases
- [x] A fallback chain: each method returns a result or a typed failure, and the next one is tried
- [x] Cookies from the cookie file (Phase 11.3) are used where cobalt uses them; a missing login gives the same error cobalt gives
- [x] Tests with recorded responses for each method succeeding, falling through, and all failing
- [x] Tests are green, ruff and mypy are clean
- [x] The roadmap item is ticked, a PROGRESS entry is added, and an ADR is written if a real decision or a deviation from cobalt was made
