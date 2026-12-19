# 0042: YouTube stream URLs come from yt-dlp, selection stays ours

- **Status:** Accepted
- **Date:** 2026-12-19
- **Research:** [docs/research/youtube-stream-sources.md](../research/youtube-stream-sources.md)
- **Amended by:** [0050](0050-youtube-visionos-client.md) (client choice: yt-dlp is limited to `visionos`)

## Context
cobalt uses `youtubei.js` plus a V8 isolate to run YouTube's player code. No Python
library does the same job at the same quality. The signature and `n` challenges, PO
tokens and client changes are a moving target: whoever owns that code owns a weekly
chore. Our scale is one learner's server.

## Options considered
1. **yt-dlp as a library.** Public domain, updated almost daily, solves the
   challenges with `yt-dlp-ejs` and an external JS runtime. Blocking, so used from a
   thread. Gives a normalised `formats` list.
2. **pytubefix.** MIT, smaller team, bundles Node, slower to follow YouTube.
3. **Port of cobalt's `youtubei.js` use.** Full control, but means writing and
   maintaining an Innertube client and a JS sandbox ourselves.

## Decision
Option 1, behind a small seam:

- `domain/youtube.py` (pure): `YtFormat`, `normalize_formats` (from yt-dlp's dicts),
  `choose` (cobalt's selection: codec families and fallbacks, quality classes, original
  vs dubbed audio) and `error_for_message` (yt-dlp's error text to our codes).
- `extractors/youtube.py`: `YoutubeExtractor(client, cookies, fetch=...)`. `fetch` is
  the only function that imports `yt_dlp`; it runs in `asyncio.to_thread` with a 60 s
  timeout and at most four extractions at once. Tests pass a fake `fetch`.
- Cookies: the `youtube` entry of the cookie file is put into the `YoutubeDL` cookie jar.
- JS runtime: `deno` when found, else `node`; neither means yt-dlp's own warning and
  possibly fewer formats.
- Streams are served through the chunked internal tunnel (`youtube` is in
  `CHUNKED_SERVICES`); the CDN headers are `SERVICE_HEADERS["youtube"]` (cobalt's).
- [ADR 0048](0048-refresh-youtube-tunnel-urls.md) adds mid-stream URL refreshes
  using the format IDs selected by the original extraction.
- Subtitles: manual (not automatic) WebVTT tracks of the requested language.
- Errors: yt-dlp's message is mapped to `youtube.login`, `content.video.age`,
  `content.video.private`, `content.video.region`, `content.video.unavailable`,
  `content.video.live`, `fetch.rate`, `youtube.drm`, `youtube.no_matching_format`; the
  rest is `fetch.fail`.

## Rules out
- The deprecated `youtubeHLS` option (cobalt is removing it) and the session-server
  PO-token flow: yt-dlp does its own client and token handling.
- `music.youtube.com` forcing audio-only: the extractor only sees the video id.

## Consequences
- A new heavy dependency (`yt-dlp[default]`) and a JS runtime on the server for full
  format lists.
- From a datacenter IP YouTube answers "confirm you're not a bot": cookies are needed.
  The tests and the live suite treat that answer (`youtube.login`) as a pass for the
  code path, not as a broken service.
- Upkeep is `uv lock --upgrade-package yt-dlp`.
