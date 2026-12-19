# 09: Env gates cobalt has and we lack

Status: ready-for-agent

**Mode:** [known pattern] Claude writes it, the owner reviews

**Parent:** `../spec.md`

**What to build:** Four settings from cobalt's `core/env.js`. `FORCE_LOCAL_PROCESSING` (`never`, `session`, `always`): `match.js:305-318` raises a `disabled` request to `preferred` when it applies. `ENABLE_DEPRECATED_YOUTUBE_HLS` (`never` default, `key`, `always`): `match.js:68-73` turns `youtubeHLS` off unless allowed. `YOUTUBE_ALLOW_BETTER_AUDIO` (on unless `0`): gates `youtubeBetterAudio` (`match.js:132`). `PROCESSING_PRIORITY`: ffmpeg runs under `nice -n <n>` (`stream/ffmpeg.js:51`). Today `youtube_hls` and `youtube_better_audio` are accepted by the schema and read by nothing.

**Blocked by:** None

## Acceptance criteria

- [ ] Four settings in `api.settings` with cobalt's names, defaults and validation errors
- [ ] `FORCE_LOCAL_PROCESSING=always` makes a `disabled` request answer `local-processing` where cobalt would; `session` only for session-token requests
- [ ] `youtubeHLS` and `youtubeBetterAudio` reach the YouTube extractor, or an ADR says yt-dlp makes them meaningless and they are ignored on purpose
- [ ] `PROCESSING_PRIORITY` prefixes ffmpeg with `nice -n`
- [ ] Parity table rows updated; tests, ruff and mypy are green
