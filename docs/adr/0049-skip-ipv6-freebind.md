# 0049: Skip IPv6 freebind

- **Status:** Accepted
- **Date:** 2026-12-19

## Context

An IPv6 prefix describes a range of addresses. For example, `2001:db8:abcd::/64`
fixes the first 64 bits and leaves 64 bits available for selecting an address.
The source address is the local address a remote server sees for the connection.
Binding a socket selects that address. Linux freebind allows a socket to bind to
an address the host has not assigned to an interface.

Cobalt reads `FREEBIND_CIDR` on Linux (`core/env.js:68`). During extraction it
chooses an address and creates a dispatcher, an HTTP connection manager, for the
extractors that accept it (`processing/match.js:38–46`).

```js
requestIP = freebind.ip.random(env.freebindCIDR);
dispatcher = freebind.dispatcherFromIP(requestIP, { strict: false });
```

Cobalt passes `requestIP` to the action planner (`processing/match.js:321–334`)
and saves it in the tunnel record (`stream/manage.js:34`). It recreates the
dispatcher for the remote side of the internal tunnel (`stream/manage.js:139–145`).
Local calls reach that tunnel on `127.0.0.1` (`stream/manage.js:173–174`). Cobalt
refuses to start when `FREEBIND_CIDR` is active and the deprecated
`API_EXTERNAL_PROXY` is set (`core/env.js:96, 174–175`).

The Python port uses HTTPX for remote extraction and media requests. YouTube
extraction uses yt-dlp's own HTTP stack. The internal tunnel is a local endpoint
that fetches media on behalf of ffmpeg.

```text
Startup → validate settings
POST / → extractor → remote service → response with tunnel URL
GET /tunnel → proxy → remote media → streamed response
            ↳ ffmpeg → 127.0.0.1 internal tunnel → remote media → processed response
```

## Decision

Skip per-download IPv6 binding. HTTPX exposes the source address as
`local_address`, but the pinned asynchronous httpcore backend calls
`anyio.connect_tcp()` with that address before applying `socket_options`.
That order is too late for `IPV6_FREEBIND`, which must be set before the socket
binds. yt-dlp also binds through its own connection handlers. [HTTPX transport
documentation](https://www.python-httpx.org/advanced/transports/#http-transport),
[httpcore 1.0.9 backend](https://github.com/encode/httpcore/blob/1.0.9/httpcore/_backends/anyio.py#L98-L123),
[yt-dlp connection helper](https://github.com/yt-dlp/yt-dlp/blob/master/yt_dlp/networking/_helper.py#L202-L214),
[Linux IPv6 socket options](https://github.com/torvalds/linux/blob/master/net/ipv6/ipv6_sockglue.c)

A per-socket implementation would require changes to both network stacks and
connection pools separated by source address. The media transport would also
need to keep its destination checks and verify the certificate for the original
hostname on every new connection. The namespace-wide alternative,
`net.ipv6.ip_nonlocal_bind`, allows all processes in the network namespace to bind
nonlocal IPv6 addresses. Either approach would need end-to-end verification on
a Linux host with a routed IPv6 prefix. [Linux IPv6 sysctl documentation](https://docs.kernel.org/networking/ip-sysctl.html)

Reject any nonempty `FREEBIND_CIDR` at startup so copied cobalt configurations fail
visibly. Give a specific conflict error when an outbound proxy is configured via
`HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`, or cobalt's deprecated
`API_EXTERNAL_PROXY`. An empty setting counts as unset. [HTTPX environment
variables](https://www.python-httpx.org/environment_variables/#proxies)

## Consequences

The port uses the operating system's normal source selection and retains
ADR 0012's tunnel record without `requestIP`. The startup check applies on every
platform, including ones where cobalt ignores `FREEBIND_CIDR`.
