# 0026: Tunnel records in Redis through one shared client, pinged at startup

- **Status:** Accepted
- **Date:** 2026-12-12

## Context
Tunnel records lived in a per-process `MemoryStore` (ADR 0012). With
`TUNNEL_HMAC_KEY` set (ADR 0018), an old link still passed the signature check
after a restart, but `GET /tunnel` answered `404` because the new process had an
empty store (open question 33). Several workers (Phase 8, item 3) have the same
problem: `POST /` may save the record in one worker while `GET /tunnel` reaches
another one. `infra/redis_store.py::RedisStore` existed since Phase 5, but nothing
called it.

cobalt chooses the store once, at import time (`store/store.js` lines 3-8):
`if (env.redisURL) import('./redis-store.js') else import('./memory-store.js')`.
Every cobalt `RedisStore` opens its own client (`redis-store.js` lines 6-8), the
rate limiter opens another one (`redis-ratelimit.js`), and a connection error only
shows up on the first request that touches the store. Tunnel records are saved as
`streams_<id>` (`new Store('streams')`, `stream/manage.js` line 17), plus a
`streams_<id>_t` marker that says whether the value is a Buffer or JSON.

## Options considered
1. **A client per store**, as in cobalt. Two connection pools to the same server
   once item 3 adds the rate-limit store.
2. **One client, opened lazily** on the first request. A wrong URL is found only by
   the first user.
3. **One client opened in the lifespan and pinged before the app serves anything.**

## Decision
Option 3.

- `Settings.api_redis_url` reads `API_REDIS_URL` as an optional `RedisDsn`
  (`redis://` or `rediss://`; the default port and database number are filled
  in). An empty value means unset (`_empty_is_unset`). `Field(repr=False)` keeps a
  password in the URL out of `repr(settings)`, and `hide_input_in_errors=True`
  keeps it out of validation errors.
- `infra/redis_client.py::connect_redis(url)` is an async context manager:
  `Redis.from_url(url, decode_responses=False, socket_connect_timeout=5.0,
  socket_timeout=5.0)` (`REDIS_TIMEOUT_SECONDS`), then `ping()` and `yield` inside
  a `try` whose `finally` runs `aclose()`. The ping is inside the `try`, so a
  failed ping still closes the connection pool.
- `api/app.py::lifespan` enters a `contextlib.AsyncExitStack` next to the httpx
  client. When `api_redis_url` is set, it enters `connect_redis` on the stack and
  sets `app.state.tunnel_store = RedisStore(redis, prefix=TUNNEL_STORE_PREFIX)`;
  otherwise it keeps `MemoryStore()`. The stack closes the client at shutdown.
