import { TestBed } from '@angular/core/testing';
import { Observable, Subject } from 'rxjs';
import { ApiService } from '../api/api.service';
import type { ApiResponse } from '../api/contract';
import { Downloader } from './download';
import { LOCAL_ERROR_CODES } from './local/error-codes';
import { errorMessage } from './errors';
import {
  type LocalEvent,
  type LocalJob,
  LocalProcessingError,
  LocalProcessor,
} from './local/local-processor';
import { type SaveDialog, type SaveStep, SavingHandler } from './saving-handler';

// Step 10.5: the saving handler (cobalt web/src/lib/api/saving-handler.ts).
// ApiService.probeTunnel and Downloader are fakes, so each branch's states,
// dialog and opened URL can be checked.

const CDN = 'https://cdn.example.com/a.mp4';
const TUNNEL_URL = 'https://api.example.com/tunnel?id=1&exp=2&sig=3&sec=4&iv=5';

class FakeApi {
  readonly probes: string[] = [];
  readonly answers: Subject<boolean>[] = [];

  probeTunnel(url: string): Observable<boolean> {
    this.probes.push(url);
    const answer = new Subject<boolean>();
    this.answers.push(answer);
    return answer;
  }

  answer(ok: boolean): void {
    const answer = this.answers[this.answers.length - 1];
    answer.next(ok);
    answer.complete();
  }
}

class FakeDownloader {
  readonly saveFile = vi.fn<(file: File) => void>();
  readonly opened: string[] = [];
  allowed = true;

  open(url: string): boolean {
    if (!this.allowed) {
      return false;
    }
    this.opened.push(url);
    return true;
  }
}

interface Recorded {
  steps: SaveStep[];
  completed: boolean;
  errored: boolean;
}

function record(source: Observable<SaveStep>): Recorded {
  const result: Recorded = { steps: [], completed: false, errored: false };
  source.subscribe({
    next: (step) => result.steps.push(step),
    error: () => {
      result.errored = true;
    },
    complete: () => {
      result.completed = true;
    },
  });
  return result;
}

function expectSteps(result: Recorded, steps: SaveStep[]): void {
  expect(result.steps).toEqual(steps);
  expect(result.completed).toBe(true);
  expect(result.errored).toBe(false);
}

let api: FakeApi;
let downloader: FakeDownloader;
let handler: SavingHandler;
let events: Subject<LocalEvent>;
const process = vi.fn<LocalProcessor['process']>();

function errorDialog(code: string, context?: { service?: string; limit?: number }): SaveDialog {
  return { kind: 'error', message: errorMessage({ code, context }) };
}

beforeEach(() => {
  events = new Subject<LocalEvent>();
  process.mockReset().mockReturnValue(events);
  api = new FakeApi();
  downloader = new FakeDownloader();
  TestBed.configureTestingModule({
    providers: [
      SavingHandler,
      { provide: LocalProcessor, useValue: { process } },
      { provide: ApiService, useValue: api },
      { provide: Downloader, useValue: downloader },
    ],
  });
  handler = TestBed.inject(SavingHandler);
});

