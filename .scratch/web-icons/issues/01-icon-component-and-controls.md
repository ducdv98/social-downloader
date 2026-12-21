# 01: Icon component, generator and icons in the controls

Status: done (2026-12-21)

**Parent:** `../spec.md`

**What to build:** The web client draws Tabler icons through one `Icon` component, fed by a generated typed module, and uses them in the controls and navigation listed in the spec. The download button's arrow changes with the state and spins while working (not under reduced motion); the clear, paste, tabs, mode switcher, settings headings, reset, cancel and error dialog get their icons. Words and `aria-label` values stay as they are. The generator, the licence notice and a CI step that fails when the generated file is stale come with it.

**Blocked by:** None (can start immediately)

## Acceptance criteria

- [x] One `Icon` component takes a name from a generated union type and an optional size, draws an inline SVG in `currentColor`, and is hidden from assistive technology
- [x] A generated module holds only the icons in the project's list; the generator's pure part has a unit test (background path dropped, nodes kept)
- [x] A pnpm script regenerates it, and a CI step fails when it is out of date
- [x] The download button shows an icon for each of the five states and keeps its current `aria-label` for each state
- [x] The clear button, paste button, both tabs, the three modes, the five settings headings, the reset button, the processing dialog's cancel button and the error dialog heading show their icons
- [x] The spinner does not animate under `prefers-reduced-motion: reduce`
- [x] Existing specs and e2e tests pass without changing their selectors or labels, except where a spec asserted the old `>>` text, which now asserts the icon
- [x] The CSP is unchanged and the e2e CSP checks pass
- [x] The Tabler licence notice is in the repository and linked from the web README
- [x] Lint, formatting, type check, unit tests and build pass; the initial bundle grew from 354.9 kB to 365.2 kB raw (about 3 kB more over the wire), accepted
