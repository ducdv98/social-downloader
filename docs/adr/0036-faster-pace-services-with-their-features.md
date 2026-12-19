# 0036: A faster pace: services in batches, each shared feature with its first service

- **Status:** Accepted
- **Date:** 2026-12-19

## Context
After Phase 10, 4 of cobalt's 21 services work (Streamable, TikTok, Twitter, Facebook).
Seventeen are left: Pinterest, Tumblr, OK, Twitch, Rutube, Newgrounds, Dailymotion, Loom,
Snapchat, Bilibili, Reddit, VK, Bluesky, SoundCloud, Vimeo, Instagram and YouTube.

Several of them need shared features that don't exist yet. Counted from cobalt's
`processing/services/*.js`:

- filename attributes (`create-filename.js`): 12 services;
- the duration limit (`env.durationLimit`, `DURATION_LIMIT`, default 10800 s): 9 services;
- HLS (`isHLS`): Bluesky, Dailymotion, Rutube, SoundCloud, Vimeo, YouTube;
- cookies from a file (`COOKIE_PATH`): Instagram, Reddit, Vimeo, YouTube, Twitter.

The owner finds progress too slow. So far every step has had a full explanation, a spec,
a review and often an ADR, and each session has covered one step. Phase 9 mixed shared
features with services of very different sizes (Pinterest is 52 lines in cobalt, YouTube
is 642). Items 10.7 to 10.10 already used a faster mode: the owner reviewed the spec, and
Claude wrote the code and tests on request.

## Options considered
1. **Keep Phase 9 as it is.** One step per session. Slow, and the order inside it is unclear.
2. **Two phases: all shared features first, then all services.** Simple to explain, but
   the first phase builds code (HLS, cookies) that no service calls for a long time, so
   it can only be tested on fixtures.
3. **Two phases of service batches, where each shared feature arrives with the first
   service that uses it.** Every batch ends with working services, and nothing is built
   before something calls it.

## Decision
Option 3. Phase 9 is closed after item 1. Its open items move to two new phases:

- **Phase 11, easy services and their shared features:** 11.1 filename styles with
  Pinterest, Tumblr and Newgrounds; 11.2 the duration limit with OK, Twitch, Bilibili,
  Loom and Snapchat; 11.3 cookies from a file with Reddit.
- **Phase 12, hard services and operations:** 12.1 HLS and the internal tunnel with
  Rutube and Dailymotion; 12.2 SoundCloud, Vimeo, VK and Bluesky; 12.3 Instagram;
  12.4 YouTube (research and an ADR first); 12.5 the scheduled live test suite and the
  Prometheus metrics moved from Phase 7.

The working pace changes too:

- **One batch per session**, not one step.
- **A service that repeats a known pattern** (fetch a page or an API, parse it with
  pydantic, return an `ExtractResult`) gets a short context: what is new compared with
  the services the owner already knows, and cobalt's real details. Then Claude writes
  the code and tests, and the owner reviews them.
- **A new concept** (filename styles, the duration limit, cookies, merging a separate
  audio track, HLS, the internal tunnel, YouTube) keeps the full mentoring format and
  the exact spec, and the owner writes that code unless they ask Claude to.
- **ADRs only for real decisions or deviations from cobalt**, not one per service.

## Consequences
- Services arrive much faster, and each batch can be checked live through `POST /` and
  the web client.
- The owner reads more code than they write in the repeated parts. The review must stay
  real: the owner should be able to explain every file Claude writes.
- `CLAUDE.md` ("one step per session", "the owner writes the code") is updated to match.
- The order inside a batch can change when a live check shows that a service no longer
  answers anonymously (for example Reddit's `.json` endpoints).
