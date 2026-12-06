# 0017: A cap on concurrent ffmpeg processes, with a short wait

- **Status:** Accepted
- **Date:** 2026-12-07

## Context
Every `merge`, `remux`, `mute`, `audio` and `gif` tunnel starts one ffmpeg process.
A GIF conversion keeps a CPU core busy for seconds and holds every frame in memory
(open question 41). Before Phase 6, item 5b nothing limited the number of
processes: 50 simultaneous GIF requests started 50 processes, each ran about 50
times slower on a small server, and every other request (proxy downloads,
`POST /`) slowed down with them.

cobalt has no such limit. It offers two related controls, and neither caps the
process count:

- `PROCESSING_PRIORITY` runs ffmpeg under `nice` (`stream/ffmpeg.js:50-55`):
  ```js
  if (typeof env.processingPriority === 'number' && !isNaN(env.processingPriority)) {
      return ['nice', ['-n', env.processingPriority.toString(), ffmpeg, ...args]]
  }
  ```
  A lower CPU priority keeps the API responsive, but every process still starts.
- `apiTunnelLimiter` limits `/tunnel` requests per client, not per server.

cobalt's web app treats any non-OK tunnel status as a failure
(`web/src/lib/task-manager/workers/fetch.ts:30-32`,
`error("queue.fetch.bad_response")`), so a refusal is an error for the user, while
a wait only looks like a slow start.

## Options considered
1. **Wait for a slot without limit.** No errors, but waiters pile up without bound
   under sustained load, and clients time out after a long silence anyway.
2. **Refuse at once with 503 when every slot is taken.** Honest under overload,
   but a short burst gives errors although a slot frees up within seconds.
3. **Wait a short time, then refuse with 503 and `Retry-After`.** Bursts of short
   clips (the common case) are absorbed; real overload is reported within seconds.

## Decision
Option 3, with `asyncio.BoundedSemaphore` behind a small class in `infra/ffmpeg.py`:

- `MAX_FFMPEG_PROCESSES = 4`, `SLOT_WAIT_SECONDS = 5.0`.
- `FfmpegSlots(limit, *, wait_seconds)` refuses `limit < 1` with `ValueError`.
  `acquire()` waits inside `asyncio.timeout(wait_seconds)` and returns `False` on
  `TimeoutError`; a `CancelledError` (the client left while waiting) propagates
  and takes no slot. `release()` releases the semaphore. The bounded semaphore
  turns a double release into a `ValueError` instead of a silently higher cap.
- `render` takes a required keyword-only `slots`. It acquires before
  `start_ffmpeg` and answers `503` with `retry-after: 5` (`BUSY_RETRY_AFTER`) when
  `acquire()` returns `False`, without starting ffmpeg. The slot has one owner at
  a time, like the process (ADR 0013): `render` until `handed_over`, then
  `_FfmpegResponse`. Every owner releases it in a `finally` *after*
  `stop_ffmpeg` returns, so a dying process (up to the 5-second grace period)
  still counts against the cap.
- `remux`, `convert_audio` and `convert_gif` take `slots` and pass it on. They
  probe the estimated length (Phase 6, item 5a) before `render`, so no slot is
  held while waiting for the network.
- The pool is created in `lifespan` and stored in `app.state.ffmpeg_slots`
  (dependency `get_ffmpeg_slots`), not as a module global: an asyncio semaphore
  binds to the event loop that first waits on it. `proxy` doesn't use it,
  because proxying is cheap network I/O.

## Consequences
- A deviation from cobalt that only adds protection (in the spirit of ADR 0003).
  A client sees `503` with `Retry-After` under overload where cobalt would start
  the process and get slower.
- The cap is per worker process: with N uvicorn workers, up to `4 × N` ffmpeg
  processes can run. Phase 8 must choose the worker count with this in mind.
- A refusal can take up to about 8 seconds: up to 3 seconds of probes, then up to
  5 seconds of waiting.
- A slot leaks if the task is cancelled while `start_ffmpeg` is running (between
  `acquire` and the `try` that owns the process), or if a returned response is
  never sent. Starlette always sends the returned response and doesn't cancel a
  route on disconnect (open question 36), so both need a server shutdown. The
  same window was accepted for the process itself (ADR 0013).
- Writing these tests found a deadlock in `stop_ffmpeg` that would have leaked a
  slot on every client that left with a full pipe (ADR 0013, 2026-12-07
  amendment).
- `MAX_FFMPEG_PROCESSES` and `SLOT_WAIT_SECONDS` move to the Phase 7 settings,
  next to cobalt's `nice` priority, which is still not ported.
