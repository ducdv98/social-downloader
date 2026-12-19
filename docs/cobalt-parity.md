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
| Real-world proof of each service | missing (ticket 08) |

## Action decider (`processing/match-action.js`)

| cobalt | Here |
|---|---|
| Priority photo, picker, gif, audio, mute, hls, video | match (ADR 0006) |
| Per-service redirect, proxy, merge and remux rules | match (extractors report delivery hints, ADR 0006) |
| Audio rules (`best`, `bestAudio`, `audioIgnore`, HLS and Vimeo re-encode) | match |
| `alwaysProxy` turns redirect into proxy | match |
| `localProcessing` `preferred` and `forced` | match (response type only; no client processing) |
| `FORCE_LOCAL_PROCESSING` env (`always`, `session`) | missing (ticket 09) |
| Filename styles and attributes (`create-filename.js`) | match (ADR 0037) |
| Subtitle language code conversion | match |
| Picker items, thumbnails, audio and GIFs use tunnels | match (ticket 02; Bluesky, Instagram and Snapchat extractors still send direct thumbnails and items: ticket 03) |

## Tunnels and media

| cobalt | Here |
|---|---|
| Tunnel id, iv, secret, exp, HMAC (`stream/manage.js`, `misc/crypto.js`) | deviates: AES-GCM, `compare_digest`, shared HMAC key (ADR 0011, 0012) |
| `GET /tunnel` checks and error codes, `p=1` probe | match |
| Redis or memory tunnel store | match (ADR 0026) |
| ffmpeg merge, remux, mute, audio, gif; output on a pipe | match (ADR 0013) |
| Estimated content length | match; tiny deviation (open question 45) |
| Internal tunnel, headers, 8 MB Range chunks, HLS rewrite | match (ADR 0040) |
| Transplant (YouTube re-extract after a 403) | missing (ticket 04) |
| `PROCESSING_PRIORITY` (`nice` for ffmpeg) | missing (ticket 09) |
| Concurrency cap on ffmpeg | deviates: added by us (ADR 0017) |
| Private-address (SSRF) block | not in cobalt; ours to add (ticket 07) |

## Ops and security

| cobalt | Here |
|---|---|
| API keys, per-key limits, IPs, User-Agents, services | match (ADR 0020) |
| Rate limits and IPv6 /56 grouping, HMAC'd keys | match (ADR 0019, 0027) |
| Cookies file with `Set-Cookie` updates (`processing/cookie/`) | match (ADR 0039) |
| `DURATION_LIMIT` | match (ADR 0038) |
| CORS, exposed headers | match (ADR 0024) |
| Cluster of workers sharing a port | deviates: uvicorn supervisor (ADR 0028) |
| `HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY` (and deprecated `API_EXTERNAL_PROXY`) | unverified: httpx reads these variables by default; nothing tests it, and the internal tunnel on 127.0.0.1 may be sent through the proxy (ticket 10) |
| `FREEBIND_CIDR` (random IPv6 source; cobalt refuses it together with a proxy) | missing (ticket 05) |
| TLS cipher shuffle every 30 minutes | missing (ticket 06) |
| Per-service user agents | match |
| `ENABLE_DEPRECATED_YOUTUBE_HLS` (`never`, `key`, `always`) and `youtubeHLS` | missing: the request field is accepted, nothing reads it (ticket 09) |
| `YOUTUBE_ALLOW_BETTER_AUDIO` and `youtubeBetterAudio` | missing: same (ticket 09) |
| `CUSTOM_INNERTUBE_CLIENT`, `YOUTUBE_SESSION_*`, `YOUTUBE_PLAYER_ID`, `SUPPORTED_CLIENTS` | not applicable: yt-dlp replaces the client emulation (ADR 0042) |
| `SO_REUSEPORT` | not applicable (ADR 0028) |
| Metrics, health, structured logs | ours: cobalt has none (ADR 0022, 0023, 0043) |
