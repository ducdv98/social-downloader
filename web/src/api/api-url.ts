import { InjectionToken } from '@angular/core';

export function apiOrigin(raw: string): string {
  return new URL(raw).origin;
}

export const API_BASE_URL: InjectionToken<string> = new InjectionToken<string>('API_BASE_URL', {
  providedIn: 'root',
  factory: () => apiOrigin(WEB_DEFAULT_API),
});
