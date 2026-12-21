import { APP_BASE_HREF, BrowserPlatformLocation, PlatformLocation } from '@angular/common';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Subject } from 'rxjs';
import { ApiService } from '../api/api.service';
import { DEFAULT_SETTINGS, SCHEMA_VERSION, STORAGE_KEY } from '../settings/settings';
import { SETTINGS_STORAGE, SettingsService } from '../settings/settings.service';
import { Downloader } from './download';
import type { ApiRequest, ApiResponse, InstanceInfo } from '../api/contract';
import { TurnstileService } from '../auth/turnstile.service';
import { MAX_LINK_LENGTH } from './link';
import { LOCAL_ERROR_CODES } from './local/error-codes';
import { type LocalEvent, LocalProcessingError, LocalProcessor } from './local/local-processor';
import { ERROR_MESSAGES } from './errors';
import { SavePage } from './save-page';
import { RESET_DELAY_MS } from './save-state';

// Step 10.4b: the save page (cobalt web/src/components/save/Omnibox.svelte and
// buttons/DownloadButton.svelte). ApiService is replaced by a fake whose answers
// the test sends by hand, so every state of the button can be looked at.
// Step 10.5: the page runs every answer through SavingHandler (its own tests
// cover each status); Downloader is a fake, so no tab is ever opened.

const LINK = 'https://x.com/user/status/123';

const CDN_URL = 'https://cdn.example.com/a.mp4';
const TUNNEL_URL = 'https://api.example.com/tunnel?id=1';

const REDIRECT: ApiResponse = {
  status: 'redirect',
  url: CDN_URL,
  filename: 'a.mp4',
};

const TUNNEL: ApiResponse = {
  status: 'tunnel',
  url: TUNNEL_URL,
  filename: 'a.mp4',
};

const PICKER: ApiResponse = {
  status: 'picker',
  picker: [{ type: 'photo', url: 'https://cdn.example.com/1.jpg' }],
};

const LINK_INVALID: ApiResponse = {
  status: 'error',
  error: { code: 'error.api.link.invalid' },
};

class FakeApi {
  // GET / for the sitekey; the test answers it by hand, or never.
  readonly info = new Subject<InstanceInfo | null>();

  instanceInfo(): Subject<InstanceInfo | null> {
    return this.info;
  }

  readonly bodies: ApiRequest[] = [];
  readonly answers: Subject<ApiResponse>[] = [];

  request(body: ApiRequest): Subject<ApiResponse> {
    this.bodies.push(body);
    const answer = new Subject<ApiResponse>();
    this.answers.push(answer);
    return answer;
  }

  // Like ApiService: exactly one value, then complete.
  answer(response: ApiResponse, index = this.answers.length - 1): void {
    const answer = this.answers[index];
    answer.next(response);
    answer.complete();
  }

  readonly probes: string[] = [];
  readonly probeAnswers: Subject<boolean>[] = [];

  probeTunnel(url: string): Subject<boolean> {
    this.probes.push(url);
    const answer = new Subject<boolean>();
    this.probeAnswers.push(answer);
    return answer;
  }

  answerProbe(ok: boolean): void {
    const answer = this.probeAnswers[this.probeAnswers.length - 1];
    answer.next(ok);
    answer.complete();
  }
}

class FakeDownloader {
  readonly opened: string[] = [];
  allowed = true;

  open(url: string): boolean {
    if (this.allowed) {
      this.opened.push(url);
    }
    return this.allowed;
  }
}

let localEvents: Subject<LocalEvent>;
let api: FakeApi;
let downloader: FakeDownloader;
let storage: Map<string, string>;
let fixture: ComponentFixture<SavePage>;

function start(): void {
  fixture = TestBed.createComponent(SavePage);
  fixture.detectChanges();
}

function render(): void {
  fixture.detectChanges();
}

function root(): HTMLElement {
  return fixture.nativeElement as HTMLElement;
}

function find<T extends Element>(selector: string): T | null {
  return root().querySelector<T>(selector);
}

