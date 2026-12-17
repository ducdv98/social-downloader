import { DOCUMENT } from '@angular/common';
import { Injectable, InjectionToken, inject, signal } from '@angular/core';
import {
  DEFAULT_SETTINGS,
  STORAGE_KEY,
  type Settings,
  parseSettings,
  serializeSettings,
} from './settings';

// Reading `localStorage` itself can throw (storage blocked); then settings
// last only for this page load.
export const SETTINGS_STORAGE = new InjectionToken<Storage | null>('SETTINGS_STORAGE', {
  providedIn: 'root',
  factory: () => {
    try {
      return inject(DOCUMENT).defaultView?.localStorage ?? null;
    } catch {
      return null;
    }
  },
});

@Injectable({ providedIn: 'root' })
export class SettingsService {
  private readonly storage = inject(SETTINGS_STORAGE);
  private readonly state = signal<Settings>(parseSettings(this.read()));
  readonly settings = this.state.asReadonly();

  // Callers pass values they have already checked (SettingsPage does).
  update(change: Partial<Settings>): void {
    const next = { ...this.state(), ...change };
    this.state.set(next);
    this.write(next);
  }

  reset(): void {
    this.state.set(DEFAULT_SETTINGS);
    try {
      this.storage?.removeItem(STORAGE_KEY);
    } catch {
      // Nothing to undo: the signal already holds the defaults.
    }
  }

  private read(): string | null {
    try {
      return this.storage?.getItem(STORAGE_KEY) ?? null;
    } catch {
      return null;
    }
  }

  private write(settings: Settings): void {
    try {
      this.storage?.setItem(STORAGE_KEY, serializeSettings(settings));
    } catch {
      // QuotaExceededError or blocked storage: keep the in-memory value.
    }
  }
}
