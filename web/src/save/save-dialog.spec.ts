import { Component, signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { SaveDialogView } from './save-dialog';
import type { SaveDialog } from './saving-handler';

// Step 10.5: the dialogs of the saving handler (cobalt PickerDialog.svelte,
// PickerItem.svelte, SavingDialog.svelte and the small error dialog).

@Component({
  imports: [SaveDialogView],
  template: `<app-save-dialog [dialog]="dialog()" (closed)="onClosed()" />`,
})
class Host {
  readonly dialog = signal<SaveDialog | null>(null);
  closed = 0;

  onClosed(): void {
    this.closed += 1;
    this.dialog.set(null);
  }
}

let fixture: ComponentFixture<Host>;
let host: Host;

async function show(dialog: SaveDialog | null): Promise<void> {
  host.dialog.set(dialog);
  fixture.detectChanges();
  await fixture.whenStable();
  fixture.detectChanges();
}

function content(): HTMLElement | null {
  return document.querySelector<HTMLElement>('[data-slot="dialog-content"]');
}

function openContent(): HTMLElement {
  const element = content();
  if (element === null || !element.hasAttribute('data-open')) {
    throw new Error('the dialog is not open');
  }
  return element;
}

function text(selector: string): string | undefined {
  return openContent().querySelector(selector)?.textContent?.replace(/\s+/g, ' ').trim();
}

function links(): HTMLAnchorElement[] {
  return [...openContent().querySelectorAll<HTMLAnchorElement>('a')];
}

function closeButton(): HTMLButtonElement {
  const button = openContent().querySelector<HTMLButtonElement>('[data-slot="dialog-close"]');
  if (button === null) {
    throw new Error('no close button');
  }
  return button;
}

beforeEach(() => {
  fixture = TestBed.createComponent(Host);
  host = fixture.componentInstance;
  fixture.detectChanges();
});

afterEach(() => {
  fixture.destroy();
});

describe('SaveDialogView', () => {
  it('shows nothing without a dialog', () => {
    expect(content()?.hasAttribute('data-open') ?? false).toBe(false);
  });

  describe('error', () => {
    beforeEach(() => show({ kind: 'error', message: 'something broke' }));

    it('shows the title and the message', () => {
      expect(
        openContent()
          .querySelector('[data-slot="dialog-title"] app-icon')
          ?.getAttribute('data-icon'),
      ).toBe('alert-triangle');
      expect(text('[data-slot="dialog-title"]')).toBe("couldn't save");
      expect(text('[data-slot="dialog-description"]')).toBe('something broke');
    });

    it('has a "got it" button that closes it', async () => {
      expect(closeButton().textContent?.trim()).toBe('got it');
      closeButton().click();
      await fixture.whenStable();
      fixture.detectChanges();
      expect(host.closed).toBe(1);
      expect(host.dialog()).toBeNull();
    });

    it('closes on Escape', async () => {
      openContent().dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      await fixture.whenStable();
      fixture.detectChanges();
      expect(host.closed).toBe(1);
    });

    it('has no links', () => {
      expect(links()).toEqual([]);
    });
  });

  describe('picker', () => {
    const PHOTO = { type: 'photo' as const, url: 'https://cdn.example.com/1.jpg' };
    const VIDEO = {
      type: 'video' as const,
      url: 'https://cdn.example.com/2.mp4',
      thumb: 'https://cdn.example.com/2.jpg',
    };
    const GIF = { type: 'gif' as const, url: 'https://cdn.example.com/3.mp4' };

    it('shows the title and one link per item, in order', async () => {
      await show({ kind: 'picker', items: [PHOTO, VIDEO, GIF], audio: null });
      expect(text('[data-slot="dialog-title"]')).toBe('select what to save');
      const items = [...openContent().querySelectorAll<HTMLAnchorElement>('a.item')];
      expect(items.map((a) => a.href)).toEqual([PHOTO.url, VIDEO.url, GIF.url]);
      expect(items.map((a) => a.getAttribute('aria-label'))).toEqual([
        'photo 1',
        'video 2',
        'gif 3',
      ]);
    });

    it('opens every link in a new tab without opener or referrer', async () => {
      await show({ kind: 'picker', items: [PHOTO], audio: 'https://api.example.com/a' });
      for (const a of links()) {
        expect(a.target).toBe('_blank');
        expect(a.rel).toBe('noopener noreferrer');
      }
    });

    it('shows a photo as its own image, a video by its thumb, a gif without one', async () => {
      await show({ kind: 'picker', items: [PHOTO, VIDEO, GIF], audio: null });
      const items = [...openContent().querySelectorAll('a.item')];
      expect(items.map((a) => a.querySelector('img')?.getAttribute('src') ?? null)).toEqual([
        PHOTO.url,
        VIDEO.thumb,
        null,
      ]);
    });

    it('shows the audio link only when there is audio', async () => {
      await show({ kind: 'picker', items: [PHOTO], audio: null });
      expect(openContent().querySelector('a.audio')).toBeNull();

      await show({ kind: 'picker', items: [PHOTO], audio: 'https://api.example.com/a' });
      expect(openContent().querySelector<HTMLAnchorElement>('a.audio')?.href).toBe(
        'https://api.example.com/a',
      );
    });

    it('has a "done" button that closes it', async () => {
      await show({ kind: 'picker', items: [PHOTO], audio: null });
      expect(closeButton().textContent?.trim()).toBe('done');
      closeButton().click();
      await fixture.whenStable();
      expect(host.closed).toBe(1);
    });
  });

  it.each<SaveDialog>([
    { kind: 'error', message: 'failed' },
    { kind: 'picker', items: [], audio: null },
    { kind: 'saving', url: 'https://cdn.example.com/a.mp4' },
  ])('has no cancel button in the $kind dialog', async (dialog) => {
    await show(dialog);
    const labels = [...openContent().querySelectorAll('button')].map((button) =>
      button.textContent?.trim(),
    );
    expect(labels).not.toContain('cancel');
  });

  describe('processing', () => {
    it.each([
      ['download', 'downloading', null],
      ['convert', 'converting', 0],
      ['save', 'saving', 100],
    ] as const)('shows the %s stage and its progress', async (stage, label, percent) => {
      await show({ kind: 'processing', stage, percent });
      expect(text('[data-slot="dialog-title"]')).toBe(label);
      const progress = openContent().querySelector('progress');
      expect(progress?.getAttribute('aria-label')).toBe(label);
      expect(progress?.getAttribute('value')).toBe(percent === null ? null : String(percent));
      if (percent !== null) {
        expect(progress?.max).toBe(100);
        expect(openContent().textContent).toContain(`${percent}%`);
      }
      expect(closeButton().querySelector('app-icon')?.getAttribute('data-icon')).toBe('x');
      expect(closeButton().textContent?.trim()).toBe('cancel');
      closeButton().click();
      await fixture.whenStable();
      expect(host.closed).toBe(1);
    });
  });

  describe('saving', () => {
    const URL_ = 'https://cdn.example.com/a.mp4';

    beforeEach(() => show({ kind: 'saving', url: URL_ }));

    it('shows the title and an "open" link to the file', () => {
      expect(text('[data-slot="dialog-title"]')).toBe('choose how to save');
      const open = openContent().querySelector<HTMLAnchorElement>('a.open');
      expect(open?.href).toBe(URL_);
      expect(open?.target).toBe('_blank');
      expect(open?.rel).toBe('noopener noreferrer');
      expect(open?.textContent?.trim()).toBe('open');
    });

    it('has a "close" button that closes it', async () => {
      closeButton().click();
      await fixture.whenStable();
      expect(host.closed).toBe(1);
    });
  });

  it('switches from one dialog to the next', async () => {
    await show({ kind: 'error', message: 'first' });
    await show({ kind: 'saving', url: 'https://cdn.example.com/a.mp4' });
    expect(text('[data-slot="dialog-title"]')).toBe('choose how to save');
  });

  it('emits closed again for the next dialog after one was closed', async () => {
    await show({ kind: 'error', message: 'first' });
    closeButton().click();
    await fixture.whenStable();
    await show({ kind: 'error', message: 'second' });
    closeButton().click();
    await fixture.whenStable();
    expect(host.closed).toBe(2);
  });

  it('does not emit closed when the parent closes it', async () => {
    await show({ kind: 'error', message: 'x' });
    await show(null);
    expect(host.closed).toBe(0);
  });
});