function get<T extends Element>(selector: string): T {
  const element = find<T>(selector);
  if (element === null) {
    throw new Error(`no element matches ${selector}`);
  }
  return element;
}

function input(): HTMLInputElement {
  return get<HTMLInputElement>('input[uiInput]');
}

function downloadButton(): HTMLButtonElement | null {
  return find<HTMLButtonElement>('button.download');
}

function clearButton(): HTMLButtonElement | null {
  return find<HTMLButtonElement>('[data-slot="input-clear"]');
}

function pasteButton(): HTMLButtonElement {
  const button = [...root().querySelectorAll<HTMLButtonElement>('button[uiButton]')].find(
    (b) => b.textContent?.trim() === 'paste',
  );
  if (button === undefined) {
    throw new Error('no paste button');
  }
  return button;
}

function modeItem(mode: string): HTMLButtonElement {
  const item = [
    ...root().querySelectorAll<HTMLButtonElement>('button[uiSegmentedControlItem]'),
  ].find((b) => b.textContent?.trim() === mode);
  if (item === undefined) {
    throw new Error(`no mode item ${mode}`);
  }
  return item;
}

function checkedMode(): string | undefined {
  return root()
    .querySelector('button[uiSegmentedControlItem][aria-checked="true"]')
    ?.textContent?.trim();
}

function type(text: string): void {
  const box = input();
  box.value = text;
  box.dispatchEvent(new Event('input', { bubbles: true }));
  render();
}

function press(key: string): void {
  input().dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }));
  render();
}

// Lets a pending Promise (the clipboard read) settle, then renders.
async function settle(): Promise<void> {
  await vi.advanceTimersByTimeAsync(0);
  render();
}

function buttonIcon(): string | null | undefined {
  return downloadButton()?.querySelector('app-icon')?.getAttribute('data-icon');
}

const clipboardDescriptor = Object.getOwnPropertyDescriptor(navigator, 'clipboard');

function stubClipboard(clipboard: unknown): void {
  Object.defineProperty(navigator, 'clipboard', { value: clipboard, configurable: true });
}

function setUrl(url: string): void {
  window.history.replaceState(null, '', url);
}

beforeEach(() => {
  vi.useFakeTimers();
  setUrl('/');
  localEvents = new Subject<LocalEvent>();
  api = new FakeApi();
  downloader = new FakeDownloader();
  storage = new Map();
  TestBed.configureTestingModule({
    providers: [
      // TestBed's default FakeNavigationPlatformLocation never touches jsdom's
      // address bar; the prefill tests need the real one, as in a browser.
      { provide: PlatformLocation, useClass: BrowserPlatformLocation },
      { provide: APP_BASE_HREF, useValue: '/' },
      { provide: ApiService, useValue: api },
      { provide: LocalProcessor, useValue: { process: () => localEvents } },
      { provide: Downloader, useValue: downloader },
      // Only the Storage methods SettingsService calls; jsdom's localStorage stays untouched.
      {
        provide: SETTINGS_STORAGE,
        useValue: {
          getItem: (key: string) => storage.get(key) ?? null,
          setItem: (key: string, value: string) => storage.set(key, value),
          removeItem: (key: string) => storage.delete(key),
        },
      },
    ],
  });
});

afterEach(() => {
  vi.useRealTimers();
  setUrl('/');
  if (clipboardDescriptor === undefined) {
    Reflect.deleteProperty(navigator, 'clipboard');
  } else {
    Object.defineProperty(navigator, 'clipboard', clipboardDescriptor);
  }
});

