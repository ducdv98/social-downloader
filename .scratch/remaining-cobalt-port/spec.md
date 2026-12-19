# Remaining cobalt port

Status: ready-for-agent

## Problem Statement

All 15 roadmap phases are ticked, and 21 services are ported. The owner asks what is left from cobalt. Reading `docs/ROADMAP.md`, `docs/PROGRESS.md` (open questions 92 to 104) and ADRs 0005, 0008, 0040 and 0041 shows five gaps where our API still behaves differently from cobalt, or behaves like cobalt only on paper:

1. **Picker tunnels.** Pickers give direct CDN links where cobalt gives proxy tunnels (ADR 0008, open question 92). Thumbnails, picker audio, `alwaysProxy` items and GIF items are affected. Bluesky, Instagram and Snapchat pickers are the worst cases: Instagram's thumbnails send `Cross-Origin-Resource-Policy: same-origin`, so a browser may not render them.
2. **Anti-blocking.** Verified in cobalt's source: `FREEBIND_CIDR` (a random IPv6 address from a prefix per request, `stream/manage.js`, `processing/match.js`) and TLS cipher shuffling (`misc/randomize-ciphers.js`: the top 8 ciphers reshuffled every 30 minutes). We have neither. Per-service user agents are already ported (16 extractors send one). Cobalt also reads `HTTP_PROXY`, `HTTPS_PROXY` and `NO_PROXY`; httpx does too, but nothing tests it (ticket 10). The 2026-12-19 live check found Loom, Twitter, Snapchat, Newgrounds, Reddit, Instagram and YouTube blocked from a datacenter IP (open question 100).
3. **Transplant.** Verified: cobalt stores `originalRequest` only for YouTube (`youtube.js:552`). When the internal tunnel's 8 MB chunked reader gets a 403 after at least 3 good chunks, it re-runs the extractor once (`pendingTransplant` stops parallel runs) and swaps the internal tunnel URLs if their count matches. We have no transplant (ADRs 0040 and 0042).
4. **Services without a real-world check.** Eight Phase 11 services and several Phase 12 services were tested only with hand-made pages (open questions 93, 100, 102, 103, 104). YouTube was never seen working live.
5. **Service list: no gap.** Checked against `~/projects/cobalt`: its 21 extractors are all ported, and this checkout has no Xiaohongshu.

SSRF filtering for the internal tunnel (open question 99) is not cobalt behaviour. It is our own hardening, so it is listed separately below.

## Solution

After this work, a client that sends the same request to our API and to cobalt gets the same kind of answer: pickers whose every item the client can open, downloads that survive an expired CDN URL, outbound traffic that can leave through a proxy or a rotating IPv6 address, and every service cobalt lists. The phase ends with a "parity" table in the docs that records, for each cobalt behaviour, whether we match it, deviate on purpose (ADR) or skip it on purpose.

## User Stories

1. As an API client, I want every picker item to be a URL I can open, so that a thumbnail or photo from Instagram or Bluesky renders in my page.
2. As an API client, I want picker thumbnails to go through a proxy tunnel, so that cross-origin resource policy headers do not hide them.
3. As an API client, I want a picker's optional `audio` entry to be a tunnel, so that TikTok slideshow music downloads.
4. As an API client, I want `alwaysProxy: true` to turn every picker photo and video into a tunnel, so that my users' IP addresses never reach the CDN.
5. As an API client, I want an animated GIF inside a picker to come as a converted GIF tunnel when `convertGif` is on, so that I get a real `.gif`.
6. As an API client, I want a Snapchat story picker to use tunnel items, so that its behaviour matches cobalt.
7. As an API client, I want a long download to survive an expired CDN link, so that a 403 in the middle of a stream does not cut my file.
8. As an API client, I want the retry to use the original request, so that a fresh URL comes from the same service and options.
9. As an operator, I want a `FREEBIND_CIDR`-style setting, so that each request leaves from a random address of my IPv6 prefix.
10. As an operator, I want freebind off by default and never applied to `127.0.0.1` calls, so that the internal tunnel keeps working.
11. As an operator, I want to give an IPv6 prefix and have outbound requests use random addresses from it, so that a service does not block one address.
12. As a YouTube user, I want a download whose upstream link expired after several chunks to continue with a fresh link, so that long videos finish.
13. As an operator, I want TLS cipher order to vary like cobalt's, so that our client has no fixed fingerprint. I accept that this may be rejected as not worth it; the decision goes in an ADR.
14. As an operator, I want requests to private and loopback addresses blocked by default in the proxy and internal-tunnel paths, so that a crafted link cannot reach my internal network.
15. As a developer, I want a switch to allow loopback in tests, so that local CDN fixtures still work.
16. As a maintainer, I want the parity table to record that all 21 cobalt services are ported, so that nobody searches for a missing one.
17. As an operator, I want freebind and cipher shuffling to be skippable with an ADR, so that a feature that cannot be done safely is dropped on purpose.
18. As a maintainer, I want every service with only hand-made tests to get one live check with a real link, so that drift like SoundCloud's missing opus preset is found early.
19. As a maintainer, I want blocked services listed with the error code they give, so that a failing live suite tells me what changed.
20. As a maintainer, I want YouTube checked with real cookies, so that the guessed `formats` shape in `domain/youtube.py` is replaced with a recorded one.
21. As a learner, I want a parity table with one row per cobalt behaviour, so that I can see what the port covers.
22. As a learner, I want an ADR for each decision to skip or change something, so that I can later see why.
23. As a maintainer, I want each ticket small enough for one session, so that the pace rule (ADR 0036) still holds.
24. As an operator, I want `/metrics` to count tunnel retries and transplants, so that I can see how often upstream links expire.

