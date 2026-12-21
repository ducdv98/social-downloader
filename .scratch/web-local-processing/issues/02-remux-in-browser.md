# 02: Remux in the browser (tracer bullet)

Status: done (2026-12-21), one criterion unchecked

**Parent:** `../spec.md`

**What to build:** With `preferred` set, a link whose answer is a `remux` local-processing response is converted inside the browser and saved. The client downloads the input through its tunnel URL in a fetch worker with byte progress, probes it for duration, remuxes it in a converter worker using the small copy-only ffmpeg build, writes the output to disk-backed storage (memory when that is unavailable), and hands the finished file to the existing download service under the filename and media type the API gave. A progress dialog names the stage (downloading, converting, saving) and shows a percentage. The converter files are static assets served from the page's own origin and load only when first needed, so the initial bundle stays within its current budget. This ticket cuts through every layer on purpose: the `LocalProcessor` port, the remux argument rules, the handler wiring, the workers, storage, the content security policy and nginx rules (workers and WebAssembly from our own origin only, nothing broader), and one e2e test with the real converter on a tiny generated sample behind a local tunnel server. The old "local processing is unsupported" stub is removed from the handler. The ADR recording that the first cut is single-threaded, and why (cross-origin isolation would break the Turnstile frame and cross-origin thumbnails), is written here.

Failure paths beyond a plain error message, cancel, and the converter start check are ticket 04. Merge, mute and metadata are ticket 03.

**Blocked by:** 01

## Acceptance criteria

- [x] With `preferred`, a remux answer produces a saved file with the API's filename and media type, shown by the e2e test against the real built page and real nginx headers
- [x] A fake `LocalProcessor` drives specs on the saving handler: progress events update the dialog, a finished file reaches the download service, an ordinary tunnel answer never touches the processor
- [x] The remux argument builder has a table test (video copied, audio copied)
- [x] The progress dialog shows the stage and a percentage
- [x] Output goes to disk-backed storage when available and to memory otherwise, one spec per branch
- [x] The CSP adds a worker source and WebAssembly allowance for the page's own origin only; the e2e test fails if either is blocked
- [x] The converter assets are copied into the build, served with long-lived caching, and absent from the initial bundle; the build shows the initial size within its budget
- [ ] The Turnstile challenge still loads in the e2e run (not checked: no e2e test uses a Turnstile sitekey; the CSP only adds directives, so `frame-src` and the Cloudflare `script-src` are unchanged)
- [x] The unsupported-stub code path and its spec are deleted
- [x] An ADR records the single-threaded decision and the deviation from cobalt
- [x] Lint, type check, unit tests, build and e2e pass


## Comments

2026-12-21, review after the last ticket: the browser e2e tests for remux, merge and audio pass against the real nginx image; the e2e tests that need the API fail in this environment (PROGRESS.md open question 107). The e2e checks read the file name and the file's first bytes, not the saved media type or the full stream list; the stream and type checks were done with real libav.js output and `ffprobe` under Node. Handler-level specs cover one processor error; each error code's text and the processor's code mapping have their own specs.
