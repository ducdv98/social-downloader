import type { ErrorInfo } from '../api/contract';

export const GENERIC = 'error.api.generic';
// Client-only codes: the server never sends them (cobalt saving-handler.ts:109 and :150).
export const UNKNOWN_RESPONSE = 'error.api.unknown_response';
export const TUNNEL_PROBE = 'error.tunnel.probe';

const OUT_OF_DATE =
  "couldn't send the request to the processing instance. this is probably caused by the web app being out of date. reload the app and try again!";
const KEY_MISSING =
  "an access key is required to use this processing instance but it's missing. add it in instance settings!";

// Keyed by the full code. Texts from cobalt web/i18n/en/error/api.json and
// error.json where cobalt has the code; our own where it doesn't (marked "ours").
// A Map, so a code like "constructor" can't find Object.prototype members.
export const ERROR_MESSAGES: ReadonlyMap<string, string> = new Map([
  // Sent by the client itself.
  [
    'error.api.unreachable',
    "couldn't connect to the processing instance. check your internet connection and try again!",
  ],
  [
    'error.api.timed_out',
    'the processing instance took too long to respond. it may be overwhelmed at the moment, try again in a few seconds!',
  ],
  [
    UNKNOWN_RESPONSE,
    "couldn't read the response from the processing instance. this is probably caused by the web app being out of date. reload the app and try again!",
  ],
  [
    TUNNEL_PROBE,
    "couldn't test this tunnel. your browser or network configuration may be blocking access to one of the processing servers. are you sure you don't have any weird browser extensions?",
  ],
  [
    // CAPTCHA_TOO_LONG in auth/session.service.ts: cobalt's own key (error.json:8).
    'error.captcha_too_long',
    "cloudflare turnstile is taking too long to check if you're not a bot. try again, but if it takes way too long again, you can try: disabling weird browser extensions, changing networks, using a different browser, or checking your device for malware.",
  ],

  // Browser processing workers (ours: ADR 0032 forbids copying cobalt's texts).
  [
    'queue.worker_didnt_start',
    "the converter didn't start in your browser. reload the page and try again.",
  ],
  [
    'queue.generic_error',
    'the converter stopped unexpectedly. try again, and check the browser console if it keeps happening.',
  ],
  [
    'queue.fetch.network',
    "couldn't download the file through the tunnel. check your connection and try again.",
  ],
  [
    'queue.fetch.bad_response',
    'the tunnel refused to send the file. the link may have expired, so try saving it again.',
  ],
  [
    'queue.ffmpeg.probe_failed',
    "couldn't read this file. it may be damaged or in a format the browser converter doesn't know.",
  ],
  [
    'queue.ffmpeg.out_of_memory',
    'the browser ran out of memory while converting this file. try a smaller video or another download mode.',
  ],
  [
    'queue.ffmpeg.no_input_format',
    'the downloaded file has no format the browser converter can read.',
  ],
  [
    'queue.ffmpeg.no_input_type',
    "the downloaded file didn't say what kind of media it is, so the converter can't use it.",
  ],
  [
    'queue.ffmpeg.crashed',
    'the conversion failed in your browser. try again, or try another download mode.',
  ],
  ['queue.ffmpeg.no_render', 'the conversion finished but produced an empty file.'],
  [
    'queue.ffmpeg.no_args',
    'the instance answered without the details needed to convert this file.',
  ],
  [
    'queue.ffmpeg.no_audio_channel',
    "this video has no audio track, so there's no sound to extract.",
  ],
  [
    'queue.ffmpeg.unsupported_type',
    "this kind of conversion can't run in the browser yet, try another download mode",
  ],

  // The request itself.
  [
    GENERIC,
    "something went wrong and i couldn't get anything for you, try again in a few seconds. if the issue sticks, please report it!",
  ],
  ['error.api.invalid_body', OUT_OF_DATE],
  ['error.api.header.accept', OUT_OF_DATE], // ours
  ['error.api.header.content_type', OUT_OF_DATE], // ours
  ['error.api.link.missing', "there's no link to download. paste one and try again!"], // ours
  ['error.api.rate_exceeded', "you're making too many requests. try again in {{ limit }} seconds."],

  // Auth.
  [
    'error.api.auth.not_configured', // ours
    "this processing instance doesn't hand out session tokens. if you run it, check its settings!",
  ],
  [
    'error.api.auth.jwt.missing',
    "couldn't authenticate with the processing instance because the access token is missing. try again in a few seconds or reload the page!",
  ],
  [
    'error.api.auth.jwt.invalid',
    "couldn't authenticate with the processing instance because the access token is invalid. try again in a few seconds or reload the page!",
  ],
  [
    'error.api.auth.turnstile.missing',
    "couldn't authenticate with the processing instance because the captcha solution is missing. try again in a few seconds or reload the page!",
  ],
  [
    'error.api.auth.turnstile.invalid',
    "couldn't authenticate with the processing instance because the captcha solution is invalid. try again in a few seconds or reload the page!",
  ],
  ['error.api.auth.key.missing', KEY_MISSING],
  ['error.api.auth.key.not_api_key', KEY_MISSING],
  [
    'error.api.auth.key.invalid',
    'the access key is invalid. reset it in instance settings and use a proper one!',
  ],
  [
    'error.api.auth.key.not_found',
    "the access key you used couldn't be found. are you sure this instance has your key?",
  ],
  [
    'error.api.auth.key.invalid_ip',
    "your ip address couldn't be parsed. something went very wrong. report this issue!",
  ],
  [
    'error.api.auth.key.ip_not_allowed',
    'your ip address is not allowed to use this access key. use a different instance or network!',
  ],
  [
    'error.api.auth.key.ua_not_allowed',
    'your user agent is not allowed to use this access key. use a different client or device!',
  ],

  // The link and the service.
  [
    'error.api.link.invalid',
    'your link is invalid or this service is not supported yet. have you pasted the right link?',
  ],
  [
    'error.api.link.unsupported',
    "{{ service }} is supported, but i couldn't recognize your link. have you pasted the right one?",
  ],
  [
    'error.api.service.unsupported',
    'this service is not supported yet. have you pasted the right link?',
  ],
  [
    'error.api.service.disabled',
    "this service is generally supported, but it's disabled on this processing instance. try a link from another service!",
  ],
  [
    'error.api.service.tunnel_unsupported', // ours
    "this processing instance can't stream this file through itself yet. try another download mode or a different link!",
  ],

  // Fetching from the service.
  [
    'error.api.fetch.fail',
    "something went wrong when fetching info from {{ service }} and i couldn't get anything for you. if this issue sticks, please report it!",
  ],
  [
    'error.api.fetch.critical.core',
    "one of the core modules returned an error that i don't recognize. try again in a few seconds, but if this issue sticks, please report it!",
  ],
  [
    'error.api.fetch.empty',
    "couldn't find any media that i could download for you. are you sure you pasted the right link?",
  ],
  [
    'error.api.fetch.short_link',
    "couldn't get info from the short link. are you sure it works? if it does and you still get this error, please report this issue!",
  ],
  [
    'error.api.content.post.unavailable',
    "couldn't find anything about this post. its visibility may be limited or it may not exist. make sure your link works and try again in a few seconds!",
  ],
  [
    'error.api.service.audio_not_supported',
    "this service doesn't support audio extraction. try a link from another service!",
  ],
  [
    'error.api.content.too_long',
    'media you requested is too long. the duration limit on this instance is {{ limit }} minutes. try something shorter instead!',
  ],
  [
    'error.api.content.video.live',
    "this video is currently live, so i can't download it yet. wait for the live stream to finish and try again!",
  ],
  [
    'error.api.content.video.region',
    'this video is region locked, and the processing instance is in a different location. try a different link!',
  ],
  [
    'error.api.content.video.unavailable',
    "i can't access this video. it may be restricted on {{ service }}'s side. try a different link!",
  ],
  [
    'error.api.content.video.private',
    "this video is private, so i can't access it. change its visibility or try another one!",
  ],
  [
    'error.api.content.video.age',
    "this video is age-restricted, so i can't access it anonymously. try again or try a different link!",
  ],
  [
    'error.api.content.region',
    'this content is region locked, and the processing instance is in a different location. try a different link!',
  ],
  [
    'error.api.content.paid',
    "this content requires purchase. cobalt can't download paid content. try a different link!",
  ],
  [
    'error.api.content.post.private',
    "couldn't get anything about this post because it's from a private account. try a different link!",
  ],
  [
    'error.api.fetch.rate',
    'the processing instance got rate limited by {{ service }}. try again in a few seconds!',
  ],
  [
    'error.api.youtube.no_matching_format',
    "youtube didn't return any acceptable formats. cobalt may not support them or they're re-encoding on youtube's side. try again a bit later, but if this issue sticks, please report it!",
  ],
  [
    'error.api.youtube.login',
    "couldn't get this video because youtube asked the processing instance to prove that it's not a bot. try again in a few seconds, but if it still doesn't work, please report this issue!",
  ],
  [
    'error.api.youtube.api_error',
    "youtube updated something about its api and i couldn't get any info about this video. try again in a few seconds, but if this issue sticks, please report it!",
  ],
  [
    'error.api.youtube.drm',
    "this youtube video is protected by widevine DRM, so i can't download it. try a different link!",
  ],
  [
    'error.api.content.post.age',
    "this post is age-restricted, so i can't access it anonymously. try again or try a different link!",
  ],
]);

const PLACEHOLDER = /\{\{\s*(\w+)\s*\}\}/g;

export function errorMessage(error: ErrorInfo): string {
  const template = ERROR_MESSAGES.get(error.code);
  if (template === undefined) {
    return `${ERROR_MESSAGES.get(GENERIC)} (${error.code})`;
  }
  const context: Readonly<Record<string, unknown>> = error.context ?? {};
  return template.replace(PLACEHOLDER, (placeholder, name: string) =>
    Object.hasOwn(context, name) ? String(context[name]) : placeholder,
  );
}
