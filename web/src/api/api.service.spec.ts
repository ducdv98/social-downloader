import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Observable, Subject, TimeoutError } from 'rxjs';
import { TurnstileService } from '../auth/turnstile.service';
import { SETTINGS_STORAGE, SettingsService } from '../settings/settings.service';
import { API_BASE_URL } from './api-url';
import {
  ApiService,
  INFO_TIMEOUT_MS,
  JWT_INVALID,
  PROBE_TIMEOUT_MS,
  REQUEST_TIMEOUT_MS,
  TIMED_OUT,
  UNREACHABLE,
  clientError,
  isErrorResponse,
  isInstanceInfo,
  toApiResponse,
} from './api.service';
import type { ApiRequest, ApiResponse, ErrorResponse, InstanceInfo } from './contract';

// Step 10.3: the API service (cobalt web/src/lib/api/api.ts and server-info.ts).
// Every public Observable emits exactly one value and completes; it never errors.

const ORIGIN = 'https://api.example.com';
const ENDPOINT = `${ORIGIN}/`;

const INFO: InstanceInfo = {
  cobalt: {
    version: '0.1.0',
    url: '',
    startTime: '1765800000000',
    services: ['streamable', 'twitter'],
  },
  git: {},
};

const BODY: ApiRequest = { url: 'https://streamable.com/p9cln4' };

const REDIRECT: ApiResponse = {
  status: 'redirect',
  url: 'https://cdn.example.com/video.mp4',
  filename: 'streamable_p9cln4.mp4',
};

const LINK_INVALID: ErrorResponse = {
  status: 'error',
  error: { code: 'error.api.link.invalid' },
};

const RATE_EXCEEDED: ErrorResponse = {
  status: 'error',
  error: { code: 'error.api.rate_exceeded', context: { limit: 60 } },
};

const CRITICAL: ErrorResponse = {
  status: 'error',
  error: { code: 'error.api.fetch.critical' },
  critical: true,
};

interface Recorded<T> {
  values: T[];
  completed: boolean;
  errored: boolean;
}

function record<T>(source: Observable<T>): Recorded<T> {
  const result: Recorded<T> = { values: [], completed: false, errored: false };
  source.subscribe({
    next: (value) => result.values.push(value),
    error: () => {
      result.errored = true;
    },
    complete: () => {
      result.completed = true;
    },
  });
  return result;
}

function expectSingle<T>(result: Recorded<T>, expected: T): void {
  expect(result.values).toEqual([expected]);
  expect(result.completed).toBe(true);
  expect(result.errored).toBe(false);
}

function expectPending<T>(result: Recorded<T>): void {
  expect(result.values).toEqual([]);
  expect(result.completed).toBe(false);
  expect(result.errored).toBe(false);
}

describe('constants', () => {
  it('uses cobalt timeouts: 10 s for GET / and 20 s for POST /', () => {
    expect(INFO_TIMEOUT_MS).toBe(10_000);
    expect(REQUEST_TIMEOUT_MS).toBe(20_000);
  });

  it('gives the tunnel probe 10 s (cobalt has no limit)', () => {
    expect(PROBE_TIMEOUT_MS).toBe(10_000);
  });

  it('uses cobalt client error codes', () => {
    expect(UNREACHABLE).toBe('error.api.unreachable');
    expect(TIMED_OUT).toBe('error.api.timed_out');
  });
});

describe('clientError', () => {
  it('builds an error answer with only a code', () => {
    expect(clientError(UNREACHABLE)).toEqual({
      status: 'error',
      error: { code: 'error.api.unreachable' },
    });
  });
});

