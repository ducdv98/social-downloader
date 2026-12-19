# 0050: Limit yt-dlp to the VisionOS client for YouTube

- **Status:** Accepted
- **Date:** 2026-12-19
- **Amends:** [0042](0042-youtube-through-yt-dlp.md)

## Context

YouTube serves the same video through several *clients*: the apps and devices that
call its private API (web, iOS, Android, TV, VisionOS). Each client gets its own list
of formats, and each format is identified by an *itag* (for example `137` is 1080p
h264 video and `140` is AAC audio). A *PO token* is a proof-of-origin value that
YouTube asks some clients to attach to a media URL; without one the media server may
answer HTTP 403.

ADR 0042 left client choice to yt-dlp and said that a datacenter IP answers
`youtube.login`. A live run on an Oracle datacenter IP (yt-dlp 2026.12.12, Node 24,
no cookies, 2026-12-19) showed something different:

- Extraction succeeded and returned 49 formats, so no error reached the API. Of the
  28 HTTPS media URLs, 27 came from the `TVHTML5` client and one (itag 139, a
  low-bitrate audio track) from `VISIONOS`.
- Every single request to a `TVHTML5` URL answered 403 (HEAD and Range GET, with
  yt-dlp's headers, the tunnel's headers or none). Inside the tunnel, retries (up to
  three HEAD attempts, then chunk reads) got through only some of the time, so the
  same download returned HTTP 200 on one attempt and an empty HTTP 500 on the next.
  Audio-only failed twice out of two.
- yt-dlp keeps one URL per itag, so the failing `TVHTML5` URLs shadowed the `VISIONOS`
  ones for every itag except 139.
- The `TVHTML5` URLs carried no `pot` parameter, and yt-dlp's policy table has no PO
  token entry for that client. Installing `bgutil-ytdlp-pot-provider` 2.0.2 changed
  nothing: yt-dlp never asked it for a token for these URLs.

Forced to one client at a time, with the same yt-dlp and no cookies:

| `player_client` | HTTPS formats | Result |
|---|---|---|
| `visionos` | 27, up to 2160p, no `pot` | 206 for video and audio in 4 of 4 runs, three 8 MB chunks each |
| `tv_simply` with the bgutil provider | 27, up to 2160p, `pot` on every URL | 206 in 4 of 4 runs |
| `web`, `web_safari`, `mweb`, `web_embedded`, `tv` | 1 | Only SABR streams, nothing yt-dlp can use over HTTPS |
| `ios`, `android_vr` | 0 or 1 | Skipped by yt-dlp: they need a PO token it did not have |

cobalt reached the same place by another road. Its default client `IOS` now gets 403s
on media URLs (issues #1455, #1475), and two open pull requests, #1581 and #1594, add
`VISIONOS` as an opt-in client. An earlier `ANDROID_VR` workaround stopped working, so
any client trick may be short-lived.

## Decision

`extractors/youtube.py::ytdlp_fetch` passes
`extractor_args={"youtube": {"player_client": ["visionos"]}}` to yt-dlp. Format
selection (`domain/youtube.py`), the chunked tunnel and the URL refresh of
[ADR 0048](0048-refresh-youtube-tunnel-urls.md) stay as they are.
`tests/test_youtube.py::test_yt_dlp_is_limited_to_the_visionos_client` pins the option
with a fake `YoutubeDL`.

After the change the same host returned HTTP 200 and a valid file (ffprobe) for all 8
requests of the full flow: five default 1080p merges (84,356,546 bytes each), a 360p
merge, an mp3 audio download and a 720p mute download.

## Options considered

1. **Keep yt-dlp's default client mix.** Rejected: it fails about half of the
   downloads from this host, and the failure is an empty 500 after the API said "ok".
2. **`tv_simply` plus a PO token provider (`bgutil-ytdlp-pot-provider`).** Works in
   the test, but adds a sidecar container, a plugin tied to yt-dlp's version and a
   second thing to keep alive. Kept as the fallback if VisionOS stops working.
3. **Several clients in one list** (`["visionos", "tv_simply"]`). Not tested.
   Whichever client yt-dlp prefers per itag would decide the outcome again.
4. **Cookies from a throwaway account.** Not tested. cobalt's issue #1258 reports
   mixed results, and YouTube rate-limits accounts.

## Consequences

- No new dependency and no new service. `ytdlp_fetch` carries one more option.
- Corrects ADR 0042 in two places. A datacenter IP does not always give
  `youtube.login`: from this host it gave working extraction and dead URLs. And the
  PO token flow is not needed here, but it stays an option (2 above) if a client change
  makes it necessary.
- The choice depends on one client that YouTube can restrict at any time. cobalt's
  `ANDROID_VR` workaround did exactly that. When it breaks, the symptom is again a 403
  in the tunnel, not an extraction error.
- cobalt's pull request #1581 says `VISIONOS` fails on made-for-kids videos. Not tested
  here, so such videos may now return `youtube.no_matching_format` or `fetch.fail`.
- Not tested: age-restricted, live and very long videos, other IPs, and a host
  without Node.
- Still open: a stream rejected upstream surfaces as an empty HTTP 500 with no log
  line. This ADR does not change that.
