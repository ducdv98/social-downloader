# 03: Merge and mute

Status: done (2026-12-21)

**Parent:** `../spec.md`

**What to build:** Local processing handles the two other copy-only conversions. A `merge` answer (a video tunnel and an audio tunnel) is downloaded in order and combined into one file. A `mute` answer (one input) produces a silent copy. When the API supplies file metadata (title, artist, subtitle language and the like), it is written into the converted file, using cobalt's rules: only known keys, control characters removed, and the subtitle language written to the first subtitle stream. The pipeline from ticket 02 is reused; this ticket adds the argument rules for the two types, multi-input fetching, and the metadata arguments.

**Blocked by:** 02

## Acceptance criteria

- [x] The argument builder has table tests for `merge` (video and audio copied) and `mute` (audio dropped)
- [x] The metadata argument builder has table tests: known keys become metadata pairs, unknown keys and non-string values are ignored, control characters are stripped, and the subtitle language targets the first subtitle stream
- [x] A `merge` answer with two tunnel URLs fetches both inputs in order and passes both to the converter
- [x] A saving-handler spec with the fake processor covers `merge` and `mute` answers
- [x] One e2e test merges a tiny generated video and audio pair and checks the saved file has both streams
- [x] Lint, type check, unit tests, build and e2e pass
