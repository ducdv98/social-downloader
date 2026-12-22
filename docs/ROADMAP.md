# Roadmap

Each phase lists a **goal**, the **concepts** it teaches, the cobalt **reference** files, and the **done when** checklist.
Take one batch per session (ADR 0036). Tick boxes as you go.

---

## Phase 0: Tooling and project skeleton

**Goal:** an empty but professional Python project in which lint, type checks and tests all run.
**Concepts:** virtual environments, `pyproject.toml`, packages vs modules, `src/` layout, linting, static typing, CI.

- [x] `git init`, `.gitignore`, `uv init` with a `src/` layout
- [x] ruff (lint + format) configured in `pyproject.toml`
- [x] mypy in strict mode configured
- [x] pytest runs, with one trivial passing test
- [x] pre-commit hooks (ruff, mypy)
- [x] GitHub Actions CI: lint, types, tests
- [x] README: how to set up and run the checks

## Phase 1: URL pipeline (pure domain)

**Goal:** turn a raw URL into `(service, matched params)` or a typed error, with no network access.
**Concepts:** `urllib.parse`, `re` named groups, pure functions, `StrEnum`, dataclasses, `pytest.mark.parametrize`.
**Reference:** `api/src/processing/url.js`, `service-config.js`, `service-patterns.js`.

- [x] Error codes as an enum (`link.invalid`, `link.unsupported`, `service.disabled`)
- [x] `alias_url`: youtu.be, x.com → twitter.com, etc. (only the youtube and twitter cases so far; the rest arrive with their services)
- [x] `clean_url`: strip the query (with a per-service whitelist), hash, port, credentials and trailing slash (whitelist covers youtube and twitter only)
- [x] Host → service key (tldextract), plus subdomain and TLD checks (youtube and twitter configs only so far)
- [x] Pattern table and matcher (first match wins)
- [x] Per-service param testers (youtube and twitter only so far)
- [x] 50+ parametrized test cases taken from real links

## Phase 2: API contract

**Goal:** `POST /` validates the request and returns typed responses. Extraction is still stubbed.
**Concepts:** FastAPI, pydantic v2 (`extra="forbid"`, defaults, discriminated unions), exception handlers, dependency injection, `TestClient`.
**Reference:** `api/src/core/api.js`, `processing/schema.js`, `processing/request.js`, `docs/api.md`.

- [x] Request model mirroring cobalt's schema (only `url` required)
- [x] Response models: `redirect | tunnel | picker | local-processing | error`
- [x] Error mapping: dotted code, `context`, HTTP 400/500 (mapping functions plus FastAPI exception handlers in `api/app.py`)
- [x] Accept/Content-Type checks and a body size limit
- [x] `GET /` returns instance info
- [x] API tests covering every response type (using stubbed data)

## Phase 3: First extractor (redirect only)

**Goal:** a real streamable.com link returns a working `redirect` response.
**Concepts:** `async`/`await`, httpx `AsyncClient`, app lifespan, JSON parsing, timeouts.
**Reference:** `processing/services/streamable.js`, `processing/match.js`.

- [x] `Extractor` Protocol and `ExtractResult` model
- [x] Shared httpx client created in the app lifespan
- [x] Streamable extractor
- [x] Integration test with a recorded response (respx)
- [x] End-to-end check with `curl`

## Phase 4: Extractor framework and action decider

**Goal:** a plugin registry, a pure action decider, and 3+ services.
**Concepts:** Protocols, registries, the strategy pattern, decision tables, scraping embedded JSON, token caching.
**Reference:** `processing/match-action.js`, `services/tiktok.js`, `services/twitter.js`, `processing/cookie/`.

- [x] Extractor registry (service key → extractor)
- [x] `decide(result, options) -> Plan`, pure, with a matrix of tests
- [x] TikTok extractor (page-embedded JSON): 3a service config, 3b video result, 3c cookies/headers, 3d short links, 3e-1 audio, 3e-2 h265, 3e-3 subtitles and 5c photo posts (a picker) done
- [x] Twitter extractor through the syndication API: 4a guest token, 4b-1 syndication token, 4b-2 syndication media list, 4c one item to a result, 5b several items answer a picker. GraphQL `TweetDetail` + retry is deferred (it answers 404 anonymously, ADR 0010); cards, HLS subtitles and `needsFixing` stay open (questions 26 and 28)
- [x] Picker responses (multiple media items): 5a domain and resolver, 5b Twitter, 5c TikTok photo posts with a planned background track; no `thumb` or `audio` in the answer until Phase 5 (ADR 0008)
- [x] Filename builder: Half A, names that follow the action, carried in the plan (ADR 0009); filename styles (`create-filename.js`) moved to Phase 9

