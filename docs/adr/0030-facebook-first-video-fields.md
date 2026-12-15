# 0030: Facebook reads the first video's fields, `null` included

- **Status:** Accepted
- **Date:** 2026-12-15

## Context
cobalt's Facebook extractor (`api/src/processing/services/facebook.js`, lines 38-46)
fetches the public page and takes the first match of each field:

```js
const hd = html.match('"browser_native_hd_url":(".*?")');
const sd = html.match('"browser_native_sd_url":(".*?")');

if (hd?.[1]) urls.push(JSON.parse(hd[1]));
if (sd?.[1]) urls.push(JSON.parse(sd[1]));
```

and redirects to `urls[0]`, so HD if there is one, otherwise SD.

Three anonymous pages recorded on 2026-12-15 (cobalt's reel and two video ids,
fetched as `www.facebook.com/reel/<id>`) showed that a page holds several videos:
the requested one first, then the next reels of the feed (3 to 6 videos per page).
"The first match" works because the requested video comes first. But a field can
be `null`: the reel page has `"browser_native_hd_url":null` for its second video.
cobalt's regex only matches a string, so it skips `null`. If the requested video
had no HD version, cobalt would take the next reel's HD URL and redirect the user
to someone else's video, while SD would still be the right one.

## Options considered
1. Copy cobalt's regex. Exact parity, including the wrong video when HD is `null`.
2. Match `(".*?"|null)`, so the first field of each kind decides, and treat `null`
   as missing. One word in the regex.
3. Parse the page's JSON (`<script type="application/json" data-sjs>`, 100 to 270
   KB of `ScheduledServerJS` data per script) and find the video object by id. The
   most exact, but it ties us to Facebook's internal structure, which changes often.

## Decision
Option 2. `_HD_URL` and `_SD_URL` in `extractors/facebook.py` match
`(".*?"|null)`; `_first_url` decodes the first match with `json.loads` (`null`
becomes `None`) and returns it only when it is a non-empty `str`. Then the
extractor takes HD, else SD, which now both belong to the first video.

Two smaller deviations come with `_first_url`, both from cobalt crashing or
returning nonsense:
- A field whose value is not valid JSON counts as missing. cobalt's `JSON.parse`
  throws, which becomes `error.api.fetch.critical`.
- An empty string counts as missing. cobalt pushes `""` and redirects to it.

## Consequences
- A video without HD gives its own SD URL, never the next reel's HD URL.
- If Facebook ever lists another video's fields before the requested one, both
  cobalt and this port return the wrong video. The recorded quirk tests in
  `tests/test_facebook_recorded.py` check the field order we rely on only
  indirectly (several videos, a later `null`), so a re-recording that breaks the
  order would show up in the live check, not in CI.
- The regexes carry a comment that cites ADR 0030.
- Tests: `tests/test_facebook.py` (the `hd null` row, `both null`, `both empty`,
  `broken hd json`), `tests/test_facebook_recorded.py` (the reel quirk tests).
