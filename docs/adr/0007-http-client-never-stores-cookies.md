# 0007: The shared HTTP client never stores cookies

- **Status:** Accepted
- **Date:** 2026-12-03

## Context
The app keeps one `httpx.AsyncClient` for all requests (the lifespan, Phase 3). By
default httpx gives every client a cookie jar: it stores each `Set-Cookie` it receives
and sends those cookies on later requests to the same host.

TikTok's page sets cookies such as `tt_chain_token`, and the CDN URL refers to it
(`tk=tt_chain_token`), so step 3c reads them. A test showed the leak: after one TikTok
extraction, the next request (possibly another user's) was sent with
`cookie: tt_chain_token=abc; ttwid=1%7Cq`. One user's session would reach another
user's request, and the result would depend on which request ran first.

cobalt avoids this per extractor: `tiktok.js:11` creates `new Cookie({})` for every
request, and its `fetch` has no shared jar.

## Options considered
1. **Keep the default jar and clear it** (`client.cookies.clear()`) after each
   extraction. Racy: requests run concurrently on the same client, so one request can
   clear or read another's cookies mid-flight.
2. **A new client per extraction.** No shared state, but it throws away the connection
   pool that the shared client exists for.
3. **Give the shared client a jar that refuses every cookie**
   (`CookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))`). The client never
   remembers anything; `response.cookies` is still parsed, because httpx builds a
   separate jar for each response; a `cookie` header passed explicitly is still sent.

## Decision
Option 3, in `create_http_client`. A new jar is built inside the factory for each
client.

## Consequences
- No cookie can carry over between requests or users.
- An extractor that needs cookies reads `response.cookies` itself, sends them with an
  explicit `cookie` header, and returns what the download needs in
  `ExtractResult.headers` (TikTok, 3c). Future extractors (twitter's guest token,
  cobalt's cookie file in `processing/cookie/manager.js`) follow the same rule.
- Tests in `tests/test_http.py` pin this down: the client keeps no cookies, sends none
  on the next request, still parses response cookies, and still sends explicit ones.
