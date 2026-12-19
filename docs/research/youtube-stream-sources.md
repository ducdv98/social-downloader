# YouTube: where do the stream URLs come from?

Question: which library gives our extractor the stream URLs of a YouTube video (video
and audio apart, plus subtitles and other audio languages), in a way that fits an async
`httpx` server and the chunked internal tunnel (ADR 0040)? Findings checked on
2026-12-19 (PyPI metadata, the cobalt source, and a real `yt-dlp` run from this
machine).

## What cobalt does (`api/src/processing/services/youtube.js`, 642 lines)

- Uses `youtubei.js` 17.0.1 (an Innertube client, MIT) with the `IOS` client by default
  (`WEB_EMBEDDED` when a session server gives a PO token and the quality is above 1080p
  for non-h264/vp9).
- `IOS`, `ANDROID`, `YTSTUDIO_ANDROID` and `YTMUSIC_ANDROID` return URLs with no
  cipher. Other clients need `decipher`, which runs YouTube's player JavaScript. cobalt
  runs it in `isolated-vm` (a V8 isolate, 5 s timeout) via `Platform.shim.eval`.
- It reads `info.streaming_data.adaptive_formats` (separate video and audio files),
  sorts by bitrate, keeps the codec family the user asked for (h264 = avc1 + mp4a, vp9 =
  vp9 + opus, av1 = av01 + opus), picks the video whose height class equals the quality
  (or the best), the best audio (the original track unless `youtubeDubLang` matches a
  dub), and returns `type: "merge"` with two URLs. Audio-only forces vp9 so the audio is
  opus. HLS (`youtubeHLS`) is deprecated.
- Error mapping: `playability_status` (`LOGIN_REQUIRED` + "bot" is `youtube.login`, age,
  private, region), `is_live`, `duration`, DRM, "Video Not Available" stubs.
- Subtitles come from the `IOS` client caption tracks (`fmt=vtt`), or from the HLS
  manifest when the caption URL is locked (`exp=xpe`).
- Cookies (`COOKIE_PATH`, service `youtube`), a PO token from a session server, and a
  "transplant" that re-runs the extractor when a URL expires are optional extras.

## The options for Python

| | yt-dlp (library) | pytubefix | port of `youtubei.js` use |
|---|---|---|---|
| Licence | Unlicense (public domain) | MIT | MIT (`youtubei.js`), our code ours |
| How it gets URLs | Many extractors and clients (web, ios, tv, android_vr, ...), picks what works; returns an `info` dict with `formats` | Innertube clients (WEB, ANDROID, ...), `streams` objects | We would write an Innertube client in Python |
| Signature / `n` challenge | `yt-dlp-ejs` (JavaScript solver) run by an external runtime: **deno by default, node and others on request**; without one "some formats may be missing" (seen in a real run) | Bundles `nodejs-wheel-binaries` and calls Node | We would need a JS engine anyway (a Node subprocess, or `quickjs` bindings) and keep up with player changes ourselves |
| PO tokens, clients | Handles most of it and ships a fix within days of a YouTube change (last release 2026-12-13, daily cadence) | Smaller team; token generation through Node | Entirely ours |
| Session / cookies | `cookiefile` or a cookie jar set on the `YoutubeDL` object | cookies and `use_po_token` | ours |
| Async | Blocking: run `extract_info(download=False)` in a thread | `aiohttp` based, but the API is synchronous in practice | ours |
| Weight | Pure Python, `default` extra adds `requests`, `urllib3`, `pycryptodomex`, `websockets`, `yt-dlp-ejs`, `brotli`, `certifi`, `mutagen` | `aiohttp` and a bundled Node (about 40 MB wheels) | None, but weeks of work |
| Stability of the API | `extract_info` and the `formats` list keys are what every tool uses and change rarely; the options dict is documented in `YoutubeDL.py` | Public API changes between minor versions | Ours |

## What the real run showed (this machine, a datacenter IP)

`yt-dlp 2026.12.12`, `extract_info("https://www.youtube.com/watch?v=jNQXAC9IVRw",
download=False)`:

- Warning: no JavaScript runtime found (only deno is enabled by default); YouTube
  extraction without one is "deprecated" and formats may be missing.
- Error: "Sign in to confirm you're not a bot". The same IP-reputation block cobalt
  reports as `youtube.login`. It needs cookies from a logged-in browser, which the
  `COOKIE_PATH` file already carries for the service `youtube`.

So a live check from this machine cannot show a working video. The tests must not
depend on YouTube.

## Fit with our design

- **httpx and async:** none of the three options is an `httpx` client. We only need the
  *URLs*, so a blocking library in `asyncio.to_thread` is fine; the bytes still flow
  through our own `httpx` in the internal tunnel.
- **Chunked internal tunnel:** googlevideo throttles one long download but accepts `Range`
  pieces. yt-dlp itself reads in 10 MB pieces (`http_chunk_size`). Our tunnel reads in
  8 MB pieces for `youtube` (ADR 0040), so the URLs are used as they are.
- **Headers:** cobalt sends `accept`, `origin`, `referer`, `DNT` for the YouTube CDN. We
  keep that table (`SERVICE_HEADERS["youtube"]`).

## Recommendation

Use **yt-dlp as a library**, one `YoutubeDL` per extraction in a worker thread, reading
only the `formats`, `subtitles` and metadata of the `info` dict, and apply cobalt's format
selection ourselves in a pure function. See ADR 0042.
