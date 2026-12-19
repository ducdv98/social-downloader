# 01: Internal tunnel for ffmpeg inputs

**Mode:** [new concept] full mentoring format, the owner writes the code (ADR 0036)

**What to build:** Merge and remux plans (Bilibili, Reddit) feed ffmpeg through a localhost-only route on our own server instead of ffmpeg fetching the CDN with `-headers`. Python sets the upstream headers, so cookies no longer appear in ffmpeg's argument list, and a 403 from the CDN is retried.

**Blocked by:** None (can start immediately)

**Status:** done (2026-12-19)

- [x] An internal stream registry and a route that answers only requests from the local machine (anything else gets 403)
- [x] The route fetches the real file with the service's upstream headers and streams it to ffmpeg, supporting `Range` so MP4 files with the index at the end still work
- [x] A 403 from the CDN is retried before the stream fails
- [x] The internal entry is removed when the outer tunnel ends or the client disconnects
- [x] ffmpeg argument building no longer emits `-headers`; ADR 0014 is marked superseded
- [x] Tests with real ffmpeg and a local CDN cover merge and remux through the internal tunnel, a refused non-local caller, and cleanup on disconnect
- [x] Tests are green, ruff and mypy are clean
- [x] The roadmap item is ticked, a PROGRESS entry is added, and an ADR is written if a real decision or a deviation from cobalt was made
