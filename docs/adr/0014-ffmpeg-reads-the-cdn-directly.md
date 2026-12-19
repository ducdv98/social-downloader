# 0014: ffmpeg reads the CDN directly (the internal tunnel waits for Phase 9)

- **Status:** Superseded by [0040](0040-internal-tunnel.md) (the `-headers` part; the whitelist, `-map 0:a:0?` and `frag_keyframe+empty_moov` rules still stand)
- **Date:** 2026-12-05

## Context
Phase 6, item 2 gives `merge` and `remux` plans their ffmpeg arguments. ffmpeg
must download its inputs (one or two media files, plus an optional subtitle file)
from the service's CDN, and some CDNs refuse a request without the right headers:
TikTok's plan carries a cookie in `TunnelRecord.headers` plus a `referer` from
`SERVICE_HEADERS`, and answers 403 without them.

cobalt never gives ffmpeg a CDN URL. `wrapStream` (`stream/manage.js:259-285`)
replaces every input with `http://127.0.0.1:<port>/itunnel?id=<21 chars>`, served by
a second Express app bound to localhost (`core/itunnel.js:41-60`, it answers 403 to
any other IP). That app fetches the real file with `getHeaders(service)`, reads
YouTube and VK in 8 MB `Range` chunks (`stream/internal.js:6-9`), swaps in a fresh
URL after repeated 403s (the "transplant"), and rewrites HLS playlists.

## Options considered
1. **ffmpeg fetches the CDN itself, with `-headers`.** Small: no new route or
   registry. ffmpeg's HTTP client does the download, so Python can't chunk it or
   retry it, and the header values (including cookies) appear in the process's
   argument list, which `ps` shows to other users of the machine.
2. **An internal tunnel, like cobalt.** All network rules stay in Python
   (`upstream_headers`, httpx, later chunking and retries). Much bigger: a second
   route or server, an in-memory registry of internal streams, a localhost-only
   check, and cleanup when the outer tunnel ends.
3. **Pipe the bytes from Python into ffmpeg's stdin.** Ruled out: ffmpeg can't seek
   in a pipe, and an MP4 whose `moov` index sits at the end of the file needs a seek
   to be read.

## Decision
Option 1 for Phase 6. The function that builds the arguments takes the input URLs
and headers as parameters, so the internal tunnel (option 2) can replace them in
Phase 9 without changing how the arguments are built.

Rules, all checked against ffmpeg 8.1.1:
- `-headers` and `-protocol_whitelist` are **input options**: they apply only to
  the next `-i`. Each input gets its own copy. With the headers before the first
  `-i` only, the second input was sent with no cookie and the user agent
  `Lavf/62.12.101`, and the server answered 403.
- The header block is `"Name: value\r\n"` per header. A `User-Agent` in the block
  replaces ffmpeg's default one.
- A header name or value containing `\r` or `\n` is refused (no arguments are
  built), so an upstream value can't add headers of its own.
- Every input gets `-protocol_whitelist http,https,tcp,tls`. Without it, an input
  URL such as `file:///etc/passwd` coming from a hostile upstream answer makes
  ffmpeg read a local file and stream it to the client; with it, ffmpeg refuses
  with "Protocol 'file' not on whitelist".
- The subtitle input gets the same headers as the media inputs. cobalt sends it
  with `getHeaders("<service>-subtitles")`, which has no service headers.
- `-movflags frag_keyframe+empty_moov`, without cobalt's `faststart`: `faststart`
  moves the index to the front by rewriting the finished file, which a pipe can't
  do, and `empty_moov` already puts an index first.
- A single input maps its audio with `-map 0:a:0?`, not cobalt's `-map 0:a:0`. The
  trailing `?` makes the stream optional. Without it, a video with no audio track
  fails with "Stream map '0:a:0' matches no streams", ffmpeg writes nothing, and the
  client gets a 500. With it, the silent video is remuxed.

## Consequences
- `merge` and `remux` work for any CDN that only needs headers, which covers every
  service we have.
- Cookies are visible in the process list while ffmpeg runs. This is acceptable for
  a container that runs only this server. The internal tunnel removes it.
- No chunked downloads and no retry after a 403. YouTube needs both, so the
  internal tunnel is a Phase 9 item, built with the YouTube extractor.
- HLS inputs need more protocols (`crypto` for encrypted segments) and cobalt's
  audio fix for `hlsExceptions`; both wait for HLS support in Phase 9.
