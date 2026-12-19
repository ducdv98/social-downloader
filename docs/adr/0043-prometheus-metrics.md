# 0043: Prometheus counters, a bearer-protected `/metrics`, files for several workers

- **Status:** Accepted
- **Date:** 2026-12-19
- **Closes:** open question 54

## Context
cobalt has no metrics endpoint. A server that answers many services needs to show which
service fails (`fetch.fail` from Vimeo? `youtube.login` everywhere?), how often a rate
limit hits and how many tunnels are served, without logging every request.

## Decision
- **Library:** `prometheus-client` (the official one). Counters only, no gauges and no
  histograms yet.
- **Metrics** (all prefixed `social_downloader_`):

  | name | labels | counted where |
  |---|---|---|
  | `requests_total` | `service`, `outcome` (`redirect`, `tunnel`, `picker`, `local-processing`, `error`) | every answer of `POST /` that reaches the handler |
  | `errors_total` | `service`, `code` (without `error.api.`) | the same, for `error` |
  | `rate_limit_hits_total` | `rule` (`api`, `tunnel`, `session`) | the rate limit middleware |
  | `tunnels_created_total` | `processing` | the resolver |
  | `tunnel_answers_total` | `processing` (or `probe`, `rejected`), `status` | `GET /tunnel` |

- **Low cardinality:** `api/observe.py` folds every label into a closed set: a service
  key from `SERVICES` or `unknown`, an error code from the four code enums or `other`,
  a processing type or `other`. A URL, an id or an address can never become a label.
  Errors from middleware (a bad `Content-Type`, a rejected API key) are not counted by
  service; only rate limits are.
- **No extra I/O:** a counter update is a method call; with several workers it is a
  write into a memory-mapped file.
- **Several workers** (ADR 0028) are separate processes. `__main__.serve` creates a
  fresh temporary directory, sets `PROMETHEUS_MULTIPROC_DIR` and removes it when the
  server stops; the spawned workers inherit the variable and `prometheus_client`
  switches to file-backed counters. `GET /metrics` then adds the files up. With one
  worker nothing is set and the default in-process registry is used
  (`infra/metrics.py::is_multiprocess` tells which).
- **Access:** `GET /metrics` answers 404 unless `METRICS_TOKEN` (at least 32 bytes) is
  set, so a default install exposes nothing. With a token it needs
  `Authorization: Bearer <token>`, compared with `hmac.compare_digest`; anything else
  is 401. Prometheus sends the header with `authorization: {credentials: ...}`. The
  route is not in the OpenAPI schema, and the rate limiter ignores it.

## Rules out
- Per-URL or per-user metrics (cardinality, privacy).
- A separate metrics port: one more thing to expose and firewall.
- A multiprocess *gauge* for open tunnels: needs `mark_process_dead` handling on worker
  exit; add it when a number of open streams is needed.

## Consequences
- Counters restart at zero when the server restarts (Prometheus' `rate()` handles it).
- A killed worker leaves its counter files in the directory until the server stops;
  counters never decrease, so this only means its last counts stay.
