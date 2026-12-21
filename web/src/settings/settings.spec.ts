import {
  API_KEY_PATTERN,
  AUDIO_BITRATES,
  AUDIO_FORMATS,
  DEFAULT_SETTINGS,
  DOWNLOAD_MODES,
  LOCAL_PROCESSING,
  SCHEMA_VERSION,
  STORAGE_KEY,
  type Settings,
  VIDEO_QUALITIES,
  isApiKey,
  isAudioBitrate,
  isAudioFormat,
  isDownloadMode,
  isLocalProcessing,
  isVideoQuality,
  normalizeInstanceUrl,
  oneOf,
  parseSettings,
  requestBody,
  serializeSettings,
} from './settings';

// Step 10.7: settings (cobalt web/src/lib/settings/defaults.ts, lazy-get.ts,
// state/settings.ts; ADR 0034).

const KEY = '0f1e2d3c-4b5a-4968-8776-655443322110';
const URL_ = 'https://x.com/user/status/123';

function stored(fields: Record<string, unknown>, version: unknown = SCHEMA_VERSION): string {
  return JSON.stringify({ schemaVersion: version, ...fields });
}

describe('constants', () => {
  it('uses schema version 1 under the key "settings"', () => {
    expect(SCHEMA_VERSION).toBe(1);
    expect(STORAGE_KEY).toBe('settings');
  });

  it("uses the server's defaults", () => {
    expect(DEFAULT_SETTINGS).toEqual({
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
    });
  });

  it('lists the download modes in the switcher order', () => {
    expect(DOWNLOAD_MODES).toEqual(['auto', 'audio', 'mute']);
  });

  it('lists every video quality, best first', () => {
    expect(VIDEO_QUALITIES).toEqual([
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
    ]);
  });

  it('lists every audio format and bitrate', () => {
    expect(AUDIO_FORMATS).toEqual(['best', 'mp3', 'ogg', 'wav', 'opus']);
    expect(AUDIO_BITRATES).toEqual(['320', '256', '128', '96', '64', '8']);
  });

  it("uses the server's key pattern", () => {
    expect(API_KEY_PATTERN.source).toBe(
      '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$',
    );
  });
});

describe('oneOf', () => {
  const isColor = oneOf(['red', 'blue'] as const);

  it.each(['red', 'blue'])('accepts %s', (value) => {
    expect(isColor(value)).toBe(true);
  });

  it.each([null, undefined, '', 'Red', 'green', 1, {}, ['red']])('rejects %j', (value) => {
    expect(isColor(value)).toBe(false);
  });
});

describe('the list guards', () => {
  it.each([
    { name: 'isDownloadMode', guard: isDownloadMode, values: DOWNLOAD_MODES },
    { name: 'isVideoQuality', guard: isVideoQuality, values: VIDEO_QUALITIES },
    { name: 'isLocalProcessing', guard: isLocalProcessing, values: LOCAL_PROCESSING },
    { name: 'isAudioFormat', guard: isAudioFormat, values: AUDIO_FORMATS },
    { name: 'isAudioBitrate', guard: isAudioBitrate, values: AUDIO_BITRATES },
  ])('$name accepts its own list', ({ guard, values }) => {
    for (const value of values) {
      expect(guard(value)).toBe(true);
    }
  });

  it.each([null, '', 'Auto', ' auto', 'video', 1080, '1080p', 'MP3', 128, 'flac'])(
    'none accepts %j',
    (value) => {
      expect(isDownloadMode(value)).toBe(false);
      expect(isVideoQuality(value)).toBe(false);
      expect(isAudioFormat(value)).toBe(false);
      expect(isLocalProcessing(value)).toBe(false);
      expect(isAudioBitrate(value)).toBe(false);
    },
  );
});

