import { APP_BASE_HREF, BrowserPlatformLocation, PlatformLocation } from '@angular/common';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Subject } from 'rxjs';
import { ApiService } from '../api/api.service';
import type { ApiRequest, ApiResponse } from '../api/contract';
import { MAX_LINK_LENGTH } from './link';
import { SavePage } from './save-page';
import { RESET_DELAY_MS } from './save-state';

// Step 10.4b: the save page (cobalt web/src/components/save/Omnibox.svelte and
// buttons/DownloadButton.svelte). ApiService is replaced by a fake whose answers
// the test sends by hand, so every state of the button can be looked at.

const LINK = 'https://x.com/user/status/123';

const REDIRECT: ApiResponse = {
  status: 'redirect',
  url: 'https://cdn.example.com/a.mp4',
  filename: 'a.mp4',
};

const TUNNEL: ApiResponse = {
  status: 'tunnel',
  url: 'https://api.example.com/tunnel?id=1',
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
}

let api: FakeApi;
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

function buttonText(): string | undefined {
  return downloadButton()?.textContent?.trim();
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
  api = new FakeApi();
  TestBed.configureTestingModule({
    providers: [
      // TestBed's default FakeNavigationPlatformLocation never touches jsdom's
      // address bar; the prefill tests need the real one, as in a browser.
      { provide: PlatformLocation, useClass: BrowserPlatformLocation },
      { provide: APP_BASE_HREF, useValue: '/' },
      { provide: ApiService, useValue: api },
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
    expect(items.map((item) => item.textContent?.trim())).toEqual(['auto', 'audio', 'mute']);
  });

  it('enables the paste button', () => {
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
    expect(buttonText()).toBe('>>');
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
    expect(api.bodies).toEqual([{ url: LINK, downloadMode: 'auto' }]);
  });

  it('sends the link when the download button is pressed', () => {
    type(LINK);
    downloadButton()?.click();
    render();
    expect(api.bodies).toEqual([{ url: LINK, downloadMode: 'auto' }]);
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

  it.each(['auto', 'audio', 'mute'])('sends %s after switching to it', (mode) => {
    modeItem(mode === 'auto' ? 'mute' : 'auto').click();
    render();
    modeItem(mode).click();
    render();
    type(LINK);
    press('Enter');
    expect(api.bodies[0]?.downloadMode).toBe(mode);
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
    expect(buttonText()).toBe('...');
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
    { name: 'tunnel', response: TUNNEL },
    { name: 'picker', response: PICKER },
  ])('is done after a $name answer', ({ response }) => {
    api.answer(response);
    render();
    expect(buttonText()).toBe('>>>');
    expect(downloadButton()?.getAttribute('aria-label')).toBe('downloading done');
    expect(downloadButton()?.disabled).toBe(true);
    expect(input().disabled).toBe(true);
  });

  it('shows the error after an error answer', () => {
    api.answer(LINK_INVALID);
    render();
    expect(buttonText()).toBe('!!');
    expect(downloadButton()?.getAttribute('aria-label')).toBe('downloading error');
    expect(downloadButton()?.disabled).toBe(true);
  });

  it.each([
    { name: 'done', response: REDIRECT, text: '>>>' },
    { name: 'error', response: LINK_INVALID, text: '!!' },
  ])('stays $name until RESET_DELAY_MS, then goes back to idle', async ({ response, text }) => {
    api.answer(response);
    await vi.advanceTimersByTimeAsync(RESET_DELAY_MS - 1);
    render();
    expect(buttonText()).toBe(text);

    await vi.advanceTimersByTimeAsync(1);
    render();
    expect(buttonText()).toBe('>>');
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
    expect(buttonText()).toBe('...');
  });

  it('can send again once it is back to idle', async () => {
    api.answer(REDIRECT);
    await vi.advanceTimersByTimeAsync(RESET_DELAY_MS);
    render();
    press('Enter');
    expect(api.bodies).toHaveLength(2);
    expect(buttonText()).toBe('...');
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

describe('SavePage: paste', () => {
  beforeEach(start);

  it('puts the link from the clipboard into the box and sends it', async () => {
    const readText = vi.fn().mockResolvedValue(`look at this ${LINK} now`);
    stubClipboard({ readText });
    pasteButton().click();
    await settle();
    expect(readText).toHaveBeenCalledTimes(1);
    expect(input().value).toBe(LINK);
    expect(api.bodies).toEqual([{ url: LINK, downloadMode: 'auto' }]);
    expect(buttonText()).toBe('...');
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
    expect(api.bodies).toEqual([{ url: LINK, downloadMode: 'auto' }]);
    expect(buttonText()).toBe('...');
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
