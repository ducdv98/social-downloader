# 0020: API keys from a key file, checked in a middleware before the rate limit

- **Status:** Accepted
- **Date:** 2026-12-10

## Context
Every client gets the same anonymous limit (20 requests per 60 s per IP, ADR 0019)
and the same services (`DISABLED_SERVICES`, ADR 0018). An operator can't give a
trusted app a higher limit, lock the API to known clients, or open a service to
some clients only.

cobalt solves this with API keys (`security/api-keys.js`, `core/api.js:135-160`):

- `API_KEY_URL` (a `file:` or `http(s):` URL) points to a JSON object of
  lowercase UUIDs, each with optional `name`, `limit` (a number or
  `"unlimited"`), `ips` (addresses or CIDR ranges), `userAgents` (`*`
  wildcards) and `allowedServices` (a list or `"all"`). `API_AUTH_REQUIRED=1`
  rejects requests without a key.
- A local file is reloaded when it changes, a URL every 900 s. A failed load,
  even the first one, is only logged; the server then runs with no keys.
- On `POST /` only, after the header check and before `apiLimiter`, the
  `Authorization: Api-Key <uuid>` header is checked. `missing` and
  `not_api_key` are forgiven unless auth is required (or sessions are on);
  every other failure answers `400 error.api.auth.key.<reason>`.
- An accepted key sets `req.rateLimitKey` (the raw UUID) and `req.rateLimitMax`
  (`Infinity` for `"unlimited"`), and `getAllowedServices` replaces the
  instance's enabled services with the key's (`"all"` means every known
  service, disabled ones included).

## Options considered
1. Copy cobalt's behaviour exactly, including the forgiving loader, the raw key
   as the counter name and `Infinity` in the rate-limit headers.
2. Keep cobalt's file format, error codes, middleware order and per-key rules,
   but fail early where cobalt fails quietly, keep the secret out of the
   counter store, and skip the limiter for unlimited keys.

## Decision
Option 2. The file format, the seven `auth.key.*` codes, the check order, the
forgiveness rule and the per-key limit and services follow cobalt. The
deviations are listed below.

Layout: `domain/apikey.py` holds the pure parts (`ApiKey`, `parse_key_file`,
`authorize`, `NO_KEY_ERRORS`, `services_for_key`); `infra/key_source.py` reads
the file and runs the reload loop; the lifespan stores the mapping in
`app.state.api_keys`; the `_check_api_key` middleware runs between
`_check_headers` and `_rate_limit` and stores the accepted key in
`request.state.api_key`, which `_rate_limit` and `process` read through
`request_api_key`.

### Deviations from cobalt
- **Loading.** The first load must succeed, or the server does not start: a
  broken key file with `API_AUTH_REQUIRED=1` would otherwise reject every
  request, and without it would silently drop every key's limits. Later
  reloads keep the old keys and log a warning when they fail. Both kinds of
  source reload on a 900 s timer (no file watcher). A remote answer that is not
  2xx is an error instead of a key file.
- **Settings.** `API_AUTH_REQUIRED` without `API_KEY_URL` stops the startup
  (cobalt ignores it, so the operator would believe the API is locked while it
  is open). `API_AUTH_REQUIRED` accepts pydantic's boolean spellings, not only
  `"1"`, and rejects anything else.
- **Stricter key file (ADR 0003).** A present field must be valid: `limit` must
  be an integer of at least 1 or `"unlimited"` (cobalt skips `0`, `null` and
  `""`, and accepts `1.5`); `name` must be text, and we keep it. A missing
  `User-Agent` is matched as `""` (cobalt matches the text `"undefined"`).
- **Counter name.** A key's counter is `api:` plus `rate_key(uuid, salt)`, the
  same HMAC as an IP, not the raw UUID. In Phase 8 the counters move to Redis,
  and the secret must not be stored there. A UUID and an IP group are never the
  same text, so a key and an IP can't share a counter.
- **`"unlimited"`.** `rule_for` returns `None`, so the request is not counted and
  gets no `ratelimit-*` headers. cobalt counts it, never blocks, and sends
  `RateLimit-Limit: Infinity`, which isn't a valid draft-6 value.

## Consequences
- An operator can give keys their own limit, IP and User-Agent rules, and
  services, and can lock the API with `API_AUTH_REQUIRED`.
- A key's quota follows the key across IPs, and a key never uses its IP's
  anonymous quota. `GET /tunnel` is still counted by IP, as in cobalt.
- A reload replaces the whole mapping; the middleware reads `app.state.api_keys`
  on every request, so a changed key applies from the next request, and its
  counter keeps its count in the current window.
- Each worker loads and reloads the file on its own (cobalt's primary process
  broadcasts the keys instead). With several workers in Phase 8 they can
  briefly disagree after the file changes, for at most one reload interval.
- Item 4 (session JWT) must extend the forgiveness rule: cobalt also forgives
  `missing` and `not_api_key` when sessions are on, because the request then
  needs a Bearer token instead (`env.sessionEnabled ||`). It must also skip the
  session check when a key was accepted (`req.rateLimitKey` in
  `core/api.js:164`).
