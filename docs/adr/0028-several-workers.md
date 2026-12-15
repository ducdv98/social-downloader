# 0028: Several workers through uvicorn's supervisor and an app factory

- **Status:** Accepted
- **Date:** 2026-12-14

## Context
One process runs one event loop, and CPython's GIL lets one thread run Python code
at a time, so the server used one CPU core for everything that isn't ffmpeg:
validation, extractors, AES and HMAC, and every proxied chunk. A crash or a
blocking call also stopped every request at once.

cobalt reads `API_INSTANCE_COUNT` (`core/env.js` line 113, default 1) and forks
with `node:cluster` (`misc/cluster.js` lines 24-27):

```js
if (cluster.isPrimary) {
    for (let i = 1; i < env.instanceCount; ++i) {
        cluster.fork();
    }
}
```

The primary serves too, and every instance binds the port with `reusePort: true`
(`core/api.js` line 355), which needs Node 23.1 or later on a recent Linux
(`env.js` lines 148-153). Above 1 it requires Redis (`env.js` lines 146-147:
`API_REDIS_URL is required when API_INSTANCE_COUNT is >= 2`). The primary makes
`rateSalt` and `streamSalt` and sends them to each worker (`security/secrets.js`).

uvicorn has its own supervisor (`workers=N`): the parent binds the socket once,
passes it to N children, pings them every 5 s and restarts one that dies. Two
constraints come with it (open question 56):

1. The children are started with *spawn* (`uvicorn/_subprocess.py` line 18), so
   each is a fresh interpreter. They can't receive the app object; uvicorn wants
   a `"module:name"` string and stops otherwise (`uvicorn/main.py` lines 614-618).
2. `configure_logging()` ran only in the parent's `main()`. With
   `log_config=None`, uvicorn configures nothing in the child, so a worker had no
   JSON handler: INFO lines were dropped and structlog fell back to console output.

## Options considered
1. **Two branches in `main()`**: the app object for one worker, a string for more.
   Two code paths, and the multi-worker one is the one tests rarely run.
2. **Logging set up in the lifespan.** Runs in each worker, but after uvicorn's
   first lines (`Started server process`), and every test that starts the app
   would reconfigure global logging.
3. **A `log_config` dict for uvicorn's `dictConfig`.** Configures the standard
   handler in each child, but not structlog's own `configure`, and our processors
   would have to be pickled to the child.
4. **Always an import string to an app factory** that sets up logging and returns
   the app. uvicorn calls it in each worker before its first log line
   (`uvicorn/server.py` lines 96-103), and in-process when there is one worker.

## Decision
Option 4.

- `Settings.api_instance_count: PositiveInt` reads `API_INSTANCE_COUNT`, default
  `API_INSTANCE_COUNT = 1`. `0`, `-1`, `abc` and `""` stop the startup (cobalt's
  `parseInt(...) || 1` silently runs one instance).
- `Settings._instances_share_state`: above 1, `API_REDIS_URL`, `TUNNEL_HMAC_KEY`
  and `RATE_SALT` are all required, and the message lists every missing name, for
  example `API_INSTANCE_COUNT above 1 needs TUNNEL_HMAC_KEY, RATE_SALT`. cobalt
  checks Redis only because its primary hands out the secrets; ours have no such
  channel, and a random key per worker would make a link signed by one worker fail
  on another. `JWT_SECRET` is already required whenever sessions are on.
- `__main__.py::create_worker_app` calls `configure_logging()` and returns `app`.
  `main()` calls `uvicorn.run(APP_FACTORY, factory=True,
  workers=settings.api_instance_count, ...)` with
  `APP_FACTORY = "social_downloader.__main__:create_worker_app"`. With one worker
  `configure_logging()` runs twice in one process, which is harmless because it
  replaces the root's handlers.
- `compose.yaml` sets `API_INSTANCE_COUNT: "${API_INSTANCE_COUNT:-2}"`.
- Workers inherit the environment from the operating system, so every worker
  reads the same secrets; that replaces cobalt's `worker.send(...)`.

## Consequences
- No `SO_REUSEPORT`, so no operating-system check: one socket, shared by the
  children.
- `MAX_FFMPEG_PROCESSES` is per worker: the machine can run up to
  N × `MAX_FFMPEG_PROCESSES` ffmpeg processes. A global limit would need Redis.