## Implementation Decisions

- **Order of work:** (1) parity table, built by reading `~/projects/cobalt/api/src`; (2) picker tunnels; (3) transplant; (4) IPv6 freebind; (5) cipher shuffling, each behind its own ADR that may end in "not done"; (6) SSRF block; (7) live checks.
- **Parity table:** a new section in `docs/cobalt-notes.md`, or a new doc linked from it, one row per cobalt behaviour.
- **Picker tunnels:** reuse `services.tunnel` for creating tunnel URLs and `domain.action` for picker entries (`_picker_entry`). Each picker entry gets a plan, the same way a single result does. Photos and videos redirect unless `alwaysProxy`; thumbnails always proxy; picker audio is always a tunnel; GIFs use the `gif` plan when `convertGif`. Then Snapchat, Bluesky and Instagram switch from direct links to this path, and ADR 0008 and open question 92 are closed.
- **Transplant:** like cobalt, only for YouTube (the only service that sets `originalRequest`). The tunnel record keeps the extractor input; on a 403 in the chunked reader after at least 3 good chunks, `infra.internal_tunnel` re-runs the extractor once (concurrent callers wait for the same run) and swaps the internal URLs only if their count matches. If the re-run fails, the stream ends as it does now.
- **IPv6 freebind:** a setting in `api.settings` for the prefix; the request IP goes into the tunnel record (ADR 0012 left it out) and the outbound request binds a random source address. Needs Linux `IP_FREEBIND` and a local-address option in httpx; if it cannot be done safely, the ADR says so and the item is dropped.
- **Cipher shuffle:** `ssl.SSLContext.set_ciphers` on the shared client, reshuffled every 30 minutes; the ADR decides if it is worth it.
- **SSRF block:** a function in `domain` (pure: is this address private, loopback or link-local?) plus a check in `infra.internal_tunnel` and the proxy path after DNS resolution, with a setting to allow loopback for tests. This is our addition, so the ADR says "not from cobalt".
- **Deviations that stay:** AES-GCM instead of CBC, `compare_digest`, yt-dlp for YouTube, and ADR 0041's table. They do not change.
- No schema change for the API request. The response shapes stay the same; only the URLs inside pickers change.

## Testing Decisions

- A good test sends a request through the public API and checks what a client sees (status, JSON, bytes). It does not check which helper was called.
- **Seams (please confirm):**
  1. `POST /` → `GET /tunnel` through FastAPI's `TestClient` with an extractor result stubbed (existing seam; used in `test_process.py` and the tunnel tests). It covers picker tunnels, `alwaysProxy`, transplant (a local CDN fixture answers 403 on the second Range request, then 206 on the new URL), and the SSRF block.
  2. Extractor tests with respx (existing). They cover the service additions and the user agents.
  3. `tests/live/` (existing, marker `live`) for the real-link checks. No new seam.
- Prior art: `tests/test_tunnel_remux.py` (local CDN fixture), `tests/test_internal_tunnel.py`, `tests/test_review_fixes.py`, `tests/live_links.py`.
- Domain functions (the private-address check) get plain table tests like `tests/test_url.py`.
- Open question 40 (the copied CDN fixture) should be fixed in the first ticket that needs a fourth copy.

## Out of Scope

- cobalt's in-browser processing (libav.js, the `local-processing` flow in the client) and its Svelte web app.
- Languages other than English, themes, analytics, donate and changelog pages.
- Loose ends of the web client (open questions 85, 90, 91).
- Flaky or duplicated test helpers unless a ticket touches them (open questions 40 to 43).
- Rewriting YouTube. The yt-dlp choice (ADR 0042) stays.
- Replacing the memory rate-limit store or the multi-worker design.

## Further Notes

- Mentor rule: picker tunnels, transplant and freebind are new concepts, so each keeps the full big-picture format and the owner writes the code. The service list check, user agents and live checks repeat known patterns, so Claude writes the code and the owner reviews it.
- Cobalt facts above were checked against `~/projects/cobalt/api/src` (service list, `service-config.js`, `stream/manage.js`, `stream/internal.js`, `misc/randomize-ciphers.js`).

## Tickets

- `issues/01-parity-table.md`
- `issues/02-picker-tunnels-core.md`
- `issues/03-picker-tunnels-services.md`
- `issues/04-youtube-transplant.md`
- `issues/05-ipv6-freebind.md`
- `issues/06-cipher-shuffle.md`
- `issues/07-ssrf-block.md`
- `issues/08-real-world-checks.md`
- `issues/09-env-gates.md`
- `issues/10-outbound-proxy.md`

Tickets 09 and 10 were added by the parity table. All tickets except 03 can start now; 03 waits for 02.