- `TUNNEL_STORE_PREFIX = "streams"` (cobalt's name), so keys are
  `streams:<tunnel id>`. Not `"tunnel"`, because ADR 0019 already uses `api:` and
  `tunnel:` for rate-limit keys, and item 3 moves those to the same Redis.
- No type marker key: our store holds only bytes.
- A failed ping is not caught: uvicorn logs the traceback and
  `Application startup failed. Exiting.`, like a bad setting.
- `GET /health` stays liveness only (ADR 0023): a Redis outage doesn't make the
  container unhealthy.

## Consequences
- With `API_REDIS_URL` and `TUNNEL_HMAC_KEY` set, a tunnel link survives a restart
  of the API process for its whole lifetime (90 s by default). Open question 33 is
  solved for one process. Several workers still need the shared rate-limit store
  and rate salt (item 3, open question 51).
- If Redis goes down after startup, `store.get` and `store.set` raise, and the
  request answers through the generic handler, as ADR 0012 already noted.
- The same client is ready to be handed to a Redis rate-limit store in item 3.
- No test needs a Redis server: `tests/test_redis_client.py` replaces
  `Redis.from_url` with a fakeredis factory, and one test connects the real client
  to port 1 to prove the keyword arguments are accepted.
- Checked live on 2026-12-12 with `redis:8.2-alpine` (8.2.13): `POST /` with a
  TikTok link wrote one `streams:<id>` key with a TTL of 90; after the server was
  stopped and started again with the same environment, the old tunnel URL answered
  `200 video/mp4` (1,552,169 bytes, a valid MP4). With
  `API_REDIS_URL=redis://localhost:1/0` the startup failed in 0.33 s with
  `Application startup failed. Exiting.`, and nothing listened on the port.

## Amendment (2026-12-12): `compose.yaml` (Phase 8, item 2b)
cobalt's `docs/examples/docker-compose.example.yml` runs only cobalt and watchtower,
with `init: true`, `read_only: true`, `restart: unless-stopped` and
`ports: 9000:9000/tcp` (a comment suggests `127.0.0.1:9000:9000` behind a reverse
proxy). It has no Redis service.

Our `compose.yaml` (project name `social-downloader`) has two services:

- `api`: `build: .`, tagged `social-downloader:local`; `init: true` (tini forwards
  signals and reaps children) and `read_only: true` (nothing writes to disk, ADR
  0025), as in cobalt; `restart: unless-stopped`; published on
  `127.0.0.1:9000:9000` only, because a bare `9000:9000` opens every interface and
  Docker's rules bypass the host firewall. `API_URL` is `http://localhost:9000/`,
  `API_REDIS_URL` is `redis://redis:6379/0` (the service name), and
  `TUNNEL_HMAC_KEY` is required through `${TUNNEL_HMAC_KEY:?...}`, read from the
  shell or a git-ignored `.env`: without it, each restart makes a new random key
  and the records kept in Redis become useless. It starts after `redis` is healthy
  (`depends_on` with `condition: service_healthy`) and inherits the image's
  `HEALTHCHECK`.
- `redis`: `redis:8.2-alpine` with `--save "" --appendonly no` (no persistence; a
  Redis restart loses at most one tunnel lifetime of links), no published port and
  no password (only containers on the compose network reach it), and a
  `redis-cli ping` health check every 5 s.

Consequences:
- `depends_on` orders the startup only; a Redis that dies later is not noticed by
  `GET /health` and doesn't restart `api`.
- The Redis image declares a `/data` volume, so compose makes an empty anonymous
  volume; `docker compose down -v` removes it.
- Publishing Redis's port later requires a password first.
- Checked before it was committed: both services `healthy`; a proxy tunnel and a
  `mute` tunnel (ffmpeg in the read-only container) both answered `200` with a
  valid MP4 after `docker compose restart api`; Redis's `/data` stayed empty; with
  no `TUNNEL_HMAC_KEY`, `docker compose config` stops with the message from the file.

## Amendment (2026-12-14): the rate-limit counters in Redis (Phase 8, item 3a)
cobalt's `store/redis-ratelimit.js` opens one client for all three limiters and
builds a `rate-limit-redis` store per limiter with the prefix `RL<name>_`
(`RLapi_`, `RLtunnel_`, `RLsession_`; `core/api.js` lines 80-106). The library
counts with a Lua script (`dist/index.mjs` lines 2-20): `PTTL`, then either
`SET key 1 PX windowMs` when the result is `<= 0`, or `INCR`. It needs Lua because
the script branches and must still run as one step; it loads the script with
`SCRIPT LOAD` and retries after `NOSCRIPT` when Redis forgets it.

Decision:
- `infra/redis_ratelimit.py::RedisRateLimitStore(client, prefix)` fits the
  `RateLimitStore` Protocol (ADR 0019), so the middleware, `decide` and the
  `Ratelimit-*` headers don't change. An empty prefix raises, like `RedisStore`.
- `hit(key, window_seconds)` sends three plain commands in one `MULTI` / `EXEC`
  (`pipeline(transaction=True)`): `SET key 0 PX <window ms> NX` (only creates the
  key and its expiry when it is missing), `INCR key` (always adds 1 and keeps the
  expiry) and `PTTL key`. No branch is needed, so no Lua script. The reply gives
  `Hit(count, reset_after=pttl / 1000)`. A window below 1 raises before anything
  is sent, with the same message as `MemoryRateLimitStore`.
- `api/app.py::RATE_LIMIT_STORE_PREFIX = "ratelimit"`. The rule name is already in
  the key, so one store covers all three rules: `ratelimit:api:<hash>`,
  `ratelimit:tunnel:<hash>`, `ratelimit:session:<hash>`. The value is the count as
  text (`"3"`), and the key expires when the window ends.
- The lifespan hands the same client to both stores; without `API_REDIS_URL` both
  stay in memory.

Consequences:
- The window is the same fixed window as `MemoryRateLimitStore`: it starts at the
  first hit, later hits never move its end, and blocked requests still count.
- cobalt's script resets a key that has no expiry (`PTTL` -1). Ours never creates
  one, because only `SET ... PX ... NX` creates keys.
- The counters survive a restart and are shared by every worker, but the key is
  `rate_key(group, salt=...)` and the salt is still random per process, so two
  workers (or one restarted process) still count the same client under different
  keys. Item 3b shares the salt (open question 51).
- If Redis goes down after startup, `hit` raises and `POST /` answers through the
  generic handler, like the tunnel store.
