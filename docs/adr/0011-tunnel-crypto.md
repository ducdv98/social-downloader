# 0011: Tunnel crypto: AES-256-GCM, constant-time HMAC checks, a passed-in HMAC key

- **Status:** Accepted
- **Date:** 2026-12-04

## Context
A tunnel link carries `id`, `exp`, `sig`, `sec` and `iv`; the store keeps the
tunnel's plan encrypted under `sec`, a key that exists only in the URL. Two tools
protect it:

- **Encryption** keeps the stored plan (CDN URLs, the TikTok cookie header, the
  user's IP) unreadable to anyone who can read the store.
- **An HMAC signature** over `id,exp,iv,sec`, made with a server-only key, stops a
  client from forging or editing a link.

cobalt does both, with three weak spots:

| | cobalt | Where |
|---|---|---|
| Cipher | `"aes256"`, Node's alias for **AES-256-CBC** (checked: `getCipherInfo("aes256")` gives `mode: 'cbc'`) | `misc/crypto.js:3` |
| Signature check | `if (ghmac !== String(hmac)) return { status: 401 };`, a plain string comparison | `stream/manage.js:292` |
| HMAC key | `randomBytes(64)` at every process start, sent to workers over Node cluster IPC (`syncSecrets`) | `security/secrets.js:4-49` |

## Options considered
1. **Copy cobalt exactly.** It's simple to compare against, but it keeps all three
   weak spots.
2. **Keep cobalt's design (the key in the URL, ciphertext in the store, an HMAC over
   the link) and fix the three weak spots.**

## Decision
Option 2, in `infra/crypto.py`:

- **AES-256-GCM instead of CBC.** GCM is authenticated: any change to the
  ciphertext, the tag, the nonce or the key makes decryption fail (`InvalidTag`)
  instead of returning altered data. The nonce is 12 bytes (GCM's standard). Every
  tunnel gets a fresh key, so a nonce can never repeat under one key.
- **Exact lengths, checked by us.** `encrypt` and `decrypt` require a 32-byte key and
  a 12-byte nonce. The library alone would accept a 16-byte key (AES-128) and would
  raise `ValueError`, not `InvalidTag`, for a nonce under 8 bytes. `encrypt` raises
  on a wrong length (our own values, so a bug); `decrypt` returns `None` (the values
  come from the URL, so it's an expected failure; ADR 0002).
- **`hmac.compare_digest` instead of `!==`.** It closes the timing leak that lets an
  attacker recover a valid signature byte by byte.
- **The HMAC key is passed in** (`sign(message, *, key)`, at least 32 bytes) instead
  of being random per process. A random-per-start key breaks every live link on a
  restart, and works across workers only through Node's cluster IPC, which uvicorn
  workers and separate machines don't have. Where the key comes from is decided
  outside this module: generated at startup until Phase 7, then read from settings.
- Every key and nonce parameter is keyword-only, because they are all `bytes` and a
  swapped positional call would still type-check.

## Consequences
- The stored ciphertext is 16 bytes longer than the plaintext (the GCM tag).
- With GCM, a wrong `sec` already fails decryption, so the HMAC is partly redundant.
  It stays: it rejects forged links before the store is read, and it keeps cobalt's
  status contract (401 for a bad signature, 404 for an unknown or expired tunnel).
- Our tunnel URLs are not interchangeable with cobalt's. That doesn't matter, because
  clients only ever follow the `url` the API returned.
- Phase 7 must supply a stable HMAC key to every worker and machine (an environment
  variable); until then, a restart breaks live tunnel links, as in cobalt.
