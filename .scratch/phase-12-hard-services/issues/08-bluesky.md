# 08: Bluesky

**Mode:** [pattern] known pattern: short context, Claude writes code and tests, the owner reviews (ADR 0036)

**What to build:** A Bluesky post link returns its video, or a picker for a post with several images.

**Blocked by:** 02

**Status:** done (2026-12-19)

- [x] Config, patterns, handle-to-DID resolution and the post fetch
- [x] Video via HLS; images as a picker; no media returns the right error
- [x] Tests with recorded responses for each post type
- [x] Tests are green, ruff and mypy are clean
- [x] The roadmap item is ticked, a PROGRESS entry is added, and an ADR is written if a real decision or a deviation from cobalt was made
