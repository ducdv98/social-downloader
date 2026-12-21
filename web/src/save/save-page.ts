import { DOCUMENT, Location } from '@angular/common';
import { Component, DestroyRef, OnInit, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Button } from '@ui-sdk/angular/button';
import { Input, InputClear, InputGroup } from '@ui-sdk/angular/input';
import {
  SegmentedControl,
  SegmentedControlIndicator,
  SegmentedControlItem,
} from '@ui-sdk/angular/segmented-control';
import { type Subscription, concat, map, switchMap, timer } from 'rxjs';
import type { DownloadMode } from '../api/contract';
import type { IconName } from '../icons/icons.gen';
import { Icon } from '../icons/icon';
import { ApiService } from '../api/api.service';
import { TurnstileWidget } from '../auth/turnstile-widget';
import { MAX_LINK_LENGTH, isValidLink, linkFromHash, linkFromPaste } from './link';
import { SaveDialogView } from './save-dialog';
import { DOWNLOAD_MODES, isDownloadMode, requestBody } from '../settings/settings';
import { SettingsService } from '../settings/settings.service';
import { BUTTON_LABEL, BUTTON_ICON, type DownloadState, RESET_DELAY_MS } from './save-state';
import { SavingHandler } from './saving-handler';

@Component({
  selector: 'app-save-page',
  imports: [
    Icon,
    Input,
    InputGroup,
    InputClear,
    Button,
    SegmentedControl,
    SegmentedControlItem,
    SegmentedControlIndicator,
    SaveDialogView,
    TurnstileWidget,
  ],
  providers: [SavingHandler],
  templateUrl: './save-page.html',
  styleUrl: './save-page.css',
})
export class SavePage implements OnInit {
  private readonly api = inject(ApiService);
  private readonly document = inject(DOCUMENT);
  private readonly location = inject(Location);
  private readonly destroyRef = inject(DestroyRef);
  private readonly saving = inject(SavingHandler);
  private readonly settingsService = inject(SettingsService);

  private submission?: Subscription;

  protected readonly maxLength = MAX_LINK_LENGTH;
  protected readonly modeIcons = {
    auto: 'wand',
    audio: 'music',
    mute: 'volume-off',
  } satisfies Record<DownloadMode, IconName>;
  protected readonly modes = DOWNLOAD_MODES;
  protected readonly link = signal('');
  protected readonly mode = computed(() => this.settingsService.settings().downloadMode);
  protected readonly state = signal<DownloadState>('idle');
  protected readonly busy = computed(() => this.state() !== 'idle');
  protected readonly downloadable = computed(() => isValidLink(this.link()));
  protected readonly buttonIcon = computed(() => BUTTON_ICON[this.state()]);
  protected readonly buttonLabel = computed(() => BUTTON_LABEL[this.state()]);
  protected readonly dialog = this.saving.dialog;
  // cobalt state/turnstile.ts:8-16: the widget only for an instance with a
  // sitekey, and only when no API key replaces the session.
  protected readonly sitekey = signal<string | null>(null);

  ngOnInit(): void {
    this.api
      .instanceInfo()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((info) => {
        const sitekey = info?.cobalt.turnstileSitekey;
        const keySet = this.settingsService.settings().apiKey !== '';
        this.sitekey.set(sitekey === undefined || keySet ? null : sitekey);
      });

    const hash = this.document.location.hash;
    if (hash === '') {
      return;
    }
    this.location.replaceState(this.location.path());
    const url = linkFromHash(hash);
    if (url === null) {
      return;
    }
    this.link.set(url);
    this.submit();
  }

  protected submit(): void {
    if (this.busy() || !this.downloadable()) {
      return;
    }
    this.state.set('think');
    this.submission = this.api
      .request(requestBody(this.link(), this.settingsService.settings()))
      .pipe(
        // `check` comes and goes inside save(); the reset starts once save() completes.
        switchMap((response) =>
          concat(
            this.saving.save(response),
            timer(RESET_DELAY_MS).pipe(map(() => 'idle' as const)),
          ),
        ),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe((s) => this.state.set(s));
  }

  protected async paste(): Promise<void> {
    if (this.busy()) {
      return;
    }
    let text: string;
    try {
      text = await navigator.clipboard.readText();
    } catch {
      return;
    }
    const url = linkFromPaste(text);
    if (url === null) {
      return;
    }
    this.link.set(url);
    this.submit();
  }

  protected setMode(value: string | null): void {
    if (isDownloadMode(value)) {
      this.settingsService.update({ downloadMode: value });
    }
  }

  protected closeDialog(): void {
    if (this.dialog()?.kind === 'processing') {
      this.submission?.unsubscribe();
      this.state.set('idle');
      return;
    }
    this.saving.closeDialog();
  }
}
