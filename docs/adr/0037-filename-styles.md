# 0037: Filename styles come from attributes the extractor hands over

- **Status:** Accepted
- **Date:** 2026-12-19

## Context
ADR 0009 (Half A) put a finished filename in every plan. Cobalt's second mechanism,
`create-filename.js`, builds the name from attributes (service, id, title, author,
resolution, quality label, extension) and the request's `filenameStyle`.

## Decision
- `domain/filename.py` holds `FilenameAttributes`, `sanitize_string` and
  `create_filename` (pure, with the same four styles and the same full-width
  replacements for Windows-illegal characters as cobalt).
- `ExtractResult.filename_attributes` is optional. When it is set, `plan_action` names
  the file with `create_filename`; when not, the rules from ADR 0009 apply unchanged.
  `ExtractResult.filename` and `audio_filename` stay required, so a plain fallback
  always exists (it names gifs, as in cobalt).
- `DecideOptions.filename_style` and `plan_action(filename_style=...)` carry the style;
  `POST /` passes `request.filename_style` (the schema default stays `basic`, as in cobalt).
- Not ported yet: `youtubeFormat` and `youtubeDubName` (YouTube, Phase 12).

## Deviations from cobalt
- Cobalt passes `isAudioOnly = (downloadMode == "audio")` to `createFilename`. A
  service that is audio only by itself (Tumblr audio, Newgrounds audio) asked in `auto`
  mode therefore gets a video-style name with `undefined` as the extension, plus the
  audio format. We use the action: the audio plan always asks for the audio-only name.
- Tumblr's video keeps cobalt's plain `tumblr_<id>.mp4` (cobalt sets attributes only
  for its audio posts), so styles affect Tumblr audio only.
- The `cover` image of Newgrounds audio is not used (we do not embed covers yet).

## Newgrounds check (ticket 03)
Newgrounds uses `resolution` and `quality_label` for videos and neither for audio. The
builder needed no change, so it is not Tumblr-shaped.
