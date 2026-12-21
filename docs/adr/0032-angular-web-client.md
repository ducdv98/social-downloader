# 0032: An Angular web client in `web/`, before the rest of Phase 9

- **Status:** Accepted
- **Date:** 2026-12-15

## Context
The API is complete enough to use: `POST /` answers redirects, tunnels and pickers,
`GET /tunnel` streams and answers cobalt's `&p=1` probe, CORS is configurable (ADR 0024),
and API keys and session tokens exist (ADRs 0020 and 0021). Only `curl` and tests use
it today. Phase 9 (hard extractors) is open after item 1 (Facebook).

cobalt ships its client in the same repository. It is a pnpm workspace
(`pnpm-workspace.yaml`: `api`, `web`, `packages/*`):

- `api/` is the Node server, and the only thing the root `Dockerfile` builds.
- `web/` is a SvelteKit app built as static files (`@sveltejs/adapter-static`). The API
  URL is fixed at build time (`WEB_DEFAULT_API`), and the browser talks to the API over
  HTTP and CORS. The web app imports no API code.
- Inside `web/src`: `routes/` (pages), `components/` (UI pieces), `lib/api/` (HTTP calls
  and the `savingHandler` that dispatches on `status`), `lib/state/` (Svelte stores),
  `lib/settings/` (defaults and migrations, stored in `localStorage`), `lib/types/`
  (TypeScript copies of the API contract, written by hand), `lib/task-manager/`
  (in-browser ffmpeg through libav.js for `local-processing`), and `i18n/`.

The owner wants a client next, written in Angular rather than Svelte.

## Options considered
1. **Finish Phase 9 first.** Keeps the order, but the hard extractors are open-ended
   (YouTube needs research first), so the client could wait a long time.
2. **Angular client in a separate repository.** Clean separation, but two repositories
   for one learning project, and API and client changes can't land in one commit.
3. **Angular client in `web/` in this repository, like cobalt's `web/`.** One place,
   one history, one `compose.yaml`; the Python code stays where it is.
4. **Server-rendered pages from FastAPI (Jinja templates).** No second toolchain, but it
   breaks the API-only design, and it is not what cobalt does.

## Decision
Option 3. Phase 10 builds an Angular app in `web/` as a static build that calls the API
over HTTP with CORS, the same split as cobalt. Phase 9 pauses after item 1 and resumes
after Phase 10. The Python package stays at the repository root; it does not move to
`api/`.

## Consequences
- The repository has two toolchains (uv and pnpm). CI gets a second job, and the
  pre-commit hooks stay Python-only unless Phase 10 adds web hooks.
- The client depends only on the HTTP contract, so adding a service in Phase 9 needs no
  client change. The cost is that the contract lives twice (pydantic and TypeScript);
  step 10.2 decides how drift is caught.
- The Python package is not moved, so no paths change in CI, the `Dockerfile`,
  pre-commit or the existing ADRs. The repository looks less symmetric than cobalt's
  (`src/` beside `web/` instead of `api/` beside `web/`).
- cobalt's in-browser processing (`local-processing`, libav.js) is out of scope: our API
  never sends that response yet (ADR 0005).
- cobalt's web code is licensed CC-BY-NC-SA-4.0 and its branding is copyrighted. We study
  its behaviour and write our own Angular code; we copy none of its code, text or assets.

## Amendment (2026-12-15): Angular 22 or newer, and UI SDK for the UI parts
The owner set two requirements when Phase 10 started:

- **Angular 22 or newer.** The workspace comes from `@angular/cli@22` (22.3 on this
  date): standalone components, no Zone.js (zoneless change detection), Vitest as the
  unit-test runner, TypeScript 6 (whose `strict` default is on, checked with a probe),
  and no server-side rendering, because the app is a static build like cobalt's.
- **UI SDK** (`@ui-sdk/angular` and its peer `@ui-sdk/core`, Apache-2.0, from
  `vercel-labs/ui`) for the interactive parts: input, button, segmented control, dialog,
  toast. Its components are unstyled directives with keyboard, focus and screen-reader
  support built in; they are imported per entry point (`@ui-sdk/angular/button`), need
  no provider, and get a default look from `@ui-sdk/core/web.css`. Version
  `0.1.0-beta.25` declares `@angular/core` `^21.0.0 || ^22.0.0`.

Consequences:
- UI SDK is in beta and says its APIs may change, so pin its exact version in
  `package.json` and read its changelog before each upgrade.
- Its peer range stops at Angular 22. An Angular 23 upgrade has to wait until UI SDK
  supports it.
- It is installed in step 10.4, where the first component uses it, not in the skeleton.
- **pnpm** (10.28 on this date), the same package manager as cobalt; chosen by the owner
  over npm. `ng new --package-manager=pnpm` writes `pnpm-lock.yaml`, `"packageManager"`
  in `package.json`, and a `pnpm-workspace.yaml` whose `allowBuilds` denies the install
  scripts of `esbuild`, `lmdb`, `msgpackr-extract` and `@parcel/watcher`. Tests and the
  build pass with them denied (checked with a probe), so the file stays as generated.

## Amendment 2026-12-21: in-browser processing is now in scope (ADR 0050)
The line above that puts `local-processing` and libav.js out of scope is superseded: the web
client runs those answers in the browser (Phase 14, ADR 0050). The licence rule stays: the
error texts, the argument lists and the component code are written for this project, and a
review on 2026-12-21 caught and fixed copied wording.
