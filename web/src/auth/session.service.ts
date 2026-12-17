import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { type Observable, catchError, finalize, map, of, switchMap, timeout } from 'rxjs';
import { clientError, toApiResponse } from '../api/responses';
import type { ErrorResponse, SessionResponse } from '../api/contract';
import { UNKNOWN_RESPONSE } from '../save/errors';
import { TurnstileService } from './turnstile.service';

// cobalt web/src/lib/api/session.ts and api.ts:31-65.
export const SESSION_TIMEOUT_MS = 10_000;
export const CAPTCHA_TOO_LONG = 'error.captcha_too_long';
export const AUTH_NOT_CONFIGURED = 'error.api.auth.not_configured';

export type AuthResult =
  | { readonly ok: true; readonly headers: Readonly<Record<string, string>> }
  | { readonly ok: false; readonly error: ErrorResponse };

export function isSessionResponse(body: unknown): body is SessionResponse {
  if (typeof body !== 'object' || body === null) {
    return false;
  }
  const { token, exp } = body as Record<string, unknown>;
  return typeof token === 'string' && token !== '' && typeof exp === 'number';
}

interface SessionCache {
  readonly origin: string;
  readonly token: string;
  readonly expiresAt: number; // unix seconds
}

function nowSeconds(): number {
  return Math.floor(Date.now() / 1000);
}

function bearer(token: string): AuthResult {
  return { ok: true, headers: { Authorization: `Bearer ${token}` } };
}

@Injectable({ providedIn: 'root' })
export class SessionService {
  private readonly http = inject(HttpClient);
  private readonly turnstile = inject(TurnstileService);
  // Keyed by origin: a token from one instance must never reach another.
  private cache: SessionCache | null = null;

  bearer(origin: string): Observable<AuthResult> {
    const cache = this.cache;
    // cobalt session.ts:46: `cache.exp - 2 > currentTime()`.
    if (cache !== null && cache.origin === origin && cache.expiresAt - 2 > nowSeconds()) {
      return of(bearer(cache.token));
    }
    return this.turnstile
      .answer()
      .pipe(
        switchMap((answer) =>
          answer === null
            ? of<AuthResult>({ ok: false, error: clientError(CAPTCHA_TOO_LONG) })
            : this.create(origin, answer),
        ),
      );
  }

  reset(): void {
    this.cache = null;
  }

  private create(origin: string, answer: string): Observable<AuthResult> {
    return this.http
      .post<unknown>(`${origin}/session`, null, {
        headers: { 'cf-turnstile-response': answer },
        redirect: 'manual',
      })
      .pipe(
        timeout(SESSION_TIMEOUT_MS),
        map((body): AuthResult => {
          if (!isSessionResponse(body)) {
            return { ok: false, error: clientError(UNKNOWN_RESPONSE) };
          }
          this.cache = { origin, token: body.token, expiresAt: nowSeconds() + body.exp };
          return bearer(body.token);
        }),
        catchError((error: unknown) => {
          const response = toApiResponse(error);
          // cobalt api.ts:58: an instance without sessions just gets no header.
          if (response.error.code === AUTH_NOT_CONFIGURED) {
            return of<AuthResult>({ ok: true, headers: {} });
          }
          return of<AuthResult>({ ok: false, error: response });
        }),
        // cobalt session.ts:38: the answer is used up whatever the outcome.
        finalize(() => this.turnstile.reset()),
      );
  }
}
