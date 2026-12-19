# 0040: ffmpeg reads through an internal tunnel on 127.0.0.1

- **Status:** Accepted
- **Date:** 2026-12-19
- **Supersedes:** the `-headers` decision of [0014](0014-ffmpeg-reads-the-cdn-directly.md)

## Context
ADR 0014 let ffmpeg download from the CDN itself and promised an internal tunnel
for Phase 9. Three things now need one: cookies must not appear in ffmpeg's
argument list (`ps` shows them), Bilibili's Akamai CDN answers 403 unless the first
request carries `Range` (open question 97), and HLS (Rutube, Dailymotion, later
Vimeo, SoundCloud, Bluesky, YouTube) needs every playlist and segment request to
carry the service's headers.

cobalt solves this with a second Express app on `127.0.0.1:<random port>`
(`core/itunnel.js`), an in-memory map of internal streams
(`stream/manage.js: createInternalStream`), a generic fetch with
`getHeaders(service)`, 8 MB `Range` chunks for YouTube and VK
(`stream/internal.js`) and an HLS rewriter built on `hls-parser`
(`stream/internal-hls.js`).

## Decision
- **A second server, like cobalt.** `infra/internal_tunnel.py::serve_internal` binds
  a socket to `127.0.0.1` on a free port and runs a small Starlette app in uvicorn
  inside the lifespan (every worker has its own, with its own registry, because
  the worker that answers `/tunnel` is the one that starts ffmpeg). Mounting
  `/itunnel` on the public app was rejected: behind a reverse proxy on the same
  machine every caller looks like `127.0.0.1`. The route also answers 403 to a
  caller that is not local, as cobalt does. The uvicorn subclass turns
  `capture_signals` off so the public server keeps SIGINT and SIGTERM.
- **Registry.** `domain/internal.py::InternalRegistry` (pure) maps a 22-character
  `token_urlsafe(16)` id to an `InternalStream` (url, service, headers, chunked) and
  to an *owner*, one per outer tunnel. `InternalTunnel.open` registers the inputs
  of one outer tunnel and `close(owner)` drops them and everything an HLS
  playlist registered. `api/tunnel.py::render` takes a `cleanup` callable that runs
  exactly once: when the response ends (the client left, ffmpeg finished or died) or
  when ffmpeg never started (busy slots, spawn error, empty output).
- **Headers.** The internal route builds the upstream headers with
  `upstream_headers` (record headers, user agent, service headers,
  `accept-encoding: identity`) and forwards only ffmpeg's `Range`. cobalt merges
  all of ffmpeg's headers over its own, so ffmpeg's `Lavf/...` user agent can reach
  the CDN; we don't. `remux_args`, `audio_args` and `gif_args` lost their `headers`
  parameter, and a header with CR or LF is refused in `InternalTunnel.open`.
- **Retry.** A 403, a 5xx or a network error is tried again up to twice (0.25 s
  apart). cobalt retries a 403 only through its "transplant" (re-running the
  extractor for a fresh URL after three good chunks); we have no transplant yet,
  so this is a plain retry, and a 5xx is included because chunked CDNs use 503 as
  throttling.
- **HLS.** A response is a playlist when its content type is an HLS mime type or the
  path ends in `.m3u8` (cobalt trusts the name only for Bluesky). The playlist is
  read (4 MiB cap), every bare URI line and every `URI="..."` attribute is resolved
  against the playlist's final address, registered under the same owner and
  replaced by an internal URL (`domain/internal.py::rewrite_playlist`, a small
  line-based rewriter instead of the `hls-parser` dependency). `data:` URIs are left
  alone; any other scheme than http(s) rejects the playlist with 502, so a hostile
  playlist can't make ffmpeg read `file:`. ffmpeg's whitelist gains `crypto` and
  `data` (AES-128 segments and inline keys).
- **ffmpeg's HLS audio.** `remux_args(is_hls=True, service=...)` re-encodes audio to
  `aac` with `aac_adtstoasc` (or `libopus` for YouTube WebM) for cobalt's
  `hlsExceptions` (dailymotion, vimeo, rutube, bsky, youtube); other services copy.
  Mute never touches audio.
- **8 MB chunks.** `domain/internal.py::CHUNKED_SERVICES` (`youtube`, `vk`) and not
  HLS. The route asks for the size with `HEAD`, then reads `Range: bytes=a-b`
  pieces. Unlike cobalt it honours ffmpeg's own `Range` (an MP4 with its index at
  the end needs it), answers 206 for it, uses an exact inclusive end (cobalt asks
  for one byte more and relies on `content-length`), resumes a failed chunk from the
  first missing byte, ends the stream with an error after repeated failures with no
  progress, and copes with a server that ignores `Range` (200 with the whole file:
  skip what was sent). When the size is unknown it falls back to one plain stream.
- **Owners are explicit.** `InternalRegistry.begin(owner)` opens an owner and
  `close(owner)` ends it; `add` refuses a stream for an owner that is not active. An HLS
  playlist still being read when its outer tunnel ends therefore can't leave children
  behind (the route answers 410). `render` puts the slot, the spawn and the first read
  under one `try`, so a request cancelled at any of them still releases the slot, stops
  ffmpeg and calls `cleanup`.
- **The public `proxy` path is chunked too** for `youtube` and `vk` (cobalt sends every
  stream of those services through its internal reader): `proxy(..., internal=...)` calls
  `InternalTunnel.chunked_response` and adds the download headers. A chunk response is a
  `_ChunkedStream` that closes its reader when the client leaves, even in the middle of
  sending a block. A `206` whose `Content-Range` starts elsewhere than the byte asked for
  counts as a failed try.
- The internal uvicorn server runs with `proxy_headers=False`, so `request.client` is
  always the socket's peer.
- **Estimated length** for HLS stays `-1` (cobalt samples five random segments; not
  worth it yet).

## Consequences
- Cookies are no longer visible in the process list, and Bilibili's merge works from
  datacenter IPs (the first ffmpeg request carries `Range: bytes=0-`).
- Each `/tunnel` call for ffmpeg adds a loopback hop. It is the price of owning the
  network rules in Python.
- The server needs one extra socket per worker and fails to start when the loopback
  can't bind.
- The tunnel will fetch any http(s) URL an extractor or a playlist names, including
  private addresses (SSRF), exactly like `proxy` already does. Blocking private
  ranges is open question 99; tests use `127.0.0.1` as the CDN, so a blocklist
  needs a switch.
