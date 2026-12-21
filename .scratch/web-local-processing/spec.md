# Web client: local processing in the browser

Status: ready-for-agent

## Problem Statement

The API can answer a request with `local-processing`: a list of tunnel URLs plus the conversion to run (`merge`, `mute`, `audio`, `gif` or `remux`). cobalt's web client runs that conversion inside the browser with ffmpeg compiled to WebAssembly, then saves the result. Our web client does not. It never asks for local processing, it has no setting for it, and when an answer arrives anyway it stops with `error.api.local_processing.unsupported`.

Two people feel this. A user who wants the conversion to run on their own machine (to spare a small server, or to avoid the server's ffmpeg process cap) cannot choose it. An operator who sets `FORCE_LOCAL_PROCESSING` finds that every merge, remux, mute, audio and gif download in our own web client fails, so that setting is unusable with our client.

## Solution

The web client supports local processing end to end, as cobalt's client does:

- A setting with three values, `disabled`, `preferred` and `forced`, sent with every request.
- When the API answers `local-processing`, the client downloads the inputs through the tunnel URLs, runs ffmpeg in the browser, shows progress, and saves the finished file under the name the API chose.
- When the API answers with an ordinary tunnel, nothing changes.
- When something goes wrong (the browser cannot start the converter, the input has no audio track, memory runs out), the user sees a clear message and the page returns to idle.

The first delivery covers `remux`, `merge` and `mute`, which only copy streams and need the small converter build. `audio` and `gif` re-encode, need the larger build, and follow in a second ticket. Multithreaded ffmpeg is not part of this work.

## User Stories

1. As a user, I want to choose between `disabled`, `preferred` and `forced` local processing in the settings page, so that I decide where my conversions run.
2. As a user, I want the default to be `disabled`, so that nothing downloads a large converter without my consent.
3. As a user, I want my choice saved in the browser like my other settings, so that it survives a reload.
4. As a user with `preferred`, I want the client to ask the API for local processing, so that conversions that can run in my browser do.
5. As a user with `forced`, I want the client to ask for local processing and fail with a clear message when the service cannot support it, so that I know my choice was not met.
6. As a user, I want the page to show progress while inputs download, so that I know it has not frozen.
7. As a user, I want the page to show progress while ffmpeg runs, so that I can tell how long a long video takes.
8. As a user, I want the finished file to be saved with the filename the API gave, so that it matches what a server-side download would have been called.
9. As a user, I want the saved file to have the right type (video or audio), so that my device opens it with the right app.
10. As a user, I want a merge of a video track and an audio track to produce one file, so that I get sound with the picture.
11. As a user, I want a remux of one input to produce one file in the container the API chose, so that my player can open it.
12. As a user, I want a mute to remove the audio track, so that I get a silent clip.
13. As a user, I want file metadata (title, artist, subtitle language) written into the converted file when the API supplies it, so that it matches a server conversion.
14. As a user, I want to cancel a running local conversion, so that it stops downloading and stops using my CPU.
15. As a user, I want leaving or reloading the page to stop the work, so that nothing runs in the background by surprise.
16. As a user, I want a clear message when a downloaded input is not a video or audio file the converter understands, so that I know the source was bad, not my browser.
17. As a user, I want a clear message when the browser runs out of memory, so that I know to try a smaller video.
18. As a user, I want a clear message when the converter cannot start, so that I know to reload or switch browsers.
19. As a user, I want a clear message when I extract audio from a video that has none, so that I am not left with an empty file.
20. As a user, I want a failed tunnel download of one input to fail the whole job with a message, so that I never get half a file.
21. As a user, I want the page to return to idle after a failure, so that I can try another link.
22. As a user in a browser with the Origin Private File System, I want large outputs written to disk-backed storage, so that a long video does not fill memory.
23. As a user in a browser without that file system, I want the client to fall back to memory when the input is small enough, so that it still works.
24. As a user, I want the converter downloaded only when I first need it, so that the normal page stays small and fast.
25. As a user, I want the converter files cached after the first download, so that the second conversion starts at once.
26. As a user, I want the dialog that shows progress to say what stage it is in (downloading, converting, saving), so that I understand the wait.
27. As an operator, I want `FORCE_LOCAL_PROCESSING` to work with our own web client, so that I can move conversion load to browsers.
28. As an operator, I want the content security policy to allow only what the converter needs (its own workers and WebAssembly), so that the page stays locked down.
29. As an operator, I want the converter files served from the web client's own origin, so that no third-party host is trusted with code that runs in the page.
30. As an operator, I want the Turnstile challenge to keep working, so that adding the converter does not break session logins.
31. As a developer, I want the ffmpeg argument builders to be pure functions, so that every conversion type has a fast table test.
32. As a developer, I want one `LocalProcessor` interface between the saving handler and the browser converter, so that the handler can be tested without WebAssembly.
33. As a developer, I want the converter's workers killed when the job ends or is cancelled, so that no worker leaks.
34. As a developer, I want the generated API types to stay the source of truth for the `local-processing` answer, so that a schema change shows up as a compile error.
35. As a developer, I want the old `error.api.local_processing.unsupported` code removed once the feature works, so that no dead path remains.
36. As a developer, I want the new error codes to have texts in the client's message table, so that no code shows as a raw string.
37. As a developer, I want the deviation from cobalt (no threads, remux build first) recorded in an ADR, so that a later reader knows it was on purpose.

## Implementation Decisions

- **Request side.** The save request carries the user's local-processing setting, as the generated request type already allows. `disabled` is the default for every existing user, so current behaviour does not change until someone opts in.
- **Settings.** A new `localProcessing` field in the persisted settings, with the three values and a migration that fills `disabled` for stored settings that lack it. A control on the settings page, in the same style as the existing options. The settings schema version rises by one if the existing migration rules require it.
- **Handler.** The `local-processing` branch of the saving handler stops returning an error. It hands the response to a `LocalProcessor` and maps the processor's progress and result onto the existing dialog and button states. A finished job goes through the existing download service, so the filename, the user-activation check and the blocked-tab behaviour stay in one place.
- **`LocalProcessor` interface.** One method that takes the `local-processing` response and returns a stream of progress events ending in either a finished `File` or an error code. Cancelling the subscription cancels the work. This is the only new seam. Its real adapter is the browser converter; tests use a fake.
- **Pipeline stages.** Fetch every input in order through its tunnel URL into a `File` (with byte progress), probe the first input for duration, run ffmpeg with the arguments for the response type, and write the output to storage. A failure in any stage fails the whole job and kills the workers.
- **Argument builders.** Pure functions that map a response type to ffmpeg arguments, with cobalt's exact rules: video is always copied; `merge` and `remux` also copy audio; `mute` drops audio. Metadata becomes `-metadata` pairs, with the subtitle language written to the first subtitle stream, control characters stripped, and only the known metadata keys allowed. The audio and gif builders are specified in the second ticket.
- **Input type check.** Every fetched input must have a media type. The output `File` takes the type the API gave, not a sniffed one.
- **Converter variants.** Two builds, as in cobalt: a small remux build for copy-only work and a larger encode build for `audio` and `gif`. Each loads only when first needed. The first ticket ships only the remux build.
- **Workers.** Fetching and converting each run in their own web worker so the page stays responsive. The converter worker gets cobalt's start check: if it does not report in within a short time, restart it a bounded number of times, then fail with a "worker did not start" code. Workers are terminated on finish, on error and on cancel.
- **Storage.** Prefer the Origin Private File System for output; fall back to memory when it is unavailable. The output is retyped to the API's media type before it is saved.
- **Error codes.** New client-side codes with texts: converter did not start, ffmpeg crashed, no input format, probe failed, no audio channel, out of memory, no render, missing arguments, bad input type. The old unsupported code and its text are deleted.
- **Content security policy.** Add `worker-src 'self'` and `'wasm-unsafe-eval'` to `script-src`, nothing broader. The converter's files are static assets copied into the build and served from the page's own origin with long-lived caching, in the same nginx rules as other hashed files. The decision on each directive goes in an ADR amendment to ADR 0035.
- **No cross-origin isolation.** Multithreaded ffmpeg needs `Cross-Origin-Opener-Policy` and `Cross-Origin-Embedder-Policy`, which would break the Turnstile frame and cross-origin picker thumbnails. This work runs single-threaded. Recorded as a deliberate deviation from cobalt in a new ADR.
- **Bundle budget.** The converter is loaded lazily so the initial bundle stays under its current budget; the build must show the initial size did not grow beyond a small margin.
- **Docs.** Update the parity table (the web client row for local processing), ROADMAP (a new phase after 13), and the open-question list (the `FORCE_LOCAL_PROCESSING` caveat).

## Testing Decisions

- A good test drives external behaviour: a response in, dialog states and a saved file out. It does not assert on worker message shapes, private fields or how many times a function ran.
- **Highest seam: the saving handler.** With a fake API and a fake `LocalProcessor`, cover: `preferred` and `forced` requests carry the setting; a `local-processing` answer goes through the processor and then the download service; progress events update the dialog; each error code from the processor shows its message and returns to idle; cancelling stops the processor; an ordinary tunnel answer never touches the processor. Prior art: the existing saving-handler specs for `redirect`, `tunnel`, `picker` and the current `local-processing` stub, which this work replaces.
- **Pure functions, tested directly as tables.** Argument builders for `remux`, `merge` and `mute` (and `audio` and `gif` in the second ticket), metadata arguments (known keys only, control characters stripped, subtitle language target), and the output filename and media type. Prior art: the table tests for URL and filename helpers in the save folder.
- **Settings.** The settings service and spec for the new field: default, migration from older stored settings, persistence, and the settings page control. Prior art: the existing settings specs.
- **One slim real-converter test.** The browser adapter runs once against a tiny generated sample (a few kilobytes) in the e2e suite, covering a remux and a merge end to end through the real page, with a local tunnel server standing in for the CDN. Everything else about the adapter is covered through the fake.
- **Content security policy.** The existing e2e suite already loads the built page under the real nginx headers; the new test fails if the worker or WebAssembly is blocked.
- **Not tested in unit specs:** timing of the worker start check beyond one case with a fake worker, and the memory-versus-disk storage choice beyond one case per branch.

## Out of Scope

- Re-encoding types (`audio` and `gif`) in the first ticket; they follow in a second ticket under this spec.
- Multithreaded ffmpeg and cross-origin isolation.
- A queue of several simultaneous local jobs. One job at a time, as the page works today.
- Resuming an interrupted local job after a reload.
- Any change to the API: the `local-processing` response, `FORCE_LOCAL_PROCESSING` and the forced-proxy `tunnel_unsupported` answer stay as ADR 0046 left them.
- A settings control for the `forced` proxy case beyond the three values.
- Server-side ffmpeg changes, including the metadata gap in open question 38.

## Further Notes

- cobalt's pieces for reference (read from its source, not copied): a fetch worker, an ffmpeg worker, a libav wrapper with a remux and an encode build, an OPFS and memory storage pair, and a queue that chains fetch then ffmpeg. We can fold the queue into one RxJS pipeline, because our page runs one job at a time.
- cobalt retries the converter start up to ten times because Chrome sometimes refuses to start the wasm. Keep that behaviour, but cap total wait time so a broken browser fails in seconds, not minutes.
- With `isHLS` set, cobalt's remux handles the audio fix for segmented streams. No extractor produces HLS inputs for local processing today, so ignore the flag until one does (open question 37).
- Suggested tickets: 01 settings and request; 02 `LocalProcessor` port, argument builders and saving-handler wiring with a fake; 03 browser adapter for the remux build, workers, storage, CSP and nginx; 04 the encode build for `audio` and `gif`; 05 ADRs, parity table and roadmap.
