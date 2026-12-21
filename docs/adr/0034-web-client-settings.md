# 0034: The web client's settings: only what the server acts on, checked on load, and a key bound to its instance

- **Status:** Accepted
- **Date:** 2026-12-17

## Context
Item 10.7 keeps the user's choices in the browser, and 10.8 sends an API key from them.
cobalt's web app does this in `web/src/lib/settings/defaults.ts` and `state/settings.ts`:

- `defaults.ts` holds about 30 settings in nested groups (`save`, `processing`,
  `appearance`, `accessibility`, `privacy`, `advanced`) under `schemaVersion: 6`.
- `state/settings.ts` writes only what the user changed to `localStorage["settings"]`
  (lines 21-28), merges it over the defaults with `ts-deepmerge` (line 60), migrates older
  versions (line 49), and trusts whatever `JSON.parse` returns.
- `settings/lazy-get.ts` puts a value into the request only when it differs from the default.
- `api-url.ts` uses `new URL(customInstanceURL).origin` when `enableCustomInstances` is on;
  `api.ts:31-35` sends `Authorization: Api-Key <customApiKey>` when `enableCustomApiKey` is on.
- Changing the instance keeps the key.

Our server accepts every field of cobalt's request body, but it acts only on some of them
(open question 38: no metadata; filenames are fixed; no YouTube extractor; no local processing,
ADR 0005).

## Options considered
1. **Port cobalt's whole settings object.** Familiar, but most switches would do nothing,
   and the migrations exist only for cobalt's own history.
2. **A flat object with only the settings our server acts on, every field checked on load.**
   Smaller, nothing misleading, and a bad stored value can't reach the request.

## Decision
Option 2 (`web/src/settings/settings.ts`, `settings.service.ts`):

- **The settings:** `downloadMode` (the save page's switcher, now remembered), `videoQuality`,
  `audioFormat`, `audioBitrate`, `convertGif`, `allowH265`, `tiktokFullAudio`, `alwaysProxy`,
  `instanceUrl` and `apiKey`. The defaults are cobalt's, which are also our server's.
  Left out: `filenameStyle` and `disableMetadata` (accepted but ignored by the server),
  `subtitleLang` (needs a language list; only TikTok reads it), every `youtube*` setting,
  `localProcessing`, `savingMethod`, and the appearance, accessibility and privacy groups.
- **Storage:** `localStorage["settings"]` holds `{ schemaVersion: 1, ...the fields that differ
  from the defaults }`, as in cobalt, so a default changed later reaches users who never
  touched that setting. Any other schema version, broken JSON or a non-object means the
  defaults; there are no migrations until a version 2 exists. Each field is checked by its
  own guard (`FIELD_GUARDS`, a mapped type, so a new field without a guard fails to compile),
  and a bad field falls back to its default alone. Storage that throws (blocked, full) leaves
  the settings in memory for this page load.
- **No enable switches:** an empty `instanceUrl` or `apiKey` means off.
- **The instance is stored as an origin** (`normalizeInstanceUrl`: http or https only), as
  cobalt does. **Changing it clears the key**: a key belongs to one instance, and sending it
  to another, possibly hostile, instance would leak it. Saving the same origin again keeps it.
- **The key** must match the server's `UUID_PATTERN` (lowercase), cobalt's
  `SettingsInput.svelte` pattern. It goes only with `POST /`, never with `GET /` or the
  tunnel probe. `ApiService.request` reads the origin and the key at call time, together.
- **The request body** carries only the request fields that differ from the defaults
  (cobalt's lazy getter), never the instance or the key.
- Both routes are lazy-loaded, which keeps the initial bundle under its budget.

## Consequences
- A setting added later needs a guard, a default, and, if it changes the request, an entry
  in `REQUEST_KEYS`.
- A user coming from cobalt's web app on the same origin (not a real case) would start from
  our defaults, because cobalt's stored object has `schemaVersion: 6`.
- Settings changed in another tab are not picked up until a reload (cobalt doesn't listen
  for the `storage` event either).
- Session tokens and the Turnstile widget (the rest of 10.8) are a separate step: our
  `/session` needs a Turnstile answer, so they come together.

## Amendment (2026-12-17): session tokens and Turnstile (the rest of 10.8)
cobalt asks for a session only when `GET /` advertises `turnstileSitekey` and no API key
is set (`state/turnstile.ts:8-16`), and our `/session` needs a Turnstile answer
(`app.py:536-538`), so the two come together (`web/src/auth/`):

- **`TurnstileService`** loads `https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit`
  once, renders the widget with cobalt's options (`refresh-expired: never`,
  `retry-interval: 800`), and hands out the answer; a request waits at most 15 s for it
  (`error.captcha_too_long`, cobalt `api.ts:14-29`). The widget sits on the save page,
  under the link box, only for an instance with a sitekey and no API key.
- **`SessionService`** trades the answer for `{token, exp}` at `POST /session`
  (`cf-turnstile-response`, 10 s), resets the widget afterwards whatever happened (an
  answer works once), and caches the token while `expiresAt - 2 > now` (cobalt
  `session.ts:46`). **The cache is keyed by origin**: cobalt has one cache, so after an
  instance switch it would send the old instance's token to the new one.
  `auth.not_configured` means "no header" (cobalt `api.ts:58`).
- **`ApiService`** picks the header in cobalt's order (key, then session, then none) and
  retries exactly once after `error.api.auth.jwt.invalid`, with a new session
  (cobalt `api.ts:119-127`).
- **Concurrent `GET /` calls share one request** (open question 72), because the save page
  now asks for the instance info on load, to find the sitekey.
- The response helpers moved to `web/src/api/responses.ts` (re-exported by
  `api.service.ts`), so `SessionService` and `ApiService` don't import each other.

Consequences: 10.9's Content Security Policy must allow `challenges.cloudflare.com` in
`script-src` and `frame-src`, as cobalt's does. Cloudflare's published test keys
(sitekey `1x00000000000000000000AA`, secrets `1x0000000000000000000000000000000AA` to
pass and `2x0000000000000000000000000000000AA` to fail) make the flow testable locally.

## Amendment 2026-12-21: `localProcessing` is now a setting (ADR 0050)
`localProcessing` leaves the "left out" list above. It has three values, `disabled`
(default), `preferred` and `forced`, a control on the settings page, and a guard like every
other field. It follows the rule for the request body: only a value that differs from the
default is sent, so a new user's request is still just the URL. No schema version change was
needed, because the file stores only what differs from the defaults and an older file reads
as `disabled`.
