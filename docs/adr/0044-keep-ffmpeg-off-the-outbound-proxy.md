# 0044: Keep ffmpeg off the outbound proxy

- **Status:** Accepted
- **Date:** 2026-12-19

## Context

Cobalt configures its JavaScript HTTP client with an `EnvHttpProxyAgent` and lets ffmpeg inherit the API process environment (`core/api.js:340–350`, `stream/ffmpeg.js:72–78`). The Python port uses HTTPX for service and media requests. ffmpeg opens a separate connection to the internal tunnel on `127.0.0.1`. The regression test shows that ffmpeg honors lowercase `http_proxy` and sends that loopback request to the configured proxy when `NO_PROXY` is unset.

## Options considered

1. Add `127.0.0.1` to the ffmpeg subprocess's `no_proxy`. This depends on ffmpeg's bypass parsing and still gives the subprocess the proxy settings.
2. Remove proxy addresses from the ffmpeg subprocess environment. Every ffmpeg HTTP input is served through the internal tunnel, which fetches remote media with HTTPX.

## Decision

Omit `HTTP_PROXY`, `HTTPS_PROXY`, and `ALL_PROXY` in any casing when starting ffmpeg. Both service and media clients use HTTPX's environment-based routing, with cobalt's Undici fallback to `HTTP_PROXY` for HTTPS when `HTTPS_PROXY` is unset. A matching `NO_PROXY` rule takes precedence for either scheme. The port supports the standard variables and leaves cobalt's deprecated `API_EXTERNAL_PROXY` alias unsupported.

## Consequences

ffmpeg connects directly to the internal tunnel even with `NO_PROXY` unset. The proxy receives the upstream service and media requests according to HTTPX's proxy and bypass rules. Operators can set `NO_PROXY` for upstream hosts that need a direct connection.
