# 05: Audio extraction and gif (encode build)

Status: ready-for-agent

**Parent:** `../spec.md`

**What to build:** Local processing handles the two re-encoding conversions. An `audio` answer extracts the audio track as mp3, ogg or m4a with the bitrate the answer asks for, with the same flag rules cobalt's browser client uses (drop video, set the codec and bitrate, apply the metadata arguments, and its special cases for low sample rates and variable bitrate). A `gif` answer converts a clip to a gif with the filter chain cobalt uses. Both need the larger encode build of the converter, which loads only when one of these two answers arrives and is cached afterwards. The "extract audio from a file with no audio track" failure from ticket 04 applies here.

**Blocked by:** 03

## Acceptance criteria

- [ ] The audio argument builder has table tests for each output format and bitrate, the low-bitrate special case, metadata, and the unsupported-format case returning no arguments
- [ ] The gif argument builder has a table test
- [ ] The encode build is a separate lazy asset; a build check shows the initial bundle and the remux path do not load it
- [ ] Saving-handler specs with the fake processor cover `audio` and `gif` answers
- [ ] One e2e test extracts audio from a tiny generated video and checks the saved file's type and that it has an audio stream only
- [ ] The CSP still allows only the page's own origin for workers and WebAssembly
- [ ] Lint, type check, unit tests, build and e2e pass
