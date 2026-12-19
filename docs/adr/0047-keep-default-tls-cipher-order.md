# 0047: Keep the default TLS cipher order

- **Status:** Accepted
- **Date:** 2026-12-19

## Context

TLS secures an HTTPS connection. During the handshake, the client sends a list of cipher suites, which identify the cryptographic algorithms it supports. An upstream service can use the order of that list as one part of a TLS fingerprint, a profile derived from the client's handshake.

In the Python port, FastAPI starts the shared HTTPX client before serving requests. For a link that requires a fetch, the extractor uses it to reach the upstream service. The handshake occurs when HTTPX opens a new HTTPS connection. A request that reuses an open connection uses the TLS settings negotiated when it opened.

```text
POST / → match link → extractor → shared HTTPX client → upstream service
                          ↓
                    extraction result → response plan → API response
```

Cobalt saves the startup value of `tls.DEFAULT_CIPHERS`, shuffles its first eight entries, and preserves the remaining order. Its loop rejects the original startup order on every run. Two successive shuffles can produce the same non-original order (`misc/randomize-ciphers.js:4–8, 20–28`). Cobalt invokes it at startup and schedules another invocation every 30 minutes (`core/api.js:337–338`). Node 24's documented default starts with three TLS 1.3 suites, including `TLS_AES_256_GCM_SHA384`. [Node.js TLS documentation](https://nodejs.org/download/release/v24.0.0/docs/api/tls.html#modifying-the-default-tls-cipher-suite)

## Decision

Skip cipher shuffling and keep HTTPX's default TLS configuration. HTTPX accepts an `ssl.SSLContext` when creating a client. On the Python versions used in CI, `SSLContext.set_ciphers()` controls suites for TLS 1.2 and earlier. The three TLS 1.3 entries in cobalt's shuffle are outside that API's control. Python also warns that changing ciphers after a context has been used by a connection can produce surprising behavior. [HTTPX SSL configuration](https://www.python-httpx.org/advanced/ssl/#configuring-client-instances), [Python 3.12 TLS 1.3 support](https://docs.python.org/3.12/library/ssl.html#tls-1-3), [Python 3.14 TLS 1.3 support](https://docs.python.org/3.14/library/ssl.html#tls-1-3), [Python `SSLContext` documentation](https://docs.python.org/3.12/library/ssl.html#ssl.SSLContext)

## Consequences

The port keeps library-managed cipher preferences, certificate verification, and connection reuse. It deliberately omits cobalt's 30-minute cipher-order change.
