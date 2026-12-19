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
| Dailymotion | no subtitles | `SUBTITLES` renditions of the master playlist, by language prefix | ticket 03 asks for them; not yet seen live |
| Bluesky | handle in the `at://` URI | the same | the public API resolves handles itself, so no `resolveHandle` call (ticket 08 listed one) |
| Bluesky, Instagram | picker items and thumbnails go through proxy tunnels | direct CDN links | picker tunnels do not exist yet (open question 92); Instagram thumbnails send `Cross-Origin-Resource-Policy: same-origin`, so they may not render |
| Instagram | one function with `try/catch` around everything | each method returns its data or `None`; a list of attempts runs in order | the fall-through is testable one method at a time |
| Instagram | `story` crashes (`media.items`) when the reel is missing | `fetch.empty` | |
| Rutube | `HLS.parse(...).variants.reduce` throws on an empty list | `fetch.empty` | |
| all HLS services | duration limit read as a number of seconds or milliseconds by hand | `is_too_long(..., unit=...)` | ADR 0038 |
