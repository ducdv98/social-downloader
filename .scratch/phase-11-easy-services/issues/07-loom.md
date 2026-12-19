# 07: Loom

**Mode:** [pattern] known pattern: short context, Claude writes code and tests, the owner reviews (ADR 0036)

**What to build:** A Loom share link returns the video with the duration limit applied.

**Blocked by:** 02, 04

**Status:** ready-for-agent

- [ ] Config and patterns for loom.com/share/<id>
- [ ] Extractor follows cobalt's flow and returns filename attributes
- [ ] Over-limit, missing and failed fetches return the right errors
- [ ] respx tests cover success and each error
- [ ] Tests are green, ruff and mypy are clean
- [ ] The roadmap item is ticked, a PROGRESS entry is added, and an ADR is written if a real decision or a deviation from cobalt was made
