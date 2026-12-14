# 0027: The rate salt comes from `RATE_SALT`, shared by every worker

- **Status:** Accepted
- **Date:** 2026-12-14

## Context
A rate-limit counter's key is `<rule>:` plus `rate_key(group, salt=...)`, an HMAC
of the client's IP group (ADR 0019). The HMAC hides the IP, so no address is ever
stored. Until now the lifespan made the salt with `secrets.token_bytes(64)`, new in
every process. Since item 3a the counters are in Redis (ADR 0026, 3a amendment),
but two workers, or one process before and after a restart, still computed two
different keys for one client, so each counted on its own (open question 51).

cobalt makes `rateSalt = randomBytes(64)` in the primary process only and sends it
to every worker (`security/secrets.js` lines 4-48):

```js
const generateSalt = () => {
    if (cluster.isPrimary) return randomBytes(64);
    return null;
}
...
worker.send({ rateSalt, streamSalt });
```

So cobalt's workers share one salt, but it is new on every start. uvicorn's
workers have no channel to send each other values, so we can't copy this.

## Options considered
1. **A setting, `RATE_SALT`**, read like `TUNNEL_HMAC_KEY` (ADR 0018); random when
   unset.
2. **Derive the salt from `TUNNEL_HMAC_KEY`** (an HMAC of a fixed label). One secret
   to manage, but rotating the tunnel key silently changes every rate key, and the
   two purposes are tied together.
3. **Keep the salt in Redis**: the first worker creates it with `SET NX`, the others
   read it. Nothing to configure, but whoever can read Redis then has both the
   hashed keys and the salt, and can try all 2^32 IPv4 addresses to get the real
   IPs back, which defeats the hashing.

## Decision
Option 1.

- `Settings.rate_salt: SecretStr | None` reads `RATE_SALT`. `_long_enough` checks it
  together with `tunnel_hmac_key`: at least `HMAC_KEY_MIN_BYTES` (32) bytes of UTF-8,
  because the salt is the key of an HMAC. An empty value is an error, not "unset",
  the same as `TUNNEL_HMAC_KEY`. `SecretStr` and `hide_input_in_errors=True` keep
  it out of reprs and validation errors.
- The lifespan sets `app.state.rate_salt` to the encoded setting, otherwise to
  `secrets.token_bytes(RATE_SALT_BYTES)` (64 random bytes, cobalt's size).
- `compose.yaml` requires it through `${RATE_SALT:?...}`, next to `TUNNEL_HMAC_KEY`;
  `secrets.token_hex(32)` gives 64 characters, so 64 bytes. The two values must
  differ.

## Consequences
- With `API_REDIS_URL` and `RATE_SALT` set, one client has one counter for every
  worker, and the count continues after a restart. Open question 51 is resolved.
  This is stricter than cobalt, whose counters restart with every new salt.
- Without `RATE_SALT` nothing changes: a random salt per process, and a restart
  counts from zero.
- Changing `RATE_SALT` starts every client's count again. That is harmless, so the
  salt can be rotated at any time.
- Anyone who can read the environment (for example `docker inspect`) sees the salt,
  the same as `TUNNEL_HMAC_KEY`. Someone who can only read Redis can't get IPs
  back from the keys.
- Item 3 still needs the server to start several workers (open question 56), and
  each worker still reloads the key file on its own (open question 53).
- Checked on 2026-12-14: tests on two app startups sharing one fake Redis (the
  count goes 19, 18, 17 with `RATE_SALT`, and 19, 19 without it); without
  `RATE_SALT`, `docker compose config` stops with the message from the file. Not
  yet checked live in compose (Docker was not running).
