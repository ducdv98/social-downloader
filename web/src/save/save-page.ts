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
import { concat, map, of, switchMap, timer } from 'rxjs';
import { ApiService } from '../api/api.service';
import type { DownloadMode } from '../api/contract';
import { MAX_LINK_LENGTH, isValidLink, linkFromHash, linkFromPaste } from './link';
import {
  BUTTON_LABEL,
  BUTTON_TEXT,
  DOWNLOAD_MODES,
  type DownloadState,
  RESET_DELAY_MS,
  finalState,
  isDownloadMode,
} from './save-state';

@Component({
  selector: 'app-save-page',
  imports: [
    Input,
    InputGroup,
    InputClear,
    Button,
    SegmentedControl,
    SegmentedControlItem,
    SegmentedControlIndicator,
  ],
  templateUrl: './save-page.html',
  styleUrl: './save-page.css',
})
export class SavePage implements OnInit {
  private readonly api = inject(ApiService);
  private readonly document = inject(DOCUMENT);
  private readonly location = inject(Location);
  private readonly destroyRef = inject(DestroyRef);

  protected readonly maxLength = MAX_LINK_LENGTH;
  protected readonly modes = DOWNLOAD_MODES;
  protected readonly link = signal('');
  protected readonly mode = signal<DownloadMode>('auto');
  protected readonly state = signal<DownloadState>('idle');
  protected readonly busy = computed(() => this.state() !== 'idle');
  protected readonly downloadable = computed(() => isValidLink(this.link()));
  protected readonly buttonText = computed(() => BUTTON_TEXT[this.state()]);
  protected readonly buttonLabel = computed(() => BUTTON_LABEL[this.state()]);

  ngOnInit(): void {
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
    this.api
      .request({ url: this.link(), downloadMode: this.mode() })
      .pipe(
        map(finalState),
        switchMap((s) => concat(of(s), timer(RESET_DELAY_MS).pipe(map(() => 'idle' as const)))),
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
      this.mode.set(value);
    }
  }
}
