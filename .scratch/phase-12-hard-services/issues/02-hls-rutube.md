# 02: HLS playlists and Rutube

**Mode:** [new concept] full mentoring format, the owner writes the code (ADR 0036)

**What to build:** A Rutube link returns a working tunnel. HLS (a playlist of small video segments) is read through the internal tunnel: the playlist is rewritten so every segment and key request goes through our server with the right headers.

**Blocked by:** 01

**Status:** done (2026-12-19)

- [x] HLS result flag (`isHLS`) flows from extractor to decider to ffmpeg arguments, including cobalt's audio fix for HLS inputs and the extra protocols encrypted segments need
- [x] Playlist rewriting in the internal tunnel (relative and absolute segment URLs, nested playlists)
- [x] Rutube config, patterns and extractor, with quality selection
- [x] respx and local-CDN tests cover the rewriter, an encrypted-segment case and the Rutube answer
- [x] Tests are green, ruff and mypy are clean
- [x] The roadmap item is ticked, a PROGRESS entry is added, and an ADR is written if a real decision or a deviation from cobalt was made