describe('SavePage: first render', () => {
  beforeEach(start);

  it('shows an empty link box with cobalt attributes', () => {
    const box = input();
    expect(box.value).toBe('');
    expect(box.disabled).toBe(false);
    expect(box.getAttribute('maxlength')).toBe(String(MAX_LINK_LENGTH));
    expect(box.getAttribute('placeholder')).toBe('paste the link here');
    expect(box.getAttribute('aria-label')).toBe('link input area');
    expect(box.getAttribute('spellcheck')).toBe('false');
    expect(box.getAttribute('autocomplete')).toBe('off');
    expect(box.getAttribute('autocapitalize')).toBe('off');
  });

  it('shows no download button and no clear button', () => {
    expect(downloadButton()).toBeNull();
    expect(clearButton()).toBeNull();
  });

  it('checks auto in the mode switcher', () => {
    expect(get('[uiSegmentedControl]').getAttribute('aria-label')).toBe('download mode');
    expect(checkedMode()).toBe('auto');
  });

  it('shows the three modes in order', () => {
    const items = [...root().querySelectorAll('button[uiSegmentedControlItem]')];
    expect(items.map((item) => item.querySelector('app-icon')?.getAttribute('data-icon'))).toEqual([
      'wand',
      'music',
      'volume-off',
    ]);
    expect(items.map((item) => item.textContent?.trim())).toEqual(['auto', 'audio', 'mute']);
  });

  it('enables the paste button', () => {
    expect(pasteButton().querySelector('app-icon')?.getAttribute('data-icon')).toBe('clipboard');
    expect(pasteButton().disabled).toBe(false);
  });

  it('sends no request', () => {
    expect(api.bodies).toEqual([]);
  });
});

describe('SavePage: the link box', () => {
  beforeEach(start);

  it('shows the download button, idle, for a valid link', () => {
    type(LINK);
    expect(clearButton()?.querySelector('app-icon')?.getAttribute('data-icon')).toBe('x');
    expect(buttonIcon()).toBe('arrow-right');
    expect(downloadButton()?.getAttribute('aria-label')).toBe('download');
    expect(downloadButton()?.disabled).toBe(false);
  });

  it.each(['x.com/user/status/123', 'not a link', 'ftp://example.com/a', 'javascript:alert(1)'])(
    'shows no download button for %j',
    (text) => {
      type(text);
      expect(downloadButton()).toBeNull();
    },
  );

  it('hides the download button again when the link becomes invalid', () => {
    type(LINK);
    type('https://');
    expect(downloadButton()).toBeNull();
  });

  it('shows the clear button while there is text, even text that is not a link', () => {
    type('abc');
    expect(clearButton()).not.toBeNull();
  });

  it('empties the box when the clear button is pressed', () => {
    type(LINK);
    clearButton()?.click();
    render();
    expect(input().value).toBe('');
    expect(downloadButton()).toBeNull();
    expect(clearButton()).toBeNull();
  });

  it('empties the box on Escape', () => {
    type(LINK);
    press('Escape');
    expect(input().value).toBe('');
    expect(downloadButton()).toBeNull();
  });

  it('sends nothing on Escape', () => {
    type(LINK);
    press('Escape');
    expect(api.bodies).toEqual([]);
  });
});

describe('SavePage: submit', () => {
  beforeEach(start);

  it('sends the link and the auto mode on Enter', () => {
    type(LINK);
    press('Enter');
    expect(api.bodies).toEqual([{ url: LINK }]);
  });

  it('sends the link when the download button is pressed', () => {
    type(LINK);
    downloadButton()?.click();
    render();
    expect(api.bodies).toEqual([{ url: LINK }]);
  });

  it.each(['', 'not a link', 'ftp://example.com/a'])('sends nothing on Enter with %j', (text) => {
    type(text);
    press('Enter');
    expect(api.bodies).toEqual([]);
  });

  it('sends the mode chosen in the switcher', () => {
    modeItem('audio').click();
    render();
    expect(checkedMode()).toBe('audio');
    type(LINK);
    press('Enter');
    expect(api.bodies).toEqual([{ url: LINK, downloadMode: 'audio' }]);
  });

  it.each([
    { mode: 'auto', body: { url: LINK } },
    { mode: 'audio', body: { url: LINK, downloadMode: 'audio' } },
    { mode: 'mute', body: { url: LINK, downloadMode: 'mute' } },
  ])('sends $mode after switching to it (auto, the default, is left out)', ({ mode, body }) => {
    modeItem(mode === 'auto' ? 'mute' : 'auto').click();
    render();
    modeItem(mode).click();
    render();
    type(LINK);
    press('Enter');
    expect(api.bodies).toEqual([body]);
  });

  it('sends a second Enter while the first request runs only once', () => {
    type(LINK);
    press('Enter');
    press('Enter');
    expect(api.bodies).toHaveLength(1);
  });
});

