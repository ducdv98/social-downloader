# 06: Bilibili with separate video and audio tracks

**Mode:** [mentor] new concept: full big picture and exact spec, the owner writes the code (ADR 0036)

**What to build:** A bilibili.com video link, a b23.tv short link or a multi-part video (?p=) returns one merged file. The extractor finds the best video and the best audio track by bandwidth and hands over both URLs, and the existing merge path combines them. Durations are in milliseconds.

**Blocked by:** 02, 04

**Status:** ready-for-agent

- [ ] Config, aliases, short-link resolution and part selection
- [ ] Parsing of the embedded play info JSON, choosing the highest bandwidth video and audio
- [ ] The extractor result can carry two sources, and the decider turns it into a merge plan
- [ ] Over-limit returns content.too_long; a page without play info returns `fetch.empty`
- [ ] A test with real ffmpeg on tiny sample files proves the merge end to end
- [ ] Tests are green, ruff and mypy are clean
- [ ] The roadmap item is ticked, a PROGRESS entry is added, and an ADR is written if a real decision or a deviation from cobalt was made
