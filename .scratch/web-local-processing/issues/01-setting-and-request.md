# 01: Local processing setting and request

Status: done (2026-12-21)

**Parent:** `../spec.md`

**What to build:** The web client gets a local processing setting with three values, `disabled`, `preferred` and `forced`, and sends it with every save request. A user opens the settings page, picks a value, reloads, and finds it still chosen. The default is `disabled`, so nothing changes for anyone who does not opt in. Stored settings from before this ticket are migrated and get `disabled`. Nothing converts yet: an answer of `local-processing` still ends in the existing unsupported error until ticket 02.

**Blocked by:** None (can start immediately)

## Acceptance criteria

- [x] The settings page shows the three values as a control in the style of the existing options, with `disabled` selected for a new user
- [x] The choice is saved in the browser and survives a reload
- [x] Settings saved before this ticket load without error and read as `disabled` (migration test)
- [x] Every save request carries the current setting in the field the generated request type already defines
- [x] A request made with `preferred` and one made with `forced` are covered by specs on the highest seam (the saving handler with a fake API)
- [x] The settings service, migration and page control have specs in the style of the existing settings specs
- [x] Lint, type check, unit tests and the build pass
