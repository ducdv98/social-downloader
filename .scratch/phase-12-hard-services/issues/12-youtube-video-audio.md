# 12: YouTube: video and audio merge

**Mode:** [new concept] full mentoring format, the owner writes the code (ADR 0036)

**What to build:** A YouTube watch link returns merged video and audio, or audio only, using the approach chosen in ticket 11, with chunked reads.

**Blocked by:** 11, 04

**Status:** done (2026-12-19)

- [x] Config, patterns and extractor following the ADR
- [x] Quality, codec and container selection through the decider; audio-only and mute modes
- [x] Chunked internal tunnel used for the streams
- [x] Errors for private, age-restricted, region-blocked and live videos match cobalt's codes
- [x] Tests with recorded responses for each outcome
- [x] Tests are green, ruff and mypy are clean
- [x] The roadmap item is ticked, a PROGRESS entry is added, and an ADR is written if a real decision or a deviation from cobalt was made
