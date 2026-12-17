import { Component, computed, inject, linkedSignal } from '@angular/core';
import { Button } from '@ui-sdk/angular/button';
import { Input } from '@ui-sdk/angular/input';
import {
  PasswordInput,
  PasswordInputControl,
  PasswordInputToggle,
} from '@ui-sdk/angular/password-input';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@ui-sdk/angular/select';
import { Switch, SwitchThumb } from '@ui-sdk/angular/switch';
import {
  AUDIO_BITRATES,
  AUDIO_FORMATS,
  type ToggleKey,
  VIDEO_QUALITIES,
  isApiKey,
  isAudioBitrate,
  isAudioFormat,
  isVideoQuality,
  normalizeInstanceUrl,
} from './settings';
import { SettingsService } from './settings.service';

@Component({
  selector: 'app-settings-page',
  imports: [
    Select,
    SelectTrigger,
    SelectValue,
    SelectContent,
    SelectItem,
    Switch,
    SwitchThumb,
    Input,
    PasswordInput,
    PasswordInputControl,
    PasswordInputToggle,
    Button,
  ],
  templateUrl: './settings-page.html',
  styleUrl: './settings-page.css',
})
export class SettingsPage {
  private readonly service = inject(SettingsService);
  protected readonly settings = this.service.settings;
  // Copies: UI SDK's `items` input takes a mutable array.
  protected readonly qualities = [...VIDEO_QUALITIES];
  protected readonly formats = [...AUDIO_FORMATS];
  protected readonly bitrates = [...AUDIO_BITRATES];
  protected readonly instanceDraft = linkedSignal(() => this.settings().instanceUrl);
  protected readonly apiKeyDraft = linkedSignal(() => this.settings().apiKey);
  protected readonly instanceValid = computed(
    () => normalizeInstanceUrl(this.instanceDraft()) !== null,
  );
  protected readonly apiKeyValid = computed(() => isApiKey(this.apiKeyDraft().trim()));

  protected setVideoQuality(value: unknown): void {
    if (isVideoQuality(value)) {
      this.service.update({ videoQuality: value });
    }
  }

  protected setAudioFormat(value: unknown): void {
    if (isAudioFormat(value)) {
      this.service.update({ audioFormat: value });
    }
  }

  protected setAudioBitrate(value: unknown): void {
    if (isAudioBitrate(value)) {
      this.service.update({ audioBitrate: value });
    }
  }

  protected setToggle(key: ToggleKey, value: boolean): void {
    this.service.update({ [key]: value });
  }

  // A key belongs to one instance: a new instance clears it (ADR 0034).
  protected saveInstance(): void {
    const origin = normalizeInstanceUrl(this.instanceDraft());
    if (origin === null || origin === this.settings().instanceUrl) {
      return;
    }
    this.service.update({ instanceUrl: origin, apiKey: '' });
  }

  protected saveApiKey(): void {
    if (this.apiKeyValid()) {
      this.service.update({ apiKey: this.apiKeyDraft().trim() });
    }
  }

  protected reset(): void {
    this.service.reset();
  }
}
