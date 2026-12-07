# 0019: Our own fixed-window rate limiter behind a store Protocol

- **Status:** Accepted
- **Date:** 2026-12-07

## Context
`POST /` and `GET /tunnel` have no limit, so one client in a loop can get our IP
blocked by TikTok or Twitter, or keep every ffmpeg slot busy (ADR 0017).

cobalt limits both routes with `express-rate-limit` (`core/api.js:68-110`):

- `apiLimiter` on `POST /`: `RATELIMIT_WINDOW` 60 s, `RATELIMIT_MAX` 20; over the
  limit it answers `429` with `error.api.rate_exceeded` and
  `context: { limit: env.rateLimitWindow }` (the window, not the max).
- `apiTunnelLimiter` on `GET /tunnel`: `TUNNEL_RATELIMIT_WINDOW` 60 s,
  `TUNNEL_RATELIMIT_MAX` 40; over the limit it answers a bare `429`.
- The key is `hashHmac(getIP(req), 'rate')` in base64url. `getIP`
  (`processing/request.js:129-140`) strips `::ffff:`, keeps an IPv4 address whole
  and zeroes an IPv6 address after its first 56 bits. `rateSalt` is 64 random
  bytes per start, shared with the cluster workers (`security/secrets.js`).
- Both stores count in a fixed window that starts at the client's first hit:
  the memory store resets a client when `resetTime <= now`, and the Redis store
  runs `SET key 1 PX windowMs`, then `INCR`. A blocked request still counts.
- `standardHeaders: 'draft-6'` sends `RateLimit-Policy: 20;w=60`,
  `RateLimit-Limit`, `RateLimit-Remaining` and `RateLimit-Reset`, plus
  `Retry-After` on a `429`.

## Options considered
1. A library such as `slowapi` (a port of `flask-limiter`): little code, but its
   decorator API needs the `Request` in every route signature, its windows and
   headers differ from cobalt's, and its storage layer is its own, not our
   Protocols.
2. Our own fixed window: about 30 lines of logic that match cobalt exactly, a
   pure part that is easy to test with a fake clock, and a `RateLimitStore`
   Protocol, so Phase 8 adds a Redis store the same way it adds `RedisStore`
   for tunnels.

## Decision
Option 2. `domain/ratelimit.py` holds the pure parts (IP grouping, the HMAC key,
the decision from a hit count) and the `RateLimitStore` Protocol;
`infra/memory_ratelimit.py` holds the in-memory fixed window. Cobalt's defaults,
the `/56` grouping, the hashed key, the `429` shapes and the draft-6 headers stay
the same.

## Consequences
- The memory store counts per process. With several workers each one has its
  own counters, so a client gets the limit once per worker until Phase 8 adds
  the Redis store; the rate salt then has to be shared too, like
  `TUNNEL_HMAC_KEY` (ADR 0018).
- A fixed window allows a burst of up to twice the limit around a window edge
  (20 hits at second 59, 20 more at second 61). cobalt accepts the same.
- The client IP and the reverse proxy rule (cobalt's `trust proxy`) are decided
  in item 2b, in an amendment to this ADR.

## Amendment (2026-12-07): the client IP behind a reverse proxy (item 2b)
Behind a reverse proxy every connection comes from the proxy, so
`request.client.host` would be the same for every user, and they would all share
one limit. The proxy sends the real address in `X-Forwarded-For`, but any client
can send that header too, so it may only be believed when the connection comes
from a trusted proxy.

cobalt: `app.set('trust proxy', ['loopback', 'uniquelocal'])` (`core/api.js:112`).
Express's `proxy-addr` then reads `X-Forwarded-For` only when the peer is in
`127.0.0.0/8`, `::1/128`, `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16` or
`fc00::/7`, from the right, skipping trusted entries; the first untrusted entry is
`req.ip`, which `getIP` reads.

Change: `app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=...)` in
`api/app.py`, with uvicorn's middleware and cobalt's six ranges as the constant
`TRUSTED_PROXIES`. It is the same algorithm (checked against uvicorn 0.54.0, which
accepts CIDR ranges and walks the header from the right). It is added inside the
app, not left to uvicorn's server flags (`--forwarded-allow-ips`, default
`127.0.0.1`), so `TestClient` runs it and every way of starting the app behaves
the same. It is added after every other middleware, so it is the outermost layer
and the limiter already sees the real client. No setting: cobalt has none, and
only the same host or a private network can claim to be a proxy.

Consequences:
- The middleware also takes the scheme from `X-Forwarded-Proto` when the peer is
  trusted, so `request.base_url` is `https://…` behind a TLS proxy, and tunnel
  links are right without `API_URL` (Express's `req.protocol` follows the same
  rule).
