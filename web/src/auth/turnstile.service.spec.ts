import { TestBed } from '@angular/core/testing';
import type { Observable } from 'rxjs';
import {
  CAPTCHA_TIMEOUT_MS,
  TURNSTILE_LOADER,
  TURNSTILE_SCRIPT_URL,
  type TurnstileApi,
  type TurnstileOptions,
  TurnstileService,
} from './turnstile.service';

// Step 10.8: the Turnstile widget (cobalt web/src/components/misc/Turnstile.svelte,
// lib/api/turnstile.ts, lib/state/turnstile.ts).

class FakeTurnstile implements TurnstileApi {
  readonly rendered: { element: HTMLElement; options: TurnstileOptions }[] = [];
  readonly resets: string[] = [];
  readonly removed: string[] = [];

  render(element: HTMLElement, options: TurnstileOptions): string {
    this.rendered.push({ element, options });
    return `widget-${this.rendered.length}`;
  }
  reset(widgetId: string): void {
    this.resets.push(widgetId);
  }
  remove(widgetId: string): void {
    this.removed.push(widgetId);
  }

  options(): TurnstileOptions {
    const last = this.rendered.at(-1);
    if (last === undefined) {
      throw new Error('nothing rendered');
    }
    return last.options;
  }
}

interface Recorded {
  values: (string | null)[];
  completed: boolean;
}

function record(source: Observable<string | null>): Recorded {
  const result: Recorded = { values: [], completed: false };
  source.subscribe({
    next: (value) => result.values.push(value),
    complete: () => {
      result.completed = true;
    },
  });
  return result;
}

let fake: FakeTurnstile;
let load: ReturnType<typeof vi.fn>;
let service: TurnstileService;
let element: HTMLElement;

beforeEach(() => {
  vi.useFakeTimers();
  fake = new FakeTurnstile();
  load = vi.fn().mockResolvedValue(fake);
  TestBed.configureTestingModule({ providers: [{ provide: TURNSTILE_LOADER, useValue: load }] });
  service = TestBed.inject(TurnstileService);
  element = document.createElement('div');
});

afterEach(() => {
  vi.useRealTimers();
});

describe('constants', () => {
  it("loads Cloudflare's script for explicit rendering", () => {
    expect(TURNSTILE_SCRIPT_URL).toBe(
      'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit',
    );
  });

  it('waits 15 s for a solve, as cobalt', () => {
    expect(CAPTCHA_TIMEOUT_MS).toBe(15_000);
  });
});

