import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { DEFAULT_SETTINGS, STORAGE_KEY } from './settings';
import { SettingsPage } from './settings-page';
import { SETTINGS_STORAGE, SettingsService } from './settings.service';

// Step 10.7: the settings page (cobalt web/src/routes/settings/{video,audio,instances}).

const KEY = '0f1e2d3c-4b5a-4968-8776-655443322110';

let fixture: ComponentFixture<SettingsPage>;
let storage: Map<string, string>;
let service: SettingsService;

beforeEach(() => {
  storage = new Map();
  TestBed.configureTestingModule({
    providers: [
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
  service = TestBed.inject(SettingsService);
});

afterEach(() => {
  fixture?.destroy();
});

async function start(): Promise<void> {
  fixture = TestBed.createComponent(SettingsPage);
  fixture.detectChanges();
  await fixture.whenStable();
  fixture.detectChanges();
}

async function settle(): Promise<void> {
  fixture.detectChanges();
  await fixture.whenStable();
  fixture.detectChanges();
}

function root(): HTMLElement {
  return fixture.nativeElement as HTMLElement;
}

function get<T extends Element>(selector: string): T {
  const element = root().querySelector<T>(selector);
  if (element === null) {
    throw new Error(`no element matches ${selector}`);
  }
  return element;
}

type SelectName = 'quality' | 'format' | 'bitrate' | 'local-processing';

function trigger(name: SelectName): HTMLButtonElement {
  return get<HTMLButtonElement>(`button.${name}`);
}

async function choose(name: SelectName, label: string): Promise<void> {
  trigger(name).click();
  await settle();
  const option = [...document.querySelectorAll<HTMLElement>('[data-slot="select-item"]')].find(
    (item) => item.textContent?.trim() === label,
  );
  if (option === undefined) {
    throw new Error(`no option ${label}`);
  }
  option.click();
  await settle();
}

function toggle(name: string): HTMLButtonElement {
  return get<HTMLButtonElement>(`button[uiSwitch][data-setting="${name}"]`);
}

function checked(name: string): boolean {
  return toggle(name).getAttribute('aria-checked') === 'true';
}

function typeInto(selector: string, text: string): void {
  const box = get<HTMLInputElement>(selector);
  box.value = text;
  box.dispatchEvent(new Event('input', { bubbles: true }));
  fixture.detectChanges();
}

function instanceBox(): HTMLInputElement {
  return get<HTMLInputElement>('#instance-url');
}

function keyBox(): HTMLInputElement {
  return get<HTMLInputElement>('#api-key');
}

function errors(): string[] {
  return [...root().querySelectorAll('.error')].map((e) => e.textContent?.trim() ?? '');
}

function stored(): unknown {
  const raw = storage.get(STORAGE_KEY);
  return raw === undefined ? null : JSON.parse(raw);
}

describe('SettingsPage: first render', () => {
  beforeEach(start);

  it('shows the settings sections', () => {
    expect(get('button.reset app-icon').getAttribute('data-icon')).toBe('refresh');
    const sections = [...root().querySelectorAll('h2')];
    expect(sections.map((h) => h.querySelector('app-icon')?.getAttribute('data-icon'))).toEqual([
      'video',
      'music',
      'cpu',
      'server',
      'key',
    ]);
    const headings = sections.map((h) => h.textContent?.trim());
    expect(headings).toEqual(['video', 'audio', 'local processing', 'instance', 'access key']);
  });

  it('shows the default choices', () => {
    expect(trigger('local-processing').textContent?.trim()).toBe('disabled');
    expect(trigger('quality').textContent?.trim()).toBe('1080');
    expect(trigger('format').textContent?.trim()).toBe('mp3');
    expect(trigger('bitrate').textContent?.trim()).toBe('128');
  });

  it('shows the default switches', () => {
    expect(checked('convertGif')).toBe(true);
    expect(checked('allowH265')).toBe(false);
    expect(checked('tiktokFullAudio')).toBe(false);
    expect(checked('alwaysProxy')).toBe(false);
  });

  it('shows empty instance and key boxes, the key hidden, and no errors', () => {
    expect(instanceBox().value).toBe('');
    expect(keyBox().value).toBe('');
    expect(keyBox().type).toBe('password');
    expect(errors()).toEqual([]);
  });

  it('writes nothing on its own', () => {
    expect(storage.size).toBe(0);
  });
});

describe('SettingsPage: stored settings', () => {
  it('shows them', async () => {
    service.update({
      videoQuality: '720',
      audioFormat: 'opus',
      audioBitrate: '320',
      convertGif: false,
      alwaysProxy: true,
      instanceUrl: 'https://dl.example.com',
      apiKey: KEY,
    });
    await start();
    expect(trigger('quality').textContent?.trim()).toBe('720');
    expect(trigger('format').textContent?.trim()).toBe('opus');
    expect(trigger('bitrate').textContent?.trim()).toBe('320');
    expect(checked('convertGif')).toBe(false);
    expect(checked('alwaysProxy')).toBe(true);
    expect(instanceBox().value).toBe('https://dl.example.com');
    expect(keyBox().value).toBe(KEY);
  });
});

describe('SettingsPage: choices and switches', () => {
  beforeEach(start);

  it('lists every quality, best first', async () => {
    trigger('quality').click();
    await settle();
    const labels = [...document.querySelectorAll('[data-slot="select-item"]')].map((item) =>
      item.textContent?.trim(),
    );
    expect(labels).toEqual([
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

  it.each([
    { name: 'local-processing', label: 'preferred', change: { localProcessing: 'preferred' } },
    { name: 'local-processing', label: 'forced', change: { localProcessing: 'forced' } },
    { name: 'quality', label: '720', change: { videoQuality: '720' } },
    { name: 'format', label: 'ogg', change: { audioFormat: 'ogg' } },
    { name: 'bitrate', label: '64', change: { audioBitrate: '64' } },
  ] as const)('saves $label for $name', async ({ name, label, change }) => {
    await choose(name, label);
    expect(service.settings()).toEqual({ ...DEFAULT_SETTINGS, ...change });
    expect(stored()).toEqual({ schemaVersion: 1, ...change });
    expect(trigger(name).textContent?.trim()).toBe(label);
  });

  it.each([
    { name: 'convertGif', value: false },
    { name: 'allowH265', value: true },
    { name: 'tiktokFullAudio', value: true },
    { name: 'alwaysProxy', value: true },
  ])('saves $name when switched', async ({ name, value }) => {
    toggle(name).click();
    await settle();
    expect(service.settings()).toEqual({ ...DEFAULT_SETTINGS, [name]: value });
    expect(checked(name)).toBe(value);
  });

  it('switches back', async () => {
    toggle('allowH265').click();
    await settle();
    toggle('allowH265').click();
    await settle();
    expect(service.settings().allowH265).toBe(false);
    expect(stored()).toEqual({ schemaVersion: 1 });
  });

  it.each([
    { method: 'setVideoQuality', value: '1080p' },
    { method: 'setAudioFormat', value: null },
    { method: 'setLocalProcessing', value: 'auto' },
    { method: 'setAudioBitrate', value: 128 },
  ] as const)('ignores a value its guard rejects in $method', ({ method, value }) => {
    // Bracket access reaches the protected handler with a value the select never sends.
    fixture.componentInstance[method](value);
    expect(service.settings()).toEqual(DEFAULT_SETTINGS);
  });
});

describe('SettingsPage: instance', () => {
  beforeEach(start);

  function saveInstance(): void {
    instanceBox().form?.requestSubmit();
    fixture.detectChanges();
  }

  it('saves the origin of a valid url', () => {
    typeInto('#instance-url', ' https://dl.example.com/api?x=1 ');
    saveInstance();
    expect(service.settings().instanceUrl).toBe('https://dl.example.com');
    expect(instanceBox().value).toBe('https://dl.example.com');
  });

  it('saves with the save button', () => {
    typeInto('#instance-url', 'https://dl.example.com');
    get<HTMLButtonElement>('button.save-instance').click();
    fixture.detectChanges();
    expect(service.settings().instanceUrl).toBe('https://dl.example.com');
  });

  it('clears the key when the instance changes, in the settings and in the key box', async () => {
    service.update({ apiKey: KEY });
    await settle();
    expect(keyBox().value).toBe(KEY);
    typeInto('#instance-url', 'https://dl.example.com');
    saveInstance();
    await settle();
    expect(service.settings()).toEqual({
      ...DEFAULT_SETTINGS,
      instanceUrl: 'https://dl.example.com',
      apiKey: '',
    });
    expect(keyBox().value).toBe('');
  });

  it('keeps the key when the same instance is saved again', () => {
    service.update({ instanceUrl: 'https://dl.example.com', apiKey: KEY });
    typeInto('#instance-url', 'https://dl.example.com/');
    saveInstance();
    expect(service.settings().apiKey).toBe(KEY);
  });

  it('goes back to the default instance when emptied, and clears the key', () => {
    service.update({ instanceUrl: 'https://dl.example.com', apiKey: KEY });
    fixture.detectChanges(); // the user sees the stored value before emptying the box
    typeInto('#instance-url', '');
    saveInstance();
    expect(service.settings().instanceUrl).toBe('');
    expect(service.settings().apiKey).toBe('');
  });

  it.each(['dl.example.com', 'ftp://dl.example.com', 'javascript:alert(1)'])(
    'shows an error, disables save and saves nothing for %j',
    (text) => {
      typeInto('#instance-url', text);
      expect(errors()).toEqual(['enter an http or https url, or leave it empty.']);
      expect(instanceBox().getAttribute('aria-invalid')).toBe('true');
      expect(get<HTMLButtonElement>('button.save-instance').disabled).toBe(true);
      saveInstance();
      expect(service.settings()).toEqual(DEFAULT_SETTINGS);
      expect(storage.size).toBe(0);
    },
  );
});

describe('SettingsPage: access key', () => {
  beforeEach(start);

  function saveKey(): void {
    keyBox().form?.requestSubmit();
    fixture.detectChanges();
  }

  it('saves a valid key, trimmed', () => {
    typeInto('#api-key', ` ${KEY} `);
    saveKey();
    expect(service.settings().apiKey).toBe(KEY);
  });

  it('removes the key when emptied', () => {
    service.update({ apiKey: KEY });
    fixture.detectChanges(); // the user sees the stored key before emptying the box
    typeInto('#api-key', '');
    saveKey();
    expect(service.settings().apiKey).toBe('');
  });

  it.each([KEY.toUpperCase(), 'secret', KEY.slice(1)])(
    'shows an error, disables save and saves nothing for %j',
    (text) => {
      typeInto('#api-key', text);
      expect(errors()).toEqual(['an access key looks like 00000000-0000-0000-0000-000000000000.']);
      expect(get<HTMLButtonElement>('button.save-key').disabled).toBe(true);
      saveKey();
      expect(service.settings().apiKey).toBe('');
    },
  );

  it('shows the key on request', async () => {
    typeInto('#api-key', KEY);
    const show = get<HTMLButtonElement>('[uiPasswordInputToggle]');
    expect(show.getAttribute('aria-label')).toBe('show the key');
    show.click();
    await settle();
    expect(keyBox().type).toBe('text');
    expect(show.getAttribute('aria-label')).toBe('hide the key');
  });
});

describe('SettingsPage: reset', () => {
  it('goes back to the defaults, empties the boxes and removes the stored value', async () => {
    service.update({ audioFormat: 'wav', instanceUrl: 'https://dl.example.com', apiKey: KEY });
    await start();
    get<HTMLButtonElement>('button.reset').click();
    await settle();
    expect(service.settings()).toEqual(DEFAULT_SETTINGS);
    expect(storage.has(STORAGE_KEY)).toBe(false);
    expect(trigger('format').textContent?.trim()).toBe('mp3');
    expect(instanceBox().value).toBe('');
    expect(keyBox().value).toBe('');
  });

  it('drops an unsaved draft', async () => {
    await start();
    typeInto('#instance-url', 'not a url');
    service.update({ audioFormat: 'wav' });
    get<HTMLButtonElement>('button.reset').click();
    await settle();
    expect(instanceBox().value).toBe('');
    expect(errors()).toEqual([]);
  });
});
