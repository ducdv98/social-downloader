# 0038: The duration limit is a setting the extractors read from their options

- **Status:** Accepted
- **Date:** 2026-12-19

## Context
cobalt's extractors read `env.durationLimit` (`DURATION_LIMIT`, default 10800 seconds)
and answer `content.too_long`; `match.js` adds `{limit: minutes}` to the error.
Services report a duration in seconds (OK, Twitch) or milliseconds (Bilibili).

## Decision
- `domain/duration.py` holds `is_too_long(duration, limit_seconds, unit=...)` (strictly
  above the limit, like cobalt's `>`; the unit is named at the call site) and
  `limit_in_minutes` (`parseFloat((s / 60).toFixed(2))`: "180", "1.5").
- `Settings.duration_limit` reads `DURATION_LIMIT`. Anything that is not a positive whole
  number falls back to 10800, like cobalt's `parseInt(...) || 10800` (we also drop
  negatives). This is the one setting that does not fail fast, because the owner's
  ticket asks for cobalt's behaviour.
- `ExtractOptions.duration_limit` carries it to the extractors; they return
  `ExtractError(CONTENT_TOO_LONG)` and `services/resolve.py` adds
  `{"limit": limit_in_minutes(...)}`, so the extractors stay free of presentation.
- `ErrorContext.limit` is `int | float` (180 stays an integer on the wire; 1.5 is a float).
- New error codes: `content.too_long`, `content.video.live`, `service.audio_not_supported`
  (the extractor of OK and Loom answers it when `downloadMode` is `audio`, as ADR 0006
  planned), each with a text in the web client.
- Open question 47 is closed. Gif plans are still not capped (open question 41).

## Deviations and notes
- The ticket says Loom and Snapchat use the limit. cobalt's `loom.js` and `snapchat.js`
  never read `durationLimit` (neither API gives a duration), so we follow cobalt: no check.
- Twitch compares `durationSeconds` of the clip; Bilibili compares `timelength` (ms) for
  videos and the chosen track's `duration` (ms) for bilibili.tv.
- Snapchat story pickers: cobalt wraps every item and thumbnail in a proxy tunnel. Our
  picker tunnels do not exist yet (ADR 0008), so we answer direct CDN links and a `thumb`
  (`MediaItem.thumb`, `PickerEntry.thumb`). With `alwaysProxy` the existing
  `service.tunnel_unsupported` answer applies.
- Tumblr, OK and Newgrounds names: see ADR 0037.
