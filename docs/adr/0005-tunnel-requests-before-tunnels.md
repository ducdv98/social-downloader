# 0005: Reject requests that need a tunnel until tunnels exist

- **Status:** Superseded by [ADR 0041](0041-phase-12-services-deviations.md) and [ADR 0046](0046-env-gates-and-local-processing.md)
- **Date:** 2026-11-30

## Context
Phase 3 connects the first real extractor (streamable) to `POST /`. cobalt delivers a
plain streamable video as a `redirect` (`match-action.js:190-193`), but several request
options turn the answer into a `tunnel` (or `local-processing`), which needs the
tunnel and ffmpeg machinery from Phases 5 and 6:

- `downloadMode: "audio"`: the `audio` action (`match-action.js:197-237`); cobalt's own
  test `streamable.json` "regular video (isAudioOnly)" expects `"status": "tunnel"`.
- `downloadMode: "mute"`: the `muteVideo` action (type `mute`), also a tunnel.
- `alwaysProxy: true`: `match-action.js:244-247` turns any redirect into a proxy tunnel.
- `localProcessing: "forced"`: `match.js` sets `alwaysProxy` for it, and the response
  then becomes `local-processing`.

None of these can be answered correctly yet.

## Options considered
1. **Return `error.api.fetch.empty`.** A real cobalt code, but its message ("couldn't
   find any media that i could download for you") is misleading: the media exists.
2. **Redirect to the video anyway.** The client asks for audio and silently gets a video
   file. Wrong output with no signal is the worst outcome.
3. **A new code, `error.api.service.tunnel_unsupported`.** Honest and easy to find, but
   cobalt clients don't know it and show a generic error instead.

## Decision
Option 3. The api-layer resolver returns HTTP 400 with
`error.api.service.tunnel_unsupported` (no context) for any request that needs a
tunnel, before an extractor is called.

## Consequences
- Clients get an explicit "not supported here yet" instead of wrong media.
- The check runs before extraction, so no upstream request is wasted.
- This is a deviation from cobalt's API contract. Delete the code, its check and its
  tests when Phase 5 (tunnels) lands; Phase 4's action decider replaces the check.

## Amendment (2026-12-02): the check runs on the plan, after extraction
Phase 4 step 2e wired the action decider into the resolver, so the check now looks at
what the request actually needs instead of guessing from its options:

- The option check before extraction (`downloadMode` mute/audio, `alwaysProxy`,
  `localProcessing: "forced"`) is gone.
- The resolver runs the extractor, then `decide(result, DecideOptions(...))`. A
  `RedirectPlan` gives the `redirect` response; a `TunnelPlan` or `LocalPlan` gives
  `error.api.service.tunnel_unsupported`.

Consequences:
- The check is exact. It also catches `localProcessing: "preferred"` with a plan that
  needs ffmpeg work (a `LocalPlan`), which the option check missed, and it will not
  reject a future service whose muted video is a plain redirect.
- One upstream request is now made before a tunnel request is rejected. This only
  happens for requests we cannot serve yet, and only until Phase 5.
- An extractor error now wins over `tunnel_unsupported` (a deleted video with
  `downloadMode: "audio"` gives `fetch.empty`). This is cobalt's order: `match.js`
  returns `r.error` before it calls `matchAction`.
- The Phase 5 removal is now smaller: replace the `else` branch in the resolver with
  the tunnel response, and delete `TUNNEL_UNSUPPORTED` and its tests.

## Amendment (2026-12-05): proxy plans tunnel; ffmpeg plans still don't
Phase 5 items 3 and 4 added real tunnels (ADR 0012), but only for the `proxy`
processing, which streams the CDN file unchanged:

- A `TunnelPlan` with `processing == "proxy"` now gives the `tunnel` response: the
  resolver stores a `TunnelRecord` (plan, service, the extractor's headers) with
  `create_tunnel` and returns its link, which `GET /tunnel` streams.
- Every other `TunnelPlan` (`merge`, `remux`, `mute`, `gif`, `audio`) and every
  `LocalPlan` still gives `error.api.service.tunnel_unsupported`, because they need
  ffmpeg (Phase 6) or local processing.
- A picker with `proxy` entries is still rejected (ADR 0008, open question 32).

Consequences:
- TikTok videos, single Twitter photos and any `alwaysProxy` request now work.
- `TUNNEL_UNSUPPORTED` and its tests stay until Phase 6 (and the picker step) cover
  the remaining plans. Delete them then.

## Amendment (2026-12-06): merge and remux plans tunnel
Phase 6, item 2 (ADR 0014) streams `merge` and `remux` plans through ffmpeg:

- The resolver now gives the `tunnel` response for every `TunnelPlan` whose
  `processing` is in `_TUNNELED` (`proxy`, `merge`, `remux`). `GET /tunnel` sends
  `proxy` to `proxy()` and `merge` / `remux` to `remux()`, and answers 500 for any
  other processing.
- `mute`, `audio` and `gif` plans, every `LocalPlan`, and pickers with `proxy`
  entries still give `error.api.service.tunnel_unsupported`.

Consequences:
- A TikTok video with subtitles (`subtitleLang`) now gives a tunnel that streams
  one MP4 with a `mov_text` track. This is proven against a local server; a live
  check waits for TikTok's WAF (open question 35).
- Items 3 and 4 add their processing types to `_TUNNELED`. When all six are in,
  the check and `TUNNEL_UNSUPPORTED` go away.

## Amendment (2026-12-06): mute plans tunnel
Phase 6, item 3a sends `mute` plans through the same `remux()` as merge and remux,
as cobalt's `stream/stream.js` (lines 16-19) does:

- `_TUNNELED` is now `proxy`, `merge`, `remux`, `mute`. `GET /tunnel` sends `mute`
  to `remux()`, which expects exactly one URL and passes `mute=True` to
  `remux_args`. That replaces `-c:a copy` with `-an` (cobalt's `ffmpeg.js` lines
  129-132). The maps stay as they are, because `-an` wins over `-map 0:a:0?`.
- A mute plan now carries `subtitles_url`, as cobalt gives `subtitles` to every
  tunnel (`match-action.js` line 36). A mute that is a plain `proxy` (separate
  audio, no HLS) still has no subtitles, because no ffmpeg runs.
- `audio` and `gif` plans, every `LocalPlan`, and pickers with `proxy` entries
  still give `error.api.service.tunnel_unsupported`.

Consequences:
- `downloadMode: "mute"` on a single-file video (Streamable, TikTok) now gives a
  tunnel that streams the video without its audio track. This is proven with
  ffprobe against a local server.
- Items 3b (`audio`) and 4 (`gif`) are the last two types to add to `_TUNNELED`.

## Amendment (2026-12-06): audio plans tunnel
Phase 6, item 3b serves `audio` plans with `convert_audio()` (cobalt's
`convertAudio`; the deviations are in ADR 0016):

- `_TUNNELED` is now `proxy`, `merge`, `remux`, `mute`, `audio`. `GET /tunnel`
  sends `audio` to `convert_audio()`, which expects one URL and `plan.audio`, and
  answers 500 otherwise.
- `gif` plans, every `LocalPlan`, and pickers with `proxy` entries still give
  `error.api.service.tunnel_unsupported`.

Consequences:
- `downloadMode: "audio"` now gives a tunnel for Streamable and TikTok in every
  format (`mp3`, `ogg`, `wav`, `opus`, and `m4a` for `best` without a hint).
- Item 4 (`gif`) is the last processing type to add to `_TUNNELED`.

## Amendment (2026-12-06): gif plans tunnel
Phase 6, item 4 serves `gif` plans with `convert_gif()` (cobalt's `convertGif`,
`stream/ffmpeg.js` lines 192-209, with our input group from ADR 0014 in front):

- `_TUNNELED` is now every `ProcessingType`: `proxy`, `merge`, `remux`, `mute`,
  `audio`, `gif`. `GET /tunnel` sends `gif` to `convert_gif()`, which expects one
  URL and answers 500 otherwise. The dispatch ends with `assert_never` instead of
  a 500, so mypy fails if a new processing type has no handler. This is safe at
  runtime because `TypeAdapter(TunnelRecord)` validates the `Literal` when the
  record is read back from the store.
- Every `LocalPlan`, and pickers with `proxy` entries, still give
  `error.api.service.tunnel_unsupported`. A picker `gif` entry is still sent as
  its plain mp4 (ADR 0008).

Consequences:
- A Twitter `animated_gif` with `convertGif: true` (the default) now gives a
  tunnel that streams a looping GIF built with a palette made from the clip.
- ffmpeg writes nothing until it has read the whole source, because `palettegen`
  needs the last frame before `paletteuse` can draw the first one. The client
  waits, and the frames are held in memory meanwhile. This is fine for Twitter's
  short clips; a duration limit (Phase 7 settings) would bound it.
