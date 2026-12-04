# 0008: Pickers before tunnels: leave out the parts that need a tunnel

- **Status:** Accepted (temporary; revisit in Phase 5)
- **Date:** 2026-12-04

## Context
Phase 4 item 5 adds the `picker` response (several media items in one post). In
cobalt, some parts of a picker are tunnel URLs made by `createStream`, and tunnels
only arrive in Phase 5:

| Picker part | cobalt |
|---|---|
| Twitter photo `url` | direct CDN URL, a proxy tunnel when `alwaysProxy` (`twitter.js:332-336`) |
| Twitter video `url` | direct, a `gif` tunnel when the item is an animated GIF and `convertGif` is on, a proxy tunnel when `alwaysProxy` (`twitter.js:344-358`) |
| Twitter `thumb` | always a proxy tunnel (`proxyThumb`, `twitter.js:327-328`) |
| TikTok photo `url` | direct, a proxy tunnel when `alwaysProxy` (`tiktok.js:137-149`) |
| TikTok `audio` | always a tunnel (`match-action.js:108-123`) |

`alwaysProxy` here is the request's own value: `match.js:332` adds
`localProcessing === "forced"` only for `matchAction`, and `matchAction` skips
local processing for pickers (`match-action.js:255`), so `forced` changes nothing in a
picker.

## Options considered
1. **Wait for Phase 5.** Correct, but TikTok photo posts and multi-item tweets stay
   `fetch.empty` for a whole phase.
2. **Reject every picker with `tunnel_unsupported`.** Honest, but it throws away the
   parts that work today (direct photo and video URLs).
3. **Answer with what works, and leave out or downgrade the rest.** `thumb` and
   `audio` are optional in the API; a GIF can be delivered as its mp4, which is what
   cobalt sends with `convertGif: false`.

## Decision
Option 3, applied in the api-layer resolver only, so the domain plan stays faithful
to cobalt:

- The domain's `PickerPlan` records every entry's processing (`None` for a direct
  link, `"gif"`, or `"proxy"`).
- The resolver sends no `thumb` and no `audio`.
- An entry with `"gif"` processing is sent as `{"type": "video", "url": <mp4>}`.
- If any entry needs `"proxy"` (the user sent `alwaysProxy: true`), the whole answer
  is `error.api.service.tunnel_unsupported`, the same rule as ADR 0005.

## Consequences
- Multi-item tweets and TikTok photo posts work now, without thumbnails or the
  slideshow's background audio.
- With the default `convertGif: true`, a GIF in a picker comes back as an mp4 instead
  of a `.gif`. This is a visible deviation from cobalt.
- Phase 5 removal: the resolver turns every non-`None` processing into a tunnel URL,
  adds `thumb` and `audio`, and this ADR becomes "Superseded".
