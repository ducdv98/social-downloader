import { HttpErrorResponse } from '@angular/common/http';
import { TimeoutError } from 'rxjs';
import type { ErrorResponse, InstanceInfo } from './contract';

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

export function toApiResponse(error: unknown): ErrorResponse {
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