describe('SavePage: button states', () => {
  beforeEach(() => {
    start();
    type(LINK);
    press('Enter');
  });

  it('thinks while the request runs', () => {
    expect(downloadButton()?.querySelector('app-icon.spin')).toBeTruthy();
    expect(buttonIcon()).toBe('loader-2');
    expect(downloadButton()?.getAttribute('aria-label')).toBe('processing the link...');
  });

  it('disables the link box, the download button and the paste button while it thinks', () => {
    expect(input().disabled).toBe(true);
    expect(downloadButton()?.disabled).toBe(true);
    expect(pasteButton().disabled).toBe(true);
  });

  it('hides the clear button while it thinks', () => {
    expect(clearButton()).toBeNull();
  });

  it.each([
    { name: 'redirect', response: REDIRECT },
    { name: 'picker', response: PICKER },
  ])('is done after a $name answer', ({ response }) => {
    api.answer(response);
    render();
    expect(buttonIcon()).toBe('check');
    expect(downloadButton()?.getAttribute('aria-label')).toBe('downloading done');
    expect(downloadButton()?.disabled).toBe(true);
    expect(input().disabled).toBe(true);
  });

  it('shows the error after an error answer', () => {
    api.answer(LINK_INVALID);
    render();
    expect(buttonIcon()).toBe('alert-triangle');
    expect(downloadButton()?.getAttribute('aria-label')).toBe('downloading error');
    expect(downloadButton()?.disabled).toBe(true);
  });

  it.each([
    { name: 'done', response: REDIRECT, icon: 'check' },
    { name: 'error', response: LINK_INVALID, icon: 'alert-triangle' },
  ])('stays $name until RESET_DELAY_MS, then goes back to idle', async ({ response, icon }) => {
    api.answer(response);
    await vi.advanceTimersByTimeAsync(RESET_DELAY_MS - 1);
    render();
    expect(buttonIcon()).toBe(icon);

    await vi.advanceTimersByTimeAsync(1);
    render();
    expect(buttonIcon()).toBe('arrow-right');
    expect(downloadButton()?.getAttribute('aria-label')).toBe('download');
    expect(downloadButton()?.disabled).toBe(false);
    expect(input().disabled).toBe(false);
    expect(pasteButton().disabled).toBe(false);
  });

  it('keeps the link in the box after the answer', async () => {
    api.answer(REDIRECT);
    await vi.advanceTimersByTimeAsync(RESET_DELAY_MS);
    render();
    expect(input().value).toBe(LINK);
  });

  it('waits for the answer however long it takes; the timeout belongs to ApiService', async () => {
    await vi.advanceTimersByTimeAsync(60_000);
    render();
    expect(buttonIcon()).toBe('loader-2');
  });

  it('can send again once it is back to idle', async () => {
    api.answer(REDIRECT);
    await vi.advanceTimersByTimeAsync(RESET_DELAY_MS);
    render();
    press('Enter');
    expect(api.bodies).toHaveLength(2);
    expect(buttonIcon()).toBe('loader-2');
  });

  it('stops listening for the answer when the page is destroyed', () => {
    const answer = api.answers[0];
    expect(answer.observed).toBe(true);
    fixture.destroy();
    expect(answer.observed).toBe(false);
  });

  it('cancels the reset timer when the page is destroyed', async () => {
    // Bracket access reaches the protected signal; only a test should do this.
    const state = fixture.componentInstance['state'];
    api.answer(REDIRECT);
    expect(state()).toBe('done');
    fixture.destroy();
    await vi.advanceTimersByTimeAsync(RESET_DELAY_MS);
    expect(state()).toBe('done');
  });
});

