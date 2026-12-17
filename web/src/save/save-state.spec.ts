import type { ApiResponse } from '../api/contract';
import {
  BUTTON_LABEL,
  BUTTON_TEXT,
  DOWNLOAD_MODES,
  type DownloadState,
  RESET_DELAY_MS,
  finalState,
  isDownloadMode,
} from './save-state';

// Step 10.4b: the download button's states and the download modes
// (cobalt web/src/components/save/buttons/DownloadButton.svelte, i18n/en/a11y/save.json).

const STATES: readonly DownloadState[] = ['idle', 'think', 'check', 'done', 'error'];

describe('DOWNLOAD_MODES', () => {
  it("lists cobalt's three modes in the switcher's order", () => {
    expect(DOWNLOAD_MODES).toEqual(['auto', 'audio', 'mute']);
  });
});

describe('RESET_DELAY_MS', () => {
  it('is 1500 ms, as in DownloadButton.svelte:46', () => {
    expect(RESET_DELAY_MS).toBe(1500);
  });
});

describe('BUTTON_TEXT', () => {
  it.each([
    { state: 'idle', text: '>>' },
    { state: 'think', text: '...' },
    { state: 'check', text: '..?' },
    { state: 'done', text: '>>>' },
    { state: 'error', text: '!!' },
  ] as const)('shows $text for $state', ({ state, text }) => {
    expect(BUTTON_TEXT[state]).toBe(text);
  });

  it('has an entry for every state and nothing else', () => {
    expect(Object.keys(BUTTON_TEXT).sort()).toEqual([...STATES].sort());
  });
});

describe('BUTTON_LABEL', () => {
  it.each([
    { state: 'idle', label: 'download' },
    { state: 'think', label: 'processing the link...' },
    { state: 'check', label: 'verifying download...' },
    { state: 'done', label: 'downloading done' },
    { state: 'error', label: 'downloading error' },
  ] as const)('says "$label" for $state', ({ state, label }) => {
    expect(BUTTON_LABEL[state]).toBe(label);
  });

  it('has an entry for every state and nothing else', () => {
    expect(Object.keys(BUTTON_LABEL).sort()).toEqual([...STATES].sort());
  });
});

describe('isDownloadMode', () => {
  it.each(['auto', 'audio', 'mute'])('accepts %s', (value) => {
    expect(isDownloadMode(value)).toBe(true);
  });

  it.each([null, '', 'Auto', 'AUDIO', 'video', ' auto', 'auto '])('rejects %j', (value) => {
    expect(isDownloadMode(value)).toBe(false);
  });
});

describe('finalState', () => {
  const responses: { name: string; response: ApiResponse; expected: 'done' | 'error' }[] = [
    {
      name: 'error',
      response: { status: 'error', error: { code: 'error.api.link.invalid' } },
      expected: 'error',
    },
    {
      name: 'critical error',
      response: { status: 'error', error: { code: 'error.api.fetch.critical' }, critical: true },
      expected: 'error',
    },
    {
      name: 'redirect',
      response: { status: 'redirect', url: 'https://cdn.example.com/a.mp4', filename: 'a.mp4' },
      expected: 'done',
    },
    {
      name: 'tunnel',
      response: { status: 'tunnel', url: 'https://api.example.com/tunnel?id=1', filename: 'a.mp4' },
      expected: 'done',
    },
    {
      name: 'picker',
      response: {
        status: 'picker',
        picker: [{ type: 'photo', url: 'https://cdn.example.com/1.jpg' }],
      },
      expected: 'done',
    },
    {
      name: 'local-processing',
      response: {
        status: 'local-processing',
        type: 'merge',
        service: 'twitter',
        tunnel: ['https://api.example.com/tunnel?id=1'],
        output: { type: 'video/mp4', filename: 'a.mp4' },
      },
      expected: 'done',
    },
  ];

  it.each(responses)('gives $expected for a $name response', ({ response, expected }) => {
    expect(finalState(response)).toBe(expected);
  });
});
