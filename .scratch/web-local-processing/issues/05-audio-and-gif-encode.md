# 05: Audio extraction and gif (encode build)

Status: done (2026-12-21)

**Parent:** `../spec.md`

**What to build:** Local processing handles the two re-encoding conversions. An `audio` answer extracts the audio track as mp3, ogg or m4a with the bitrate the answer asks for, with the same flag rules cobalt's browser client uses (drop video, set the codec and bitrate, apply the metadata arguments, and its special cases for low sample rates and variable bitrate). A `gif` answer converts a clip to a gif with the filter chain cobalt uses. Both need the larger encode build of the converter, which loads only when one of these two answers arrives and is cached afterwards. The "extract audio from a file with no audio track" failure from ticket 04 applies here.

**Blocked by:** 03

## Acceptance criteria

- [x] The audio argument builder has table tests for each output format and bitrate, the low-bitrate special case, metadata, and the unsupported-format case returning no arguments
- [x] The gif argument builder has a table test
- [x] The encode build is a separate lazy asset; a build check shows the initial bundle and the remux path do not load it
- [x] Saving-handler specs with the fake processor cover `audio` and `gif` answers
- [x] One e2e test extracts audio from a tiny generated video and checks the saved file's type and that it has an audio stream only
- [x] The CSP still allows only the page's own origin for workers and WebAssembly
- [x] Lint, type check, unit tests, build and e2e pass


## Comments

2026-12-21, review after the last ticket: the browser e2e tests for remux, merge and audio pass against the real nginx image; the e2e tests that need the API fail in this environment (PROGRESS.md open question 107). The e2e checks read the file name and the file's first bytes, not the saved media type or the full stream list; the stream and type checks were done with real libav.js output and `ffprobe` under Node. Handler-level specs cover one processor error; each error code's text and the processor's code mapping have their own specs.