describe('SavePage: settings', () => {
  function storeSettings(fields: Record<string, unknown>): void {
    storage.set(STORAGE_KEY, JSON.stringify({ schemaVersion: SCHEMA_VERSION, ...fields }));
  }

  it('checks the stored mode in the switcher', () => {
    storeSettings({ downloadMode: 'mute' });
    start();
    expect(checkedMode()).toBe('mute');
  });

  it('remembers the mode chosen in the switcher', () => {
    start();
    modeItem('audio').click();
    render();
    expect(TestBed.inject(SettingsService).settings().downloadMode).toBe('audio');
    expect(JSON.parse(storage.get(STORAGE_KEY) ?? 'null')).toEqual({
      schemaVersion: SCHEMA_VERSION,
      downloadMode: 'audio',
    });
  });

  it.each(['preferred', 'forced'])(
    'sends the stored localProcessing choice %s',
    (localProcessing) => {
      storeSettings({ localProcessing });
      start();
      type(LINK);
      press('Enter');
      expect(api.bodies).toEqual([{ url: LINK, localProcessing }]);
    },
  );

  it('sends the stored settings that differ from the defaults', () => {
    storeSettings({ audioFormat: 'opus', audioBitrate: '320', convertGif: false });
    start();
    type(LINK);
    press('Enter');
    expect(api.bodies).toEqual([
      { url: LINK, audioFormat: 'opus', audioBitrate: '320', convertGif: false },
    ]);
  });

  it('never sends the instance or the key in the body', () => {
    storeSettings({
      instanceUrl: 'https://dl.example.com',
      apiKey: '0f1e2d3c-4b5a-4968-8776-655443322110',
    });
    start();
    type(LINK);
    press('Enter');
    expect(api.bodies).toEqual([{ url: LINK }]);
  });

  it('sends settings changed after the page opened', () => {
    start();
    TestBed.inject(SettingsService).update({ videoQuality: '720' });
    type(LINK);
    press('Enter');
    expect(api.bodies).toEqual([{ url: LINK, videoQuality: '720' }]);
  });

  it('starts from the defaults without stored settings', () => {
    start();
    expect(TestBed.inject(SettingsService).settings()).toEqual(DEFAULT_SETTINGS);
  });
});

describe('SavePage: the Turnstile widget', () => {
  const SITEKEY = '1x00000000000000000000AA';

  function info(turnstileSitekey?: string): InstanceInfo {
    return {
      cobalt: {
        version: '0.1.0',
        url: '',
        startTime: '1',
        services: [],
        ...(turnstileSitekey === undefined ? {} : { turnstileSitekey }),
      },
      git: {},
    };
  }

  let mounts: { element: HTMLElement; sitekey: string }[];
  let unmounts: number;

  beforeEach(() => {
    mounts = [];
    unmounts = 0;
    TestBed.overrideProvider(TurnstileService, {
      useValue: {
        mount: async (element: HTMLElement, sitekey: string) => {
          mounts.push({ element, sitekey });
        },
        unmount: () => {
          unmounts += 1;
        },
      },
    });
  });

  function widget(): HTMLElement | null {
    return find<HTMLElement>('app-turnstile');
  }

  it('asks for the instance info when the page opens', () => {
    start();
    expect(api.info.observed).toBe(true);
  });

  it('shows no widget until the instance info arrives', () => {
    start();
    expect(widget()).toBeNull();
  });

  it('mounts the widget with the sitekey when the instance has one', async () => {
    start();
    api.info.next(info(SITEKEY));
    await settle();
    expect(widget()).not.toBeNull();
    expect(mounts).toHaveLength(1);
    expect(mounts[0].sitekey).toBe(SITEKEY);
    expect(widget()?.contains(mounts[0].element)).toBe(true);
  });

  it('shows no widget for an instance without a sitekey', async () => {
    start();
    api.info.next(info());
    await settle();
    expect(widget()).toBeNull();
    expect(mounts).toEqual([]);
  });

  it('shows no widget when the instance is unreachable', async () => {
    start();
    api.info.next(null);
    await settle();
    expect(widget()).toBeNull();
  });

  it('shows no widget when an API key replaces the session', async () => {
    storage.set(
      STORAGE_KEY,
      JSON.stringify({
        schemaVersion: SCHEMA_VERSION,
        apiKey: '0f1e2d3c-4b5a-4968-8776-655443322110',
      }),
    );
    start();
    api.info.next(info(SITEKEY));
    await settle();
    expect(widget()).toBeNull();
  });

  it('removes the widget when the page is destroyed', async () => {
    start();
    api.info.next(info(SITEKEY));
    await settle();
    fixture.destroy();
    expect(unmounts).toBe(1);
  });

  it('stops listening for the instance info when the page is destroyed', () => {
    start();
    fixture.destroy();
    expect(api.info.observed).toBe(false);
  });
});

