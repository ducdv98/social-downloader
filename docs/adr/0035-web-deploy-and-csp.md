# 0035: The web client is served by nginx with a Content Security Policy header, and tested end to end

- **Status:** Accepted
- **Date:** 2026-12-17

## Context
Items 10.9 and 10.10 deploy the web client next to the API and test the whole stack from a
real browser. The client is static files (`pnpm build`), with one client route
(`/settings`) that must survive a reload, and it keeps an API key in `localStorage`
(ADR 0034, open question 82), so the page should load nothing it doesn't need.

cobalt ships no image for its web app: `web/wrangler.jsonc` deploys the build to
Cloudflare (`"not_found_handling": "404-page"`, with SvelteKit's `fallback: '404.html'` as
the SPA fallback). Its CSP (`svelte.config.js:46-90`, `mode: "hash"`) is a `<meta>` tag:
`default-src 'none'`, `script-src 'self' challenges.cloudflare.com` plus hashes of its
inline scripts, `style-src 'self' 'unsafe-inline'`, `img-src * data:`, `connect-src *`,
`frame-src 'self' challenges.cloudflare.com` and `frame-ancestors 'none'`. The CSP spec
ignores `frame-ancestors` in a `<meta>` tag, so that last directive has no effect.

Our production build wrote one inline script into `index.html`: Angular's critical-CSS
inlining (Beasties) loads the stylesheet with `media="print"` and switches it back with a
small `<script>`.

## Decision
1. **An nginx image of its own** (`web/Dockerfile`): a Node 24 stage builds with the locked
   pnpm and `--define WEB_DEFAULT_API` from a build argument; the runtime stage is
   `nginxinc/nginx-unprivileged:1.29-alpine` (uid 101, port 8080, pid and temp files in
   `/tmp`), so compose runs it `read_only` with a `tmpfs` on `/tmp`, and a `wget`
   healthcheck. `web/nginx/default.conf`: content-hashed `.js` and `.css` files are cached
   for a year (`immutable`) and a missing one is a 404; every other path falls back to
   `index.html` with `Cache-Control: no-cache`.
2. **The CSP is an HTTP header**, not a `<meta>` tag, so `frame-ancestors 'none'` works. The
   headers live in `web/nginx/security-headers.conf`, included in every location, because
   nginx drops the server's `add_header` lines in a location that has its own (a break
   that moved them to the server level failed the tests).
3. **No inline scripts**: `inlineCritical: false` in the production build, so `script-src`
   is `'self' https://challenges.cloudflare.com` with no hashes to keep in step.
4. **`img-src 'self' https: data:`** instead of `*`: picker thumbnails come from https CDNs,
   and http images would be blocked as mixed content on an https deploy anyway.
5. **`connect-src *`**, as in cobalt: a user may pick any instance (ADR 0034). The CSP
   therefore can't stop a running script from sending the key away; it keeps foreign
   scripts from loading in the first place.
6. **`style-src 'self' 'unsafe-inline'`**, as in cobalt: Angular injects component styles as
   `<style>` elements at runtime (a break without `'unsafe-inline'` was reported as
   `style-src-elem blocked inline`). Nonces would need nginx to rewrite every response.
   The rest: `default-src 'none'`, `font-src 'self'`, `frame-src
   https://challenges.cloudflare.com` (Turnstile), `manifest-src 'self'`, `base-uri 'self'`,
   `form-action 'none'` (both settings forms call `preventDefault`), `object-src 'none'`,
   plus `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer` and a
   `Permissions-Policy` that turns off camera, microphone and geolocation.
7. **Compose** adds a `web` service on `127.0.0.1:8080`, and the API sets `CORS_WILDCARD=0`
   and `CORS_URL=http://localhost:8080` (both overridable, for `ng serve`).
8. **End-to-end tests with Playwright** (`web/e2e/*.e2e.ts`, not `*.spec.ts`, which belong
   to Vitest) run against the running stack. Every test also asserts that no
   `securitypolicyviolation` fired and nothing logged an error. The offline part (headers,
   SPA fallback, caching, no inline script, an API error through CORS) needs no third-party
   service and runs in CI, which now builds both images on every push (open question 58).
   The online part fetches a real Streamable video, by redirect and through the tunnel,
   and runs only with `E2E_ONLINE=1`, because CI runners' addresses may be blocked by the
   services.

## Consequences
- A change to the CSP must change `security-headers.conf` and the `CSP` constant in
  `web/e2e/smoke.e2e.ts` together; the test compares the whole header.
- A new third-party resource (fonts, analytics) needs a CSP change first, or the e2e tests
  fail on the violation.
- The image bakes in one API origin; another deploy builds with another
  `WEB_DEFAULT_API` argument.
- TLS is not handled here: a reverse proxy in front of both services terminates it, as for
  the API (ADR 0025).

## Amendment 2026-12-21: workers and WebAssembly for local processing (ADR 0050)
The web client now runs ffmpeg in the browser for `local-processing` answers, so the policy
gains exactly two things and nothing else:

- `script-src` adds `'wasm-unsafe-eval'`, the allowance for compiling WebAssembly. It does
  not allow `eval` or `new Function`.
- `worker-src 'self'` (new). The fetch and converter workers are bundled with the app and the
  libav.js loaders sit under `/_libav/` on the page's own origin. There is no `blob:` source.

`connect-src *` already covered the fetch worker's tunnel requests. `frame-src` and the
Cloudflare entry in `script-src` did not change. `security-headers.conf` and the `CSP`
constant in `web/e2e/smoke.e2e.ts` changed together, as the Consequences above require.
nginx also serves `.mjs` and `.wasm` with a JavaScript and a `application/wasm` type, caches
them like other versioned files, and compresses `.wasm`.
