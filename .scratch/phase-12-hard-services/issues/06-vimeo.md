# 06: Vimeo

**Mode:** [pattern] known pattern: short context, Claude writes code and tests, the owner reviews (ADR 0036)

**What to build:** A Vimeo link returns video with its separate audio, and subtitles when present.

**Blocked by:** 02

**Status:** done (2026-12-19)

- [x] Config, patterns and extractor (player config, HLS or progressive, separate audio merge)
- [x] Subtitle handling
- [x] Tests with recorded responses for public, unlisted-with-hash and missing videos
- [x] Tests are green, ruff and mypy are clean
- [x] The roadmap item is ticked, a PROGRESS entry is added, and an ADR is written if a real decision or a deviation from cobalt was made
