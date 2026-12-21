import { BUTTON_LABEL, BUTTON_ICON, type DownloadState, RESET_DELAY_MS } from './save-state';

// Step 10.4b: the download button's states
// (cobalt web/src/components/save/buttons/DownloadButton.svelte, i18n/en/a11y/save.json).

const STATES: readonly DownloadState[] = ['idle', 'think', 'check', 'done', 'error'];

describe('RESET_DELAY_MS', () => {
  it('is 1500 ms, as in DownloadButton.svelte:46', () => {
    expect(RESET_DELAY_MS).toBe(1500);
  });
});

describe('BUTTON_ICON', () => {
  it.each([
    { state: 'idle', icon: 'arrow-right' },
    { state: 'think', icon: 'loader-2' },
    { state: 'check', icon: 'refresh' },
    { state: 'done', icon: 'check' },
    { state: 'error', icon: 'alert-triangle' },
  ] as const)('shows $icon for $state', ({ state, icon }) => {
    expect(BUTTON_ICON[state]).toBe(icon);
  });

  it('has an entry for every state and nothing else', () => {
    expect(Object.keys(BUTTON_ICON).sort()).toEqual([...STATES].sort());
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
