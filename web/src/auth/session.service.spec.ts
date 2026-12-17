import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { type Observable, Subject } from 'rxjs';
import { clientError } from '../api/responses';
import {
  AUTH_NOT_CONFIGURED,
  type AuthResult,
  CAPTCHA_TOO_LONG,
  SESSION_TIMEOUT_MS,
  SessionService,
  isSessionResponse,
} from './session.service';
import { TurnstileService } from './turnstile.service';

// Step 10.8: session tokens (cobalt web/src/lib/api/session.ts, api.ts:31-65).

const ORIGIN = 'https://api.example.com';
const OTHER = 'https://dl.example.com';
const NOW_MS = Date.UTC(2026, 11, 17, 12, 0, 0);

class FakeTurnstile {
  answers: Subject<string | null>[] = [];
  resets = 0;

  answer(): Observable<string | null> {
    const answer = new Subject<string | null>();
    this.answers.push(answer);
    return answer;
  }

  solve(value: string | null): void {
    const answer = this.answers.at(-1);
    if (answer === undefined) {
      throw new Error('nobody asked for an answer');
    }
    answer.next(value);
    answer.complete();
  }

  reset(): void {
    this.resets += 1;
  }
}

function record(source: Observable<AuthResult>): AuthResult[] {
  const values: AuthResult[] = [];
  source.subscribe((value) => values.push(value));
  return values;
}

function bearerOf(token: string): AuthResult {
  return { ok: true, headers: { Authorization: `Bearer ${token}` } };
}

let turnstile: FakeTurnstile;
let http: HttpTestingController;
let service: SessionService;

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(NOW_MS);
  turnstile = new FakeTurnstile();
  TestBed.configureTestingModule({
    providers: [
      provideHttpClient(),
      provideHttpClientTesting(),
      { provide: TurnstileService, useValue: turnstile },
    ],
  });
  service = TestBed.inject(SessionService);
  http = TestBed.inject(HttpTestingController);
});

afterEach(() => {
  http.verify();
  vi.useRealTimers();
});

function expectSession(origin = ORIGIN) {
  const req = http.expectOne({ method: 'POST', url: `${origin}/session` });
  expect(req.request.redirect).toBe('manual');
  return req;
}

// Gets a token for `origin` through the whole flow.
function login(token: string, exp = 60, origin = ORIGIN): AuthResult[] {
  const result = record(service.bearer(origin));
  turnstile.solve('answer');
  expectSession(origin).flush({ token, exp });
  return result;
}

describe('constants', () => {
  it("uses cobalt's 10 s session timeout and its codes", () => {
    expect(SESSION_TIMEOUT_MS).toBe(10_000);
    expect(CAPTCHA_TOO_LONG).toBe('error.captcha_too_long');
    expect(AUTH_NOT_CONFIGURED).toBe('error.api.auth.not_configured');
  });
});

describe('isSessionResponse', () => {
  it('accepts a token and an exp', () => {
    expect(isSessionResponse({ token: 'a.b.c', exp: 58 })).toBe(true);
  });

  it.each([
    null,
    'a.b.c',
    {},
    { token: 'a.b.c' },
    { exp: 58 },
    { token: '', exp: 58 },
    { token: 1, exp: 58 },
    { token: 'a.b.c', exp: '58' },
    { status: 'error', error: { code: 'x' } },
  ])('rejects %j', (body) => {
    expect(isSessionResponse(body)).toBe(false);
  });
});