describe('isErrorResponse', () => {
  it.each([
    { name: 'a plain error', body: LINK_INVALID },
    { name: 'an error with context', body: RATE_EXCEEDED },
    { name: 'a critical error', body: CRITICAL },
  ])('accepts $name', ({ body }) => {
    expect(isErrorResponse(body)).toBe(true);
  });

  it.each([
    { name: 'null', body: null },
    { name: 'undefined', body: undefined },
    { name: 'a string', body: '<html>502 Bad Gateway</html>' },
    { name: 'an array', body: [] },
    { name: 'an empty object', body: {} },
    { name: 'a success answer', body: REDIRECT },
    { name: 'an error without error', body: { status: 'error' } },
    { name: 'an error with error null', body: { status: 'error', error: null } },
    { name: 'an error with a string error', body: { status: 'error', error: 'boom' } },
    { name: 'an error without a code', body: { status: 'error', error: {} } },
    { name: 'an error with a number code', body: { status: 'error', error: { code: 1 } } },
    { name: 'instance info', body: INFO },
  ])('rejects $name', ({ body }) => {
    expect(isErrorResponse(body)).toBe(false);
  });
});

describe('isInstanceInfo', () => {
  it.each([
    { name: 'a full answer', body: INFO },
    { name: 'any object with a cobalt key (cobalt only checks the key)', body: { cobalt: {} } },
  ])('accepts $name', ({ body }) => {
    expect(isInstanceInfo(body)).toBe(true);
  });

  it.each([
    { name: 'null', body: null },
    { name: 'undefined', body: undefined },
    { name: 'a string', body: 'cobalt' },
    { name: 'an empty object', body: {} },
    { name: 'an error answer', body: RATE_EXCEEDED },
    { name: 'a cobalt key next to a status key', body: { ...INFO, status: 'error' } },
  ])('rejects $name', ({ body }) => {
    expect(isInstanceInfo(body)).toBe(false);
  });
});

describe('toApiResponse', () => {
  it('maps an RxJS TimeoutError to timed_out', () => {
    expect(toApiResponse(new TimeoutError())).toEqual(clientError(TIMED_OUT));
  });

  it.each([
    { name: '400', status: 400, body: LINK_INVALID },
    { name: '429', status: 429, body: RATE_EXCEEDED },
    { name: '500', status: 500, body: CRITICAL },
  ])('returns the JSON error body of a $name answer as it is', ({ status, body }) => {
    const error = new HttpErrorResponse({ status, error: body });
    expect(toApiResponse(error)).toBe(body);
  });

  it.each([
    {
      name: 'a network failure (status 0)',
      error: new HttpErrorResponse({ status: 0, error: new ProgressEvent('error') }),
    },
    {
      name: 'an HTML error page',
      error: new HttpErrorResponse({ status: 502, error: '<html>502 Bad Gateway</html>' }),
    },
    {
      name: 'invalid JSON on a 200 (how HttpClient reports a parse failure)',
      error: new HttpErrorResponse({
        status: 200,
        error: { error: new SyntaxError('Unexpected token'), text: 'not json' },
      }),
    },
    {
      name: 'a 4xx whose JSON is not an error answer',
      error: new HttpErrorResponse({ status: 404, error: { detail: 'Not Found' } }),
    },
    { name: 'a plain Error', error: new Error('boom') },
    { name: 'undefined', error: undefined },
  ])('maps $name to unreachable', ({ error }) => {
    expect(toApiResponse(error)).toEqual(clientError(UNREACHABLE));
  });
});

