import type {
  ApiRequest,
  AudioBitrate,
  AudioFormat,
  DownloadMode,
  LocalProcessing,
  VideoQuality,
} from '../api/contract';

// ADR 0034. cobalt web/src/lib/settings/defaults.ts and state/settings.ts, cut
// down to the options our server acts on, flat, with every field checked on load.

export const SCHEMA_VERSION = 1;
export const STORAGE_KEY = 'settings';

export interface Settings {
  readonly downloadMode: DownloadMode;
  readonly videoQuality: VideoQuality;
  readonly audioFormat: AudioFormat;
  readonly audioBitrate: AudioBitrate;
  readonly localProcessing: LocalProcessing;
  readonly convertGif: boolean;
  readonly allowH265: boolean;
  readonly tiktokFullAudio: boolean;
  readonly alwaysProxy: boolean;
  readonly instanceUrl: string; // '' or an origin
  readonly apiKey: string; // '' or a lowercase UUID
}

export type ToggleKey = 'convertGif' | 'allowH265' | 'tiktokFullAudio' | 'alwaysProxy';

// Match ApiRequest defaults so a fresh client sends only the URL.
export const DEFAULT_SETTINGS: Settings = {
  downloadMode: 'auto',
  videoQuality: '1080',
  audioFormat: 'mp3',
  audioBitrate: '128',
  localProcessing: 'disabled',
  convertGif: true,
  allowH265: false,
  tiktokFullAudio: false,
  alwaysProxy: false,
  instanceUrl: '',
  apiKey: '',
};

export const DOWNLOAD_MODES: readonly DownloadMode[] = ['auto', 'audio', 'mute'];
export const VIDEO_QUALITIES: readonly VideoQuality[] = [
  'max',
  '4320',
  '2160',
  '1440',
  '1080',
  '720',
  '480',
  '360',
  '240',
  '144',
];
export const AUDIO_FORMATS: readonly AudioFormat[] = ['best', 'mp3', 'ogg', 'wav', 'opus'];
export const AUDIO_BITRATES: readonly AudioBitrate[] = ['320', '256', '128', '96', '64', '8'];

export const LOCAL_PROCESSING: readonly LocalProcessing[] = ['disabled', 'preferred', 'forced'];

// cobalt SettingsInput.svelte:34; our domain/apikey.py UUID_PATTERN.
export const API_KEY_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export function oneOf<T extends string>(values: readonly T[]): (value: unknown) => value is T {
  return (value: unknown): value is T => values.some((v) => v === value);
}

export const isDownloadMode = oneOf(DOWNLOAD_MODES);
export const isVideoQuality = oneOf(VIDEO_QUALITIES);
export const isAudioFormat = oneOf(AUDIO_FORMATS);
export const isAudioBitrate = oneOf(AUDIO_BITRATES);
export const isLocalProcessing = oneOf(LOCAL_PROCESSING);

export function normalizeInstanceUrl(value: string): string | null {
  const trimmed = value.trim();
  if (trimmed === '') {
    return '';
  }
  let url: URL;
  try {
    url = new URL(trimmed);
  } catch {
    return null;
  }
  return url.protocol === 'http:' || url.protocol === 'https:' ? url.origin : null;
}

export function isApiKey(value: string): boolean {
  return value === '' || API_KEY_PATTERN.test(value);
}

function isBoolean(value: unknown): value is boolean {
  return typeof value === 'boolean';
}

// A mapped type: a field added to Settings without a guard fails to compile.
const FIELD_GUARDS: { readonly [K in keyof Settings]: (value: unknown) => value is Settings[K] } = {
  downloadMode: isDownloadMode,
  videoQuality: isVideoQuality,
  audioFormat: isAudioFormat,
  audioBitrate: isAudioBitrate,
  localProcessing: isLocalProcessing,
  convertGif: isBoolean,
  allowH265: isBoolean,
  tiktokFullAudio: isBoolean,
  alwaysProxy: isBoolean,
  instanceUrl: (value): value is string =>
    typeof value === 'string' && normalizeInstanceUrl(value) === value,
  apiKey: (value): value is string => typeof value === 'string' && isApiKey(value),
};

const SETTING_KEYS = Object.keys(DEFAULT_SETTINGS) as (keyof Settings)[];

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function pick<K extends keyof Settings>(stored: Record<string, unknown>, key: K): Settings[K] {
  // JSON.parse makes "__proto__" an own key, and no setting name exists on
  // Object.prototype, so a plain read can't pick up an inherited value.
  const value = stored[key];
  return FIELD_GUARDS[key](value) ? value : DEFAULT_SETTINGS[key];
}

export function parseSettings(raw: string | null): Settings {
  if (raw === null) {
    return DEFAULT_SETTINGS;
  }
  let stored: unknown;
  try {
    stored = JSON.parse(raw);
  } catch {
    return DEFAULT_SETTINGS;
  }
  if (!isPlainObject(stored) || stored['schemaVersion'] !== SCHEMA_VERSION) {
    return DEFAULT_SETTINGS;
  }
  const settings: Record<string, unknown> = {};
  for (const key of SETTING_KEYS) {
    settings[key] = pick(stored, key);
  }
  return settings as unknown as Settings;
}

function changed(settings: Settings, keys: readonly (keyof Settings)[]): Partial<Settings> {
  const result: Record<string, unknown> = {};
  for (const key of keys) {
    if (settings[key] !== DEFAULT_SETTINGS[key]) {
      result[key] = settings[key];
    }
  }
  return result as Partial<Settings>;
}

// cobalt stores only what the user changed (state/settings.ts:21-28), so a
// default changed later still reaches users who never touched that setting.
export function serializeSettings(settings: Settings): string {
  return JSON.stringify({ schemaVersion: SCHEMA_VERSION, ...changed(settings, SETTING_KEYS) });
}

const REQUEST_KEYS = [
  'downloadMode',
  'videoQuality',
  'audioFormat',
  'audioBitrate',
  'localProcessing',
  'convertGif',
  'allowH265',
  'tiktokFullAudio',
  'alwaysProxy',
] as const satisfies readonly (keyof Settings & keyof ApiRequest)[];

// cobalt lazy-get.ts: only values that differ from the default, so the
// server's defaults stay in charge (and the body stays far below 1024 bytes).
export function requestBody(url: string, settings: Settings): ApiRequest {
  return { url, ...(changed(settings, REQUEST_KEYS) as Partial<ApiRequest>) };
}
