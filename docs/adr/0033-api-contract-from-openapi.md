# 0033: The client's API types are generated from FastAPI's OpenAPI schema

- **Status:** Accepted
- **Date:** 2026-12-15

## Context
The Angular client (ADR 0032) needs TypeScript types for the request body and for every
JSON answer: the five `POST /` responses (a union on `status`), instance info from
`GET /`, and the session answer from `POST /session`. The Python side already defines
all of them as pydantic models in `api/schemas.py`.

cobalt writes its client types by hand in `web/src/lib/types/api.ts` and has no check
that they match the API. They have drifted in at least two places:

- `CobaltServerInfo.git` (lines 105-109) declares `branch`, `commit` and `remote` as
  required strings, but the API leaves them out when there is no `.git` folder.
- `CobaltErrorResponse` (lines 11-20) has no `critical` field, but the API sends
  `critical: true` with its 500 errors.

FastAPI builds an OpenAPI 3.1 document from the pydantic models (`GET /openapi.json`).
On 2026-12-15 ours was not usable as a contract:

1. It had no response schemas. Every route returns a `JSONResponse` through `_json`, so
   FastAPI does not know their shapes; only `ApiRequest` appeared.
2. pydantic leaves a field with a default out of `required`, so `status` (a `Literal`
   with a default) would become `status?: "redirect"` in TypeScript, and narrowing on it
   would break.
3. A field typed `X | None = None` appears as `X | null`, but `_json` dumps with
   `exclude_none=True`, so on the wire the field is missing, never `null`.

## Options considered
1. **Hand-written types, like cobalt,** with a drift check from example files: a pytest
   writes one JSON example per response type, and a Vitest test runs them through the
   client's type guards. No Python changes, but the check only covers what the examples
   happen to contain.
2. **Types generated from the OpenAPI document.** Make the schema describe the real wire
   format, commit a snapshot of it in `web/`, generate TypeScript from the snapshot with
   `openapi-typescript`, and fail CI when either the snapshot or the generated file is
   out of date.

## Decision
Option 2, in two sub-steps:

- **10.2a (Python):** a `json_schema_extra` hook on `ResponseModel` (and `FileMetadata`)
  makes every field with a non-`None` default required, and turns every
  `X | None = None` field into an optional, non-nullable `X`. The JSON routes declare
  their answers with `responses=`: `POST /` and `POST /session` answer their success
  model on 200 and `ErrorResponse` on 400 and 429; `GET /` and `GET /health` answer 200.
  No JSON route sends a 500 today (`critical_response` has no caller yet).
- **10.2b (TypeScript):** the snapshot, the generator, the friendly type names on the
  client side, and the CI checks.

## Consequences
- A change to a response model that the client does not expect fails CI instead of
  failing in the browser.
- `/docs` and `/openapi.json` now describe what the API really sends, which helps any
  other client too.
- The hook assumes schemas are generated with `by_alias=True` (pydantic's and FastAPI's
  default), because it looks fields up by their alias.
- FastAPI still adds an automatic `422` answer to routes with a body, although our
  handler answers `400` (`from_validation_error`). This is a known gap in the schema.
- Deviation from cobalt: cobalt has no contract check at all.
