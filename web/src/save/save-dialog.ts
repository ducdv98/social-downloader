import { Component, computed, input, linkedSignal, output } from '@angular/core';
import {
  Dialog,
  DialogBackdrop,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@ui-sdk/angular/dialog';
import { Icon } from '../icons/icon';
import type { SaveDialog } from './saving-handler';

@Component({
  selector: 'app-save-dialog',
  imports: [
    Icon,
    Dialog,
    DialogBackdrop,
    DialogContent,
    DialogTitle,
    DialogDescription,
    DialogClose,
  ],
  templateUrl: './save-dialog.html',
  styleUrl: './save-dialog.css',
})
export class SaveDialogView {
  readonly dialog = input.required<SaveDialog | null>();
  readonly closed = output<void>();
  protected readonly stageLabels = {
    download: 'downloading',
    convert: 'converting',
    save: 'saving',
  };
  protected readonly open = computed(() => this.dialog() !== null);
  // Keeps the last dialog's content while it animates out after `dialog` turns null.
  protected readonly shown = linkedSignal<SaveDialog | null, SaveDialog | null>({
    source: this.dialog,
    computation: (dialog, previous) => dialog ?? previous?.value ?? null,
  });

  private closedFor: SaveDialog | null = null;

  // Emits once per dialog the user closes. UI SDK can report the same close
  // twice (Escape, then the controlled `open` turning false), and a close from
  // the parent (dialog set to null) is not the user's.
  protected onOpenChange(open: boolean): void {
    const dialog = this.dialog();
    if (!open && dialog !== null && dialog !== this.closedFor) {
      this.closedFor = dialog;
      this.closed.emit();
    }
  }
}
