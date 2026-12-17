import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable, TimeoutError, catchError, map, of, switchMap, timeout } from 'rxjs';
import { SettingsService } from '../settings/settings.service';
import { API_BASE_URL } from './api-url';
import type { ApiRequest, ApiResponse, ErrorResponse, InstanceInfo } from './contract';

// cobalt server-info.ts:19 (GET /) and api.ts:99 (POST /).
export const INFO_TIMEOUT_MS = 10_000;
export const REQUEST_TIMEOUT_MS = 20_000;
// cobalt's probe (api.ts:132) has no timeout; without one a hung probe keeps the button on `check`.
export const PROBE_TIMEOUT_MS = 10_000;

// Codes the client makes up itself; the server never sends them.
export const UNREACHABLE = 'error.api.unreachable';
export const TIMED_OUT = 'error.api.timed_out';

export function clientError(code: string): ErrorResponse {
  return { status: 'error', error: { code } };
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

export function isErrorResponse(body: unknown): body is ErrorResponse {
  if (!isObject(body) || body['status'] !== 'error') {
    return false;
  }
  const error = body['error'];
  return isObject(error) && typeof error['code'] === 'string';
}

// cobalt server-info.ts:53-57: a `cobalt` key and no `status` key.
export function isInstanceInfo(body: unknown): body is InstanceInfo {
  return isObject(body) && 'cobalt' in body && !('status' in body);
}

export function toApiResponse(error: unknown): ApiResponse {
  if (error instanceof TimeoutError) {
    return clientError(TIMED_OUT);
  }
  // HttpClient errors on 4xx/5xx; our API's error answers are in the body.
  if (error instanceof HttpErrorResponse && isErrorResponse(error.error)) {
    return error.error;
  }
  // Status 0 (network, CORS, opaque redirect), a non-JSON body or invalid JSON.
  return clientError(UNREACHABLE);
}

interface InfoCache {
  readonly origin: string;
  readonly info: InstanceInfo;
}

@Injectable({ providedIn: 'root' })
export class ApiService {
  private readonly http = inject(HttpClient);
  private readonly defaultOrigin = inject(API_BASE_URL);
  private readonly settings = inject(SettingsService);
  private cache: InfoCache | null = null;

  instanceInfo(): Observable<InstanceInfo | null> {
    const origin = this.currentOrigin();
    if (this.cache !== null && this.cache.origin === origin) {
      return of(this.cache.info);
    }
    return this.http.get<unknown>(`${origin}/`, { redirect: 'manual' }).pipe(
      timeout(INFO_TIMEOUT_MS),
      map((body) => {
        if (!isInstanceInfo(body)) {
          return null;
        }
        this.cache = { origin, info: body };
        return body;
      }),
      catchError(() => of(null)),
    );
  }

  request(body: ApiRequest): Observable<ApiResponse> {
    // Origin and key are read together now, so they always belong to each other.
    const origin = this.currentOrigin();
    const authorization = this.authorization();
    return this.instanceInfo().pipe(
      switchMap((info) => {
        if (info === null) {
          return of(clientError(UNREACHABLE));
        }
        return this.http
          .post<ApiResponse>(`${origin}/`, body, {
            headers: {
              Accept: 'application/json',
              'Content-Type': 'application/json',
              ...authorization,
            },
            redirect: 'manual',
          })
          .pipe(
            timeout(REQUEST_TIMEOUT_MS),
            catchError((error: unknown) => of(toApiResponse(error))),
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

  // cobalt api.ts:31-35. Only POST / carries it; GET / and the probe don't.
  private authorization(): Record<string, string> {
    const key = this.settings.settings().apiKey;
    return key === '' ? {} : { Authorization: `Api-Key ${key}` };
  }
}
