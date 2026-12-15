# 0031: fb.watch short links are resolved from the first redirect

- **Status:** Accepted
- **Date:** 2026-12-15

## Context
cobalt aliases `fb.watch/<code>` to `web.facebook.com/_shortLink/<code>`
(`processing/url.js` lines 79-81), and the extractor resolves it with
`resolveUrl` (`services/facebook.js` lines 11-24):

```js
const resolveUrl = (url, dispatcher) => {
    return fetch(url, { headers, dispatcher })
        .then(r => {
            if (r.headers.get('location')) {
                return decodeURIComponent(r.headers.get('location'));
            }
            if (r.headers.get('link')) {
                const linkMatch = r.headers.get('link').match(/<(.*?)\/>/);
                return decodeURIComponent(linkMatch[1]);
            }
            return false;
        })
        .catch(() => false);
}
```

JavaScript's `fetch` follows redirects by default, so `r` is the final page and has
no `Location`. On 2026-12-15, cobalt's function, run unchanged in Node 24, gave
`status 200, redirected true, location null, link null`, so it returned `false` for
the real public link `fb.watch/dKiwp3Km3F` (quoted in a Discord support thread)
and for a made-up code alike. `fetch(false)` then throws, and cobalt answers
`error.api.fetch.short_link` for every fb.watch link. The code is unchanged since
2024, and Facebook sent no `Link` header either.

What fb.watch answers, with cobalt's headers and no redirects followed:

```
fb.watch/dKiwp3Km3F → 302 location: https://www.facebook.com/watch/?v=437788611187099&ref=sharing&share_url=...
                    → 302 location: https://www.facebook.com/makeyourmoneymaya/videos/437788611187099/?share_url=...
                    → 200 the video page, with browser_native_*_url fields
fb.watch/abc123     → 302 location: https://www.facebook.com/watch/   (generic page, no fields)
```

## Options considered
1. Copy cobalt. Every fb.watch link fails, so the port would carry dead code.
2. Follow the redirects and read the final page. Simple, but a bad code lands on
   the generic `/watch/` page; it has no video fields today, but a feed page could
   start carrying some, and then a bad link would return a random video.
3. Request fb.watch with `follow_redirects=False`, take the first `Location`, and
   run it through our own pipeline: `extract(normalize_url(location))`. The `?v=`
   alias (9.1b) turns `/watch/?v=<id>` into `{"username": "user", "id": <id>}`, and
   the page is fetched as for an id link. Same idea as TikTok's
   `_post_id_from_location`.

## Decision
Option 3. In `extractors/facebook.py`: `SHORT_URL`, `_params_from_location` (only a
`facebook` result that has an `id` counts, so a Location back to fb.watch can't
loop) and `FacebookExtractor._resolve_short_link` (no status check, as cobalt reads
`location` from any answer). The `Link` header fallback is not ported: no response
has carried one.

Kept from cobalt:
- Every failure on the short-link side gives `fetch.short_link`: a network error,
  no or empty `Location`, a Location that isn't a Facebook video link, and also a
  failed or empty page after resolving (`if (!html && shortLink)`).
- The filename uses the short code (`facebook_${id || shortLink}`), so
  `fb.watch/dKiwp3Km3F` gives `facebook_dKiwp3Km3F.mp4`.

## Consequences
- fb.watch links work; a bad code costs one request and gives `fetch.short_link`.
- If fb.watch ever answers with a Location shape our patterns don't know, the link
  fails as `fetch.short_link`; the live check, not CI, would notice.
- Tests: `tests/test_facebook.py` (`SHORT_CASES`, `SHORT_FAIL_CASES`, network and
  page failures), `tests/test_facebook_recorded.py::test_recorded_short_link` (the
  recorded Location and the trimmed page of 437788611187099).
