# 0022: JSON logs with structlog, and no request logs

- **Status:** Accepted
- **Date:** 2026-12-11

## Context
cobalt has no logging library. It writes coloured text with `console.log` and the
helpers in `misc/console-text.js`, and only for startup and background events: API
keys, cookies, env reloads (`security/api-keys.js:173-181`, `core/env.js:232-248`).
It never logs a request, because it promises a "strict zero log policy"
(`web/i18n/en/about/general.md:36`) and says tunnel decryption keys are "never
logged/cached/stored anywhere" (`privacy.md:74`). Even an env reload prints `***`
for secrets (`core/env.js:242`).

Before this item the port logged in two ways, both as plain text:

- uvicorn's access log, one line per request with the client IP and the full query
  string (`uvicorn/protocols/http/h11_impl.py:477-484`). For `GET /tunnel` that
  query holds `sec` and `iv`, the tunnel's AES key.
- `logging.getLogger(__name__)` in `infra/key_source.py`.

Also, httpx logs every upstream request at INFO with its URL
(`httpx/_client.py:1025`). Those lines were hidden only because nothing had
configured logging; a root level of INFO would show the media URL of every
request.

A log collector (Docker logs, Loki, CloudWatch) can filter JSON fields, but must
guess the layout of text lines with a regex, and splits a traceback into one
entry per line.

## Options considered
1. **Keep text, like cobalt.** Nothing new to learn or depend on; hard to query.
2. **The standard library with a JSON formatter** (for example
   `python-json-logger`). JSON output, but our own code still writes sentences and
   passes fields through `extra={...}`.
3. **structlog**, with its `ProcessorFormatter` also rendering the standard
   library's records. Our code logs an event name plus key-value fields, and
   uvicorn's records get the same shape.

## Decision
Option 3, with cobalt's privacy rule kept as it is:

- `infra/logs.py::configure_logging` writes one JSON object per line to stdout with
  `event`, `level`, `logger` and an ISO `timestamp` in UTC; a traceback becomes
  one `exception` string in the same line. The root level is INFO, and `httpx` and
  `httpcore` only show warnings.
- Our events are stable `noun.verb` names with fields: `api_keys.loaded`
  (`count`, the first load only, as cobalt logs it for a key URL) and
  `api_keys.reload_failed` (the exception in `exc_info`).
- **No request is logged.** `__main__.py::main` runs `uvicorn.run` with
  `access_log=False`, and with `log_config=None`, so uvicorn applies no config of
  its own and its records reach our JSON handler. Traffic numbers will come from
  metrics (item 5c), which hold counts and nothing about a person.
- The server now starts with `uv run social-downloader` (or `python -m
  social_downloader`): logging is set up before uvicorn starts, then `Settings()`
  is read, so a bad variable stops the program before it listens. Two new
  settings: `API_PORT` (9000, cobalt's default) and `API_LISTEN_ADDRESS`
  (`"0.0.0.0"`; cobalt leaves it unset and Node listens on every interface).
- `cache_logger_on_first_use=False`, so a module-level logger follows a later
  config, such as `structlog.testing.capture_logs()` in tests.

## Consequences
- One dependency more (structlog). The domain layer still logs nothing (ADR 0001).
- Starting the app with `uvicorn social_downloader.api.app:app` skips
  `configure_logging` and turns the access log back on. The Phase 8 Dockerfile
  must use `social-downloader`.
- `uvicorn.run(app, ...)` with an app object can't start several workers (uvicorn
  needs an import string for that), and each worker process would have to set up
  logging itself. Phase 8 decides how.
- When a route raises, Starlette re-raises the exception after our handler has
  answered, and `uvicorn.error` logs the traceback. An httpx error message there
  can contain the upstream URL. Open question.
- Checked live on 2026-12-11: every startup and shutdown line was JSON,
  `api_keys.loaded` showed `count: 1`, and `POST /` plus a `GET /tunnel` with
  fake `sec` / `iv` values left no line at all.
