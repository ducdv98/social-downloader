# 0023: A liveness-only `GET /health`, separate from `GET /`

- **Status:** Accepted
- **Date:** 2026-12-12

## Context
Docker's `HEALTHCHECK` (Phase 8) and load balancers need a request that tells a
program whether the server works: `200` means healthy; anything else, or no answer
before a timeout, is a failure. Repeated failures make Docker restart the container
(liveness) or a balancer stop routing traffic to it (readiness).

cobalt has no health route, and its `Dockerfile` has no `HEALTHCHECK` (it ends with
`USER node`, `EXPOSE 9000`, `CMD ["node", "src/cobalt"]`). Operators probe `GET /`,
the server info route (`core/api.js:319-322`). Every other unknown GET redirects to
`/` (`core/api.js:328-330`), so `GET /health` on cobalt gives `302` and then `200`
only by accident. We never ported that catch-all, so it gave `404` here.

## Options considered
1. **Probe `GET /`, like cobalt's operators.** Nothing new to build, but `GET /` is
   cobalt's public contract, and its body changes when cobalt's does.
2. **`GET /health` with a readiness check** of its dependencies (settings, keys,
   the HTTP client, upstream services).
3. **`GET /health` as a liveness check only:** a fixed `200 {"status": "ok"}`.

## Decision
Option 3. `api/app.py::health` returns `_json(200, HealthResponse())`, where
`api/schemas.py::HealthResponse` has one field, `status: Literal["ok"] = "ok"`.

- No `Depends(...)`. uvicorn starts listening only after the lifespan has finished
  ("Application startup complete" comes before "Uvicorn running on" in the 5a live
  log), so any `200` already proves the settings, keys and HTTP client are ready.
- No upstream checks. If TikTok went down, every copy of the server would fail its
  probe at once and Docker would restart healthy containers in a loop.
- Nothing in front of it gets in the way: `_check_headers`, `_check_api_key` and
  `_check_session` only look at `POST /`, and `rule_for` returns `None` for
  `/health`, so a probe is never rate-limited and needs no key or token.
  `tests/test_health.py` pins every one of these.
- Like every request, a probe leaves no log line (ADR 0022).

## Consequences
- Phase 8's `HEALTHCHECK` can call `GET /health`. The slim image may have no
  `curl`, so the command may need to be a short Python one-liner.
- Once Phase 8 adds Redis, which is our own dependency, a Redis ping may join the
  check; that will be a separate decision, because a Redis outage would then mark
  every copy unhealthy at once.
- `HEAD /health` answers `405`, like every FastAPI `GET` route. Docker and the
  common balancers send `GET`.
- Checked live on 2026-12-12: `curl -i /health` gave `200`,
  `content-type: application/json` and `{"status":"ok"}`. Five more probes with
  `RATELIMIT_MAX=1` all gave `200`, and the log had no line for any of them.
