# 0048: Refresh expired YouTube tunnel URLs

- **Status:** Accepted
- **Date:** 2026-12-19
- **Amends:** [0040](0040-internal-tunnel.md) and [0042](0042-youtube-through-yt-dlp.md)

## Context

A YouTube media URL can return HTTP 403 before a download completes. A range
request asks for a specific interval of the file, so a reader can resume at the
first missing byte when YouTube supplies a fresh URL for the same file.

cobalt's `stream/internal.js:28` checks `chunksSinceTransplant >= 3` on a 403.
Its `stream/manage.js:218–255` shares a pending extraction across readers of one
download and replaces the URLs in order after checking their count.
`processing/services/youtube.js:552–557` also saves the selected format IDs
(`itag`) and the YouTube client so the new extraction can select the same files.

## Decision

```text
POST / → YouTube extractor → tunnel record with replay inputs → tunnel URL
GET /tunnel → chunk reader → YouTube media server
              fourth or later chunk returns 403
              → replay extraction → replace URLs → resume at the same byte
```

- Save the original YouTube parameters, extraction and planning options, and
  yt-dlp's selected format IDs. Reuse the action planner to select the same
  tracks for audio, mute, merge, and local processing. A local input tunnel
  selects its original position from the refreshed plan.
- After three successful chunks on the current URLs, the reader can start an
  `asyncio.Task` to refresh them on a 403. Readers of one download share the
  task. A reader that receives a late 403 from a previous set of URLs uses the
  current set. Each reader counts three more good chunks after adopting new
  URLs before starting another refresh.
- Replace the whole tuple of media URLs when the refresh returns the expected
  number. Resumed bytes must start at the requested offset, report the original
  total length in `Content-Range`, and match the original strong ETag when one
  was supplied. `/metrics` counts each verified URL generation once as a success
  and records extraction or stream validation failures.
- Apply this recovery to the range reader. If a sibling refreshes the URLs
  during a HEAD request, probe again and use the current URL for any fallback.
  Cobalt also refreshes on a HEAD 403. The Python port
  delegates YouTube client selection to yt-dlp and pins the selected format IDs.

## Consequences

Audio and video inputs can resume together, with the refreshed lookup scoped to
one download. The saved replay input is optional so earlier tunnel records can
still be read.
