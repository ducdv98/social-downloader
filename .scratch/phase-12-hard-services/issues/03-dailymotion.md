# 03: Dailymotion

**Mode:** [pattern] known pattern: short context, Claude writes code and tests, the owner reviews (ADR 0036)

**What to build:** A Dailymotion link returns HLS video with the requested quality, and subtitles when available.

**Blocked by:** 02

**Status:** done (2026-12-19)

- [x] Config, patterns and extractor (metadata fetch, HLS master playlist, quality pick)
- [x] Subtitle track handling
- [x] Tests with recorded responses for video, missing video and over-limit
- [x] Tests are green, ruff and mypy are clean
- [x] The roadmap item is ticked, a PROGRESS entry is added, and an ADR is written if a real decision or a deviation from cobalt was made
