# Progress log

The handover between sessions. **Newest entry on top.** Keep each entry short.

## Current status

- **Phase:** 2 (API contract) is done. Phase 3 (first extractor, streamable) is next.
- **Next step:** Phase 3, item 1: the `Extractor` Protocol and the `ExtractResult` model.
- **Open questions:** (1) `_youtube_watch_url` always rewrites to `youtube.com`; cobalt keeps the subdomain (`music.youtube.com/watch?v=`). Harmless for `extract`; revisit if filenames or redirects care. (2) Resolved on 2026-11-28: a `ValueError` from `urlsplit` gives `link.invalid` (ADR 0003 amendment). (3) cobalt does `patternMatch.index - 1` on a string (JS coerces `"1"` to 0); the Phase 4 twitter extractor must convert with `int()` explicitly. (4) zod's `.optional()` rejects `null`, but our `LangCode | None` accepts `"subtitleLang": null`. This is a small deviation; decide whether it matters. (5) Two small deviations in the `link.missing` check, both from JS vs Python truthiness and body types: a JSON list body (`[1, 2]`) gets `invalid_body` from us but `link.missing` from cobalt; `{"url": []}` gets `link.missing` from us (`not []` is `True`) but `invalid_body` from cobalt (`![]` is `false`). (6) Starlette warns that using `httpx` with `TestClient` is deprecated in favour of `httpx2`; switch the dev dependency at some point. (7) The `try` / `except ValueError` in `process` also wraps the resolver call. Once a real extractor sits behind it (Phase 3), a `ValueError` from the extractor would wrongly become `link.invalid`; narrow the `try` to `normalize_url` and `extract`. (8) A chunked body is read fully into memory before the 1024-byte check (cobalt stops at byte 1025). Close the gap at the reverse proxy in Phase 8.
---

## Entry template

```
### YYYY-MM-DD: <short title>
- Done:
- Learned:
- Questions / blockers:
- Next:
```

---

