# 08: Snapchat spotlights and stories

**Mode:** [pattern] known pattern: short context, Claude writes code and tests, the owner reviews (ADR 0036)

**What to build:** A Snapchat Spotlight link returns a video, and a story link returns a picker with one item per snap. It reuses the picker from Phase 4.

**Blocked by:** 02, 04

**Status:** ready-for-agent

- [ ] Config and patterns for spotlight and story links
- [ ] A single video answers with a redirect; several snaps answer with a picker (photo or video items)
- [ ] Duration limit applied to videos
- [ ] respx tests cover spotlight, story picker and errors
- [ ] Tests are green, ruff and mypy are clean
- [ ] The roadmap item is ticked, a PROGRESS entry is added, and an ADR is written if a real decision or a deviation from cobalt was made