describe('normalizeInstanceUrl', () => {
  it.each([
    { value: '', origin: '' },
    { value: '   ', origin: '' },
    { value: 'https://dl.example.com', origin: 'https://dl.example.com' },
    { value: 'https://dl.example.com/', origin: 'https://dl.example.com' },
    { value: ' https://dl.example.com/api?x=1#y ', origin: 'https://dl.example.com' },
    { value: 'HTTPS://DL.EXAMPLE.COM', origin: 'https://dl.example.com' },
    { value: 'http://localhost:9000', origin: 'http://localhost:9000' },
    { value: 'https://dl.example.com:443', origin: 'https://dl.example.com' },
    { value: 'https://user:pass@dl.example.com', origin: 'https://dl.example.com' },
  ])('gives $origin for $value', ({ value, origin }) => {
    expect(normalizeInstanceUrl(value)).toBe(origin);
  });

  it.each([
    'dl.example.com',
    'not a url',
    'ftp://dl.example.com',
    'javascript:alert(1)',
    'file:///etc/passwd',
    'https://',
  ])('rejects %j', (value) => {
    expect(normalizeInstanceUrl(value)).toBeNull();
  });
});

describe('isApiKey', () => {
  it.each(['', KEY, '00000000-0000-0000-0000-000000000000'])('accepts %j', (value) => {
    expect(isApiKey(value)).toBe(true);
  });

  it.each([
    KEY.toUpperCase(),
    ` ${KEY}`,
    `${KEY}0`,
    KEY.slice(1),
    KEY.replaceAll('-', ''),
    '0f1e2d3c-4b5a-4968-8776-65544332211g',
    'key',
  ])('rejects %j', (value) => {
    expect(isApiKey(value)).toBe(false);
  });
});

describe('parseSettings', () => {
  it.each([
    { name: 'nothing stored', raw: null },
    { name: 'invalid JSON', raw: '{' },
    { name: 'an empty string', raw: '' },
    { name: 'JSON null', raw: 'null' },
    { name: 'an array', raw: '[]' },
    { name: 'a string', raw: '"settings"' },
    { name: 'no schema version', raw: JSON.stringify({ audioFormat: 'ogg' }) },
    { name: 'schema version 0', raw: stored({ audioFormat: 'ogg' }, 0) },
    { name: 'schema version 2', raw: stored({ audioFormat: 'ogg' }, 2) },
    { name: 'schema version "1"', raw: stored({ audioFormat: 'ogg' }, '1') },
    { name: "cobalt's nested settings", raw: stored({ save: { audioFormat: 'ogg' } }, 6) },
  ])('gives the defaults for $name', ({ raw }) => {
    expect(parseSettings(raw)).toEqual(DEFAULT_SETTINGS);
  });

  it('gives the defaults for only a schema version', () => {
    expect(parseSettings(stored({}))).toEqual(DEFAULT_SETTINGS);
  });

  it('keeps existing version 1 preferences and defaults missing localProcessing to disabled', () => {
    expect(parseSettings('{"schemaVersion":1,"videoQuality":"720"}')).toEqual({
      ...DEFAULT_SETTINGS,
      videoQuality: '720',
      localProcessing: 'disabled',
    });
  });

  it('reads every field', () => {
    const settings: Settings = {
      downloadMode: 'audio',
      videoQuality: '720',
      audioFormat: 'opus',
      audioBitrate: '320',
      localProcessing: 'preferred',
      convertGif: false,
      allowH265: true,
      tiktokFullAudio: true,
      alwaysProxy: true,
      instanceUrl: 'https://dl.example.com',
      apiKey: KEY,
    };
    expect(parseSettings(stored({ ...settings }))).toEqual(settings);
  });

  it.each([
    { key: 'downloadMode', value: 'video' },
    { key: 'videoQuality', value: 1080 },
    { key: 'audioFormat', value: 'flac' },
    { key: 'audioBitrate', value: '512' },
    { key: 'localProcessing', value: 'automatic' },
    { key: 'convertGif', value: 'false' },
    { key: 'allowH265', value: 1 },
    { key: 'tiktokFullAudio', value: null },
    { key: 'alwaysProxy', value: 'yes' },
    { key: 'instanceUrl', value: 'https://dl.example.com/' },
    { key: 'instanceUrl', value: 'javascript:alert(1)' },
    { key: 'instanceUrl', value: 42 },
    { key: 'apiKey', value: KEY.toUpperCase() },
    { key: 'apiKey', value: 'secret' },
  ])('drops only a bad $key ($value) and keeps the rest', ({ key, value }) => {
    // A good field next to the bad one; never the field under test.
    const kept = key === 'audioFormat' ? { videoQuality: '720' } : { audioFormat: 'wav' };
    const parsed = parseSettings(stored({ ...kept, [key]: value }));
    expect(parsed).toEqual({ ...DEFAULT_SETTINGS, ...kept });
  });

  it('ignores unknown fields', () => {
    const parsed = parseSettings(stored({ audioFormat: 'wav', theme: 'dark' }));
    expect(parsed).toEqual({ ...DEFAULT_SETTINGS, audioFormat: 'wav' });
    expect(parsed).not.toHaveProperty('theme');
  });

  it('does not read fields from Object.prototype', () => {
    const raw = '{"schemaVersion":1,"__proto__":{"audioFormat":"ogg"}}';
    expect(parseSettings(raw)).toEqual(DEFAULT_SETTINGS);
  });
});