### 2026-11-30: Phase 2 done: body size limit, `GET /`, resolver seam
- Done: (committed on 2026-11-28) a `_check_headers` middleware for `POST /` only: Accept, then Content-Type, each must fullmatch `application/json(; charset=utf-8)?`, giving `header.accept` / `header.content_type`. Body size limit in the same middleware: `_MAX_BODY_BYTES = 1024`, a fast path on `Content-Length`, then `await request.body()` for chunked uploads; too large gives 400 `invalid_body` (cobalt's `express.json({ limit: 1024 })` plus its error handler, not 413). `GET /` returns instance info built once at import (`_INSTANCE_INFO`): new `GitInfo`, `CobaltInfo`, `InstanceInfoResponse` models in `api/schemas.py`; version from `importlib.metadata.version`, `startTime` as unix milliseconds in a string, `services=list(SERVICES)`, `url=""` and `git={}` until Phases 7 and 8. A `Resolver` type alias, `stub_resolver` and `get_resolver`; `process` takes `resolver: Annotated[Resolver, Depends(get_resolver)]` and returns `_json(*resolver(url, extracted))`. 24 new tests in `tests/test_app.py` (body size, instance info, every response type through a fake resolver with `app.dependency_overrides`, a spy resolver). ADR 0004 updated. 303 tests green, ruff and mypy clean.
- Learned: `BaseHTTPMiddleware` caches `request.body()` for the route, but a consumed `request.stream()` leaves the route an empty body; `a and int(a)` short-circuits, so `int("")` never runs; module-level code runs once at the first import (Python's version of cobalt's `serverInfo`); `importlib.metadata` keeps the version in one place; `time.time_ns() // 1_000_000` for milliseconds (`/` always returns a float, so `str()` gets a dot); `_` digit separators; 405 means the path exists but not the method; pydantic allows a default field before a required one (dataclasses don't); FastAPI `Depends` and `app.dependency_overrides` (clear it after each test); the four uses of `*` and `**` (unpack in calls, collect in definitions, merge in literals, "the rest" in assignments); `*` spreads into positional arguments, which pydantic models reject; a chained `&&` command stops before mypy when ruff fails, so mypy's warning was missed at first.
- Questions / blockers: see Open questions (7 and 8 are new).
- Next: Phase 3, item 1.

### 2026-11-28: Phase 2, real URL pipeline in `POST /`
- Done: `normalize_url` in `domain/url.py` (strips whitespace, fixes the `https//` typo with `removeprefix`, then `clean_url(alias_url(...))`, the same order as cobalt's `normalizeURL`). `process` in `api/app.py` now returns `JSONResponse`: it calls `normalize_url` and `extract`, maps an `ExtractError` through `error_response(code, context)`, catches `ValueError` as `link.invalid`, and on success still answers with a stub redirect (`url` is the normalized link, `filename` is the service key). `_json` now takes any `ResponseModel`. Ten new or updated rows in `tests/test_app.py` (aliasing, cleaning, the typo fix with and without leading spaces, `link.invalid`, `link.unsupported` with context). ADR 0003 amendment, ADR 0004 updated. 261 tests green, ruff and mypy clean.
- Learned: a JS regex literal (`/^https\/\//`) is not a string, so `str.startswith` needs the plain text it matches (`"https//"`); `"\/"` in a normal string is an invalid escape (`SyntaxWarning` in 3.12); slice the same string you checked, or use `removeprefix` and skip the counting; IDE auto-import picked `tarfile.ExtractError`, so `isinstance` was always `False` (second time this trap came up); `*` unpacks the `(status, body)` tuple into two arguments; mypy caught a wrong enum member (`INVALID_URL`) on a branch the tests barely reach; when a route's return type is a `Response` class, FastAPI skips its response model; cobalt answers `invalid_body`, not `link.invalid`, when `new URL()` throws inside the zod transform.
- Questions / blockers: open question 2 is resolved.
- Next: Phase 2, item 4.

### 2026-11-28: Phase 2, FastAPI app and exception handlers
- Done: added `fastapi` and `uvicorn` (and `httpx` for `TestClient` as a dev dependency). New `api/app.py`: `app = FastAPI()`, a `_json` helper (`model_dump(mode="json", exclude_none=True)`), a `RequestValidationError` handler that calls `from_validation_error(exc.errors())`, a catch-all `Exception` handler that returns `error.api.generic` with status 400 (the same as cobalt's last `app.use`, because `fail()` always answers 400), and `POST /` with a stub that echoes the url back as a `redirect` with `filename="stub"`. `from_validation_error` now takes the error list instead of the exception, and matches FastAPI's `loc` values (`("body", "url")`, and `("body",)` for an empty body). New `tests/test_app.py` (16 `POST /` rows sent as raw bytes, plus a crash route test using `raise_server_exceptions=False`); `tests/test_api_errors.py` now adds the `"body"` prefix the way FastAPI does, plus raw FastAPI error rows. 253 tests green, ruff and mypy clean.
- Learned: FastAPI's request flow (body parsing, then pydantic validation, then the route; failures go to the handler registered for the exception class); `RequestValidationError` is not a subclass of pydantic's `ValidationError`, and its `loc` starts with `"body"`; decorators (`@d` above `def f` means `f = d(f)`, decorator expressions are evaluated top-down and applied bottom-up); `app.exception_handler(X)` returns a decorator, while `app.add_exception_handler(X, fn)` returns `None`; parameter contravariance (a handler typed for `RequestValidationError` can't be passed where any `Exception` may arrive, which is why mypy rejects it with `add_exception_handler`); match cobalt's `!request.url` on the *value* (`not error["input"]`), not on the error `type`, because `0` and `123` share `string_type`; Python truthiness vs JS falsy; a redefined function name (mypy `no-redef`); the magic trailing comma in ruff format; once again, remove debug `print` calls.
- Questions / blockers: see Open questions (5 and 6 are new).
- Next: wire the real URL pipeline into `POST /`.

### 2026-11-27: Phase 2, request model, response models, error mapping
- Done: `domain/options.py` (8 `Literal` type aliases with cobalt's exact values). `api/schemas.py`: `ApiRequest` (camelCase aliases, `extra="forbid"`, `StrictBool`, `LangCode` with 2 to 8 characters, explicit `youtubeHLS` alias, `convert_gif` defaults to `True`); a `ResponseModel` base (`to_camel`, `validate_by_name`, `serialize_by_alias`); 5 response classes plus 6 nested classes; the `ApiResponse` discriminated union on `status`. `api/errors.py`: `ApiErrorCode`, `error_response` (400, `error.api.` prefix, context only when not empty), `critical_response` (500, `critical: true`), `from_validation_error` (cobalt's `!request.url` check gives `link.missing`, anything else gives `invalid_body`). ADR 0004. 232 tests green, ruff and mypy clean.
- Learned: zod to pydantic mapping; `Literal` vs `StrEnum` (use StrEnum only when the name differs from the value); the PEP 695 `type` statement; `Annotated` + `StringConstraints` (`pattern`, not v1's `regex`); pydantic's lax vs strict mode, and why model-wide strict breaks enums when FastAPI passes a dict; alias-only validation rejects snake_case keys; `validate_by_name` (without it, the constructor silently drops snake_case values); a field named `copy` clashes with `BaseModel.copy` (use `copy_` with an alias); a base class should hold only what every child shares; discriminated unions and `TypeAdapter`; `ValidationError.errors()` keys (`loc`, `type`, `input`), and a missing key puts the whole body in `input`; `X | None` for a variable that may be empty; `collections.abc.Mapping` instead of `typing.Mapping`; remove debug `print` before committing.
- Questions / blockers: see Open questions (4 is new; 2 is updated).
- Next: Phase 2, item 3, second half (FastAPI app and exception handlers).

### 2026-11-26: Phase 1 done, real-link pipeline tests, two deviations from cobalt
- Done: `PIPELINE_CASES`, 62 raw links (most real, from cobalt's `util/tests/{youtube,twitter}.json`) run through `_run = extract(clean_url(alias_url(url)))`. Two deviations from cobalt (ADR 0003): the twitter tester requires ASCII digits (`_DIGITS = re.compile(r"[0-9]+")`); `alias_url` also aliases `www.`/`mobile.` on alt domains via tldextract `subdomain` + `top_domain_under_public_suffix`, and leaves every other subdomain alone. Guard rows for `api.x.com`, `www.mobile.x.com`, `notx.com`, `x.com.evil.com`. 156 tests green, mypy clean.
- Learned: pure-layer tests can't know a video exists (cobalt's 400s for dead links come from the network); JS `Number("abc")` is `NaN`, Python `int("abc")` raises; `\d` matches Unicode digits (`١٢٣`), `[0-9]` or `re.ASCII` doesn't; `a and re.fullmatch(...)` returns `None`, not `False`, so wrap it with `is not None` or `bool()`; `is` vs `==` in tester tests caught it too; aliasing must never turn an invalid host into a valid one; TDD red → green; PEP 8 two blank lines before a top-level `def`.
- Questions / blockers: see Open questions (3 is new).
- Next: Phase 2, item 1 (request model).

### 2026-11-26: Phase 1, pattern matcher, `extract`, param testers
- Done: `compile_pattern` (cobalt `":user/status/:id"` → regex via `re.split` with a capture group, `re.escape`, named groups). `ServiceConfig.patterns` (compiled once at import through `_patterns`) and a required `tester` field. `ExtractError` (in `errors.py`) and `Extracted` frozen dataclasses. `extract(url, enabled_services)` returns `Extracted | ExtractError` (ADR 0002): `LINK_INVALID`, `SERVICE_DISABLED`, first match wins, tester failure or no match → `LINK_UNSUPPORTED` with `{"service": key}`. Fixed a music.youtube.com bug: `QUERY_WHITELIST` and the youtube alias are now keyed by service key via `_service_key` (`YOUTUBE_HOSTS` removed). 79 tests green, mypy clean.
- Learned: regex metacharacters and `re.escape`; `(?P<name>...)` and `groupdict`; `^` inside `[]` means NOT; `fullmatch` as the anchor; the `r""` prefix only applies to literals; `tuple[X, ...]`, `*args`, dataclass field order; `field(default_factory=dict)`; frozen protects the reference, not the value; union returns and `isinstance` narrowing; JS `url.search` vs Python `query`; `Callable` and `lambda`; `a and b` returns an operand; `in` / `.get` / `d[k]` and mypy narrowing; JS `?.` is not `.get(k, "")`; watch IDE auto-imports.
- Questions / blockers: see Open questions. A correction from this session: cobalt's testers are length caps only, and they don't resolve pattern ambiguity.
- Next: Phase 1, item 7 (real-link test cases).

### 2026-11-24: Phase 1, `get_host_if_valid`
- Done: added `tldextract` (offline: `TLDExtract(suffix_list_urls=())`). Frozen `ServiceConfig` dataclass (`tld="com"`, `subdomains: frozenset[str] | Literal["*"]`) and a `SERVICES` dict (youtube, twitter). `get_host_if_valid(url) -> str | None` checks the sld, then the tld, then the subdomain; `""` and `www` are always allowed. 19-row `HOST_CASES` table. 48 tests green, mypy clean.
- Learned: subdomain / SLD / TLD / public suffix (`co.uk`); `tldextract` gives `""` for a missing subdomain; guard clauses; `dict.get` returning `None`; narrowing (`is None`, `!= "*"` inside `and`); `in` on a `str` is a substring check; shadowing and `UnboundLocalError` (ruff F823); tuple vs frozenset annotations; `urlsplit().hostname` lowercases and can be `None`; mypy found the same bug as the tests, and more.
- Questions / blockers: none new. `hostname.lower()` is redundant (optional cleanup).
- Next: Phase 1, item 5 (pattern table and matcher).

### 2026-11-23: Phase 1, error codes, `alias_url`, `clean_url`
- Done: `ErrorCode` StrEnum in `domain/errors.py` (values `link.invalid`, `link.unsupported`, `service.disabled`). `alias_url` in `domain/url.py` (x.com/vxtwitter/fixvx → twitter.com, youtu.be and shorts/live → `youtube.com/watch?v=`). `clean_url` (per-host query whitelist as a `dict`, strips credentials, port, fragment, trailing slash, first value wins). `tests/test_url.py` with 15 alias rows and 13 clean rows via `parametrize`. 29 tests green, ruff and mypy clean.
- Learned: `StrEnum` (name vs value; a dot can't be in an identifier); dot = attribute access; `urlsplit` and immutable `SplitResult` with `_replace` / `urlunsplit`; `quote` vs `urlencode`; `parse_qs` (dict of lists) vs `parse_qsl` (list of pairs); `frozenset`, `dict.fromkeys`, `**` unpacking; list slicing never raises (`[:1]`); `str.removesuffix` vs `removeprefix`; total pure functions; mypy catching what tests miss and tests catching what mypy misses (`v[:1]` on a string); `pytest.param(id=...)`; write the test table first.
- Questions / blockers: return vs raise for URL errors (see Open questions). Pipeline order is alias first, then clean, which is why the whitelist needs no `x.com`.
- Next: Phase 1, item 4 (host → service key with tldextract).

### 2026-11-22: Phase 0, tooling skeleton
- Done: `uv init --package` (src layout), `requires-python >=3.12`, `.gitignore`, ruff (E,F,I,UP,B), mypy strict, pytest smoke test with `capsys`, pre-commit (ruff + local mypy hook), GitHub Actions CI with a 3.12/3.14 matrix, README. Committed and pushed.
- Learned: venv and `uv`; `src/` layout and editable installs; linter vs formatter; `requires-python` vs `.python-version`; type hints are ignored at runtime, mypy enforces them; pytest fixtures as dependency injection; git hooks, and `--all-files` only sees tracked files; keeping pre-commit and `uv.lock` versions in sync.
- Questions / blockers: none. CI result was reported green by the owner.
- Next: Phase 1, error codes enum.

### 2026-11-22: Study of cobalt (done in the cobalt repo)
- Done: a 10-chunk study of cobalt's API (what it does, architecture, API contract, URL pipeline, extractors, action decision, tunnels and security, media processing, ops, Python design). Set up these mentor docs.
- Learned: the two-phase design (`POST /` thinks, `/tunnel` streams); a pure core with impure edges; tunnel crypto; containers vs codecs. A summary is in `docs/cobalt-notes.md`.
- Questions / blockers: the code-ownership split (see above).
- Next: Phase 0.