describe('SavePage: tunnel answers', () => {
  beforeEach(() => {
    start();
    type(LINK);
    press('Enter');
    api.answer(TUNNEL);
    render();
  });

  it('checks while the tunnel is probed', () => {
    expect(api.probes).toEqual([TUNNEL_URL]);
    expect(downloadButton()?.querySelector('app-icon.spin')).toBeTruthy();
    expect(buttonIcon()).toBe('refresh');
    expect(downloadButton()?.getAttribute('aria-label')).toBe('verifying download...');
    expect(downloadButton()?.disabled).toBe(true);
    expect(input().disabled).toBe(true);
  });

  it('does not start the reset while it checks', async () => {
    await vi.advanceTimersByTimeAsync(RESET_DELAY_MS * 4);
    render();
    expect(buttonIcon()).toBe('refresh');
  });

  it('opens the tunnel after a good probe, then is done', () => {
    api.answerProbe(true);
    render();
    expect(downloader.opened).toEqual([TUNNEL_URL]);
    expect(buttonIcon()).toBe('check');
  });

  it('shows the error after a failed probe', () => {
    api.answerProbe(false);
    render();
    expect(downloader.opened).toEqual([]);
    expect(buttonIcon()).toBe('alert-triangle');
  });

  it('goes back to idle RESET_DELAY_MS after the probe answers', async () => {
    await vi.advanceTimersByTimeAsync(5000);
    api.answerProbe(true);
    await vi.advanceTimersByTimeAsync(RESET_DELAY_MS - 1);
    render();
    expect(buttonIcon()).toBe('check');
    await vi.advanceTimersByTimeAsync(1);
    render();
    expect(buttonIcon()).toBe('arrow-right');
  });

  it('stops waiting for the probe when the page is destroyed', () => {
    expect(api.probeAnswers[0].observed).toBe(true);
    fixture.destroy();
    expect(api.probeAnswers[0].observed).toBe(false);
  });
});

