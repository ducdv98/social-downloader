# 0015: TikTok page requests send our own user agent, not a browser one

- **Status:** Accepted
- **Date:** 2026-12-06

## Context
Since 2026-12-05, every anonymous TikTok page request from this machine has been
answered with a 1,462-byte `SlardarWAF` challenge page ("Please wait...") instead
of the video page, so the extractor finds no `__UNIVERSAL_DATA_FOR_REHYDRATION__`
script and returns `fetch.fail` (open question 35). The page is a proof-of-work
puzzle that a browser solves with JavaScript (`waf-aiso/dd9808.js`: find `i` with
`sha256(a + str(i)) == c`, store the answer in a `_wafchallengeid` cookie, reload).

cobalt has no answer to this in its code. Upstream `tiktok.js` (unchanged since
July 2025; the checkout matches `origin/main`, `a636575b`) fetches the page once
with the browser user agent (`genericUserAgent`, `config.js:9`). Sent from this
machine with Node's `fetch`, cobalt's exact request got the same challenge page.

The cobalt repository explains it:
- **PR #1514** ("api/tiktok: use cobalt user agent", 2026-02): "The generic user
  agent seems to get challenged a lot on datacenter IPs; using any other UA that
  doesn't contain "Mozilla/5.0" works completely fine." It replaces
  `genericUserAgent` with `cobaltUserAgent` (`config.js:10`,
  `cobalt/<version> (+https://github.com/imputnet/cobalt)`) on both TikTok
  requests. Its author closed it without a merge on 2026-03-31.
- **Issue #1505:** self-hosters fixed their instances by applying #1514 and
  building their own image.
- **Issue #1461:** a maintainer: "works on cobalt.tools, so if you are running the
  docker image, then it's probably a problem with your IP reputation".

Checked from this machine on 2026-12-06:

| Request | User agent | Result |
|---|---|---|
| TikTok page, 2 posts | browser (`GENERIC_USER_AGENT`) | 1,462-byte challenge |
| TikTok page, 2 posts | `cobalt/11.7 (+https://github.com/imputnet/cobalt)` | 437 KB real page, 4 cookies |
| CDN video (`v16-webapp-prime`), with the page's cookie | either | `206 video/mp4` |
| CDN video, no cookie | either | `403` |

## Options considered
1. **Our own user agent on the page requests (PR #1514).** One constant, no new
   code path. It relies on a WAF rule that TikTok can change at any time.
2. **Solve the proof-of-work puzzle.** Deliberately defeats TikTok's bot check,
   which may break its terms of service; fragile, because the script can change
   without notice; and a big deviation from cobalt. Not chosen.
3. **Keep upstream cobalt's behaviour and rely on the network** (a proxy through
   `HTTPS_PROXY`, which httpx already reads with `trust_env=True`, the same as
   cobalt's `EnvHttpProxyAgent`, `core/api.js:347`). Needs a cleaner IP; it doesn't
   help a VPS or a home connection with a bad reputation.

## Decision
Option 1, a deliberate deviation from upstream cobalt that follows its unmerged
PR #1514:
- `APP_USER_AGENT` in `infra/http.py`:
  `social-downloader/<version> (+https://github.com/ducdv98/social-downloader)`,
  with the version from `importlib.metadata`, like `GET /`.
- The TikTok extractor sends it on the page request and on the short link
  request (`_SHORT_LINK_USER_AGENT`, cobalt's browser user agent cut before
  `" Chrome/1"`, is gone). The short link request is changed as in #1514; it is
  not checked live, because no valid short link has been seen yet (open
  question 20).
- The tunnel keeps `GENERIC_USER_AGENT` in `upstream_headers` (cobalt's
  `itunnel.js`): the CDN accepts either user agent and checks only the cookie.
- Twitter keeps `GENERIC_USER_AGENT`; it isn't challenged.

## Consequences
- Live on 2026-12-06: `POST /` gives a `tunnel` for the `fatfatmillycat` video and a
  10-photo `picker` for the `matryoshk4` post; the tunnel streams a playable MP4
  (h264 576×1024 plus aac, 8.06 s). Open question 35 is resolved.
- `test_app_user_agent_is_not_browser_like` (`tests/test_http.py`) fails if
  `"Mozilla/5.0"` comes back into `APP_USER_AGENT`.
- Recording a new TikTok fixture needs `APP_USER_AGENT` too
  (`tests/fixtures/tiktok/trim.py`).
- If TikTok starts challenging non-browser user agents, the next step is option 3
  (a proxy). Option 2 needs a new ADR and the owner's explicit decision.
