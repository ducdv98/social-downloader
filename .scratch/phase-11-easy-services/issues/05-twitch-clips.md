# 05: Twitch clips

**Mode:** [pattern] known pattern: short context, Claude writes code and tests, the owner reviews (ADR 0036)

**What to build:** A Twitch clip link returns a working response using the clip's signed token URL, the requested quality or the first one, with the broadcaster and curator in the filename attributes. Over-limit clips return content.too_long.

**Blocked by:** 02, 04

**Status:** ready-for-agent

- [ ] Config and patterns for clips.twitch.tv and twitch.tv/<channel>/clip/<slug>
- [ ] Two GraphQL calls (metadata, then access token) with the signature and token appended to the URL
- [ ] Missing qualities or broadcaster return `fetch.empty`; failed calls return `fetch.fail`
- [ ] respx tests cover success, quality choice, over-limit and failures
- [ ] Tests are green, ruff and mypy are clean
- [ ] The roadmap item is ticked, a PROGRESS entry is added, and an ADR is written if a real decision or a deviation from cobalt was made
