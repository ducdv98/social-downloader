# 0004: How the API contract is modelled

- **Status:** Proposed (the owner should review and accept it)
- **Date:** 2026-11-27

## Context
Phase 2 ports cobalt's request schema (`api/src/processing/schema.js`, written in zod),
its response shapes (`createResponse` in `processing/request.js`), and its error codes
(`fail` in `core/api.js`) to pydantic. A one-to-one copy doesn't fit our layered design
(ADR 0001), and some zod and pydantic behaviours differ.

## Options considered
1. **Copy cobalt one-to-one.** The URL would be normalized inside the schema (cobalt uses
   `.transform(normalizeURL)`), option values would be StrEnums, and all error codes would
   go in one enum. That's simple to compare with cobalt, but it puts domain logic inside a
   framework model, and digit values such as `"1080"` need awkward enum names.
2. **Keep the shape check separate from the logic.** The pydantic models only check shape
   and types, the option values are `Literal` type aliases in the domain, and the error
   codes are split by layer.

## Decision
Option 2:
- `api/schemas.py` holds the request model, the response models and the `ApiResponse`
  discriminated union (on `status`). The request model checks that `url` is a non-empty
  string and nothing more. The `alias_url` / `clean_url` / `extract` pipeline runs later,
  in the service layer.
- The option values are `type X = Literal[...]` aliases in `domain/options.py`, so the
  Phase 4 decider can share them without importing pydantic.
- The request model rejects snake_case keys (it validates by alias only) and uses
  `StrictBool`, to match zod's `.strict()` and `z.boolean()`. Strictness is set per field,
  not model-wide: in strict mode, pydantic would reject plain strings for enums when the
  input is a Python dict, which is what FastAPI passes in.
- `ErrorCode` (domain) keeps the pipeline errors. `ApiErrorCode` (`api/errors.py`) holds
  the web-layer errors (`link.missing`, `invalid_body`, `generic`, `fetch.critical.core`).
  The `error.api.` prefix is added only in `api/errors.py`.

## Consequences
- The domain stays free of pydantic, and the option types are checked by mypy
  (`--strict-equality` catches typos).
- A malformed URL that makes `urlsplit` raise `ValueError` is no longer caught by the
  schema, as cobalt's `new URL()` is. `process` in `api/app.py` catches it and returns
  `link.invalid` (see the 2026-11-28 amendment to ADR 0003). For now `process` calls
  the domain directly; a service layer arrives when there is more to orchestrate.
- Two fields need explicit aliases because `to_camel` can't produce cobalt's spelling:
  `youtubeHLS` and `isHLS`. The metadata keys are not camelCase (`album_artist`), so
  `FileMetadata` doesn't use the camelCase base class.

## Amendment (2026-11-30): `GET /` and the resolver seam
- `GET /` keeps cobalt's exact shape, including the top-level `"cobalt"` key
  (`{"cobalt": {version, url, startTime, turnstileSitekey?, services}, "git": {...}}`),
  so existing cobalt clients can read our instance. Like cobalt's `serverInfo`, it is
  built once at startup (a module-level `_INSTANCE_INFO`). Until settings (Phase 7) and
  build info (Phase 8) exist, `url` is `""` and `git` is `{}`, the same as cobalt without
  a `.git` folder. `InstanceInfoResponse` is not part of `ApiResponse`, which only
  describes `POST /` answers.
- `POST /` no longer builds its success response. It asks a `Resolver`
  (`(url, Extracted) -> (status, body)`), chosen by FastAPI `Depends(get_resolver)`.
  Today `get_resolver` returns a stub that answers with a redirect; tests swap in fakes
  with `app.dependency_overrides`, so every response type (`tunnel`, `picker`,
  `local-processing`, errors, critical) is tested through the real route. The real
  extractors (Phase 3) and the extractor registry (Phase 4) plug in behind this seam
  without changing the route. The resolver returns the same `(status, body)` pair as
  `error_response`, so the route stays `_json(*...)` in every branch.

## Amendment (2026-12-01): the real resolver and the services layer
- `Resolver` is now async and takes the request: `(ApiRequest, Extracted) ->
  Awaitable[(status, body)]`. The stub is gone from `api/app.py`; `get_resolver`
  depends on `get_http_client` (the lifespan's shared client) and returns a closure over
  `{"streamable": StreamableExtractor(client)}`. Tests in `tests/test_app.py` install
  their own stub with an autouse fixture.
- The resolver is the translation point between layers: it rejects requests that need a
  tunnel (ADR 0005), turns `ApiRequest` into the domain `ExtractOptions`, calls
  `services.resolve.resolve`, and turns `ExtractResult` / `ExtractError` back into
  `RedirectResponse` / `error_response`. The services layer (cobalt's `match.js`) only
  knows domain types: it picks the extractor (`service.unsupported` when there is none)
  and adds `{"service": key}` to `fetch.fail`, as cobalt does.
- `process` now wraps only `normalize_url` and `extract` in its `try`, so a
  `ValueError` raised deeper (for example by an extractor) can't become `link.invalid`.