- A small deviation: Express turns an IPv4-mapped peer (`::ffff:10.0.0.2`) into
  IPv4 before the trust check; uvicorn doesn't, so such a peer is not trusted.
  These peers only appear when the server listens on `::` (dual stack).
- uvicorn copies the chosen entry as it is, without checking that it is an IP
  address (`X-Forwarded-For: garbage` from a trusted peer gives the host
  `garbage`), and `TestClient`'s default peer is `testclient`. `group_ip` returns
  `None` for both; item 2c decides what the limiter does then.
- Tests: "client IP behind a reverse proxy" in `tests/test_app.py`.

## Amendment (2026-12-07): the limiter on the routes (item 2c)
Item 2c connects the pieces from 2a and 2b to `POST /` and `GET /tunnel`.

Change:
- `Settings` gets `ratelimit_window`, `ratelimit_max`, `tunnel_ratelimit_window`
  and `tunnel_ratelimit_max` (`PositiveInt`, read from cobalt's variable names
  `RATELIMIT_WINDOW`, `RATELIMIT_MAX`, `TUNNEL_RATELIMIT_WINDOW`,
  `TUNNEL_RATELIMIT_MAX`; defaults 60 / 20 and 60 / 40 from `domain/ratelimit.py`).
  A bad value stops the startup, where cobalt's `parseInt(x) || default` falls back.
- `api/ratelimit.py`: `RateLimitRule`, `rule_for` (which rule, if any, applies to
  a method and path), `client_group` (what gets hashed) and `rate_limit_headers`
  (the draft-6 headers). `api/errors.py`: `rate_exceeded_response`, a `429` with
  `context.limit` set to the window, as in cobalt's `handleRateExceeded`.
- A `_rate_limit` HTTP middleware in `api/app.py`, with the store and a 64-byte
  random salt in `app.state` (lifespan), read through `get_rate_limit_store` and
  `get_rate_salt`. `RateLimitStore` is now `@runtime_checkable` for that check.

Decisions:
1. **A middleware, not a FastAPI dependency.** Our routes return `Response`
   objects directly, and FastAPI drops the headers a dependency sets in that case.
   A dependency also can't answer `429` without raising. The middleware answers
   `429` itself, or adds the headers to whatever the route returned (streaming
   tunnel responses included).
2. **A host that is not an IP address is still limited.** `client_group` returns
   the `group_ip` result, else the raw host (`"testclient"`, garbage copied from a
   trusted proxy's `X-Forwarded-For`), else `"unknown"` when `request.client` is
   `None`. cobalt's `ipaddr.parse` throws in these cases; we never leave a request
   unlimited and never crash.
3. **Order: proxy headers → `_check_headers` → `_rate_limit` → route.** A request
   with a bad `Accept` or `Content-Type` is not counted, as in cobalt. A body over
   1024 bytes is not counted either, while cobalt counts it (`express.json` runs
   after `apiLimiter`); matching that would mean splitting `_check_headers`, and
   the rejection costs us nothing upstream. A body that fails validation is counted,
   as in cobalt, because validation happens in the route.
4. **One store, keys prefixed by the rule name** (`api:<key>`, `tunnel:<key>`), so
   the two routes count separately, like cobalt's `createStore('api')` and
   `createStore('tunnel')`. A Redis store in Phase 8 can use the same prefixes.
5. **Only `GET /tunnel` is limited, not `HEAD`.** FastAPI's GET routes answer
   `HEAD` with `405` (Express's `app.get` also serves `HEAD`), so a `HEAD` never
   reaches a tunnel and has nothing to limit.

Consequences:
- Every limited response carries `RateLimit-Policy`, `RateLimit-Limit`,
  `RateLimit-Remaining` and `RateLimit-Reset`; a `429` adds `Retry-After`. A
  blocked request still counts and never reaches the route.
- A small deviation: the tunnel `429` has no body, while Express's
  `res.sendStatus(429)` writes `Too Many Requests` as `text/plain`.
- A browser can't read the `RateLimit-*` headers until CORS lists them in
  `Access-Control-Expose-Headers`, as cobalt does (`core/api.js:114-122`). We have
  no CORS yet (PROGRESS open question 44).
- Counters and the salt are still per process (see the first Consequences).
- Tests: `tests/test_api_ratelimit.py`, the rate-limit sections of
  `tests/test_settings.py` and `tests/test_memory_ratelimit.py`, and "rate limiting
  on the routes" in `tests/test_app.py`.
