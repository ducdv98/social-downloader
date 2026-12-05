# 0012: The tunnel record and the tunnel link format

- **Status:** Accepted
- **Date:** 2026-12-04

## Context
A tunnel spans two HTTP requests: `POST /` decides a `TunnelPlan`, and a later
`GET /tunnel` must find that plan again. `create_tunnel` saves it encrypted in the
`Store` and returns a signed link; `verify_tunnel` checks the link and gives the
plan back, or a status code. Two things had to be decided: **what is stored**, and
**what the link looks like**.

cobalt stores a `streamData` object (`stream/manage.js:27-48`) with `type`, `urls`,
`service`, `filename`, `headers`, `metadata`, `audioBitrate`, `audioCopy`,
`audioFormat`, `isHLS`, `subtitles`, `requestIP` and `originalRequest`. Its link is
`/tunnel?id&exp&sig&sec&iv`, and the route rejects any other shape with 400
(`core/api.js:295-301`):

```js
const checkBaseLength = id.length === 21 && exp.length === 13;
const checkSafeLength = sig.length === 43 && sec.length === 43 && iv.length === 22;
```

`verifyStream` (`manage.js:287-306`) then answers 401 for a bad signature, 404 for a
missing entry, 404 for an expired `exp` (checked last), and 500 for any exception.

## Options considered
**What is stored**

1. **The `TunnelPlan` alone.** Smallest, but `GET /tunnel` also needs the service
   (for per-service headers, `stream/shared.js:6-26`) and the extractor's headers
   (TikTok's cookie, open question 19), and the plan carries neither.
2. **Everything cobalt stores.** `requestIP` (freebind) and `originalRequest`
   (YouTube's tunnel transplant) belong to features we haven't ported, and
   `metadata` and `subtitles` are only read by ffmpeg (Phase 6).
3. **A `TunnelRecord` that wraps the plan and adds only what streaming needs now.**

**The link**

1. **cobalt's exact lengths.** Impossible without copying its cipher: our GCM nonce
   is 12 bytes (ADR 0011), not CBC's 16.
2. **cobalt's names, separators and signed message, with lengths that follow our
   own values.**

## Decision
**Stored record:** option 3. `domain/tunnel.py`:

```python
@dataclass(frozen=True)
class TunnelRecord:
    plan: TunnelPlan
    service: str
    headers: Mapping[str, str] = field(default_factory=dict)
```

It is serialized with one module-level `TypeAdapter(TunnelRecord)` (`dump_json` /
`validate_json`), then encrypted with AES-256-GCM under a fresh key per tunnel.
`metadata` and `subtitles` are added in Phase 6 as fields with defaults.

**Link:** option 2. `services/tunnel.py` builds `/tunnel?id&exp&sig&sec&iv`:

| Param | Value | Length | cobalt |
|---|---|---|---|
| `id` | `secrets.token_urlsafe(16)` | 22 | 21 (nanoid) |
| `exp` | unix ms, `now_ms + 90 * 1000` | 13 | 13 |
| `sig` | HMAC-SHA256 of `f"{id},{exp},{iv},{sec}"`, base64url | 43 | 43 |
| `sec` | 32-byte AES key, base64url | 43 | 43 |
| `iv` | 12-byte GCM nonce, base64url | 16 | 22 |

base64url is written without `=` padding, as in cobalt. The signed message is built
from the link's **strings**, in cobalt's order (`iv` before `sec`).

`verify_tunnel` returns `TunnelRecord | TunnelRejected` (ADR 0002) in this order:

1. Each value must `fullmatch` its pattern (ASCII classes only), else **400**. This
   is cobalt's route check moved into the service, so it is testable without HTTP.
2. Bad signature (`hmac.compare_digest`), **401**.
3. `exp <= now_ms`, **404**. *Deviation:* cobalt checks expiry last. It needs no
   I/O, so it runs before the store is read; a real link gets 404 either way.
4. No stored entry, **404**.
5. Decryption fails, **500**.
6. The decrypted bytes are not a valid record, **500**.

The time is passed in as `now_ms`, and the store and the HMAC key are passed in,
so the module has no clock and no globals.

## Consequences
- `create_tunnel` awaits `store.set`, which removes cobalt's race (its FIXME at
  `manage.js:50-52`: a fast client could reach `/tunnel` before the entry was saved).
- No 400, 401 or expired link reads the store, so forged or stale links cost no I/O.
  Tests check this with a spy store.
- Because the shape is checked first, the base64url decoding after it can't fail.
- Our links are not interchangeable with cobalt's. Clients only follow the `url` the
  API returned, so this doesn't matter.
- A Redis or network error inside `store.get` or `store.set` is not caught (cobalt
  turns any exception in `verifyStream` into 500); it propagates to the caller, and
  the `GET /tunnel` route (item 4) decides how to answer it.
- Phase 6 must extend `TunnelRecord` (metadata, subtitles), and every new field needs
  a default, or entries stored by an older version would fail validation during a
  rolling deploy. With a 90-second lifespan, that window is short.
