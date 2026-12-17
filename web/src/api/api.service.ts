import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable, catchError, finalize, map, of, shareReplay, switchMap, timeout } from 'rxjs';
import { type AuthResult, SessionService } from '../auth/session.service';
import { SettingsService } from '../settings/settings.service';
import { API_BASE_URL } from './api-url';
import type { ApiRequest, ApiResponse, InstanceInfo } from './contract';
import { UNREACHABLE, clientError, isInstanceInfo, toApiResponse } from './responses';

export {
  TIMED_OUT,
  UNREACHABLE,
  clientError,
  isErrorResponse,
  isInstanceInfo,
  toApiResponse,
} from './responses';

// cobalt server-info.ts:19 (GET /) and api.ts:99 (POST /).
export const INFO_TIMEOUT_MS = 10_000;
export const REQUEST_TIMEOUT_MS = 20_000;
// cobalt's probe (api.ts:132) has no timeout; without one a hung probe keeps the button on `check`.
export const PROBE_TIMEOUT_MS = 10_000;
// cobalt api.ts:119-127: one retry with a new session after this answer.
export const JWT_INVALID = 'error.api.auth.jwt.invalid';

interface InfoCache {
  readonly origin: string;
  readonly info: InstanceInfo;
}

interface InfoRequest {
  readonly origin: string;
  readonly info: Observable<InstanceInfo | null>;
}

@Injectable({ providedIn: 'root' })
export class ApiService {
  private readonly http = inject(HttpClient);
  private readonly defaultOrigin = inject(API_BASE_URL);
  private readonly settings = inject(SettingsService);
  private readonly session = inject(SessionService);
  private cache: InfoCache | null = null;
  // The GET / in flight, shared by every caller for the same origin.
  private pending: InfoRequest | null = null;

  instanceInfo(): Observable<InstanceInfo | null> {
    const origin = this.currentOrigin();
    if (this.cache !== null && this.cache.origin === origin) {
      return of(this.cache.info);
    }
    if (this.pending !== null && this.pending.origin === origin) {
      return this.pending.info;
    }
    const pending: InfoRequest = {
      origin,
      info: this.http.get<unknown>(`${origin}/`, { redirect: 'manual' }).pipe(
        timeout(INFO_TIMEOUT_MS),
        map((body) => {
          if (!isInstanceInfo(body)) {
            return null;
          }
          this.cache = { origin, info: body };
          return body;
        }),
        catchError(() => of(null)),
        finalize(() => {
          if (this.pending === pending) {
            this.pending = null;
          }
        }),
        // refCount: when every caller unsubscribes, the GET is cancelled.
        shareReplay({ bufferSize: 1, refCount: true }),
      ),
    };
    this.pending = pending;
    return pending.info;
  }

  request(body: ApiRequest): Observable<ApiResponse> {
    // Origin and key are read together now, so they always belong to each other.
    const origin = this.currentOrigin();
    const key = this.settings.settings().apiKey;
    return this.instanceInfo().pipe(
      switchMap((info) => {
        if (info === null) {
          return of(clientError(UNREACHABLE));
        }
        const attempt = (): Observable<ApiResponse> =>
          this.authorize(origin, key, info).pipe(
            switchMap((auth) => (auth.ok ? this.send(origin, body, auth.headers) : of(auth.error))),
          );
        return attempt().pipe(
          switchMap((response) => {
            if (response.status !== 'error' || response.error.code !== JWT_INVALID) {
              return of(response);
            }
            this.session.reset();
            return attempt();
          }),
        );
      }),
    );
  }

  // cobalt api.ts:132-138: GET <tunnel>&p=1; only 200 counts. Our GET /tunnel
  // answers 200 without streaming when the link has the right shape.
  probeTunnel(url: string): Observable<boolean> {
    let probe: URL;
    try {
      probe = new URL(url);
    } catch {
      return of(false);
    }
    probe.searchParams.set('p', '1');
    return this.http
      .get(probe.href, { observe: 'response', responseType: 'text', redirect: 'manual' })
      .pipe(
        timeout(PROBE_TIMEOUT_MS),
        map((response) => response.status === 200),
        catchError(() => of(false)),
      );
  }

  // A custom instance (settings) wins over the build-time WEB_DEFAULT_API.
  private currentOrigin(): string {
    const custom = this.settings.settings().instanceUrl;
    return custom === '' ? this.defaultOrigin : custom;
  }

  // cobalt api.ts:31-65: the key first, then a session when the instance
  // advertises Turnstile, otherwise nothing.
  private authorize(origin: string, key: string, info: InstanceInfo): Observable<AuthResult> {
    if (key !== '') {
      return of({ ok: true, headers: { Authorization: `Api-Key ${key}` } });
    }
    if (info.cobalt.turnstileSitekey === undefined) {
      return of({ ok: true, headers: {} });
    }
    return this.session.bearer(origin);
  }

  private send(
    origin: string,
    body: ApiRequest,
    headers: Readonly<Record<string, string>>,
  ): Observable<ApiResponse> {
    return this.http
      .post<ApiResponse>(`${origin}/`, body, {
        headers: {
          Accept: 'application/json',
          'Content-Type': 'application/json',
          ...headers,
        },
        redirect: 'manual',
      })
      .pipe(
        timeout(REQUEST_TIMEOUT_MS),
        catchError((error: unknown) => of(toApiResponse(error))),
      );
  }
}
