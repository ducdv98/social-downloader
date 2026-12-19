# 03: Newgrounds

**Mode:** [pattern] known pattern: short context, Claude writes code and tests, the owner reviews (ADR 0036)

**What to build:** Newgrounds movie and audio links return a video or an audio-only response with styled filenames. It is the second user of the builder, so it checks the design is not Tumblr-shaped.

**Blocked by:** 02

**Status:** ready-for-agent

- [ ] Service config and patterns for movies and audio
- [ ] Extractor returns filename attributes, and audio-only works through the same path as Tumblr
- [ ] respx tests cover video, audio-only and a missing page
- [ ] If the builder needed changes to fit, the change is noted in the ADR for ticket 02
- [ ] Tests are green, ruff and mypy are clean
- [ ] The roadmap item is ticked, a PROGRESS entry is added, and an ADR is written if a real decision or a deviation from cobalt was made
