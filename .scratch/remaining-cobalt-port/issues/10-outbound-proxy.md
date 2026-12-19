# 10: Outbound proxy variables

Status: done (2026-12-19)

**Mode:** [known pattern] Claude writes it, the owner reviews

**Parent:** `../spec.md`

**What to build:** cobalt sends outgoing requests through `HTTP_PROXY`, `HTTPS_PROXY` and `NO_PROXY` (`undici` `EnvHttpProxyAgent`, `core/api.js:340-348`). httpx does this by default (`trust_env`), but nothing tests it, and the internal tunnel to `127.0.0.1` must not go through the proxy. Verify, fix, and test. Note cobalt refuses `FREEBIND_CIDR` together with a proxy (`env.js:174`); ticket 05 must keep that rule.

**Blocked by:** None

## Acceptance criteria

- [x] A test starts a local fake proxy and shows a service request goes through it
- [x] A test shows the internal tunnel's `127.0.0.1` request does not
- [x] `NO_PROXY` hosts are skipped
- [x] README or the settings doc names the variables
- [x] Parity table row updated; tests, ruff and mypy are green