describe('TurnstileService', () => {
  it('renders into the element with the sitekey and cobalt options', async () => {
    await service.mount(element, 'site-1');
    expect(load).toHaveBeenCalledTimes(1);
    expect(fake.rendered).toHaveLength(1);
    expect(fake.rendered[0].element).toBe(element);
    expect(fake.options()).toMatchObject({
      sitekey: 'site-1',
      'refresh-expired': 'never',
      'retry-interval': 800,
    });
  });

  it('tells Turnstile an error was handled, so it retries', async () => {
    await service.mount(element, 'site-1');
    expect(fake.options()['error-callback']('300030')).toBe(true);
  });

  it('emits the answer once the widget solves, then completes', async () => {
    await service.mount(element, 'site-1');
    const result = record(service.answer());
    expect(result.values).toEqual([]);
    fake.options().callback('answer-1');
    expect(result.values).toEqual(['answer-1']);
    expect(result.completed).toBe(true);
  });

  it('emits an answer that came before the call at once', async () => {
    await service.mount(element, 'site-1');
    fake.options().callback('answer-1');
    expect(record(service.answer()).values).toEqual(['answer-1']);
  });

  it('emits null after 15 s without a solve', async () => {
    await service.mount(element, 'site-1');
    const result = record(service.answer());
    vi.advanceTimersByTime(CAPTCHA_TIMEOUT_MS - 1);
    expect(result.values).toEqual([]);
    vi.advanceTimersByTime(1);
    expect(result.values).toEqual([null]);
    expect(result.completed).toBe(true);
  });

  it('waits for a widget mounted after the call', async () => {
    const result = record(service.answer());
    await service.mount(element, 'site-1');
    fake.options().callback('answer-1');
    expect(result.values).toEqual(['answer-1']);
  });

  it('forgets the answer and resets the widget on reset()', async () => {
    await service.mount(element, 'site-1');
    fake.options().callback('answer-1');
    service.reset();
    expect(fake.resets).toEqual(['widget-1']);
    const result = record(service.answer());
    expect(result.values).toEqual([]);
    fake.options().callback('answer-2');
    expect(result.values).toEqual(['answer-2']);
  });

  it('resets itself when the answer expires', async () => {
    await service.mount(element, 'site-1');
    fake.options().callback('answer-1');
    fake.options()['expired-callback']();
    expect(fake.resets).toEqual(['widget-1']);
    expect(record(service.answer()).values).toEqual([]);
  });

  it('removes the widget and forgets the answer on unmount', async () => {
    await service.mount(element, 'site-1');
    fake.options().callback('answer-1');
    service.unmount();
    expect(fake.removed).toEqual(['widget-1']);
    expect(record(service.answer()).values).toEqual([]);
  });

  it('does not reset or remove anything before a mount', () => {
    service.reset();
    service.unmount();
    expect(fake.resets).toEqual([]);
    expect(fake.removed).toEqual([]);
  });

  it('renders nothing when unmounted while the script was still loading', async () => {
    let finish: (api: TurnstileApi) => void = () => undefined;
    load.mockReturnValue(new Promise<TurnstileApi>((resolve) => (finish = resolve)));
    const mounting = service.mount(element, 'site-1');
    service.unmount();
    finish(fake);
    await mounting;
    expect(fake.rendered).toEqual([]);
  });

  it('renders nothing, and times out later, when the script fails to load', async () => {
    load.mockRejectedValue(new Error('blocked'));
    await service.mount(element, 'site-1');
    expect(fake.rendered).toEqual([]);
    const result = record(service.answer());
    vi.advanceTimersByTime(CAPTCHA_TIMEOUT_MS);
    expect(result.values).toEqual([null]);
  });
});

describe('TURNSTILE_LOADER', () => {
  beforeEach(() => {
    TestBed.resetTestingModule();
  });

  afterEach(() => {
    document.head
      .querySelectorAll('script[src*="challenges.cloudflare.com"]')
      .forEach((s) => s.remove());
    Reflect.deleteProperty(window, 'turnstile');
  });

  function scripts(): HTMLScriptElement[] {
    return [...document.head.querySelectorAll<HTMLScriptElement>('script')].filter(
      (s) => s.src === TURNSTILE_SCRIPT_URL,
    );
  }

  it('adds the script once and resolves with window.turnstile on load', async () => {
    const loader = TestBed.inject(TURNSTILE_LOADER);
    const first = loader();
    const second = loader();
    expect(scripts()).toHaveLength(1);
    expect(scripts()[0].async).toBe(true);
    Object.defineProperty(window, 'turnstile', { value: fake, configurable: true });
    scripts()[0].dispatchEvent(new Event('load'));
    await expect(first).resolves.toBe(fake);
    await expect(second).resolves.toBe(fake);
  });

  it('rejects when the script loads without window.turnstile', async () => {
    const loading = TestBed.inject(TURNSTILE_LOADER)();
    scripts()[0].dispatchEvent(new Event('load'));
    await expect(loading).rejects.toThrow('without window.turnstile');
  });

  it('rejects on a load error and adds a new script on the next call', async () => {
    const loader = TestBed.inject(TURNSTILE_LOADER);
    const loading = loader();
    scripts()[0].dispatchEvent(new Event('error'));
    await expect(loading).rejects.toThrow('failed to load');
    void loader().catch(() => undefined);
    expect(scripts()).toHaveLength(2);
  });
});