describe('ApiService', () => {
  let service: ApiService;
  let http: HttpTestingController;

  beforeEach(() => {
    vi.useFakeTimers();
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: API_BASE_URL, useValue: ORIGIN },
        // Settings live in memory only; jsdom's localStorage stays untouched.
        { provide: SETTINGS_STORAGE, useValue: null },
      ],
    });
    service = TestBed.inject(ApiService);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    http.verify();
    vi.useRealTimers();
  });

  function expectInfoGet() {
    const req = http.expectOne({ method: 'GET', url: ENDPOINT });
    expect(req.request.redirect).toBe('manual');
    return req;
  }

  function expectPost() {
    const req = http.expectOne({ method: 'POST', url: ENDPOINT });
    expect(req.request.redirect).toBe('manual');
    return req;
  }

  describe('instanceInfo', () => {
    it('sends GET {origin}/ without following redirects and emits the info', () => {
      const result = record(service.instanceInfo());

      expectInfoGet().flush(INFO);

      expectSingle(result, INFO);
    });

    it('caches the info, so a second call sends nothing', () => {
      record(service.instanceInfo());
      expectInfoGet().flush(INFO);

      const second = record(service.instanceInfo());

      http.expectNone(ENDPOINT);
      expectSingle(second, INFO);
    });

    it.each([
      {
        name: 'a network failure',
        answer: (req: ReturnType<typeof expectInfoGet>) => req.error(new ProgressEvent('error')),
      },
      {
        name: 'a JSON error answer',
        answer: (req: ReturnType<typeof expectInfoGet>) =>
          req.flush(RATE_EXCEEDED, { status: 429, statusText: 'Too Many Requests' }),
      },
      {
        name: 'an HTML error page',
        answer: (req: ReturnType<typeof expectInfoGet>) =>
          req.flush('<html>502 Bad Gateway</html>', { status: 502, statusText: 'Bad Gateway' }),
      },
      {
        name: 'an opaque redirect (status 0)',
        answer: (req: ReturnType<typeof expectInfoGet>) =>
          req.flush(null, { status: 0, statusText: '' }),
      },
      {
        name: 'a 200 that is not instance info',
        answer: (req: ReturnType<typeof expectInfoGet>) => req.flush({ hello: 'world' }),
      },
      {
        name: 'a 200 with a cobalt key and a status key',
        answer: (req: ReturnType<typeof expectInfoGet>) => req.flush({ ...INFO, status: 'error' }),
      },
    ])('emits null for $name and does not cache it', ({ answer }) => {
      const first = record(service.instanceInfo());
      answer(expectInfoGet());
      expectSingle(first, null);

      const second = record(service.instanceInfo());
      expectInfoGet().flush(INFO);
      expectSingle(second, INFO);
    });

    it('emits null after 10 s without an answer and cancels the request', () => {
      const result = record(service.instanceInfo());
      const req = expectInfoGet();

      vi.advanceTimersByTime(INFO_TIMEOUT_MS - 1);
      expectPending(result);

      vi.advanceTimersByTime(1);
      expectSingle(result, null);
      expect(req.cancelled).toBe(true);
    });
  });

  describe('request', () => {
    it('loads the instance info first, then posts the body to {origin}/', () => {
      const result = record(service.request(BODY));

      http.expectNone({ method: 'POST', url: ENDPOINT });
      expectInfoGet().flush(INFO);

      const post = expectPost();
      expect(post.request.body).toEqual(BODY);
      post.flush(REDIRECT);

      expectSingle(result, REDIRECT);
    });

    it('sends exactly application/json in Accept and Content-Type (our API rejects the default Accept)', () => {
      record(service.request(BODY));
      expectInfoGet().flush(INFO);

      const post = expectPost();
      expect(post.request.headers.get('Accept')).toBe('application/json');
      expect(post.request.headers.get('Content-Type')).toBe('application/json');
      post.flush(REDIRECT);
    });

    it('reuses the cached instance info for the next request', () => {
      record(service.request(BODY));
      expectInfoGet().flush(INFO);
      expectPost().flush(REDIRECT);

      const second = record(service.request(BODY));

      expectPost().flush(REDIRECT);
      expectSingle(second, REDIRECT);
    });

    it.each([
      {
        name: 'a network failure',
        answer: (req: ReturnType<typeof expectInfoGet>) => req.error(new ProgressEvent('error')),
      },
      {
        name: 'a JSON error answer',
        answer: (req: ReturnType<typeof expectInfoGet>) =>
          req.flush(RATE_EXCEEDED, { status: 429, statusText: 'Too Many Requests' }),
      },
      {
        name: 'a 200 that is not instance info',
        answer: (req: ReturnType<typeof expectInfoGet>) => req.flush({ hello: 'world' }),
      },
    ])('answers unreachable without posting when GET / fails with $name', ({ answer }) => {
      const result = record(service.request(BODY));

      answer(expectInfoGet());

      http.expectNone({ method: 'POST', url: ENDPOINT });
      expectSingle(result, clientError(UNREACHABLE));
    });

    it('answers unreachable without posting when GET / times out after 10 s', () => {
      const result = record(service.request(BODY));
      const get = expectInfoGet();

      vi.advanceTimersByTime(INFO_TIMEOUT_MS);

      expect(get.cancelled).toBe(true);
      http.expectNone({ method: 'POST', url: ENDPOINT });
      expectSingle(result, clientError(UNREACHABLE));
    });

    it.each([
      { name: '400', status: 400, statusText: 'Bad Request', body: LINK_INVALID },
      { name: '429', status: 429, statusText: 'Too Many Requests', body: RATE_EXCEEDED },
      { name: '500', status: 500, statusText: 'Internal Server Error', body: CRITICAL },
    ])('emits the JSON error body of a $name answer', ({ status, statusText, body }) => {
      const result = record(service.request(BODY));
      expectInfoGet().flush(INFO);

      expectPost().flush(body, { status, statusText });

      expectSingle(result, body);
    });

    it.each([
      {
        name: 'a network failure',
        answer: (req: ReturnType<typeof expectPost>) => req.error(new ProgressEvent('error')),
      },
      {
        name: 'an HTML error page',
        answer: (req: ReturnType<typeof expectPost>) =>
          req.flush('<html>502 Bad Gateway</html>', { status: 502, statusText: 'Bad Gateway' }),
      },
      {
        name: 'an opaque redirect (status 0)',
        answer: (req: ReturnType<typeof expectPost>) =>
          req.flush(null, { status: 0, statusText: '' }),
      },
    ])('emits unreachable when POST / fails with $name', ({ answer }) => {
      const result = record(service.request(BODY));
      expectInfoGet().flush(INFO);

      answer(expectPost());

      expectSingle(result, clientError(UNREACHABLE));
    });

    it('emits timed_out after 20 s without an answer and cancels the request', () => {
      const result = record(service.request(BODY));
      expectInfoGet().flush(INFO);
      const post = expectPost();

      vi.advanceTimersByTime(REQUEST_TIMEOUT_MS - 1);
      expectPending(result);

      vi.advanceTimersByTime(1);
      expectSingle(result, clientError(TIMED_OUT));
      expect(post.cancelled).toBe(true);
    });
  });

  describe('probeTunnel', () => {
    const TUNNEL = `${ORIGIN}/tunnel?id=abc&exp=1765800000000&sig=xyz&sec=k&iv=v`;
    const PROBE = `${TUNNEL}&p=1`;

    function expectProbe() {
      const req = http.expectOne({ method: 'GET', url: PROBE });
      expect(req.request.redirect).toBe('manual');
      expect(req.request.responseType).toBe('text');
      return req;
    }

    it('sends GET <tunnel>&p=1 and emits true on 200', () => {
      const result = record(service.probeTunnel(TUNNEL));

      expectProbe().flush('', { status: 200, statusText: 'OK' });

      expectSingle(result, true);
    });

    it('needs no instance info first', () => {
      record(service.probeTunnel(TUNNEL));

      http.expectNone(ENDPOINT);
      expectProbe().flush('');
    });

    it('sets p=1 instead of adding a second p', () => {
      record(service.probeTunnel(`${ORIGIN}/tunnel?id=abc&p=0`));

      http.expectOne(`${ORIGIN}/tunnel?id=abc&p=1`).flush('');
    });

    it('adds ?p=1 to a URL without a query', () => {
      record(service.probeTunnel(`${ORIGIN}/tunnel`));

      http.expectOne(`${ORIGIN}/tunnel?p=1`).flush('');
    });

    it.each([
      { name: '204', status: 204, statusText: 'No Content' },
      { name: '206', status: 206, statusText: 'Partial Content' },
      { name: '401', status: 401, statusText: 'Unauthorized' },
      { name: '404', status: 404, statusText: 'Not Found' },
      { name: '500', status: 500, statusText: 'Internal Server Error' },
      { name: 'an opaque redirect (status 0)', status: 0, statusText: '' },
    ])('emits false on $name', ({ status, statusText }) => {
      const result = record(service.probeTunnel(TUNNEL));

      expectProbe().flush('', { status, statusText });

      expectSingle(result, false);
    });

    it('emits false on a network failure', () => {
      const result = record(service.probeTunnel(TUNNEL));

      expectProbe().error(new ProgressEvent('error'));

      expectSingle(result, false);
    });

    it('emits false after 10 s without an answer and cancels the probe', () => {
      const result = record(service.probeTunnel(TUNNEL));
      const probe = expectProbe();

      vi.advanceTimersByTime(PROBE_TIMEOUT_MS - 1);
      expectPending(result);

      vi.advanceTimersByTime(1);
      expectSingle(result, false);
      expect(probe.cancelled).toBe(true);
    });

    it.each(['', 'not a url', '/tunnel?id=abc'])('emits false for %j and sends nothing', (url) => {
      const result = record(service.probeTunnel(url));

      http.expectNone(() => true);
      expectSingle(result, false);
    });
  });

  describe('settings: instance and key', () => {
    const CUSTOM = 'https://dl.example.com';
    const KEY = '0f1e2d3c-4b5a-4968-8776-655443322110';
    let settings: SettingsService;

    beforeEach(() => {
      settings = TestBed.inject(SettingsService);
    });

    it('sends GET / and POST / to the custom instance', () => {
      settings.update({ instanceUrl: CUSTOM });
      const result = record(service.request(BODY));

      http.expectOne({ method: 'GET', url: `${CUSTOM}/` }).flush(INFO);
      http.expectOne({ method: 'POST', url: `${CUSTOM}/` }).flush(REDIRECT);

      expectSingle(result, REDIRECT);
    });

    it('goes back to the default instance when the custom one is cleared', () => {
      settings.update({ instanceUrl: CUSTOM });
      settings.update({ instanceUrl: '' });
      record(service.request(BODY));

      expectInfoGet().flush(INFO);
      expectPost().flush(REDIRECT);
    });

    it('asks the new instance for its info after a switch, and the old one again after', () => {
      record(service.instanceInfo());
      expectInfoGet().flush(INFO);

      settings.update({ instanceUrl: CUSTOM });
      record(service.instanceInfo());
      http.expectOne({ method: 'GET', url: `${CUSTOM}/` }).flush(INFO);

      settings.update({ instanceUrl: '' });
      record(service.instanceInfo());
      expectInfoGet().flush(INFO);
    });

    it('sends no Authorization header without a key', () => {
      record(service.request(BODY));
      expectInfoGet().flush(INFO);

      expect(expectPost().request.headers.has('Authorization')).toBe(false);
    });

    it('sends Authorization: Api-Key <key> with POST / only', () => {
      settings.update({ apiKey: KEY });
      record(service.request(BODY));

      const info = expectInfoGet();
      expect(info.request.headers.has('Authorization')).toBe(false);
      info.flush(INFO);

      const post = expectPost();
      expect(post.request.headers.get('Authorization')).toBe(`Api-Key ${KEY}`);
      expect(post.request.headers.get('Accept')).toBe('application/json');
      expect(post.request.headers.get('Content-Type')).toBe('application/json');
    });

    it('sends no key with the tunnel probe', () => {
      settings.update({ apiKey: KEY });
      record(service.probeTunnel(`${ORIGIN}/tunnel?id=1`));

      const probe = http.expectOne(`${ORIGIN}/tunnel?id=1&p=1`);
      expect(probe.request.headers.has('Authorization')).toBe(false);
      probe.flush('');
    });

    it('keeps the origin and key read at call time while GET / is pending', () => {
      settings.update({ instanceUrl: CUSTOM, apiKey: KEY });
      record(service.request(BODY));
      settings.update({ instanceUrl: '', apiKey: '' });

      http.expectOne({ method: 'GET', url: `${CUSTOM}/` }).flush(INFO);
      const post = http.expectOne({ method: 'POST', url: `${CUSTOM}/` });
      expect(post.request.headers.get('Authorization')).toBe(`Api-Key ${KEY}`);
      post.flush(REDIRECT);
    });
  });

  describe('one GET / at a time', () => {
    it('shares the GET / between two callers', () => {
      const first = record(service.instanceInfo());
      const second = record(service.instanceInfo());

      expectInfoGet().flush(INFO);

      expectSingle(first, INFO);
      expectSingle(second, INFO);
    });

    it('shares the GET / between the page and a request', () => {
      record(service.instanceInfo());
      const result = record(service.request(BODY));

      expectInfoGet().flush(INFO);
      expectPost().flush(REDIRECT);

      expectSingle(result, REDIRECT);
    });

    it('cancels the shared GET / only when every caller has left', () => {
      const first = service.instanceInfo().subscribe();
      const second = service.instanceInfo().subscribe();
      const req = expectInfoGet();

      first.unsubscribe();
      expect(req.cancelled).toBe(false);
      second.unsubscribe();
      expect(req.cancelled).toBe(true);
    });

    it('sends a new GET / after a failed one', () => {
      record(service.instanceInfo());
      expectInfoGet().error(new ProgressEvent('error'));

      const again = record(service.instanceInfo());
      expectInfoGet().flush(INFO);
      expectSingle(again, INFO);
    });

    it('does not share a GET / across origins', () => {
      record(service.instanceInfo());
      TestBed.inject(SettingsService).update({ instanceUrl: 'https://dl.example.com' });
      record(service.instanceInfo());

      expectInfoGet().flush(INFO);
      http.expectOne({ method: 'GET', url: 'https://dl.example.com/' }).flush(INFO);
    });
  });

  describe('sessions', () => {
    const SITEKEY_INFO: InstanceInfo = {
      ...INFO,
      cobalt: { ...INFO.cobalt, turnstileSitekey: '1x00000000000000000000AA' },
    };
    const KEY = '0f1e2d3c-4b5a-4968-8776-655443322110';
    const SESSION = `${ORIGIN}/session`;
    const JWT_INVALID_ANSWER: ErrorResponse = { status: 'error', error: { code: JWT_INVALID } };

    let answers: Subject<string | null>[];

    beforeEach(() => {
      answers = [];
      // A fresh injector with a fake Turnstile whose answers the test sends.
      TestBed.resetTestingModule();
      TestBed.configureTestingModule({
        providers: [
          provideHttpClient(),
          provideHttpClientTesting(),
          { provide: API_BASE_URL, useValue: ORIGIN },
          { provide: SETTINGS_STORAGE, useValue: null },
          {
            provide: TurnstileService,
            useValue: {
              answer: () => {
                const answer = new Subject<string | null>();
                answers.push(answer);
                return answer;
              },
              reset: () => undefined,
            },
          },
        ],
      });
      service = TestBed.inject(ApiService);
      http = TestBed.inject(HttpTestingController);
    });

    function solve(answer: string | null): void {
      const subject = answers.at(-1);
      if (subject === undefined) {
        throw new Error('nobody asked for an answer');
      }
      subject.next(answer);
      subject.complete();
    }

    function expectSessionPost(token: string) {
      const req = http.expectOne({ method: 'POST', url: SESSION });
      req.flush({ token, exp: 60 });
    }

    it('waits for the answer, then sends POST /session with it', () => {
      record(service.request(BODY));
      expectInfoGet().flush(SITEKEY_INFO);
      http.expectNone(SESSION);

      solve('answer-1');
      const session = http.expectOne({ method: 'POST', url: SESSION });
      expect(session.request.headers.get('cf-turnstile-response')).toBe('answer-1');
      session.flush({ token: 't1', exp: 60 });
      expectPost().flush(REDIRECT);
    });

    it('sends the Bearer token with POST /', () => {
      const result = record(service.request(BODY));
      expectInfoGet().flush(SITEKEY_INFO);
      solve('answer-1');
      expectSessionPost('t1');

      const post = expectPost();
      expect(post.request.headers.get('Authorization')).toBe('Bearer t1');
      post.flush(REDIRECT);
      expectSingle(result, REDIRECT);
    });

    it('reuses the session for the next request', () => {
      record(service.request(BODY));
      expectInfoGet().flush(SITEKEY_INFO);
      solve('answer-1');
      expectSessionPost('t1');
      expectPost().flush(REDIRECT);

      record(service.request(BODY));
      http.expectNone(SESSION);
      expect(expectPost().request.headers.get('Authorization')).toBe('Bearer t1');
      expect(answers).toHaveLength(1);
    });

    it('prefers the API key and asks for no session', () => {
      TestBed.inject(SettingsService).update({ apiKey: KEY });
      record(service.request(BODY));
      expectInfoGet().flush(SITEKEY_INFO);

      expect(answers).toEqual([]);
      http.expectNone(SESSION);
      expect(expectPost().request.headers.get('Authorization')).toBe(`Api-Key ${KEY}`);
    });

    it('sends no header and asks for no session without a sitekey', () => {
      record(service.request(BODY));
      expectInfoGet().flush(INFO);

      expect(answers).toEqual([]);
      expect(expectPost().request.headers.has('Authorization')).toBe(false);
    });

    it('emits the session error and sends no POST /', () => {
      const result = record(service.request(BODY));
      expectInfoGet().flush(SITEKEY_INFO);
      solve('answer-1');
      const error: ErrorResponse = {
        status: 'error',
        error: { code: 'error.api.auth.turnstile.invalid' },
      };
      http.expectOne(SESSION).flush(error, { status: 400, statusText: 'Bad Request' });

      http.expectNone({ method: 'POST', url: ENDPOINT });
      expectSingle(result, error);
    });

    it('emits captcha_too_long when the widget never solves', () => {
      const result = record(service.request(BODY));
      expectInfoGet().flush(SITEKEY_INFO);
      solve(null);

      http.expectNone(SESSION);
      expectSingle(result, clientError('error.captcha_too_long'));
    });

    it('sends POST / without a header when the instance has no sessions after all', () => {
      record(service.request(BODY));
      expectInfoGet().flush(SITEKEY_INFO);
      solve('answer-1');
      http
        .expectOne(SESSION)
        .flush(
          { status: 'error', error: { code: 'error.api.auth.not_configured' } },
          { status: 400, statusText: 'Bad Request' },
        );

      expect(expectPost().request.headers.has('Authorization')).toBe(false);
    });

    it('gets a new session and retries once after jwt.invalid', () => {
      const result = record(service.request(BODY));
      expectInfoGet().flush(SITEKEY_INFO);
      solve('answer-1');
      expectSessionPost('t1');
      expectPost().flush(JWT_INVALID_ANSWER, { status: 400, statusText: 'Bad Request' });

      solve('answer-2');
      expectSessionPost('t2');
      const retry = expectPost();
      expect(retry.request.headers.get('Authorization')).toBe('Bearer t2');
      retry.flush(REDIRECT);

      expectSingle(result, REDIRECT);
    });

    it('passes a second jwt.invalid through without a third try', () => {
      const result = record(service.request(BODY));
      expectInfoGet().flush(SITEKEY_INFO);
      solve('answer-1');
      expectSessionPost('t1');
      expectPost().flush(JWT_INVALID_ANSWER, { status: 400, statusText: 'Bad Request' });
      solve('answer-2');
      expectSessionPost('t2');
      expectPost().flush(JWT_INVALID_ANSWER, { status: 400, statusText: 'Bad Request' });

      http.expectNone(SESSION);
      http.expectNone({ method: 'POST', url: ENDPOINT });
      expect(answers).toHaveLength(2);
      expectSingle(result, JWT_INVALID_ANSWER);
    });

    it.each(['error.api.auth.jwt.missing', 'error.api.link.invalid'])(
      'does not retry after %s',
      (code) => {
        const answer: ErrorResponse = { status: 'error', error: { code } };
        const result = record(service.request(BODY));
        expectInfoGet().flush(SITEKEY_INFO);
        solve('answer-1');
        expectSessionPost('t1');
        expectPost().flush(answer, { status: 400, statusText: 'Bad Request' });

        http.expectNone(SESSION);
        expectSingle(result, answer);
      },
    );
  });
});
