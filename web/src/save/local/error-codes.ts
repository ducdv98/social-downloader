export const LOCAL_ERROR_CODES = [
  'queue.worker_didnt_start',
  'queue.generic_error',
  'queue.fetch.network',
  'queue.fetch.bad_response',
  'queue.ffmpeg.probe_failed',
  'queue.ffmpeg.out_of_memory',
  'queue.ffmpeg.no_input_format',
  'queue.ffmpeg.no_input_type',
  'queue.ffmpeg.crashed',
  'queue.ffmpeg.no_render',
  'queue.ffmpeg.no_args',
  'queue.ffmpeg.no_audio_channel',
  'queue.ffmpeg.unsupported_type',
] as const;

export type LocalErrorCode = (typeof LOCAL_ERROR_CODES)[number];
