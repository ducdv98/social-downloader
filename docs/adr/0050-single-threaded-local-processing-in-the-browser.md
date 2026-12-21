# 0050: Local processing runs single-threaded, from the page's own origin

- **Status:** Accepted
- **Date:** 2026-12-21

## Context

The API answers `local-processing` when a client asks for it (`localProcessing`
set to `preferred` or `forced`) or when the operator sets `FORCE_LOCAL_PROCESSING`
(ADR 0046). cobalt's web client then runs ffmpeg compiled to WebAssembly in the
browser (`@imput/libav.js-remux-cli`, a fetch worker and an ffmpeg worker).

cobalt starts the threaded libav.js variant when it can. That needs a
cross-origin isolated page, which means `Cross-Origin-Opener-Policy: same-origin`
and `Cross-Origin-Embedder-Policy: require-corp` (cobalt's `vite.config.ts` sets
both in `configureServer`). With those headers every cross-origin subresource
must opt in. Our page loads the Cloudflare Turnstile frame and picker
thumbnails from CDNs we don't control (ADR 0035), and neither would load.

## Decision

- Use only the plain `wasm` variant of libav.js, with no threads, in two builds:
  `remux` (copy only, for remux, merge, mute and subtitles) and `encode` (mp3, ogg,
  opus, m4a and gif). Copy five files per build into `/_libav/`; the threaded and
  asm.js variants stay out of the build. Both packages are pinned to one version.
- Serve those files from the page's own origin. The converter runs in module
  workers created through the Angular build, so nothing is fetched from a
  third-party host.
- Change the Content Security Policy by two directives only: `'wasm-unsafe-eval'`
  on `script-src` (WebAssembly compilation) and `worker-src 'self'`. No `blob:`,
  no `unsafe-eval`. `connect-src *` already lets the fetch worker read tunnel URLs.
- nginx serves `.mjs` as JavaScript and `.wasm` as `application/wasm`, with the
  same one-year immutable caching as other versioned files (the libav file names
  carry the library version).
- The converter loads only when a job runs, so the initial bundle is unchanged
  (354.9 kB), and the encode build loads only for an audio or gif job.

## Consequences

- A remux of a short clip is fast enough. A long video converts slower than
  with threads; cobalt gets the threaded speed-up, we don't.
- If threads are wanted later, the page needs isolation headers, and the Turnstile
  frame and the thumbnails need `Cross-Origin-Resource-Policy` or CORS support
  from their hosts. That is a separate decision.
- The first remux, merge or mute downloads about 2.4 MB of WebAssembly. The first audio
  or gif job downloads about 10.4 MB (nginx compresses it on the wire). Browsers cache both
  after that, and a page that never converts locally downloads neither.
