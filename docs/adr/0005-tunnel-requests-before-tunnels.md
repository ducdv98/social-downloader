# 0005: Reject requests that need a tunnel until tunnels exist

- **Status:** Accepted (temporary; remove in Phase 5)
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
