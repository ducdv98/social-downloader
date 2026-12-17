import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { TurnstileWidget } from './turnstile-widget';
import { TurnstileService } from './turnstile.service';

// Step 10.8: the widget's host element (cobalt components/misc/Turnstile.svelte).

@Component({
  imports: [TurnstileWidget],
  template: `@if (shown()) {
    <app-turnstile [sitekey]="'site-1'" />
  }`,
})
class Host {
  readonly shown = signal(true);
}

let mounts: { element: HTMLElement; sitekey: string }[];
let unmounts: number;

beforeEach(() => {
  mounts = [];
  unmounts = 0;
  TestBed.configureTestingModule({
    providers: [
      {
        provide: TurnstileService,
        useValue: {
          mount: async (element: HTMLElement, sitekey: string) => {
            mounts.push({ element, sitekey });
          },
          unmount: () => {
            unmounts += 1;
          },
        },
      },
    ],
  });
});

describe('TurnstileWidget', () => {
  it('mounts Turnstile into its own div after the first render', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.detectChanges();
    await fixture.whenStable();
    const host = (fixture.nativeElement as HTMLElement).querySelector(
      'app-turnstile div.turnstile',
    );
    expect(mounts).toHaveLength(1);
    expect(mounts[0].element).toBe(host);
    expect(mounts[0].sitekey).toBe('site-1');
  });

  it('unmounts when it leaves the page', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.componentInstance.shown.set(false);
    fixture.detectChanges();
    expect(unmounts).toBe(1);
  });
});