describe('SavePage: downloads and dialogs', () => {
  function dialogContent(): HTMLElement | null {
    const content = document.querySelector<HTMLElement>('[data-slot="dialog-content"]');
    return content?.hasAttribute('data-open') === true ? content : null;
  }

  function dialogTitle(): string | undefined {
    return dialogContent()?.querySelector('[data-slot="dialog-title"]')?.textContent?.trim();
  }

  beforeEach(() => {
    start();
    type(LINK);
    press('Enter');
  });

  afterEach(() => {
    fixture.destroy();
  });

  async function answer(response: ApiResponse): Promise<void> {
    api.answer(response);
    render();
    await fixture.whenStable();
    render();
  }

  async function beginProcessing(): Promise<void> {
    api.answer({
      status: 'local-processing',
      type: 'remux',
      service: 'test',
      tunnel: [TUNNEL_URL],
      output: { type: 'video/mp4', filename: 'a.mp4' },
    });
    localEvents.next({ kind: 'progress', stage: 'download', percent: null });
    render();
    await fixture.whenStable();
  }

  it.each(['cancel', 'Escape'])('stops processing immediately on %s', async (action) => {
    await beginProcessing();
    expect(localEvents.observed).toBe(true);
    if (action === 'cancel') {
      dialogContent()?.querySelector<HTMLButtonElement>('[data-slot="dialog-close"]')?.click();
    } else {
      dialogContent()?.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }),
      );
    }
    render();
    expect(localEvents.observed).toBe(false);
    expect(fixture.componentInstance['dialog']()).toBeNull();
    expect(buttonIcon()).toBe('arrow-right');
    expect(input().disabled).toBe(false);
  });

  it('cancels processing when the page is destroyed', async () => {
    await beginProcessing();
    fixture.destroy();
    expect(localEvents.observed).toBe(false);
    expect(fixture.componentInstance['dialog']()).toBeNull();
  });

  it.each(LOCAL_ERROR_CODES)(
    'shows the processor error %s until the page can retry',
    async (code) => {
      await beginProcessing();
      localEvents.error(new LocalProcessingError(code));
      render();
      expect(dialogTitle()).toBe("couldn't save");
      expect(dialogContent()?.querySelector('.message')?.textContent?.trim()).toBe(
        ERROR_MESSAGES.get(code),
      );
      await vi.advanceTimersByTimeAsync(RESET_DELAY_MS - 1);
      render();
      expect(buttonIcon()).toBe('alert-triangle');
      await vi.advanceTimersByTimeAsync(1);
      render();
      expect(buttonIcon()).toBe('arrow-right');
      expect(input().disabled).toBe(false);
    },
  );

  it('opens a redirect without a dialog', async () => {
    await answer(REDIRECT);
    expect(downloader.opened).toEqual([CDN_URL]);
    expect(dialogContent()).toBeNull();
  });

  it('shows the saving dialog when the tab cannot be opened', async () => {
    downloader.allowed = false;
    await answer(REDIRECT);
    expect(dialogTitle()).toBe('choose how to save');
    expect(dialogContent()?.querySelector<HTMLAnchorElement>('a.open')?.href).toBe(CDN_URL);
  });

  it('shows the error message for an error answer', async () => {
    await answer({
      status: 'error',
      error: { code: 'error.api.link.unsupported', context: { service: 'twitter' } },
    });
    expect(dialogTitle()).toBe("couldn't save");
    expect(dialogContent()?.textContent).toContain(
      "twitter is supported, but i couldn't recognize your link.",
    );
  });

  it('shows the picker for a picker answer', async () => {
    await answer(PICKER);
    expect(dialogTitle()).toBe('select what to save');
    expect(dialogContent()?.querySelectorAll('a.item')).toHaveLength(1);
  });

  it('closes the dialog with its close button and keeps it closed', async () => {
    await answer(LINK_INVALID);
    dialogContent()?.querySelector<HTMLButtonElement>('[data-slot="dialog-close"]')?.click();
    await fixture.whenStable();
    render();
    expect(dialogContent()).toBeNull();
    expect(fixture.componentInstance['dialog']()).toBeNull();
  });

  it('keeps the dialog open after the button goes back to idle', async () => {
    await answer(LINK_INVALID);
    await vi.advanceTimersByTimeAsync(RESET_DELAY_MS);
    render();
    expect(buttonIcon()).toBe('arrow-right');
    expect(dialogTitle()).toBe("couldn't save");
  });
});

