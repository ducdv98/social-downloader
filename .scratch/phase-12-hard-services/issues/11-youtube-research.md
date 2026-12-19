# 11: YouTube: research and decision

**Mode:** [research] findings captured as a Markdown file, then an ADR

**What to build:** A written comparison of ways to get YouTube streams (`yt-dlp` internals, `pytubefix`, a port of cobalt's `youtubei.js` use) and an ADR recording the choice. No extractor code.

**Blocked by:** None (can start immediately)

**Status:** done (2026-12-19)

- [x] Findings from primary sources: how each option gets stream URLs, signature and `n` parameter handling, client emulation, session and token needs, upkeep cost, licence
- [x] The comparison covers fit with our async httpx design and the chunked internal tunnel
- [x] An ADR records the decision and what it rules out
- [x] The roadmap item 12.4 notes the chosen approach
