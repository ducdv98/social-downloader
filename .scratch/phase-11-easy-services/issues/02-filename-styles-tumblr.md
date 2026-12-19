# 02: Filename styles, proven by Tumblr

**Mode:** [mentor] new concept: full big picture and exact spec, the owner writes the code (ADR 0036)

**What to build:** A request with filenameStyle classic, basic, pretty or nerdy gets a differently named file back, for video and for audio-only. This needs a pure filename builder with Windows-illegal character sanitising, extractors able to hand over filename attributes (service, id, title, author, resolution, extension) instead of a finished filename, and the plan using the builder (ADR 0009 Half B). Tumblr is the first service to use it.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] `filenameStyle` and `filenameAttributes` in the request change the name in the response, defaulting to classic
- [ ] The builder is pure and has a parametrized test matrix: four styles x audio-only x muted x missing optional attributes
- [ ] Illegal characters and control characters in titles and authors are replaced the way cobalt does
- [ ] Services that already return a plain filename keep working unchanged
- [ ] Tumblr posts return video or audio-only with styled filenames (respx test)
- [ ] Tests are green, ruff and mypy are clean
- [ ] The roadmap item is ticked, a PROGRESS entry is added, and an ADR is written if a real decision or a deviation from cobalt was made
