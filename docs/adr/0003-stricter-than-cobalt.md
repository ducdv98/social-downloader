# 0003: Deliberate deviations from cobalt in the URL pipeline

- **Status:** Accepted
- **Date:** 2026-11-26

## Context
Running real links through the full pipeline (Phase 1, item 7) surfaced two cobalt
behaviours that are harmless in JS but wrong or unfriendly in the Python port.

1. **Twitter id is only length-checked.** `api/src/processing/service-patterns.js:74`
   is `pattern.id?.length < 20`, so `x.com/jack/status/abc` passes. The id later
   reaches `twitter.js:75`, `(Number(id) / 1e15) * Math.PI`, where `Number("abc")`
   is `NaN`. JS carries on, makes a useless request and fails at the network. In
   Python the equivalent `int("abc")` raises `ValueError`, which would be a 500.
2. **Alt domains match exact hosts only.** `aliasURL` in `url.js` checks
   `services.twitter.altDomains.includes(url.hostname)` with
   `altDomains: ["x.com", "vxtwitter.com", "fixvx.com"]`. `getHostIfValid`
   (`url.js:178`) allows `www` and `mobile` on `twitter.com`, but `www.x.com` and
   `mobile.x.com` are never aliased, so they fail with `link.invalid`. This
   looks like an oversight from when `altDomains` was added for the X rebrand.

## Options considered
1. **Keep parity** with cobalt in both cases. It's easy to compare, but it leaves a
   crash path for Phase 4 and rejects real links that users paste.
2. **Deviate in the pure layer.** Reject non-digit twitter ids in the tester, and
   alias `www.` / `mobile.` on alt domains.
3. **Deviate later.** Leave the pipeline alone and catch bad ids in the extractor.
   This spreads validation across layers.

## Decision
Option 2.
- The twitter tester also requires `[0-9]+` (ASCII only, so not `\d`, which
  matches Unicode digits like `١٢٣`). Failure is `link.unsupported`, as for any
  tester failure. YouTube is unchanged: its ids are base64url, not digits.
- `alias_url` rewrites a host to `twitter.com` only when its registered domain
  (tldextract `top_domain_under_public_suffix`) is in `TWITTER_ALT_HOSTS` **and**
  its subdomain is in `TWITTER_ALLOWED_SUBDOMAINS` (`""`, `www`, `mobile`). Any
  other subdomain is left alone. Aliasing replaces the whole netloc, so aliasing
  `api.x.com` would turn an invalid host into a valid one and skip the subdomain
  check that `api.twitter.com` fails.

## Consequences
- Extractors can assume a twitter `id` is all ASCII digits and fewer than 20 of them.
- `www.x.com`, `mobile.x.com`, `www.vxtwitter.com` and `mobile.fixvx.com` work.
  `api.x.com`, `www.mobile.x.com`, `notx.com` and `x.com.evil.com` stay rejected
  (guard rows in `tests/test_url.py`).
- Both spots carry a `Deviation from cobalt (ADR 0003)` comment, so nobody "fixes"
  them back to parity.
- `alias_url` now calls tldextract on every host (offline, cheap).

## Amendment (2026-11-28): a URL that cannot be parsed gives `link.invalid`

**Context.** cobalt parses the URL inside the request schema
(`api/src/processing/schema.js` lines 5-7, `.transform(url => normalizeURL(url))`).
When `new URL()` throws there, the error escapes zod, and `normalizeRequest`
(`processing/request.js` lines 124-126) turns the rejected promise into
`{ success: false }`, so the client gets `error.api.invalid_body`. Our schema only
checks that `url` is a non-empty string (ADR 0004), and the pipeline runs after it
in `process` (`api/app.py`). `urlsplit` accepts far more strings than `new URL()`
does: `"abc"` parses, finds no host, and already gives `link.invalid`. Only input
such as `https://[abc/` raises `ValueError`.

**Decision.** `process` catches the `ValueError` from `normalize_url` and answers
`error.api.link.invalid`. Exact parity isn't possible anyway, because the two
parsers reject different strings, and "invalid link" tells the client where the
problem is, which "invalid body" does not.

**Consequences.**
- Every unparseable or unknown link gives `link.invalid`, whichever parser step
  rejects it. `invalid_body` now only means a body shape or type problem.
- The test row `url that urlsplit rejects` in `tests/test_app.py` guards this.

## Amendment (2026-12-15): the path is percent-encoded the way `new URL()` does it

**Context.** cobalt's `normalizeURL` (`processing/url.js` lines 184-190) starts with
`new URL(...)`, which follows the WHATWG URL standard and escapes the path
percent-encode set (space, `"`, `<`, `>`, `` ` ``, `{`, `}`, `^`, controls and all
non-ASCII). So cobalt's patterns only ever see an ASCII path. `urlsplit` changes
nothing, so the Facebook caption test link
(`/wood57/videos/𝐒𝐞𝐛𝐚𝐬𝐤𝐨𝐦-𝐟𝐮𝐥𝐥/883839773514682`) failed `_CHARSET` and gave
`link.unsupported`, while cobalt matches it (145 escaped characters, under the
tester's `caption.length <= 255`).

**Decision.** `normalize_url` calls `percent_encode_path` right after the `https//`
fix and before `alias_url`, the same order as cobalt. It uses
`quote(path, safe=_PATH_SAFE)` with `_PATH_SAFE = "!$%&'()*+,/:;=@[\\]|"`: every
printable ASCII character outside the encode set. `%` stays safe, so existing
escapes (and a broken `%zz`) are kept, as in the standard. The values were checked
against Node 22's `new URL().pathname`.

**Not ported** (no service needs them; each stays a small deviation): removing tabs
and newlines inside the URL, turning `\` into `/`, resolving `.` and `..` segments,
IDNA for Unicode hosts, and encoding the query (`clean_url` drops it or rebuilds it
with `urlencode`).

**Consequences.**
- Pattern values and tester lengths are measured on the escaped text, as in cobalt.
- Encoding before aliasing escapes `%` twice in an aliased value
  (`youtu.be/ü` gives `watch?v=%25C3%25BC`), exactly like cobalt's
  `encodeURIComponent(parts[1])`.
- `ENCODE_PATH_CASES` and `NORMALIZE_CASES` in `tests/test_url.py` guard this.
