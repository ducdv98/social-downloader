# 0013: The ffmpeg runner

- **Status:** Accepted
- **Date:** 2026-12-05

## Context
Plans with a `processing` other than `proxy` (`merge`, `remux`, `mute`, `gif`,
`audio`) can't pass the CDN's bytes straight through: ffmpeg has to change the file
on its way to the user, with no temporary file. Phase 6, item 1 is the part that
starts ffmpeg, streams its output into the `GET /tunnel` response, and always stops
it, however the stream ends. The arguments for each job come in later items.

cobalt's `render` (`stream/ffmpeg.js:57-97`) does this:

```js
process = spawn(...getCommand(args), {
    stdio: ['inherit', 'inherit', 'inherit', 'pipe'],   // media on fd 3
});
const shutdown = () => (killProcess(process), closeResponse(res), urls.map(destroyInternalStream));
pipe(muxOutput, res, shutdown);
process.on('close', shutdown);
res.on('finish', shutdown);
```

Its arguments start with `-loglevel -8` and end with `pipe:3`. `killProcess`
(`ffmpeg.js:41-48`) sends `SIGTERM`, then `SIGKILL` from a 5-second timer if
`exitCode` is still `null`. `closeResponse` (`shared.js:32-38`) answers 500 only
while no header has gone out. The response headers are `Connection`,
`Content-Disposition` and `Estimated-Content-Length` (`ffmpeg.js:82-88`).

## Options considered
**Where the media comes out**

1. **fd 3, like cobalt.** In asyncio this needs `os.pipe()`, `pass_fds` and
   `loop.connect_read_pipe`. cobalt doesn't say why it uses fd 3 (commit `aa376d76`).
2. **stdout (`pipe:1`).** ffmpeg writes its logs to stderr only; checked on
   ffmpeg 8.1.1: stdout starts with `GIF89a` even with logging left on.
   `stdout=PIPE` gives an `asyncio.StreamReader` in one argument.

**stdin and stderr**

1. **Inherit them, like cobalt.** ffmpeg then reads keypresses from the server's
   terminal (`q` quits it).
2. **`PIPE` for stderr, to keep the logs.** A pipe nobody reads fills up (about
   64 KiB) and ffmpeg blocks on its next log line: a deadlock.
3. **`DEVNULL` for both, plus `-nostdin` and cobalt's `-loglevel -8`.**

**Failing before any output**

1. **Return the `StreamingResponse` at once.** Starlette sends the status line
   before the first chunk (`starlette/responses.py:254`), so a dead input would
   give `200` and an empty body.
2. **Read the first chunk first**, and answer 500 when it is empty. This is
   cobalt's `!res.headersSent` rule, because Express sends headers at the first
   write.

**Stopping ffmpeg**

1. **A timer, like cobalt**, and move on.
2. **Await the exit**: `terminate()`, wait up to 5 seconds, `kill()`, then always
   `wait()` so the process is reaped (no zombie).

## Decision
`infra/ffmpeg.py` knows about processes; `api/tunnel.py` knows about HTTP.

- `BASE_ARGS = ("-nostdin", "-loglevel", "-8")`, `CHUNK_BYTES = 64 * 1024`,
  `KILL_GRACE_SECONDS = 5.0`, `FFMPEG_BINARY = "ffmpeg"`.
- `start_ffmpeg(args, *, binary)` runs `asyncio.create_subprocess_exec` (never a
  shell: the URLs come from outside) with `stdin=DEVNULL`, `stdout=PIPE`,
  `stderr=DEVNULL`, and returns a frozen `FfmpegProcess(process, stdout)` so that
  no caller has to handle `stdout is None`. Job arguments end with `pipe:1`.
- `stop_ffmpeg(process, *, grace_seconds)` runs its whole body inside
  `anyio.CancelScope(shield=True)`: terminate if still running, wait up to the
  grace period, kill on `TimeoutError`, then `wait()`. Both signals ignore
  `ProcessLookupError` (ffmpeg may exit between the check and the signal). The
  shield lives here, not in the callers, so every caller gets a cleanup that
  finishes even inside a cancelled scope.
