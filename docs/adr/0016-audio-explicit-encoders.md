# 0016: Audio extraction names its encoder and fixes the m4a movflags

- **Status:** Accepted
- **Date:** 2026-12-06

## Context
Phase 6, item 3b serves `audio` plans. cobalt builds their ffmpeg arguments in
`convertAudio` (`stream/ffmpeg.js:155-190`):

```js
const args = ['-i', streamInfo.urls, '-vn',
    ...(streamInfo.audioCopy ? ['-c:a', 'copy'] : ['-b:a', `${streamInfo.audioBitrate}k`])];
if (streamInfo.audioFormat === 'mp3' && streamInfo.audioBitrate === '8') args.push('-ar', '12000');
if (streamInfo.audioFormat === 'opus') args.push('-vbr', 'off');
if (streamInfo.audioFormat === 'mp4a') args.push('-movflags', 'frag_keyframe+empty_moov');
args.push('-f', streamInfo.audioFormat === 'm4a' ? 'ipod' : streamInfo.audioFormat, 'pipe:3');
```

Two details don't carry over. Both were checked on 2026-12-06 with the local
ffmpeg (Homebrew build):

1. **cobalt never names an encoder.** ffmpeg then uses the muxer's default encoder.
   cobalt ships `ffmpeg-static`, which has all of them. Our local build has no
   `libvorbis`, so `-f ogg` silently wrote **FLAC** in Ogg (ffprobe:
   `codec_name=flac`) and ignored `-b:a`. The file was valid, but it wasn't what
   the user asked for, and it was much bigger.
2. **cobalt checks `'mp4a'`, a format no plan has.** The `m4a` plans (`audioFormat:
   "best"` without a service hint) therefore never get the movflags. Without them,
   `-f ipod` to a pipe fails with `muxer does not support non seekable output` and
   writes 0 bytes. With `frag_keyframe+empty_moov` it wrote a valid AAC file.

## Options considered
1. **Name the encoder for every format** (`AUDIO_ENCODERS`). The output is the
   requested codec, or ffmpeg fails (`Unknown encoder`) and `render` answers 500.
2. **Let ffmpeg pick, like cobalt.** The code is simpler, but the codec depends on
   how ffmpeg was built, and the failure is silent.

## Decision
Option 1, and the movflags check uses `m4a`:
- `AUDIO_ENCODERS` in `infra/ffmpeg_args.py`: `mp3` → `libmp3lame`, `ogg` →
  `libvorbis`, `opus` → `libopus`, `wav` → `pcm_s16le`, `m4a` → `aac`.
  `AUDIO_MUXERS`: every format names its muxer, except `m4a` → `ipod`.
- `audio_args` adds `-c:a <encoder> -b:a <bitrate>k` when it re-encodes, and
  `-c:a copy` when it copies.
- `-ar 12000` (mp3 at 8 kbps: LAME can't reach 8 kbps at 44.1 kHz, so it silently
  used a higher bitrate) and `-vbr off` (opus) are encoder options, so they are
  added only when re-encoding. In practice this matches cobalt, because a copy
  plan is always `m4a`.
- `-movflags frag_keyframe+empty_moov` is added for `m4a`, whether it copies or
  re-encodes.

## Consequences
- An ffmpeg build without one of the five encoders answers 500 for that format.
  Without `libvorbis`, an `ogg` request gives 500 instead of a FLAC file.
  `test_ogg_without_libvorbis_gives_500_not_flac` runs only on such a build, and
  the real-ffmpeg format tests skip a format whose encoder is missing.
- The Phase 8 Dockerfile must install an ffmpeg with `libmp3lame`, `libvorbis` and
  `libopus` (Debian's and Ubuntu's `ffmpeg` packages have all three; CI uses
  Ubuntu's).
- `audioFormat: "best"` without a hint works (an m4a stream), where cobalt's
  version of it fails.
- `libvorbis` at 8 kbps is not verified, because no local build has it. Check it in
  CI or in the Docker image.
