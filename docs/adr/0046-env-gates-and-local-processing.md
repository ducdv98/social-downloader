# 0046: Apply media environment settings at the API boundary

- **Status:** Accepted
- **Date:** 2026-12-19

## Context

Cobalt's `processing/match.js:312–318` raises a disabled request to
`preferred` according to the server setting and the request's authentication
type. Its `stream/ffmpeg.js:50–54` uses `nice -n` when the operator configures
the ffmpeg scheduling priority.

## Decision

- Apply `FORCE_LOCAL_PROCESSING` after extraction and before choosing the
  response. A verified session token satisfies `session`. A conversion chosen
  for local processing returns one proxy tunnel per input in order, with the
  subtitles tunnel last. Clients perform the conversion themselves.
- Keep `ENABLE_DEPRECATED_YOUTUBE_HLS` and `YOUTUBE_ALLOW_BETTER_AUDIO` as
  compatibility settings. Both request options are accepted and ignored.
  `youtubeHLS` selects cobalt's iOS client and its HLS playlists, which are
  manifests for segmented streams (`processing/services/youtube.js:193–203`).
  The port selects from yt-dlp's normalized formats under ADR 0042.
  `youtubeBetterAudio` raises cobalt's audio-only quality request from
  `1080` to `max` (`processing/match.js:126–134`). That can select its
  alternate client when a session server is configured. The port already
  chooses the best eligible audio from the formats yt-dlp returns.
- Use `nice -n <priority>` in the shared ffmpeg launcher. Leave priority unset
  on Windows and when the environment value has no integer prefix.

## Consequence

Cobalt can return a `local-processing` response of type `proxy` for an
explicit `forced` request. The port retains its existing
`error.api.service.tunnel_unsupported` response for that case. The existing
response schema covers the five conversions selected by `preferred`,
including requests raised to `preferred` by the operator setting.