## Phase 5: Tunnels

**Goal:** `tunnel` responses stream bytes through our server, with signed, expiring links.
**Concepts:** HMAC, AES-GCM, constant-time comparison, TTL stores, Redis, `StreamingResponse`, backpressure.
**Reference:** `api/src/stream/manage.js`, `stream/proxy.js`, `misc/crypto.js`, `security/secrets.js`, `store/`.

- [x] `Store` Protocol with memory and Redis implementations
- [x] Crypto helpers: AES-GCM encrypt/decrypt, HMAC sign/verify (`compare_digest`) (ADR 0011)
- [x] `create_tunnel` and `verify_tunnel` with tests for tampering, expiry and missing entries (ADR 0012)
- [x] `GET /tunnel` proxy streaming with the required upstream headers (proxy only; ffmpeg plans wait for Phase 6)
- [x] Client disconnect cancels the upstream request (the CDN response is always closed; `_ProxyResponse` with `finally` + an anyio shield)

## Phase 6: Media processing

**Goal:** merge, remux, mute, audio extraction and GIF conversion via ffmpeg, streamed with no temp files.
**Concepts:** containers vs codecs, `asyncio.create_subprocess_exec`, pipes, cancellation and cleanup, semaphores.
**Reference:** `api/src/stream/ffmpeg.js`, `stream/internal.js`, `core/itunnel.js`, `stream/shared.js`.

- [x] ffmpeg runner (stdout pipe → response, kill on disconnect) (ADR 0013)
- [x] Merge (video + audio, `-c copy`) and remux (ADR 0014)
- [x] Mute and audio extraction (copy or re-encode, bitrate) (ADR 0016)
- [x] GIF conversion
- [x] Concurrency cap (`asyncio.BoundedSemaphore`, ADR 0017) and an estimated content length
- [x] Tests with real ffmpeg on tiny sample files (already covered by the per-plan local CDN tests; remaining gaps in open question 43)

## Phase 7: Ops and security

**Goal:** production concerns: auth, rate limits, config, logs and metrics.
**Concepts:** middleware, pydantic-settings, JWT, rate-limit algorithms, structured logging, Prometheus.
**Reference:** `security/api-keys.js`, `security/jwt.js`, `security/turnstile.js`, `core/env.js`, `store/redis-ratelimit.js`.

