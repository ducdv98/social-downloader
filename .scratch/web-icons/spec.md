# Web client: icons

Status: ready-for-agent

## Problem Statement

The web client is text only. The download button shows `>>`, `...`, `..?`, `>>>` and `!!`, the clear button is a multiplication sign, the page tabs and the mode switcher are plain words, and the browser tab shows Angular's default favicon under the title `SocialDownloaderWeb`. A first-time user cannot tell the app from a template, and the state of a download is hard to read at a glance.

## Solution

The client shows small, consistent icons next to or instead of its text where an icon helps, and has its own app icon. The words stay (as visible text or as accessible labels), so nothing becomes harder to understand or to use with a screen reader.

- Controls and navigation: the download button shows an arrow that changes with the state (idle, working, verifying, done, error); the clear button, the paste button, the two page tabs, the three download modes, the section headings on the settings page, the reset button and the cancel button in the processing dialog get an icon.
- App identity: a favicon, an Apple touch icon, web app manifest icons and a proper page title, all from one original logo.

## User Stories

1. As a user, I want the download button to show an arrow that turns into a spinner while the link is processed, so that I can see something is happening.
2. As a user, I want the same button to show a check mark when the download starts and a warning sign when it fails, so that I notice the result without reading.
3. As a user, I want the clear button in the link box to show a cross, so that its job is obvious.
4. As a user, I want the paste button to show a clipboard next to its word, so that I find it quickly.
5. As a user, I want the save and settings tabs to show a download and a gear icon next to their names, so that I can move around at a glance.
6. As a user, I want each download mode (auto, audio, mute) to show a matching icon next to its name, so that I pick the right one.
7. As a user, I want each settings section (video, audio, local processing, instance, access key) to show an icon in its heading, so that I can scan a long page.
8. As a user, I want the reset button to show an icon that signals a reset, so that I do not press it by accident.
9. As a user, I want the cancel button of the conversion dialog to show a cross next to its word, so that I can stop a job easily.
10. As a user, I want the error dialog to show a warning icon, so that a failure looks different from a normal message.
11. As a user of a screen reader, I want decorative icons hidden from assistive technology and the existing labels unchanged, so that nothing is announced twice or lost.
12. As a user who prefers reduced motion, I want the spinner to stop spinning, so that the page does not move against my settings.
13. As a user in dark or light mode, I want icons to follow the text colour, so that they are always readable and match the theme.
14. As a user, I want a favicon and a home-screen icon that look like the app, so that I can find its tab or its shortcut.
15. As a user, I want the browser tab to say "social downloader" instead of the template's name, so that I know which tab is which.
16. As an operator, I want the icons drawn inline, so that the content security policy does not change and no extra request is made.
17. As an operator, I want the icon files and the manifest served by the same nginx rules and cached sensibly, so that nothing needs special deployment.
18. As a developer, I want every icon to come from one typed list generated from the Tabler Icons package, so that adding an icon is one name in a list and a regenerate.
19. As a developer, I want CI to fail when the generated icon file is out of date, so that it cannot drift from the list (like the API types).
20. As a developer, I want a single `Icon` component used everywhere, so that size, stroke and accessibility are set in one place.
21. As a developer, I want the Tabler licence notice kept in the repository, so that the MIT terms are met.
22. As a developer, I want the logo kept as one SVG source with a script that makes the PNG and ICO files, so that the icon set can be rebuilt.

## Implementation Decisions

- **Icon source.** Tabler Icons, outline set, from the framework-agnostic package (the Angular wrapper supports only Angular 19 and older). The package is a dev dependency, pinned. No cobalt icons or branding are copied (ADR 0032).
- **Generation.** A small script reads a list of icon names and writes one generated TypeScript module with the drawing nodes of exactly those icons (path, circle, rect, line, polyline and similar, without Tabler's invisible background path). A pnpm script runs it, and CI checks the file is current, as it does for the API types.
- **`Icon` component.** One standalone component taking an icon name (a union type of the generated names, so a wrong name is a compile error) and an optional size. It draws an inline SVG with `currentColor`, round caps and joins, `aria-hidden`, and no focus. It never carries its own label: the parent keeps its text or `aria-label`.
- **Placement.** Download button state arrows (idle arrow, spinner while working, a different one while verifying, check, warning); clear button; paste button; the two tabs; the mode switcher items; settings section headings; reset button; the processing dialog's cancel button and the error dialog heading. Existing text and `aria-label` values do not change, so existing specs and e2e selectors keep working. The `BUTTON_TEXT` table that holds `>>` and friends is replaced by an icon table; its labels stay.
- **Motion.** The working spinner rotates with a CSS animation that is switched off under `prefers-reduced-motion: reduce`.
- **App icon.** One original logo as an SVG source (not derived from cobalt's mascot or marks). A script rasterizes it with the headless Chromium that Playwright already installs and writes the favicon SVG, a multi-size ICO, an Apple touch icon (180) and manifest icons (192, 512, plus a maskable 512). A web app manifest is added and linked, with the page title set to "social downloader" and a theme colour.
- **Serving.** New files go in the build's public assets; the existing nginx rules already serve and cache them, and the CSP already allows `img-src 'self'` and `manifest-src 'self'`. The manifest and icons get no year-long immutable cache because their names are not hashed (the `no-cache` rule for other paths applies).
- **Licence notice.** A third-party notices file in `web/` with the Tabler MIT text, linked from the web README.

## Testing Decisions

- A good test checks what the user can perceive and what assistive technology sees: which icon a state shows, that icons are hidden from the accessibility tree, and that labels are unchanged. It does not assert on the SVG path data.
- Prior art: the save page, save dialog and settings page specs in the existing Vitest style; the Playwright smoke test for headers and the SPA fallback.
- `Icon` component spec: renders an SVG for a known name, is `aria-hidden`, follows the size input.
- Save page spec: the download button shows the icon for each state and keeps its `aria-label`.
- Generator: a unit test of the pure part (nodes in, module text out, background path dropped), and the CI "icons are current" step.
- e2e: the page serves the manifest and the icon files with a 200 and the right types, the HTML links them, and the CSP assertions still pass (they run in every test).
- The logo and the visual look are checked by eye, with a screenshot attached to the ticket, not asserted in tests.

## Out of Scope

- Per-service icons (a YouTube or TikTok icon on pickers or in a services list).
- Filled icon variants and an icon picker or theme switch.
- A dark or light logo variant and a splash screen.
- Replacing the page's text controls with icon-only buttons: text stays.
- Installable-app behaviour (service worker, offline support); only the manifest and icons are added.

## Further Notes

- Tabler's package is large (12 MB unpacked) but only the generated module of the chosen icons reaches the bundle.
- Suggested tickets: 01 icon component, generator and icons in the controls; 02 app icon, favicon, manifest and title.