- Each worker loads and reloads the key file on its own (open question 53), and
  `startTime` in `GET /` differs per worker, as in cobalt (`api.js` line 48).
- A worker whose lifespan fails exits with `STARTUP_FAILURE`, and the supervisor
  then stops the parent, the same "fail at startup" as with one process.
- Prometheus metrics, when they come (open question 54), need the library's
  multiprocess mode.
- Open question 56 is resolved.
- Checked on 2026-12-14: 3051 tests green (1 skipped), ruff and mypy clean; live,
  `API_INSTANCE_COUNT=2` without Redis stops with the message, and with an
  unreachable Redis both workers log JSON from `Started server process`, fail
  their ping, and the parent stops. In compose (2 workers): `docker compose top api`
  shows tini, the parent, multiprocessing's `resource_tracker` helper and two
  `spawn_main` workers; every log line is JSON; a Streamable `alwaysProxy` tunnel
  answered `206` to ten range requests; eight slow downloads at once added four
  downloads (two sockets each) to each worker (idle 8 and 7 sockets, then 16 and
  15). `startTime` can't tell the workers apart: both imported `api.app` in the
  same millisecond.

## Amendment (2026-12-15): `TCP_NODELAY` on the listening socket (Phase 8, item 4)
The load check (ADR 0029) found that with two workers every request on a reused
connection took about 43 ms, against 0.3 ms with one worker. The cause:

- With `workers > 1`, `uvicorn.run` binds the socket in `Config.bind_socket()`
  with `socket.socket(family=family)`, so the Python object's `proto` is 0 (the
  kernel still picks TCP). An accepted socket copies it
  (`socket.py`: `socket(self.family, self.type, self.proto, fileno=fd)`).
- asyncio turns Nagle off only when the label says TCP
  (`asyncio/base_events.py`, `_set_nodelay`: `sock.proto == socket.IPPROTO_TCP`),
  so it skips every connection. With one worker asyncio binds the socket itself
  from `getaddrinfo`, `proto` is 6, and the option is set.
- uvicorn writes the headers and the body as two writes
  (`protocols/http/h11_impl.py`). With Nagle on, the body waits for the ACK of
  the headers, and the client delays its ACK by up to 40 ms. A new connection is
  fast because Linux acknowledges at once at the start of a connection.

cobalt never needed this: Node's `http.createServer` turns Nagle off on every
connection by default (`noDelay: true`).

Options: set the option on the listening socket in `main()` (chosen); one
worker per container behind a reverse proxy (changes the deployment model);
accept and document it (a proxy without upstream keep-alive hides it).

Decision:
- `__main__.py::build_config(settings)` returns the `uvicorn.Config` with the
  same six options as before (`factory`, `workers`, `host`, `port`,
  `log_config=None`, `access_log=False`).
- `__main__.py::bind_listener(config)` calls `config.bind_socket()` and sets
  `TCP_NODELAY` on the listening socket. Accepted sockets inherit it (checked on
  Linux and macOS).
- `__main__.py::serve(config)` does `uvicorn.run`'s last steps itself: with
  `workers > 1`, `Multiprocess(config, sockets=[sock]).run()`; otherwise
  `uvicorn.Server(config).run(sockets=[sock])`, a swallowed `KeyboardInterrupt`,
  and `sys.exit(STARTUP_FAILURE)` (3) when the server never started. One worker
  uses the same socket, so neither path depends on asyncio's check.
- `main()` is `configure_logging()`, `Settings()`, `serve(build_config(settings))`;
  it no longer calls `uvicorn.run`.

Consequences:
- `serve()` depends on `uvicorn.supervisors.Multiprocess` (in `__all__`, not
  documented) and on `Server.run(sockets=...)`. A uvicorn upgrade could change
  them; `tests/test_main.py` and the load check would catch it (open question 62).
- `tests/test_main.py::test_uvicorn_alone_binds_a_socket_without_tcp_nodelay`
  documents the bug; when it fails, uvicorn sets the option itself and
  `bind_listener` may be dropped.
- Checked on 2026-12-15 in compose with two workers: a raw keep-alive request
  went from 43.9 ms to 0.3 ms, `/health` at 50 in flight inside the container
  from 404 to 1510 requests per second, and the startup still logs
  `Uvicorn running on http://0.0.0.0:9000` and `Started parent process`.
  3185 tests green (1 skipped), ruff and mypy clean.
