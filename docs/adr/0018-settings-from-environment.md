# 0018: Settings from environment variables, validated at startup

- **Status:** Accepted
- **Date:** 2026-12-07

## Context
Until Phase 7 the values an operator wants to change were constants in the code:
the HMAC key was random at every start (`secrets.token_bytes(32)` in `lifespan`,
open question 33), `MAX_FFMPEG_PROCESSES = 4`, `TUNNEL_LIFESPAN_SECONDS = 90`,
`FFMPEG_BINARY = "ffmpeg"`, every service was always enabled, and tunnel links were
built from `request.base_url`, which is the wrong host behind a reverse proxy.

cobalt reads its variables in `api/src/core/env.js` (`loadEnvs`, lines 41-137) into
a plain object. Numbers use one pattern:

```js
// core/env.js:89-90
durationLimit: (env.DURATION_LIMIT && parseInt(env.DURATION_LIMIT)) || 10800,
streamLifespan: (env.TUNNEL_LIFESPAN && parseInt(env.TUNNEL_LIFESPAN)) || 90,
```

`parseInt("abc")` is `NaN` and `parseInt("0")` is `0`; both are falsy, so a typo
and a zero both become the default without a message. `DISABLED_SERVICES` is
`split(',')` with no trimming, and unknown names are ignored (lines 43-48).
`API_URL` is required (`cobalt.js:21`) and is the base of every tunnel link
(`new URL('/tunnel', env.apiURL)`, `stream/manage.js:59`). cobalt has no variable
for its stream salt: the primary process makes `randomBytes(64)` and sends it to its
workers over Node's cluster messages (`security/secrets.js:4-20`). It can also
reload an env file at runtime (`API_ENV_FILE`, lines 190-221).

## Options considered
1. **Read `os.environ` by hand**, as cobalt does. No dependency, but every parse,
   default and error message is code we write and test.
2. **pydantic-settings `BaseSettings`.** Typed fields filled from the environment,
   the same validation as our request models, and one `ValidationError` that names
   every bad variable.

## Decision
Option 2, in `api/settings.py`. Only the API layer (the `lifespan` and the
dependencies) reads `Settings`; it passes plain values (`int`, `bytes`,
`frozenset`) to the lower layers, which never import it.

| Field | Variable | Type | Default |
|---|---|---|---|
| `api_url` | `API_URL` | `HttpUrl \| None` | `None` (use `request.base_url`) |
| `disabled_services` | `DISABLED_SERVICES` | `Annotated[frozenset[str], NoDecode]` | empty |
| `tunnel_lifespan` | `TUNNEL_LIFESPAN` | `PositiveInt` | `TUNNEL_LIFESPAN_SECONDS` (90) |
| `max_ffmpeg_processes` | `MAX_FFMPEG_PROCESSES` | `PositiveInt` | `MAX_FFMPEG_PROCESSES` (4) |
| `ffmpeg_binary` | `FFMPEG_BINARY` | `str`, at least 1 character | `FFMPEG_BINARY` |
| `tunnel_hmac_key` | `TUNNEL_HMAC_KEY` | `SecretStr \| None`, at least 32 bytes | `None` (random per start) |

- **cobalt's names, no prefix,** where cobalt has the variable, so a cobalt
  operator's config carries over.
- **Fail fast.** A bad value raises `ValidationError` in `lifespan`, before the HTTP
  client opens, so the server never starts with it. This deviates from cobalt's
  silent defaults on purpose: `"0"`, `"abc"`, `""`, an unknown service name (`tiktk`)
  and a short key all stop the startup.
- **`DISABLED_SERVICES` is a comma list.** `NoDecode` stops pydantic-settings from
  running `json.loads` on it first; items are stripped and empty items dropped.
  `enabled_services` is a property, so there is no `ENABLED_SERVICES` variable.
- **The HMAC key is optional for now.** Without it each start makes a random key,
  which is what cobalt does and what we did before; one worker works. Its length is
  counted in bytes (`.encode()`), because HMAC uses bytes.
- **`hide_input_in_errors=True`.** By default pydantic prints the raw input in an
  error (`input_value='short-secret-value'`), even for a `SecretStr` field. Startup
  errors end up in logs, so no input is ever printed.
- **No hot reload and no `.env` reading inside `Settings`.** Local development uses
  `uv run --env-file .env ...`, so the test suite never reads a personal `.env`.
- **`API_URL` keeps its path.** `https://example.com/media/` gives
  `https://example.com/media/tunnel?...`; cobalt's `new URL('/tunnel', ...)` drops
  the path. Keeping it lets the API live under a path behind a reverse proxy.
- `GET /` is built per request now (its `url` and `services` come from the
  settings); `version` and `startTime` are still module constants.

Left out until something reads them: `DURATION_LIMIT` (none of our three extractors
checks a duration, and cobalt's twitter, tiktok and streamable don't either),
`PROCESSING_PRIORITY` (`nice`, needs a change in `start_ffmpeg`), `API_REDIS_URL`
(Phase 8) and the rate limit and auth variables (later Phase 7 items).

## Consequences
- A typo in the config is reported at startup with the field name, not discovered
  later as odd behaviour.
- Open question 33 is half solved: a restart or a second worker accepts old links
  when `TUNNEL_HMAC_KEY` is set (the signature passes), but the record lives in a
  per-process `MemoryStore`, so the link still gives 404 until Phase 8 shares a
  Redis store. Phase 8 should make `TUNNEL_HMAC_KEY` required when more than one
  worker runs (cobalt's equivalent check: `API_REDIS_URL` is required when
  `API_INSTANCE_COUNT >= 2`, `env.js:146-147`).
- Tests start the app with `with TestClient(app)` after `monkeypatch.setenv`;
  `tests/conftest.py` clears every settings variable before each test.
- `BaseSettings` validates its defaults (`validate_default=True`), unlike
  `BaseModel`, so every default must be a valid value of its field's type.