- `iter_output(stdout, first)` yields `first`, then chunks of up to `CHUNK_BYTES`
  until end of stream.
- `render(args, filename, *, binary)` answers 500 when ffmpeg can't start
  (`OSError`) or writes nothing, otherwise an `_FfmpegResponse` with status 200
  and `content-disposition` only. A `handed_over` flag gives the process one
  owner at a time: `render` stops it in `finally` unless the response took it.
- `_FfmpegResponse(StreamingResponse)` calls `stop_ffmpeg` in `finally` around
  `super().__call__()`, the same pattern as `_ProxyResponse` (not a
  `BackgroundTask`, which Starlette skips after an exception).

## Consequences
- Deviations from cobalt, none visible to a client: stdout instead of fd 3;
  `DEVNULL` and `-nostdin` instead of inherited streams; the exit is awaited and
  reaped instead of a fire-and-forget timer.
- Headers left out: `Connection: keep-alive` (hop-by-hop, managed by uvicorn, and
  HTTP/1.1's default anyway); `Estimated-Content-Length` until Phase 6, item 5.
  Like cobalt, there is no `Content-Type` and no `Cross-Origin-Resource-Policy`.
- cobalt's `nice` priority (`ffmpeg.js:50-55`, `env.processingPriority`) waits for
  the Phase 7 settings. So does making `FFMPEG_BINARY` configurable.
- ffmpeg's exit code after a stop is its own (255 after `SIGTERM`, 254 for a
  missing input on ffmpeg 8.1.1), not a negative signal number, because it
  catches the signal and exits by itself.
- A stream that fails after the first chunk ends early: the client gets a cut-off
  file and no error status, the same as cobalt's `res.end()`.
- Nothing calls `render` yet. The resolver in `POST /` keeps answering
  `tunnel_unsupported` for plans that need ffmpeg (ADR 0005), so no such tunnel
  link exists until item 2 builds the first arguments and wires `render` into
  `GET /tunnel`.
- The tests need the real ffmpeg binary and are skipped without it, so CI must
  install ffmpeg for them to run.

## Amendment (2026-12-07): `stop_ffmpeg` drains stdout while it stops ffmpeg
The decision above avoided the full-pipe deadlock for stderr (`DEVNULL`) but not
for stdout. When the client leaves, nobody reads stdout any more: the OS pipe
(64 KiB) and the `StreamReader` buffer fill up, and asyncio stops reading the pipe.
`process.wait()` returns only once the process has exited *and* its pipes are
closed, and an unread pipe never closes. So `stop_ffmpeg` hung forever, even
after `SIGKILL` (return code `-9`, `wait()` still pending). Python's documentation
warns about this: "wait() can deadlock when using stdout=PIPE".

Measured on 2026-12-07 with an endless GIF and no reader for 0.5 seconds: the old
`stop_ffmpeg` hung (SIGKILL sent, never reaped); with stdout drained, ffmpeg
finished its own clean exit in 0.02 seconds (return code 255). A blocked write
also stopped ffmpeg from completing its clean exit after `SIGTERM`.

The tests missed it because they stopped ffmpeg right after the stream ended,
before the pipe filled. Phase 6, item 5b found it: a test that paused inside
`stop_ffmpeg` hung, and with the new cap every hang would have leaked a slot for
good (ADR 0017).

Change: `stop_ffmpeg` starts `_discard(process.stdout)` (read `CHUNK_BYTES` at a
time and throw it away until end of file) as a task when stdout is a pipe, then
terminates, waits, kills and reaps as before, and finally awaits the drain task,
all inside the same shield. The tests in `tests/test_ffmpeg.py` ("stop_ffmpeg with
a full, unread stdout") cover a child that obeys `SIGTERM`, one that ignores it,
and real ffmpeg; a hang fails them after 8 seconds instead of freezing the suite.
