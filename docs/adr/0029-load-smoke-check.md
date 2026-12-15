# 0029: A load smoke check as a module, run by hand against compose

- **Status:** Accepted
- **Date:** 2026-12-15

## Context
The test suite sends one request at a time into one process. The deployed stack
(ADR 0026, ADR 0028) runs two workers that share one Redis, and some bugs only
show when many requests arrive at once: counters that are not really shared, a
blocking call inside an `async def`, a crash under load, a connection pool that
runs out.

cobalt has no load test. Its only runner, `api/src/util/test.js` (136 lines),
sends live service links one at a time and lets "finnicky" services fail:

```js
for (const test of tests) {
    const { name, url, params, expected } = test;
    const canFail = test.canFail || finnicky.has(service);
    await runTest(url, params, expected);
```

A smoke check is not a benchmark: a few hundred requests over a few seconds,
then yes/no checks. It must never call TikTok or Twitter, which would measure
their speed and could get the IP blocked.

## Options considered
1. **An external tool** (k6, locust, oha, wrk). Mature, but another language or
   install, and it hides the client side of asyncio that this project teaches.
2. **A script in `scripts/`.** Outside the image, but ruff, mypy and pytest only
   cover `src` and `tests`, so it would need config changes to stay typed and
   tested.
3. **A module in the package, `social_downloader/loadcheck.py`**, run with
   `python -m`. Covered by the existing checks; it ships in the image (about
   10 KB) but the server never imports it.

## Decision
Option 3.

- Two scenarios, picked by `argparse`: `ratelimit` and `latency`. Exit codes:
  0 (OK), 1 (problems, each printed as `FAIL: ...`), 2 (the server can't be
  reached).
- Only two paths, both inside our stack: `GET /health`, and `POST /` with
  `https://twitter.com/u`, which runs the whole pipeline (headers, rate limit in
  Redis, URL pipeline) and answers `400 error.api.link.unsupported`.
- The expected codes are plain strings, not the server's enums: the check tests
  the wire contract as a client sees it. Contract tests in
  `tests/test_loadcheck.py` import both, so drift fails there.
- `ratelimit` uses the rate limit as an assertion. It probes once, reads
  `ratelimit-remaining` and `ratelimit-reset`, waits for a fresh window when less
  than `MIN_RESET_SECONDS` (5) is left, then sends `remaining + 10` requests at
  once. Exactly `remaining` must pass and the rest must get `429
  error.api.rate_exceeded`. With per-worker counters the worker that missed the
  probe still has its full limit, so too many pass. It refuses to run when more
  than `RATELIMIT_BURST_MAX` (500) are left.
- `latency` needs a raised limit (`RATELIMIT_MAX=100000 docker compose up -d`;
  `compose.yaml` now passes `RATELIMIT_MAX: "${RATELIMIT_MAX:-20}"`). It sends
  1000 requests per path with at most 50 in flight (`asyncio.Semaphore`) and
  checks that every answer is the expected one and that p95 is at most 1 s.
  p50 and p95 come from `statistics.quantiles(..., n=100, method="inclusive")`.
- Not in CI: it needs the running compose stack, and timings on shared runners
  are noisy.

## Consequences
- The first run found a real bug: with two workers every request on a reused
  connection waited about 43 ms (Nagle's algorithm plus the client's delayed ACK,
  because uvicorn's multi-worker socket never gets `TCP_NODELAY`). Fixed in
  ADR 0028's item 4 amendment.
- The 1-second p95 budget did not catch that bug: at 50 in flight the 43 ms hid
  inside the queueing time, and only a run at `--concurrency 1` showed it. A
  baseline run with a tight budget would catch it (open question 61).
- macOS loopback doesn't show the delay at all (0.3 ms with and without the
  fix), so this class of bug only shows on Linux, in Docker (open question 63).
- The requests-per-second figure measures the client as much as the server: the
  client is one Python process, and from macOS Docker Desktop adds its own port
  forwarding.
- Checked on 2026-12-15 against compose with two workers, after the fix:
  `ratelimit` passed (19 left, 29 sent); `latency` from the host passed with
  p95 279 ms (`/health`) and 344 ms (`POST /`); inside the container one at a
  time took 0.6 ms (`/health`) and 1.4 ms (`POST /`).
