import { TestBed } from '@angular/core/testing';
import { DEFAULT_SETTINGS, STORAGE_KEY } from './settings';
import { SETTINGS_STORAGE, SettingsService } from './settings.service';

// Step 10.7: settings kept in localStorage (cobalt web/src/lib/state/settings.ts).

const KEY = '0f1e2d3c-4b5a-4968-8776-655443322110';

class MemoryStorage implements Storage {
  readonly items = new Map<string, string>();

  get length(): number {
    return this.items.size;
  }
  clear(): void {
    this.items.clear();
  }
  getItem(key: string): string | null {
    return this.items.get(key) ?? null;
  }
  key(index: number): string | null {
    return [...this.items.keys()][index] ?? null;
  }
  removeItem(key: string): void {
    this.items.delete(key);
  }
  setItem(key: string, value: string): void {
    this.items.set(key, value);
  }
}

class BrokenStorage extends MemoryStorage {
  override getItem(): string | null {
    throw new DOMException('denied', 'SecurityError');
  }
  override setItem(): void {
    throw new DOMException('full', 'QuotaExceededError');
  }
  override removeItem(): void {
    throw new DOMException('denied', 'SecurityError');
  }
}

function setup(storage: Storage | null): SettingsService {
  TestBed.configureTestingModule({
    providers: [{ provide: SETTINGS_STORAGE, useValue: storage }],
  });
  return TestBed.inject(SettingsService);
}

function storedJson(storage: MemoryStorage): unknown {
  const raw = storage.getItem(STORAGE_KEY);
  return raw === null ? null : JSON.parse(raw);
}

describe('SettingsService', () => {
  it('starts with the defaults when nothing is stored, and writes nothing', () => {
    const storage = new MemoryStorage();
    const service = setup(storage);
    expect(service.settings()).toEqual(DEFAULT_SETTINGS);
    expect(storage.items.size).toBe(0);
  });

  it('reads what is stored', () => {
    const storage = new MemoryStorage();
    storage.setItem(STORAGE_KEY, JSON.stringify({ schemaVersion: 1, audioFormat: 'ogg' }));
    const service = setup(storage);
    expect(service.settings()).toEqual({ ...DEFAULT_SETTINGS, audioFormat: 'ogg' });
  });

  it('starts with the defaults when the stored value is broken', () => {
    const storage = new MemoryStorage();
    storage.setItem(STORAGE_KEY, '{broken');
    expect(setup(storage).settings()).toEqual(DEFAULT_SETTINGS);
  });

  it('updates the signal and writes only the changed fields', () => {
    const storage = new MemoryStorage();
    const service = setup(storage);
    service.update({ audioBitrate: '320', downloadMode: 'audio' });
    expect(service.settings()).toEqual({
      ...DEFAULT_SETTINGS,
      audioBitrate: '320',
      downloadMode: 'audio',
    });
    expect(storedJson(storage)).toEqual({
      schemaVersion: 1,
      audioBitrate: '320',
      downloadMode: 'audio',
    });
  });

  it('keeps earlier changes on a later update', () => {
    const storage = new MemoryStorage();
    const service = setup(storage);
    service.update({ audioFormat: 'wav' });
    service.update({ apiKey: KEY });
    expect(service.settings()).toEqual({ ...DEFAULT_SETTINGS, audioFormat: 'wav', apiKey: KEY });
    expect(storedJson(storage)).toEqual({ schemaVersion: 1, audioFormat: 'wav', apiKey: KEY });
  });

  it('writes only the schema version when a change goes back to the default', () => {
    const storage = new MemoryStorage();
    const service = setup(storage);
    service.update({ convertGif: false });
    service.update({ convertGif: true });
    expect(storedJson(storage)).toEqual({ schemaVersion: 1 });
  });

  it('resets to the defaults and removes the stored value', () => {
    const storage = new MemoryStorage();
    storage.setItem(STORAGE_KEY, JSON.stringify({ schemaVersion: 1, audioFormat: 'ogg' }));
    storage.setItem('other', 'kept');
    const service = setup(storage);
    service.reset();
    expect(service.settings()).toEqual(DEFAULT_SETTINGS);
    expect(storage.getItem(STORAGE_KEY)).toBeNull();
    expect(storage.getItem('other')).toBe('kept');
  });

  describe('when storage throws', () => {
    it('starts with the defaults', () => {
      expect(setup(new BrokenStorage()).settings()).toEqual(DEFAULT_SETTINGS);
    });

    it('still updates the signal', () => {
      const service = setup(new BrokenStorage());
      service.update({ audioFormat: 'opus' });
      expect(service.settings().audioFormat).toBe('opus');
    });

    it('still resets the signal', () => {
      const service = setup(new BrokenStorage());
      service.update({ audioFormat: 'opus' });
      service.reset();
      expect(service.settings()).toEqual(DEFAULT_SETTINGS);
    });
  });

  describe('without storage', () => {
    it('works in memory', () => {
      const service = setup(null);
      expect(service.settings()).toEqual(DEFAULT_SETTINGS);
      service.update({ alwaysProxy: true });
      expect(service.settings().alwaysProxy).toBe(true);
      service.reset();
      expect(service.settings()).toEqual(DEFAULT_SETTINGS);
    });
  });

  describe('SETTINGS_STORAGE', () => {
    it("is the window's localStorage by default", () => {
      TestBed.configureTestingModule({});
      expect(TestBed.inject(SETTINGS_STORAGE)).toBe(window.localStorage);
    });
  });
});
