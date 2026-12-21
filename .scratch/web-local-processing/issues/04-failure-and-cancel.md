# 04: Failure and cancel handling

Status: done (2026-12-21)

**Parent:** `../spec.md`

**What to build:** Every way a local job can go wrong ends in a clear message and a page back at idle, and the user can stop a running job. The failures are: the converter worker does not start (restart a bounded number of times within a bounded total wait, then fail), the probe fails, an input has no media type, the input has no audio track when audio is wanted, the browser runs out of memory, ffmpeg crashes, ffmpeg produces no output, the converter arguments are missing, and a tunnel download of any input fails (the whole job fails, never half a file). Cancelling the running job, or leaving or reloading the page, ends every worker. Each new error code gets its text in the client's message table, and the old unsupported error code and its text are deleted.

**Blocked by:** 02

## Acceptance criteria

- [x] Each failure above has a spec: the processor specs cover the codes, one handler spec covers a processor error ending in the error dialog and then idle, and the errors spec checks every code has its own text (there is no separate handler spec per code)
- [x] The converter start check has a spec with a fake worker: it restarts a bounded number of times, then fails with the "did not start" code, within a capped total wait
- [x] A failed download of the second input of a merge fails the whole job and kills the first input's worker
- [x] Cancelling the subscription stops the processor; a spec checks that no worker stays alive after a cancel, an error and a success
- [x] Every new error code has a text, and a spec fails if a code lacks one
- [x] The old unsupported code, its text and its spec no longer exist
- [x] Lint, type check, unit tests and the build pass


## Comments

2026-12-21, review after the last ticket: the browser e2e tests for remux, merge and audio pass against the real nginx image; the e2e tests that need the API fail in this environment (PROGRESS.md open question 107). The e2e checks read the file name and the file's first bytes, not the saved media type or the full stream list; the stream and type checks were done with real libav.js output and `ffprobe` under Node. Handler-level specs cover one processor error; each error code's text and the processor's code mapping have their own specs.
