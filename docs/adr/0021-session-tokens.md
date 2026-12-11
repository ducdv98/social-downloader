# 0021: Session tokens built with the standard library in a pure domain module

- **Status:** Accepted
- **Date:** 2026-12-10

## Context
A public web page can't ship an API key (ADR 0020), because anyone can read it in the
page's JavaScript. cobalt lets such a page prove it has a human in front of it instead:
the browser solves a Cloudflare Turnstile challenge, `POST /session` checks the answer
and returns a short-lived JWT, and `POST /` then requires `Authorization: Bearer
<token>` (`core/api.js:163-190`, `207-232`).

cobalt builds the token by hand in `security/jwt.js` (66 lines):

- The header is always `{"alg":"HS256","typ":"JWT"}`; the payload is
  `{"jti": nanoid(8), "sub": <first 8 base64url characters of HMAC-SHA256(JWT_SECRET,
  ip)>, "exp": now + JWT_EXPIRY}`, with `JWT_EXPIRY` defaulting to 120 seconds. The
  signature is HMAC-SHA256 of `header.payload` with `JWT_SECRET`.
- The client is told `exp: JWT_EXPIRY - 2`, a duration, so it asks for a new token
  before the server rejects the old one.
- `verify` accepts exactly three parts, compares the signature with `!==`, then
  `JSON.parse`s the payload and checks `sub` against the client's IP hash and
  `now <= exp`. A payload that fails to parse throws, and the middleware answers
  `error.api.generic`.
- Nothing is stored: the secret alone verifies a token, so a token can't be revoked,
  which is why it lives two minutes.

This ADR covers item 4a, the token module. The route, the settings and the check on
`POST /` follow in 4b and 4c.

## Options considered
1. **PyJWT.** A maintained library that handles every algorithm and claim. It adds a
   runtime dependency for one fixed algorithm and three claims, and its general
   `decode` needs care (an `algorithms=` list) to avoid the classic `alg: none` and
   algorithm-confusion attacks.
2. **The standard library** (`hmac`, `hashlib`, `base64`, `json`, `secrets`), like
   cobalt. About 40 lines. We never read `alg`, and the signature covers the fixed
   header, so those attacks have nothing to change. It keeps the format visible for
   learning. The risk is the usual one of writing security code by hand, which we keep
   small by using only standard library primitives and a byte-for-byte test against
   cobalt.

## Decision
Option 2: `domain/session.py`, a pure module. The secret, the current time (`now`) and
the token id (`jti`) are arguments; `new_jti()` (`secrets.token_urlsafe(6)`, 8
characters like `nanoid(8)`) is a separate helper, so tests control every input.
`generate_token` produces exactly cobalt's bytes (compact JSON in cobalt's key order).
`verify_token` differs from cobalt on purpose:

- The signature is compared with `hmac.compare_digest` on bytes instead of `!==`.
  `!==` can stop at the first different character, so its timing leaks how much of a
  guessed signature is right. Bytes, because `compare_digest` raises `TypeError` on
  non-ASCII `str`, and a client can put any Latin-1 character in a header.
- The payload is decoded only after the signature passes, and a payload that doesn't
  decode, isn't a JSON object, or has a `sub` that isn't a string or an `exp` that
  isn't an integer (`bool` and `float` included) gives `False` instead of an exception.
  Only a holder of the secret can produce such a token (ADR 0003, stricter than cobalt).

## Consequences
- No new dependency, and the module needs no framework or I/O, so the domain layer
  stays pure (ADR 0001).
- A cobalt token and ours are interchangeable for the same secret, which a test pins.
- `exp` must be an integer; cobalt would accept a float. Our own tokens never carry one.
- Tokens stay irrevocable until they expire, as in cobalt. With several workers
  (Phase 8) every worker needs the same `JWT_SECRET`, which 4b reads from the
  environment.
- Callers must pass an already grouped IP (`group_ip(ip, ipv6_prefix=32)`, cobalt's
  `getIP(req, 32)`); that is 4c's job.

## Amendment (2026-12-11): settings, Turnstile and `POST /session` (item 4b)
- **Settings.** `TURNSTILE_SITEKEY`, `TURNSTILE_SECRET` and `JWT_SECRET` turn sessions
  on together, as in cobalt (`env.js:105-107`). Two deviations (ADR 0003): one or two
  of them set stops the startup, where cobalt silently stays off; and the 16-character
  minimum for `JWT_SECRET` applies whenever it is set, where cobalt checks it only
  with sessions on. An empty value counts as unset, like cobalt's falsy `""`.
  `Settings.session` returns a frozen `SessionSettings` with plain, non-optional
  values (the secrets kept out of `repr`), or `None`.
- **`JWT_EXPIRY` is a number.** cobalt reads it as a string (`env.JWT_EXPIRY || 120`),
  so `now + "120"` joins text and the `exp` claim becomes `"1765000000120"`: with
  the variable set, cobalt's tokens effectively never expire. `PositiveInt` avoids it.
- **`SESSION_RATELIMIT`**, cobalt's old misspelled name, is not read; only
  `SESSION_RATELIMIT_MAX`.
- **Turnstile** (`infra/turnstile.py`) uses the shared client and its 10-second
  timeout (cobalt's `fetch` has none), accepts only `"success": true` (cobalt:
  `!!result?.success`), leaves `remoteip` out without a client address, and never
  reads the status code, like cobalt.
- **The session rate limit** (10 per 60 s per IP group) runs before the route, so it
  also counts with sessions off, as in cobalt. Its 429 reports the session window;
  cobalt always reports `RATELIMIT_WINDOW` (both 60 by default).
- Checked live on 2026-12-11 with Cloudflare's always-pass test keys: `POST /session`
  returned a token and `exp: 118`.

## Amendment (2026-12-11): the session check on `POST /` (item 4c)
- **Order.** A new `_check_session` middleware runs after the key check and before
  the rate limit, as in cobalt (`core/api.js:163-190`). It is skipped when sessions
  are off or a key was accepted (cobalt: `!env.sessionEnabled || req.rateLimitKey`).
- **Header parsing** is the pure `domain/session.py::check_session`: no header or
  `""` gives `error.api.auth.jwt.missing`; 256 characters or more, a scheme other than
  `bearer` (any case), an empty token, any other number of space-separated parts, or a
  token that fails `verify_token` for the client's /32 group gives
  `error.api.auth.jwt.invalid`. A rejected request is not counted by the rate limit.
- **The key rule** (open question 52): a missing or non-key `Authorization` is let
  through when sessions are on *or* auth is optional, so with `API_AUTH_REQUIRED` and
  sessions on, a session token is enough (cobalt: `env.sessionEnabled ||
  !env.authRequired`).
- **Rate limit.** An accepted token replaces the IP as the `POST /` subject (cobalt:
  `req.rateLimitKey = hashHmac(token, 'rate')`); the subject is hashed with the rate
  salt like every other, so the store never holds the token. The limit is
  `RATELIMIT_MAX`. A new token starts a new counter, which `POST /session`'s own limit
  bounds.
- **`GET /`** shows `turnstileSitekey` when sessions are on.
- Checked live on 2026-12-11: no token gives `auth.jwt.missing`, a token from
  `POST /session` (Cloudflare's test keys) reaches the route, a garbage token gives
  `auth.jwt.invalid`.
