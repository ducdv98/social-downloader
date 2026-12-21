# 02: App icon, favicon, manifest and page title

Status: ready-for-agent

**Parent:** `../spec.md`

**What to build:** The app has its own look in the browser tab and on a home screen. One original logo is kept as an SVG source. A script rasterizes it with Playwright's headless Chromium into a favicon SVG, a multi-size ICO, an Apple touch icon, and the manifest icons (192, 512 and a maskable 512). A web app manifest is added and linked, the page title becomes "social downloader", and a theme colour is set. The default Angular favicon is removed.

**Blocked by:** None (can start immediately)

## Acceptance criteria

- [ ] The logo SVG source is in the repository, original, and not derived from cobalt's mascot or marks
- [ ] A script rebuilds every PNG and the ICO from the SVG source, and the generated files are committed
- [ ] The HTML links the SVG favicon, the ICO fallback, the Apple touch icon and the manifest, and sets the title and theme colour
- [ ] The manifest has the name, short name, start URL, display mode, colours and the three icons (one maskable)
- [ ] Served by nginx: the icons and the manifest answer 200 with the right content types, are not cached for a year, and the CSP is unchanged
- [ ] The e2e test checks the manifest and icon responses and the page title, and the CSP checks pass
- [ ] A screenshot of the tab and of the icons at 16, 32, 180 and 512 pixels is attached in the ticket's comments for the owner to look at
- [ ] Open question 91 in `docs/PROGRESS.md` (title and favicon) is marked resolved
- [ ] Lint, formatting, type check, unit tests, build and e2e pass