describe('SavePage: paste', () => {
  beforeEach(start);

  it('puts the link from the clipboard into the box and sends it', async () => {
    const readText = vi.fn().mockResolvedValue(`look at this ${LINK} now`);
    stubClipboard({ readText });
    pasteButton().click();
    await settle();
    expect(readText).toHaveBeenCalledTimes(1);
    expect(input().value).toBe(LINK);
    expect(api.bodies).toEqual([{ url: LINK }]);
    expect(buttonIcon()).toBe('loader-2');
  });

  it('sends the chosen mode with a pasted link', async () => {
    stubClipboard({ readText: vi.fn().mockResolvedValue(LINK) });
    modeItem('mute').click();
    render();
    pasteButton().click();
    await settle();
    expect(api.bodies).toEqual([{ url: LINK, downloadMode: 'mute' }]);
  });

  it('replaces what was typed before', async () => {
    stubClipboard({ readText: vi.fn().mockResolvedValue(LINK) });
    type('https://old.example.com/1');
    pasteButton().click();
    await settle();
    expect(input().value).toBe(LINK);
  });

  it.each(['', 'no link here', 'example.com/video', 'HTTPS://X.COM/A'])(
    'changes nothing when the clipboard holds %j',
    async (text) => {
      stubClipboard({ readText: vi.fn().mockResolvedValue(text) });
      type('typed');
      pasteButton().click();
      await settle();
      expect(input().value).toBe('typed');
      expect(api.bodies).toEqual([]);
    },
  );

  it('changes nothing when reading the clipboard is refused', async () => {
    stubClipboard({
      readText: vi.fn().mockRejectedValue(new DOMException('denied', 'NotAllowedError')),
    });
    pasteButton().click();
    await settle();
    expect(input().value).toBe('');
    expect(api.bodies).toEqual([]);
  });

  it('changes nothing when the browser has no clipboard API', async () => {
    stubClipboard(undefined);
    pasteButton().click();
    await settle();
    expect(input().value).toBe('');
    expect(api.bodies).toEqual([]);
  });

  it('ignores paste() while a request runs, even when called past the disabled button', async () => {
    const readText = vi.fn().mockResolvedValue('https://other.example.com/1');
    stubClipboard({ readText });
    type(LINK);
    press('Enter');
    // Bracket access reaches the protected method; the button can't be clicked now.
    await fixture.componentInstance['paste']();
    render();
    expect(readText).not.toHaveBeenCalled();
    expect(input().value).toBe(LINK);
  });

  it('does not read the clipboard while a request runs', async () => {
    const readText = vi.fn().mockResolvedValue(LINK);
    stubClipboard({ readText });
    type(LINK);
    press('Enter');
    pasteButton().click();
    await settle();
    expect(readText).not.toHaveBeenCalled();
    expect(api.bodies).toHaveLength(1);
  });
});

describe('SavePage: the #<url> prefill', () => {
  it('puts a percent-encoded link from the hash into the box and sends it', () => {
    setUrl(`/#${encodeURIComponent(LINK)}`);
    start();
    expect(input().value).toBe(LINK);
    expect(api.bodies).toEqual([{ url: LINK }]);
    expect(buttonIcon()).toBe('loader-2');
  });

  it('accepts a link that is not encoded', () => {
    setUrl(`/#${LINK}`);
    start();
    expect(input().value).toBe(LINK);
    expect(api.bodies).toHaveLength(1);
  });

  it('decodes the raw hash once, so an encoded % in the link survives', () => {
    const link = 'https://example.com/a%20b';
    setUrl(`/#${encodeURIComponent(link)}`);
    start();
    expect(input().value).toBe(link);
  });

  it('removes the hash from the address bar', () => {
    setUrl(`/#${encodeURIComponent(LINK)}`);
    start();
    expect(window.location.hash).toBe('');
    expect(window.location.pathname).toBe('/');
  });

  it('keeps the query string when it removes the hash', () => {
    setUrl(`/?lang=en#${encodeURIComponent(LINK)}`);
    start();
    expect(window.location.hash).toBe('');
    expect(window.location.search).toBe('?lang=en');
  });

  it.each([
    { name: 'not a link', hash: '#not%20a%20link' },
    { name: 'an ftp link', hash: `#${encodeURIComponent('ftp://example.com/a')}` },
    { name: 'a broken % escape', hash: '#https://x.com/100%' },
    { name: 'a lone #', hash: '#' },
  ])('removes the hash but sends nothing for $name', ({ hash }) => {
    setUrl(`/${hash}`);
    start();
    expect(window.location.hash).toBe('');
    expect(input().value).toBe('');
    expect(api.bodies).toEqual([]);
    expect(downloadButton()).toBeNull();
  });

  it('sends nothing and leaves the address alone without a hash', () => {
    setUrl('/?lang=en');
    start();
    expect(window.location.search).toBe('?lang=en');
    expect(api.bodies).toEqual([]);
  });
});
