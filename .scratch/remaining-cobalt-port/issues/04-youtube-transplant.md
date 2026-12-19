# 04: Transplant for YouTube

Status: done (2026-12-19)

**Mode:** [new concept] full mentoring format, the owner writes the code (ADR 0036)

**Parent:** `../spec.md`

**What to build:** When the internal tunnel's 8 MB chunked reader gets a 403 after at least 3 good chunks, re-run the extractor once with the stored original request and swap the internal URLs if their count matches. Concurrent callers wait for the same run. Only YouTube stores an original request, like cobalt (`stream/manage.js` `transplantTunnel`, `stream/internal.js`). Supersedes the note in ADR 0042 that transplant is not ported.

**Blocked by:** None

## Acceptance criteria

- [x] The tunnel record keeps what is needed to re-run the YouTube extractor
- [x] A 403 after 3 good chunks triggers one re-extract; the stream continues from the current byte offset
- [x] Two parallel 403s cause one re-extract, not two
- [x] A URL count mismatch or a failed re-extract ends the stream as today
- [x] Test with a local CDN that answers 403 on a later `Range` request, then 206 on the new URL
- [x] `/metrics` counts transplants (success and failure)
- [x] ADR 0048 written using the next free number. ADRs 0042 and 0040 updated. Tests, ruff and mypy are green.
