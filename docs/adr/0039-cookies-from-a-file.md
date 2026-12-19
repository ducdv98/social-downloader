# 0039: Cookies come from a JSON file; each worker merges its changes under a file lock

- **Status:** Accepted
- **Date:** 2026-12-19

## Context
cobalt's `processing/cookie/manager.js` reads `COOKIE_PATH` (a JSON object: one list of
`"a=1; b=2"` strings per service), hands a random cookie to a service, writes changes
back every 60 seconds when something changed, and in cluster mode lets the primary
process own the file and broadcast updates to the workers. Reddit stores
`client_id; client_secret; refresh_token` there and caches `access_token` and `expiry`.

## Decision
- `domain/cookie.py` (pure): `Cookie` (parse, `set`, `unset`, `values`, `str`) and
  `parse_set_cookie` (a header is a removal when `Expires` is in the past or `Max-Age`
  is 0 or less, like cobalt's `updateCookie`).
- `infra/cookies.py`: `CookieStore.load(path)` sets aside entries with an unknown
  service, a non-list or a non-string and logs one warning per service
  (`cookies.unknown_service`, `cookies.not_a_list`, `cookies.non_string_entry`); a
  missing or broken file logs `cookies.load_failed` and leaves an empty store, so the
  server still starts. `flush()` writes only when a cookie changed; `flush_forever`
  does it every 60 seconds and the lifespan flushes once more at shutdown.
- **Several workers** (ADR 0028) are separate processes without a primary that
  owns the file. Each worker keeps its own copy. `flush()` takes an exclusive `flock`
  on `<file>.lock`, re-reads the file, replaces only the cookies this worker changed,
  writes `<file>.tmp` and `os.replace`s it, so a reader never sees half a file and
  another worker's change is not overwritten. The merged file then becomes the
  worker's copy, which is how workers learn each other's tokens, within one interval.
- Reddit (`extractors/reddit.py`) uses the `reddit` cookie for the OAuth
  refresh-token grant, caches `access_token` and `expiry` (milliseconds) in the cookie
  and refreshes when the token is missing or expired. Without a cookie, or when the
  grant fails, the request goes anonymously to `www.reddit.com`, as in cobalt.

## Consequences and known gaps
- Two workers that both find a token expired both refresh it (Reddit accepts that);
  the last flush wins. A flush that happens between `get()` and `update_values()` of
  a request makes that request's update land on a detached object and be lost; the
  next request refreshes again. Neither case is worth a cross-process lock.
- `flock` is POSIX only. The container is Linux; Windows is not supported for
  `COOKIE_PATH`.
- Nothing calls `update_from_headers` yet (cobalt uses it for Instagram and Twitter,
  Phase 12). It is tested with the store.
- Reddit pictures and text posts answer `fetch.empty` (cobalt too); only videos and
  `.gif` links work.