describe('serializeSettings', () => {
  it('writes only the schema version for the defaults', () => {
    expect(JSON.parse(serializeSettings(DEFAULT_SETTINGS))).toEqual({ schemaVersion: 1 });
  });

  it('writes only the fields that differ from the defaults', () => {
    const settings = { ...DEFAULT_SETTINGS, audioFormat: 'ogg', convertGif: false } as const;
    expect(JSON.parse(serializeSettings(settings))).toEqual({
      schemaVersion: 1,
      audioFormat: 'ogg',
      convertGif: false,
    });
  });

  it('writes the instance and the key', () => {
    const settings = { ...DEFAULT_SETTINGS, instanceUrl: 'https://dl.example.com', apiKey: KEY };
    expect(JSON.parse(serializeSettings(settings))).toEqual({
      schemaVersion: 1,
      instanceUrl: 'https://dl.example.com',
      apiKey: KEY,
    });
  });

  it.each(['preferred', 'forced'] as const)('round-trips localProcessing %s', (localProcessing) => {
    const settings = { ...DEFAULT_SETTINGS, localProcessing };
    expect(parseSettings(serializeSettings(settings))).toEqual(settings);
  });

  it('round-trips through parseSettings', () => {
    const settings: Settings = {
      ...DEFAULT_SETTINGS,
      downloadMode: 'mute',
      videoQuality: 'max',
      alwaysProxy: true,
      apiKey: KEY,
    };
    expect(parseSettings(serializeSettings(settings))).toEqual(settings);
  });
});

describe('requestBody', () => {
  it('sends only the url for the defaults', () => {
    expect(requestBody(URL_, DEFAULT_SETTINGS)).toEqual({ url: URL_ });
  });

  it.each(['preferred', 'forced'] as const)('includes localProcessing %s', (localProcessing) => {
    const settings = { ...DEFAULT_SETTINGS, localProcessing };
    expect(requestBody(URL_, settings)).toEqual({ url: URL_, localProcessing });
  });

  it('sends every request field that differs from the defaults', () => {
    const settings: Settings = {
      ...DEFAULT_SETTINGS,
      downloadMode: 'audio',
      videoQuality: '480',
      audioFormat: 'best',
      audioBitrate: '64',
      convertGif: false,
      allowH265: true,
      tiktokFullAudio: true,
      alwaysProxy: true,
    };
    expect(requestBody(URL_, settings)).toEqual({
      url: URL_,
      downloadMode: 'audio',
      videoQuality: '480',
      audioFormat: 'best',
      audioBitrate: '64',
      convertGif: false,
      allowH265: true,
      tiktokFullAudio: true,
      alwaysProxy: true,
    });
  });

  it('never sends the instance or the key', () => {
    const settings = { ...DEFAULT_SETTINGS, instanceUrl: 'https://dl.example.com', apiKey: KEY };
    expect(requestBody(URL_, settings)).toEqual({ url: URL_ });
  });

  it('stays far below the server limit of 1024 bytes with every field and a 512-char link', () => {
    const settings: Settings = {
      ...DEFAULT_SETTINGS,
      downloadMode: 'audio',
      videoQuality: '4320',
      audioFormat: 'opus',
      audioBitrate: '320',
      localProcessing: 'preferred',
      convertGif: false,
      allowH265: true,
      tiktokFullAudio: true,
      alwaysProxy: true,
    };
    const body = JSON.stringify(requestBody(`https://x.com/${'a'.repeat(498)}`, settings));
    expect(new TextEncoder().encode(body).length).toBeLessThan(1024);
  });
});