- [x] Settings from environment variables (disabled services, API URL, tunnel lifespan, ffmpeg cap and binary, HMAC key; ADR 0018; duration limit deferred, see open question 47)
- [x] Rate limiting per IP (IPv6 grouped by /56; `POST /` and `GET /tunnel`, memory store per process until Phase 8; ADR 0019)
- [x] API-key auth with per-key limits (key file from `API_KEY_URL` reloaded every 900 s, `API_AUTH_REQUIRED`, per-key limit, IPs, User-Agents and services; ADR 0020)
- [x] Optional session JWT (built with the standard library; Turnstile, `POST /session` with its own limit, the `Bearer` check on `POST /` skipped for an accepted key; ADR 0021)
- [x] structlog JSON logs (no request logs, uvicorn's access log off, the `social-downloader` entry point; ADR 0022) and a liveness-only `GET /health` (ADR 0023)
- [x] CORS (`CORS_WILDCARD`, `CORS_URL`; Starlette's `CORSMiddleware` built from the settings, outside every check; open questions 44 and 50; ADR 0024)
- [x] Prometheus metrics (deferred on 2026-12-12; the proposal was open question 54; done in item 12.5 on 2026-12-19, ADR 0043)

## Phase 8: Deploy

**Goal:** run it like a real service.
**Concepts:** Docker multi-stage builds, non-root containers, uvicorn workers, shared state across workers.

- [x] Dockerfile (with ffmpeg, a non-root user and a healthcheck; ADR 0025)
- [x] docker-compose with Redis (tunnel records in Redis through one shared client; ADR 0026)
- [x] Multiple workers sharing secrets and state through Redis and config (3a: rate-limit counters in Redis; 3b: shared rate salt from `RATE_SALT`, ADR 0027; 3c: `API_INSTANCE_COUNT` workers through uvicorn's supervisor and an app factory, ADR 0028)
- [x] Load-test smoke check (`python -m social_downloader.loadcheck`, ADR 0029; it found the missing `TCP_NODELAY` with several workers, fixed in the ADR 0028 item 4 amendment)

## Phase 9: Hard extractors (closed)

**Status:** closed on 2026-12-19 after item 1. Its open items moved to Phases 11 and 12 (ADR 0036), where each shared feature arrives together with the first service that uses it.
**Reference:** `services/facebook.js`.

- [x] Facebook (page HTML, `browser_native_hd_url` / `browser_native_sd_url` → redirect; `fb.watch` and `?v=` aliases; short links; cobalt `services/facebook.js`). Added and done on 2026-12-15 as a warm-up before the hard services: 9.1a path percent-encoding (ADR 0003 amendment), 9.1b config and aliases, 9.1c extractor (ADR 0030), 9.1d `fb.watch` short links (ADR 0031)

## Phase 10: Web client (Angular)

**Status:** done on 2026-12-17 (started 2026-12-15). It ran before the rest of Phase 9 (ADR 0032).
**Stack:** Angular 22 or newer (standalone, zoneless, strict TypeScript, Vitest), pnpm, and UI SDK (`@ui-sdk/angular` with `@ui-sdk/core`, unstyled components, beta) for the UI parts (ADR 0032, 2026-12-15 amendment).
**Goal:** a browser app in `web/` that does for our API what cobalt's web app does for its own: paste a link, pick a mode, and get the file (redirect, tunnel or picker), with the settings kept in the browser.
**Concepts:** TypeScript (strict mode, union types, narrowing on a discriminant field), Node and pnpm, the Angular CLI, standalone components and templates, signals, dependency injection and services, `HttpClient` and interceptors, RxJS basics (`Observable`, `timeout`, `catchError`), the Router, forms, `localStorage`, CORS seen from the browser, unit tests with `HttpTestingController`, static builds served by nginx, Content Security Policy.
**Reference:** cobalt `web/src/lib/api/` (`api.ts`, `server-info.ts`, `api-url.ts`, `session.ts`, `saving-handler.ts`), `web/src/lib/download.ts`, `web/src/lib/types/api.ts`, `web/src/lib/state/settings.ts`, `web/src/lib/settings/defaults.ts`, `web/src/components/save/Omnibox.svelte`, `web/src/components/dialog/PickerDialog.svelte`, `web/i18n/en/error.json`, `web/svelte.config.js` (static build, CSP).

- [x] 10.1 Skeleton (done on 2026-12-15; the demo page in `app.html` stays until 10.4 replaces it): 10.1a the Angular 22 workspace in `web/` from `ng new` (no SSR, zoneless, routing, Vitest), the placeholder page replaced, tests and build green; 10.1b ESLint (angular-eslint) and a Prettier check; 10.1c the API base URL as build-time configuration (cobalt's `WEB_DEFAULT_API`); 10.1d a `web` job in GitHub Actions (lint, format check, test, build) and a README section
- [x] 10.2 API contract in TypeScript: the request body, the five `POST /` responses as one union on `status`, instance info and the session answer (cobalt `lib/types/api.ts`); decide hand-written vs generated from FastAPI's `/openapi.json`, and how a drift between the two sides is caught (done on 2026-12-15: generated from `/openapi.json`, ADR 0033; 10.2a `wire_schema` and `responses=`; 10.2b the `web/openapi.json` snapshot, `openapi-typescript`, `contract.ts` and the CI check)
- [x] 10.3 API service: `GET /` instance info cached per API origin; `POST /` with `Accept` and `Content-Type: application/json` and a 20 s timeout; network failures mapped to `error.api.unreachable` and `error.api.timed_out` (cobalt `api.ts`, `server-info.ts`, `api-url.ts`); tests with `HttpTestingController` (done on 2026-12-17: `web/src/api/api.service.ts`; the Observable never errors, RxJS `timeout()`, `redirect: 'manual'`; the session retry and the Turnstile reloads stay in 10.8)
- [x] 10.4 Save page, the first UI SDK step (install `@ui-sdk/angular` and `@ui-sdk/core`, import `@ui-sdk/core/web.css`): the link box (http/https check, 512-character cap, paste from the clipboard, Enter submits, Escape clears), the mode switcher (auto, audio, mute), the button states (idle, think, check, done, error), and the `#<url>` prefill (cobalt `Omnibox.svelte`, `state/omnibox.ts`; done on 2026-12-17: 10.4a UI SDK and `save/link.ts`, 10.4b `SavePage` and `save/save-state.ts` with 10.4c folded in; the status mapping is the temporary `finalState` until 10.5)
- [x] 10.5 Saving handler: one function that dispatches on `status`: `error` shows a message; `redirect` opens the URL; `tunnel` probes with `&p=1` first (our `GET /tunnel` already answers it), then opens; `picker` shows a picker dialog; `local-processing` shows "not supported", because our API never sends it yet (ADR 0005) (cobalt `saving-handler.ts`, `download.ts`; done on 2026-12-17 together with 10.6: `SavingHandler`, `Downloader`, `SaveDialogView` and `ApiService.probeTunnel`)
- [x] 10.6 Error messages: error code to English text with `context` filled in (cobalt `i18n/en/error.json`), our own `error.api.service.tunnel_unsupported` included; other languages are out of scope (done on 2026-12-17: `web/src/save/errors.ts`; `tests/test_web_error_messages.py` checks that every server code has a text)
- [x] 10.7 Settings: defaults, kept in `localStorage` with a schema version, a settings page (video, audio, filenames, metadata, instance URL, API key), and the request body built from them (cobalt `state/settings.ts`, `settings/defaults.ts`, `lib/settings/lazy-get.ts`; done on 2026-12-17: `web/src/settings/`, only the settings the server acts on, so no filenames or metadata, ADR 0034)
- [x] 10.8 Auth from the client: `Authorization: Api-Key <key>` from the settings (done on 2026-12-17 with 10.7, ADR 0034); a session token from `POST /session` cached until it expires, sent as `Bearer`, with one retry after `error.api.auth.jwt.invalid` (cobalt `session.ts`, `api.ts`); the Turnstile widget is a stretch (done on 2026-12-17: the session half with the Turnstile widget in `web/src/auth/`, ADR 0034 amendment)
- [x] 10.9 Deploy: the production build served by nginx in its own image, a `web` service in `compose.yaml`, `CORS_URL` set to the web origin (ADR 0024), and a Content Security Policy (cobalt `svelte.config.js`) (done on 2026-12-17: `web/Dockerfile`, `web/nginx/`, the CSP as a header, `CORS_URL=http://localhost:8080`, ADR 0035)
- [x] 10.10 End-to-end smoke test in a real browser against the compose stack (Playwright): paste a streamable link, get the file (done on 2026-12-17: `web/e2e/smoke.e2e.ts`; the offline part runs in the CI `e2e` job, the Streamable part with `E2E_ONLINE=1`, ADR 0035)

**Out of scope for now:** cobalt's in-browser processing (libav.js workers, the processing queue, the remux page), languages other than English, themes, analytics, and the about, donate and changelog pages. Revisit them after Phase 10.

---

## Phase 11: Easy services and their shared features

**Status:** done (ADR 0036, ADRs 0037 to 0039).
**Goal:** most of cobalt's simple services work, and each shared feature arrives with the first service that uses it, so nothing is built before something calls it.
**Pace:** one batch per session. For a service that repeats a known pattern, Claude writes the code and tests after a short context, and the owner reviews them. A new concept (filename styles, duration limits, cookies, merging a separate audio track) keeps the full mentoring format, and the owner writes that part (ADR 0036).
**Concepts:** string templates and sanitising filenames, `datetime` and durations, reading JSON files at startup, cookie jars and `Set-Cookie`, OAuth client credentials.
**Reference:** `processing/create-filename.js`, `processing/cookie/` (`manager.js`, `cookie.js`), `core/env.js` (`durationLimit`), `services/pinterest.js`, `tumblr.js`, `newgrounds.js`, `ok.js`, `twitch.js`, `loom.js`, `snapchat.js`, `bilibili.js`, `reddit.js`.

- [x] 11.1 Filename styles: `filenameStyle` (`classic`, `basic`, `pretty`, `nerdy`) and `filenameAttributes` (cobalt `create-filename.js`, ADR 0009 Half B), proven by Pinterest (photo or video redirect), Tumblr and Newgrounds (both set filename attributes and can be audio only)
- [x] 11.2 Duration limit (`DURATION_LIMIT`, open question 47, `content.too_long`), proven by OK, Twitch (clips) and Bilibili (separate video and audio tracks → merge); then Loom and Snapchat (a picker for stories)
- [x] 11.3 Cookies from a file (`COOKIE_PATH`, cobalt `processing/cookie/`: a JSON file of cookies per service, updated from `Set-Cookie` answers), proven by Reddit (OAuth token, separate audio track → merge)

## Phase 12: Hard services and operations

**Goal:** the remaining services, including the ones that need HLS, plus the operational items left from Phases 7 and 9.
**Concepts:** HLS playlists (`m3u8`) and segments, an internal tunnel that feeds ffmpeg through our own server, `Range` requests in chunks, client emulation, scheduled CI jobs, Prometheus metrics.
**Reference:** `stream/internal-hls.js`, `stream/internal.js`, `core/itunnel.js`, `services/rutube.js`, `dailymotion.js`, `soundcloud.js`, `vimeo.js`, `vk.js`, `bluesky.js`, `instagram.js`, `youtube.js`.

- [x] 12.1 HLS support and the internal tunnel for ffmpeg inputs (cobalt `core/itunnel.js`, `stream/internal.js`, `stream/internal-hls.js`: headers and 8 MB `Range` chunks in Python, retry after 403, no cookies in ffmpeg's arguments; replaces `-headers`, ADR 0014), proven by Rutube and Dailymotion
- [x] 12.2 SoundCloud, Vimeo, VK and Bluesky (HLS, subtitles, pickers)
- [x] 12.3 Instagram (several fallbacks, cookies, pickers)
- [x] 12.4 YouTube: research first (a library such as `yt-dlp` internals or `pytubefix` vs a port of cobalt's `youtubei.js` use) and record the choice in an ADR, then the extractor (**chosen: yt-dlp as a library, selection stays ours, ADR 0042**)
- [x] 12.5 Operations: a live test suite run on a schedule (one real link per service), and Prometheus metrics (open question 54)

## Phase 13: Parity with cobalt

**Goal:** close the gaps listed in `docs/cobalt-parity.md`. Spec and tickets: `.scratch/remaining-cobalt-port/`.

- [x] 13.1 Parity table (`docs/cobalt-parity.md`)
- [x] 13.2 Picker items as tunnels (2026-12-19, ADR 0008 superseded)
- [x] 13.3 Bluesky, Instagram and Snapchat pickers use tunnels
- [x] 13.4 Transplant for YouTube (ADR 0048)
- [x] 13.5 IPv6 freebind (source binding skipped, proxy conflict rejected at startup, ADR 0049)
- [x] 13.6 TLS cipher shuffling (skipped by decision, ADR 0047)
- [x] 13.7 Private-address (SSRF) block (ADR 0045)
- [x] 13.8 Live checks from the current runner (2026-12-19)
  - [ ] Owner-credential checks and YouTube format recording. Newgrounds and Snapchat also need a reachable network (ticket 08).
  - [ ] Verify a Bilibili download through the chunk reader (ticket 08).
- [x] 13.9 Env gates: `FORCE_LOCAL_PROCESSING`, `ENABLE_DEPRECATED_YOUTUBE_HLS`, `YOUTUBE_ALLOW_BETTER_AUDIO`, `PROCESSING_PRIORITY` (ADR 0046)
- [x] 13.10 Outbound proxy variables (`HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY`) and direct ffmpeg loopback (ADR 0044)
- [x] 13.11 YouTube from a datacenter IP: yt-dlp limited to the `visionos` client, because the default TVHTML5 URLs answer 403 (2026-12-19, ADR 0051, amends 0042)
  - [ ] Check VisionOS on made-for-kids, age-restricted, live and long videos, on a second IP, and without Node.
  - [ ] Report a stream rejected upstream as an error with a log line, not an empty HTTP 500.

## Phase 14: Web client local processing

**Goal:** the web client runs `local-processing` answers in the browser, like cobalt's. Spec and tickets: `.scratch/web-local-processing/`.
**Concepts:** web workers, WebAssembly (libav.js), OPFS, Content Security Policy for workers and wasm, cross-origin isolation and why we skip it.

- [x] 14.1 `localProcessing` setting and request field
- [x] 14.2 Remux in the browser: `LocalProcessor` port, fetch and ffmpeg workers, storage, CSP and nginx, e2e (ADR 0050)
- [x] 14.3 Merge, mute and metadata arguments
- [x] 14.4 Failure messages, worker start check and cancel
- [x] 14.5 Audio extraction, gif (encode build) and subtitles
- [x] 14.6 Docs: ADR 0035 amendment, parity table, this phase

## Phase 15: Web client icons

**Goal:** the web client has icons in its controls and its own app icon. Spec and tickets: `.scratch/web-icons/`.
**Concepts:** generating typed code from a package, inline SVG, reduced motion, favicons and the web app manifest.

- [x] 15.1 Tabler icons: generator, `app-icon` component, icons in the controls and navigation
- [x] 15.2 App icon: original logo, favicon, Apple touch icon, manifest, page title

