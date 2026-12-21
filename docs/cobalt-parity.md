# Parity with cobalt

Checked on 2026-12-19 against `~/projects/cobalt/api/src`. One row per cobalt behaviour.
**match** = same behaviour here. **deviates (ADR n)** = different on purpose.
**missing (ticket n)** = a gap, closed by `.scratch/remaining-cobalt-port/issues/<n>`.

## Request and URL pipeline

| cobalt (file) | Here |
|---|---|
| Strict request schema, only `url` required (`processing/schema.js`) | match (ADR 0004) |
| `POST /` checks Accept, Content-Type, 1024-byte body (`core/api.js`) | match (ADR 0004) |
| URL pipeline: alias, clean, host, patterns, testers (`processing/url.js`, `service-config.js`) | match; two stricter rules (ADR 0003) |
| `error.api.*` codes, 400 user and 500 critical (`processing/request.js`) | match; a few extra codes (ADR 0041) |
| `GET /` instance info | match |
| `GET /*` redirects to `/`, `/favicon.ico` is 404 | deviates: other paths answer 404 (tiny, no ADR) |
| `POST /session` with Turnstile and JWT | match (ADR 0021) |

## Services (21 in `service-config.js`)

All 21 are ported: bilibili, bluesky, dailymotion, facebook, instagram, loom, newgrounds,
ok, pinterest, reddit, rutube, snapchat, soundcloud, streamable, tiktok, tumblr, twitch,
twitter, vimeo, vk, youtube. **None missing.**

| Area | Here |
|---|---|
| Twitter: guest token and GraphQL | deviates: syndication only (ADR 0010) |
| YouTube: `youtubei.js` client emulation | deviates: yt-dlp as a library (ADR 0042) |
| Other 19 services | match; differences are listed in ADR 0041 |
| Real-world proof of each service | 15 passed and 6 blocked on 2026-12-19. Dailymotion subtitles were verified through downloads. The Bilibili chunk reader download remains unverified because the successful sample used a probe-only override. Ticket 08 remains open for that download, owner-credential checks, and two public services. |

## Action decider (`processing/match-action.js`)

| cobalt | Here |
|---|---|
| Priority photo, picker, gif, audio, mute, hls, video | match (ADR 0006) |
| Per-service redirect, proxy, merge and remux rules | match (extractors report delivery hints, ADR 0006) |
| Audio rules (`best`, `bestAudio`, `audioIgnore`, HLS and Vimeo re-encode) | match |
| `alwaysProxy` turns redirect into proxy | match |
| `localProcessing` `preferred` and `forced` | match for conversions. Forced proxy plans return `error.api.service.tunnel_unsupported` (ADR 0046). |
| `FORCE_LOCAL_PROCESSING` env (`always`, `session`) | match for eligible conversions (ADR 0046, ticket 09) |
| Filename styles and attributes (`create-filename.js`) | match (ADR 0037) |
| Subtitle language code conversion | match |
| Picker thumbnails, audio, converted GIFs and `alwaysProxy` items use tunnels | match (tickets 02 and 03). Bluesky uses full-size images for thumbnails, Instagram carousel thumbnails answer `Cross-Origin-Resource-Policy: cross-origin`, and Snapchat uses full photos and video previews for thumbnails. |

## Tunnels and media

| cobalt | Here |
|---|---|
| Tunnel id, iv, secret, exp, HMAC (`stream/manage.js`, `misc/crypto.js`) | deviates: AES-GCM, `compare_digest`, shared HMAC key (ADR 0011, 0012) |
| `GET /tunnel` checks and error codes, `p=1` probe | match |
| Redis or memory tunnel store | match (ADR 0026) |
| ffmpeg merge, remux, mute, audio, gif; output on a pipe | match (ADR 0013) |
| Estimated content length | match; tiny deviation (open question 45) |
| Internal tunnel, headers, 8 MB Range chunks, HLS rewrite | match (ADR 0040) |
| Transplant (YouTube re-extract after a 403) | matches mid-stream recovery. Initial HEAD uses regular retries (ADR 0048). |
| `PROCESSING_PRIORITY` (`nice` for ffmpeg) | match (ticket 09) |
| Concurrency cap on ffmpeg | deviates: added by us (ADR 0017) |
| Private-address (SSRF) block | Python hardening for tunnel media, redirects, and length probes (ADR 0045, ticket 07). |

## Ops and security

| cobalt | Here |
|---|---|
| API keys, per-key limits, IPs, User-Agents, services | match (ADR 0020) |
| Rate limits and IPv6 /56 grouping, HMAC'd keys | match (ADR 0019, 0027) |
| Cookies file with `Set-Cookie` updates (`processing/cookie/`) | match (ADR 0039) |
| `DURATION_LIMIT` | match (ADR 0038) |
| CORS, exposed headers | match (ADR 0024) |
| Cluster of workers sharing a port | deviates: uvicorn supervisor (ADR 0028) |
| `HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY` (and deprecated `API_EXTERNAL_PROXY`) | HTTPX routing verified. Configure both schemes for a shared proxy. ffmpeg connects directly to the internal tunnel. Deprecated alias unsupported (ADR 0044, ticket 10) |
| `FREEBIND_CIDR` (random IPv6 source) | Binding skipped. Startup rejects `FREEBIND_CIDR`, with a specific error if an outbound proxy is configured (ADR 0049, ticket 05). |
| TLS cipher shuffle every 30 minutes | skipped (ADR 0047). HTTPX keeps its default TLS cipher order. |
| Per-service user agents | match |
| `ENABLE_DEPRECATED_YOUTUBE_HLS` (`never`, `key`, `always`) and `youtubeHLS` | compatibility inputs. yt-dlp supplies the formats (ADR 0046). |
| `YOUTUBE_ALLOW_BETTER_AUDIO` and `youtubeBetterAudio` | compatibility inputs. The port already selects the best eligible audio yt-dlp returns (ADR 0046). |
| `CUSTOM_INNERTUBE_CLIENT`, `YOUTUBE_SESSION_*`, `YOUTUBE_PLAYER_ID`, `SUPPORTED_CLIENTS` | not applicable: yt-dlp replaces the client emulation (ADR 0042) |
| `SO_REUSEPORT` | not applicable (ADR 0028) |
| Metrics, health, structured logs | ours: cobalt has none (ADR 0022, 0023, 0043) |

## Web client (`web/`)

| cobalt behaviour | Port |
|---|---|
| `localProcessing` setting (`disabled`, `preferred`, `forced`), sent when it isn't the default `disabled` | match (ADR 0034 amendment) |
| `local-processing` answers run ffmpeg in the browser: `remux`, `merge`, `mute`, `audio`, `gif`, metadata, subtitles, cover art | match for the arguments (same flag rules) |
| Fetch worker, ffmpeg worker, OPFS with a memory fallback, two libav.js builds (remux and encode) | match, both builds load only when a job needs them |
| Threaded libav.js (needs cross-origin isolation) | deviates on purpose: single-threaded, so the Turnstile frame and thumbnails keep loading (ADR 0050) |
| Tunnels are fetched in reversed order | deviates, harmless: we pass inputs in API order, ffmpeg's stream selection does not depend on it, and the cover case was checked against real wasm |
| Processing queue popover with several jobs and retries of a failed job | missing on purpose: one job at a time, with a progress dialog and a cancel button |
| Worker start check (10 restarts of 5 s) | deviates: a `ready` message from each worker, 3 attempts of 4 s |

