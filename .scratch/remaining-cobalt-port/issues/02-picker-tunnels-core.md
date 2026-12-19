# 02: Picker items as tunnels

Status: done (2026-12-19)

**Mode:** [new concept] full mentoring format, the owner writes the code (ADR 0036)

**Parent:** `../spec.md`

**What to build:** The domain already plans picker entries (`PickerEntry.processing`, `PickerPlan.audio`, `apply_overrides` for `alwaysProxy`). The gap is the resolver stub `api/app.py::_picker_response` (ADR 0008): it drops `thumb` and `audio`, sends GIFs as mp4 and answers `tunnel_unsupported` for `alwaysProxy`. Replace it with real tunnels, following cobalt's rules: every thumbnail is a proxy tunnel (a photo's thumbnail is the photo itself), `alwaysProxy` proxies photos and videos, a GIF item is a `gif` tunnel, and the TikTok slideshow audio is a tunnel returned as `audio` and `audioFilename`. Twitter video items also need a `thumb`.

**Blocked by:** None

## Acceptance criteria

- [x] A picker with `alwaysProxy` returns tunnel URLs for photos and videos; without it, direct URLs
- [x] A picker `thumb` is always a proxy tunnel
- [x] A picker `audio` is always a tunnel (TikTok slideshow music downloads through it)
- [x] A GIF item gives a `gif` tunnel when `convertGif` is on and its mp4 when off
- [x] Following each picker tunnel with `GET /tunnel` returns the expected bytes (local CDN fixture)
- [x] Twitter and TikTok pickers use the new path; ADR 0008 is marked superseded
- [x] Tests, ruff and mypy are green
