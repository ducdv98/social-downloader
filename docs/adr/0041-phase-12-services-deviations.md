# 0041: Where the Phase 12 services differ from cobalt

- **Status:** Accepted
- **Date:** 2026-12-19

Each row is a deliberate difference, found while porting `rutube`, `dailymotion`,
`soundcloud`, `vimeo`, `vk`, `bluesky` and `instagram`.

| Service | cobalt | Here | Why |
|---|---|---|---|
| VK | patterns `video:ownerId_:videoId` before `video:ownerId_:videoId_:accessKey`; `clips:`/`videos:` after `clip:`/`video:` | key and duplicate-id patterns first | with the greedy segment charset the 2-id pattern also fits `video-1_2_key` (owner `-1_2`) and `videos-1_2` (owner `s-1`), so cobalt's later patterns could never match |
| VK | `?z=video-1_2/pl_9` becomes the path as it is | the part after `/` is cut | the playlist suffix would match no pattern |
| VK, `vk.ru`, `vkvideo.ru` | exact host | also `www.` and `m.` | like our Twitter aliases (ADR 0003) |
| Vimeo | pattern `/channels/:user/:id` (leading slash) | `channels/:user/:id` | the leading slash can never match `path.substring(1)` |
| Vimeo | bearer token from the cookie file or memory | memory only | `vimeo_bearer` is accepted by the cookie store, but nothing writes it yet |
| Vimeo | duration check only for audio (HLS) | for every request | the limit is for every download |
| SoundCloud | the home page is fetched on every request to compare `__sc_version` | the client id is cached, and one stale answer (401, 403) refreshes it once | one request fewer per track |
| Dailymotion | no subtitles | `SUBTITLES` renditions of the master playlist, by language prefix. Fall back to `ASSOC-LANGUAGE` when `LANGUAGE` is absent. | Ticket 03 asks for them. Live automatic captions on `x8t1eho` use `ASSOC-LANGUAGE="en"`. |
| Bluesky | handle in the `at://` URI | the same | the public API resolves handles itself, so no `resolveHandle` call (ticket 08 listed one) |
| Instagram | one function with `try/catch` around everything | each method returns its data or `None`; a list of attempts runs in order | the fall-through is testable one method at a time |
| Instagram | `story` crashes (`media.items`) when the reel is missing | `fetch.empty` | |
| Rutube | `HLS.parse(...).variants.reduce` throws on an empty list | `fetch.empty` | |
| all HLS services | duration limit read as a number of seconds or milliseconds by hand | `is_too_long(..., unit=...)` | ADR 0038 |
| SoundCloud | opus and mp3 presets only | falls back to the biggest `aac_<n>k` HLS stream (best audio `m4a`) | a live 2026 track listed only `aac_160k` and `aac_96k`, so cobalt's code answers `fetch.empty` |
| Bluesky | a quote post with images goes to the video parser (`fetch.empty`) | goes to the picker code | same data shape as a plain images post |
| Dailymotion | no subtitles | subtitles of the selected variant's `SUBTITLES` group only | a track of another group could belong to another rendition |
| Vimeo | `rendition.endswith('p')` then `parseInt` | the label must be `<digits>p` | a malformed label can't hide a good file |
| Instagram | the first non-empty payload ends the chain | a payload counts when it holds media; else the next method runs | a half-empty answer no longer hides a good one |

## 2026-12-19 amendment for picker delivery

Bluesky, Instagram and Snapchat now follow cobalt's picker delivery rules.
Thumbnails always go through a proxy tunnel. Media links use a proxy tunnel when
`alwaysProxy` is enabled. Bluesky uses the full-size image for its thumbnail.
Instagram uses the carousel item's image and serves it with
`Cross-Origin-Resource-Policy: cross-origin`. Snapchat uses the photo itself for
photo thumbnails and the preview image for video thumbnails.

Known and not changed: Vimeo video requests never use the HLS master (cobalt too); a
YouTube `youtubeVideoContainer` that doesn't fit the chosen codec is passed to ffmpeg as
given (cobalt too); the live suite skips some services by error code (see `BLOCKED`).
