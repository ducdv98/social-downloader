# 0006: Extractors report delivery hints; the action decider has no service names

- **Status:** Accepted
- **Date:** 2026-12-01

## Context
Phase 4 adds a pure action decider (cobalt's `match-action.js`). Its `"video"` branch
(`match-action.js:132-196`) is a `switch (host)` over 20 services that picks redirect,
proxy, remux or merge:

- redirect: facebook, instagram, tumblr, pinterest, streamable, snapchat, twitch
- proxy: ok, newgrounds; vk and tiktok (remux when there are subtitles)
- merge when there is a separate audio URL: rutube, vimeo, bilibili
- remux when there are subtitles: loom, rutube, vimeo
- decided by the extractor itself: youtube (`r.type`), reddit (`r.typeId`, `r.type`),
  twitter (`r.type`, set in `twitter.js:318` to `"remux"` when there are subtitles or
  the file needs fixing)

Almost every case reduces to rules about the result (a separate audio track means
merge; subtitles mean remux) plus one fact about the CDN: whether the client can
download the file directly or our server has to proxy it.

## Options considered
1. **Copy cobalt's `switch` (`match service:` in the decider).** Easy to compare with
   cobalt, but every new service edits the decider, and a pure media function learns
   service names.
2. **A per-service flag in `ServiceConfig` (e.g. `direct_download`).** One table, but
   too coarse: twitter, reddit and youtube decide per result, not per service.
3. **The extractor reports hints on `ExtractResult`** (`audio_url`, `subtitles_url`,
   `needs_proxy`, `needs_remux`), and the decider derives the plan from them.

## Decision
Option 3. Each extractor sets the hints for its own CDN. The decider contains no
service names. For the video action: separate audio → merge; subtitles or
`needs_remux` → remux; `needs_proxy` → proxy; otherwise redirect.

## Consequences
- Adding a service touches only its extractor and its registry entry (the same rule
  as the extractor registry).
- The decider is tested with a matrix of flags, without any service.
- When comparing with cobalt, the per-service rule now lives in the extractor module,
  not in `match-action.js`.
- cobalt's other per-service branches (`audioIgnore`, the soundcloud and vimeo audio
  rules, tiktok's picker audio, reddit's muted redirect) are handled the same way,
  but only when a service that needs them is ported.