describe('SessionService', () => {
  it('waits for the Turnstile answer before asking for a session', () => {
    const result = record(service.bearer(ORIGIN));
    http.expectNone(`${ORIGIN}/session`);
    expect(result).toEqual([]);
    turnstile.solve('answer-1');
    expectSession().flush({ token: 't1', exp: 60 });
  });

  it('sends POST /session with the answer in cf-turnstile-response and no body', () => {
    record(service.bearer(ORIGIN));
    turnstile.solve('answer-1');
    const req = expectSession();
    expect(req.request.headers.get('cf-turnstile-response')).toBe('answer-1');
    expect(req.request.body).toBeNull();
    req.flush({ token: 't1', exp: 60 });
  });

  it('gives the Bearer header for the new token and resets the widget', () => {
    expect(login('t1')).toEqual([bearerOf('t1')]);
    expect(turnstile.resets).toBe(1);
  });

  it('gives captcha_too_long when the widget never solves, and sends nothing', () => {
    const result = record(service.bearer(ORIGIN));
    turnstile.solve(null);
    http.expectNone(`${ORIGIN}/session`);
    expect(result).toEqual([{ ok: false, error: clientError(CAPTCHA_TOO_LONG) }]);
  });

  describe('the cache', () => {
    it('reuses the token without a new answer or request', () => {
      login('t1', 60);
      const result = record(service.bearer(ORIGIN));
      expect(result).toEqual([bearerOf('t1')]);
      expect(turnstile.answers).toHaveLength(1);
    });

    it('keeps the token until 3 s before it expires, as cobalt (exp - 2 > now)', () => {
      login('t1', 60);
      vi.setSystemTime(NOW_MS + 57_000);
      expect(record(service.bearer(ORIGIN))).toEqual([bearerOf('t1')]);

      vi.setSystemTime(NOW_MS + 58_000);
      record(service.bearer(ORIGIN));
      expect(turnstile.answers).toHaveLength(2);
      turnstile.solve('answer-2');
      expectSession().flush({ token: 't2', exp: 60 });
    });

    it('asks again for another origin, and keeps no token for the first', () => {
      login('t1', 60, ORIGIN);
      const result = login('t2', 60, OTHER);
      expect(result).toEqual([bearerOf('t2')]);

      record(service.bearer(ORIGIN));
      expect(turnstile.answers).toHaveLength(3);
      turnstile.solve('answer-3');
      expectSession(ORIGIN).flush({ token: 't3', exp: 60 });
    });

    it('asks again after reset()', () => {
      login('t1');
      service.reset();
      record(service.bearer(ORIGIN));
      expect(turnstile.answers).toHaveLength(2);
      turnstile.solve('answer-2');
      expectSession().flush({ token: 't2', exp: 60 });
    });

    it('caches nothing after an error', () => {
      const first = record(service.bearer(ORIGIN));
      turnstile.solve('answer-1');
      expectSession().flush(
        { status: 'error', error: { code: 'error.api.auth.turnstile.invalid' } },
        { status: 400, statusText: 'Bad Request' },
      );
      expect(first).toEqual([
        {
          ok: false,
          error: { status: 'error', error: { code: 'error.api.auth.turnstile.invalid' } },
        },
      ]);
      record(service.bearer(ORIGIN));
      expect(turnstile.answers).toHaveLength(2);
      turnstile.solve(null);
    });
  });

  describe('failures', () => {
    it.each([
      { code: 'error.api.auth.turnstile.invalid', context: undefined },
      { code: 'error.api.auth.turnstile.missing', context: undefined },
      { code: 'error.api.rate_exceeded', context: { limit: 60 } },
    ])('passes $code through and resets the widget', ({ code, context }) => {
      const body = { status: 'error', error: context ? { code, context } : { code } };
      const result = record(service.bearer(ORIGIN));
      turnstile.solve('answer-1');
      expectSession().flush(body, { status: 400, statusText: 'Bad Request' });
      expect(result).toEqual([{ ok: false, error: body }]);
      expect(turnstile.resets).toBe(1);
    });

    it('sends no header at all when the instance has no sessions (auth.not_configured)', () => {
      const result = record(service.bearer(ORIGIN));
      turnstile.solve('answer-1');
      expectSession().flush(
        { status: 'error', error: { code: 'error.api.auth.not_configured' } },
        { status: 400, statusText: 'Bad Request' },
      );
      expect(result).toEqual([{ ok: true, headers: {} }]);
    });

    it('gives unreachable on a network failure', () => {
      const result = record(service.bearer(ORIGIN));
      turnstile.solve('answer-1');
      expectSession().error(new ProgressEvent('error'));
      expect(result).toEqual([{ ok: false, error: clientError('error.api.unreachable') }]);
      expect(turnstile.resets).toBe(1);
    });

    it('gives timed_out after 10 s and cancels the request', () => {
      const result = record(service.bearer(ORIGIN));
      turnstile.solve('answer-1');
      const req = expectSession();
      vi.advanceTimersByTime(SESSION_TIMEOUT_MS - 1);
      expect(result).toEqual([]);
      vi.advanceTimersByTime(1);
      expect(result).toEqual([{ ok: false, error: clientError('error.api.timed_out') }]);
      expect(req.cancelled).toBe(true);
      expect(turnstile.resets).toBe(1);
    });

    it.each([{}, { token: 't1' }, 'a.b.c'])('gives unknown_response for a 200 with %j', (body) => {
      const result = record(service.bearer(ORIGIN));
      turnstile.solve('answer-1');
      expectSession().flush(body);
      expect(result).toEqual([{ ok: false, error: clientError('error.api.unknown_response') }]);
    });
  });
});
