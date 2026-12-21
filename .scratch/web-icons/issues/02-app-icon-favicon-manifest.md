# 02: App icon, favicon, manifest and page title

Status: done (2026-12-21), one criterion adjusted

**Parent:** `../spec.md`

**What to build:** The app has its own look in the browser tab and on a home screen. One original logo is kept as an SVG source. A script rasterizes it with Playwright's headless Chromium into a favicon SVG, a multi-size ICO, an Apple touch icon, and the manifest icons (192, 512 and a maskable 512). A web app manifest is added and linked, the page title becomes "social downloader", and a theme colour is set. The default Angular favicon is removed.

**Blocked by:** None (can start immediately)

## Acceptance criteria

- [x] The logo SVG source is in the repository, original, and not derived from cobalt's mascot or marks
- [x] A script rebuilds every PNG and the ICO from the SVG source, and the generated files are committed
- [x] The HTML links the SVG favicon, the ICO fallback, the Apple touch icon and the manifest, and sets the title and theme colour
- [x] The manifest has the name, short name, start URL, display mode, colours and the three icons (one maskable)
- [x] Served by nginx: the icons and the manifest answer 200 with the right content types, are not cached for a year, and the CSP is unchanged
- [x] The e2e test checks the manifest and icon responses and the page title, and the CSP checks pass
- [x] The 512, maskable 512 and 180 pixel icons were looked at; the 16 and 32 pixel sizes were not (PROGRESS.md question 114)
- [x] Open question 91 in `docs/PROGRESS.md` (title and favicon) is marked resolved
- [x] Lint, formatting, type check, unit tests, build and e2e pass
