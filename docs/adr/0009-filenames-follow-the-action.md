# 0009: Filenames follow the action and travel in the plan; styles wait for Phase 9

- **Status:** Accepted
- **Date:** 2026-12-04

## Context
Each extractor writes one fixed name (`twitter_1.mp4`, `tiktok_bob_1_audio`). That
name describes what the post holds, but the client should get a name for the file
we deliver. cobalt has two separate mechanisms:

1. **Rules per action** (`match-action.js:31-60`, `174-176`), for services without
   `filenameAttributes`:
   - photo, hls, video: `r.filename` unchanged;
   - gif: the name without its extension, plus `.gif`;
   - mute: `_mute` before the extension (`splitFilenameExtension`, `misc/utils.js:57-66`);
   - audio and picker: `r.audioFilename` plus `.` and the format, added last, after
     the audio case has turned `"best"` into the service's format or `m4a`.
2. **Filename styles** (`create-filename.js`): `filenameStyle` (`classic`, `basic`,
   `pretty`, `nerdy`) builds a name from `filenameAttributes` (title, author,
   quality, ...) and replaces characters Windows forbids with full-width lookalikes.
   Only services that set `filenameAttributes` use it (YouTube, Vimeo, Twitch,
   SoundCloud, ...). Streamable, TikTok and Twitter never do, so `filenameStyle` has
   no effect on them in cobalt either.

## Options considered
1. **Compute the name in the resolver** from the result and the plan. This doesn't
   work: a mute plan for a separate video track is a plain `proxy`, the same as a
   video `proxy`, so the plan alone can't tell whether `_mute` belongs.
2. **Return `(plan, filename)` from `decide`.** This keeps the plan classes unchanged,
   but a picker has no single file, and in Phase 5 each tunnel (the picker's track
   too) needs its own name stored next to its URL.
3. **A required `filename` field on every single-file plan**, chosen in
   `plan_action`, where the action is known.

## Decision
Option 3, plus these choices:

- `RedirectPlan`, `TunnelPlan` and `LocalPlan` have a required `filename: str` (no
  default, so a branch can't forget it). `PickerPlan` has none; its background track
  is a `TunnelPlan` with its own name.
- The rules live in `domain/filename.py` (`split_extension`, `gif_filename`,
  `mute_filename`); the audio name is built in `_audio_plan` from the resolved format.
- `apply_overrides` carries the name into every plan it builds; the resolver reads
  `plan.filename`, never `result.filename`.
- Deviation: `mute_filename` of a name without an extension gives `abc_mute`;
  cobalt gives `abc_mute.` (a trailing dot). None of our extractors reach it.
- `ExtractResult.filename` and `audio_filename` stay required strings (open question
  30): a picker never reads `filename`, and reads `audio_filename` only for its track,
  so a picker's `""` is harmless. A `""` default would let a video extractor forget its
  name without any error.
- Filename styles are not ported yet. They move to Phase 9, with the first service
  that sets attributes, and will live in `domain/filename.py`.

## Consequences
- The name of every planned file is decided once, in the pure domain, and tested
  through `decide`.
- Until Phase 5 the change is invisible through `POST /`: a redirect is always an
  unchanged video, and mute, gif and audio plans are tunnels (ADR 0005).
- `filenameStyle` is accepted and ignored, exactly as cobalt does for our services.
- Picker entries have no filenames yet; cobalt gives them names only inside their
  tunnels (`twitter_<id>_<n>.mp4`, `tiktok_<user>_<id>_photo_<n>.jpg`), so they arrive
  with Phase 5 (ADR 0008).
