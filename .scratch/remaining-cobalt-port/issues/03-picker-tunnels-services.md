# 03: Bluesky, Instagram and Snapchat pickers use tunnels

Status: done (2026-12-19)

**Mode:** [known pattern] Claude writes it, the owner reviews

**Parent:** `../spec.md`

**What to build:** Switch the three services that send direct CDN links in pickers (ADR 0041 table, open question 92) to the path from ticket 02, with cobalt's proxied thumbnails and items. Instagram thumbnails send `Cross-Origin-Resource-Policy: same-origin`, so a proxied thumb is the fix.

**Blocked by:** 02 (done)

**Note after ticket 02:** the three extractors already send `MediaItem`s with thumbnails, so their pickers now get tunnels through the shared path. What is left is checking the details against cobalt: Bluesky's thumbnail should be the proxied full-size image (ours uses the API's small `thumb`), Snapchat's photo thumbnail is the photo and its video thumbnail is the preview, and Instagram's carousel items. Add a test per service that follows the tunnel links.

## Acceptance criteria

- [x] Bluesky images picker, Instagram carousel and Snapchat story picker return tunnel items where cobalt does
- [x] Instagram thumbnails come through a proxy tunnel that answers `Cross-Origin-Resource-Policy: cross-origin`
- [x] The ADR 0041 rows for these services are updated
- [x] Open question 92 is marked resolved in PROGRESS
- [x] Tests, ruff and mypy are green
