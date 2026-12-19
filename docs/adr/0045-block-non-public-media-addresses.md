# 0045: Block non-public media addresses

- **Status:** Accepted
- **Date:** 2026-12-19

## Context

The public tunnel and the internal tunnel fetch media URLs supplied by upstream services. This includes redirect targets and the segment URLs in an HLS playlist. Cobalt makes these requests without a private-address check. Its proxy calls Undici's `request` with an agent and up to 16 redirects (`stream/proxy.js:21–29`). Its internal tunnel does the same for the media GET (`stream/internal.js:110–118`).

## Decision

Use a dedicated HTTPX client for media requests made by the public proxy, length probes and the internal tunnel. Resolve both IPv4 and IPv6 through the system resolver. Refuse an empty result or any result containing a non-public address. Classify IPv4-mapped IPv6 addresses using the embedded IPv4 address. Check destinations when opening connections so the same policy covers redirects, retries, ranged reads, subtitles, and playlist segments.

On a direct connection, pass only the checked numeric address to the socket backend. Keep the original hostname for the HTTP Host header and TLS certificate verification. This avoids a second hostname lookup between validation and connection. The transport uses an HTTP Core connection pool behind HTTPX's transport adapter.

`ALLOW_LOOPBACK_MEDIA` defaults to false. The pytest suite sets it to true for CDN fixtures. The override allows only loopback addresses, including IPv4-mapped loopback. The separate local connection from ffmpeg to the internal tunnel is unchanged.

## Consequences

A rejected media destination uses the existing upstream connection-error response. The public proxy returns 500 and the internal tunnel returns 502.

The guard preserves `HTTP_PROXY`, `HTTPS_PROXY`, and `NO_PROXY` routing. When an operator-configured outbound proxy applies, the application checks the origin using its local DNS and sends the original hostname to the proxy. The proxy resolves that hostname itself, so the address policy trusts the proxy's network and relies on the operator's proxy to enforce the policy against its own DNS results and connections.

This is a deliberate security addition to the Python port and resolves open question 99.