describe('SavingHandler', () => {
  it('starts without a dialog', () => {
    expect(handler.dialog()).toBeNull();
  });

  describe('error', () => {
    it('shows the message with the context filled in and ends in error', () => {
      const result = record(
        handler.save({
          status: 'error',
          error: { code: 'error.api.link.unsupported', context: { service: 'twitter' } },
        }),
      );
      expectSteps(result, ['error']);
      expect(handler.dialog()).toEqual({
        kind: 'error',
        message:
          "twitter is supported, but i couldn't recognize your link. have you pasted the right one?",
      });
      expect(downloader.opened).toEqual([]);
    });

    it('treats a critical error the same way', () => {
      const result = record(
        handler.save({ status: 'error', error: { code: 'error.api.generic' }, critical: true }),
      );
      expectSteps(result, ['error']);
      expect(handler.dialog()).toEqual(errorDialog('error.api.generic'));
    });
  });

  describe('redirect', () => {
    const REDIRECT: ApiResponse = { status: 'redirect', url: CDN, filename: 'a.mp4' };

    it('opens the URL and ends in done, without a dialog', () => {
      const result = record(handler.save(REDIRECT));
      expectSteps(result, ['done']);
      expect(downloader.opened).toEqual([CDN]);
      expect(handler.dialog()).toBeNull();
    });

    it('does not probe a redirect', () => {
      record(handler.save(REDIRECT));
      expect(api.probes).toEqual([]);
    });

    it('shows the saving dialog when the tab cannot be opened, and still ends in done', () => {
      downloader.allowed = false;
      const result = record(handler.save(REDIRECT));
      expectSteps(result, ['done']);
      expect(handler.dialog()).toEqual({ kind: 'saving', url: CDN });
    });

    it.each(['javascript:alert(1)', 'data:text/html,x', '/a.mp4', ''])(
      'refuses the URL %j: unknown_response, nothing opened',
      (url) => {
        const result = record(handler.save({ status: 'redirect', url, filename: 'a.mp4' }));
        expectSteps(result, ['error']);
        expect(handler.dialog()).toEqual(errorDialog('error.api.unknown_response'));
        expect(downloader.opened).toEqual([]);
      },
    );
  });

  describe('tunnel', () => {
    const TUNNEL: ApiResponse = { status: 'tunnel', url: TUNNEL_URL, filename: 'a.mp4' };

    it('checks first, while the probe runs', () => {
      const result = record(handler.save(TUNNEL));
      expect(result.steps).toEqual(['check']);
      expect(result.completed).toBe(false);
      expect(api.probes).toEqual([TUNNEL_URL]);
      expect(downloader.opened).toEqual([]);
    });

    it('opens the tunnel after a good probe and ends in done', () => {
      const result = record(handler.save(TUNNEL));
      api.answer(true);
      expectSteps(result, ['check', 'done']);
      expect(downloader.opened).toEqual([TUNNEL_URL]);
      expect(process).not.toHaveBeenCalled();
      expect(handler.dialog()).toBeNull();
    });

    it('shows tunnel.probe after a failed probe and opens nothing', () => {
      const result = record(handler.save(TUNNEL));
      api.answer(false);
      expectSteps(result, ['check', 'error']);
      expect(downloader.opened).toEqual([]);
      expect(handler.dialog()).toEqual(errorDialog('error.tunnel.probe'));
    });

    it('shows the saving dialog when the tab cannot be opened after the probe', () => {
      downloader.allowed = false;
      const result = record(handler.save(TUNNEL));
      api.answer(true);
      expectSteps(result, ['check', 'done']);
      expect(handler.dialog()).toEqual({ kind: 'saving', url: TUNNEL_URL });
    });

    it('stops the probe when unsubscribed', () => {
      const subscription = handler.save(TUNNEL).subscribe();
      expect(api.answers[0].observed).toBe(true);
      subscription.unsubscribe();
      expect(api.answers[0].observed).toBe(false);
    });

    it('refuses a non-http URL without probing', () => {
      const result = record(
        handler.save({ status: 'tunnel', url: 'javascript:alert(1)', filename: 'a.mp4' }),
      );
      expectSteps(result, ['error']);
      expect(api.probes).toEqual([]);
      expect(handler.dialog()).toEqual(errorDialog('error.api.unknown_response'));
    });
  });

  describe('picker', () => {
    const PHOTO = { type: 'photo' as const, url: 'https://cdn.example.com/1.jpg' };
    const VIDEO = {
      type: 'video' as const,
      url: 'https://cdn.example.com/2.mp4',
      thumb: 'https://cdn.example.com/2.jpg',
    };
    const AUDIO = 'https://api.example.com/tunnel?id=audio';

    it('shows the items and ends in done, opening nothing', () => {
      const result = record(handler.save({ status: 'picker', picker: [PHOTO, VIDEO] }));
      expectSteps(result, ['done']);
      expect(handler.dialog()).toEqual({ kind: 'picker', items: [PHOTO, VIDEO], audio: null });
      expect(downloader.opened).toEqual([]);
      expect(api.probes).toEqual([]);
    });

    it('keeps the audio link', () => {
      record(handler.save({ status: 'picker', picker: [PHOTO], audio: AUDIO }));
      expect(handler.dialog()).toEqual({ kind: 'picker', items: [PHOTO], audio: AUDIO });
    });

    it('drops an audio link that is not http', () => {
      record(handler.save({ status: 'picker', picker: [PHOTO], audio: 'javascript:alert(1)' }));
      expect(handler.dialog()).toEqual({ kind: 'picker', items: [PHOTO], audio: null });
    });

    it('drops items whose URL is not http and keeps the rest in order', () => {
      const bad = { type: 'photo' as const, url: 'javascript:alert(1)' };
      record(handler.save({ status: 'picker', picker: [bad, VIDEO, bad, PHOTO] }));
      expect(handler.dialog()).toEqual({ kind: 'picker', items: [VIDEO, PHOTO], audio: null });
    });

    it.each([
      { name: 'an empty picker', picker: [] },
      { name: 'only bad URLs', picker: [{ type: 'photo' as const, url: 'data:x' }] },
    ])('shows unknown_response for $name', ({ picker }) => {
      const result = record(handler.save({ status: 'picker', picker, audio: AUDIO }));
      expectSteps(result, ['error']);
      expect(handler.dialog()).toEqual(errorDialog('error.api.unknown_response'));
    });
  });

  describe('local-processing', () => {
    const job: LocalJob = {
      status: 'local-processing',
      type: 'remux',
      service: 'youtube',
      tunnel: [TUNNEL_URL],
      output: { type: 'video/mp4', filename: 'a.mp4' },
    };

    it.each<LocalJob>([
      job,
      { ...job, type: 'mute' },
      {
        ...job,
        type: 'audio',
        output: { type: 'audio/mpeg', filename: 'track.mp3' },
        audio: { format: 'mp3', bitrate: '128', copy: false },
      },
      { ...job, type: 'gif', output: { type: 'image/gif', filename: 'clip.gif' } },
      { ...job, type: 'merge', tunnel: [TUNNEL_URL, CDN] },
    ])('saves the finished $type file once and closes the progress dialog', (input) => {
      const file = new File(['data'], input.output.filename, { type: input.output.type });
      const result = record(handler.save(input));
      expect(process).toHaveBeenCalledExactlyOnceWith(input);
      events.next({ kind: 'progress', stage: 'save', percent: 100 });
      events.next({ kind: 'done', file });
      expect(downloader.saveFile).toHaveBeenCalledExactlyOnceWith(file);
      expect(handler.dialog()).toBeNull();
      expectSteps(result, ['check', 'done']);
    });

    it.each([
      ...LOCAL_ERROR_CODES.map((code) => [new LocalProcessingError(code), code] as const),
      [new Error('unexpected'), 'error.api.unknown_response'],
    ] as const)('maps processor failure %s to an error dialog', (error, code) => {
      const result = record(handler.save(job));
      events.next({ kind: 'progress', stage: 'download', percent: 20 });
      events.error(error);
      expectSteps(result, ['check', 'error']);
      expect(handler.dialog()).toEqual(errorDialog(code));
    });

    it('cancels the processor and clears its progress dialog on unsubscribe', () => {
      const subscription = handler.save(job).subscribe();
      events.next({ kind: 'progress', stage: 'convert', percent: 30 });
      expect(events.observed).toBe(true);
      subscription.unsubscribe();
      expect(events.observed).toBe(false);
      expect(handler.dialog()).toBeNull();
      expect(downloader.saveFile).not.toHaveBeenCalled();
    });

    it('checks first and updates the dialog as progress arrives', () => {
      const result = record(handler.save(job));
      expect(process).toHaveBeenCalledExactlyOnceWith(job);
      expect(result.steps).toEqual(['check']);
      events.next({ kind: 'progress', stage: 'download', percent: null });
      expect(handler.dialog()).toEqual({ kind: 'processing', stage: 'download', percent: null });
      events.next({ kind: 'progress', stage: 'convert', percent: 45 });
      expect(handler.dialog()).toEqual({ kind: 'processing', stage: 'convert', percent: 45 });
      expect(result.steps).toEqual(['check']);
    });
  });

  it.each([
    { name: 'an unknown status', response: { status: 'stream', url: CDN } },
    { name: 'no status', response: { url: CDN } },
  ])('shows unknown_response for $name', ({ response }) => {
    const result = record(handler.save(response as unknown as ApiResponse));
    expectSteps(result, ['error']);
    expect(handler.dialog()).toEqual(errorDialog('error.api.unknown_response'));
    expect(downloader.opened).toEqual([]);
  });

  it('replaces the previous dialog with the next one', () => {
    record(handler.save({ status: 'error', error: { code: 'error.api.fetch.empty' } }));
    record(handler.save({ status: 'error', error: { code: 'error.api.link.invalid' } }));
    expect(handler.dialog()).toEqual(errorDialog('error.api.link.invalid'));
  });

  it('closes the dialog', () => {
    record(handler.save({ status: 'error', error: { code: 'error.api.fetch.empty' } }));
    handler.closeDialog();
    expect(handler.dialog()).toBeNull();
  });
});
