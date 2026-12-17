import {
  Component,
  DestroyRef,
  ElementRef,
  afterNextRender,
  inject,
  input,
  viewChild,
} from '@angular/core';
import { TurnstileService } from './turnstile.service';

@Component({
  selector: 'app-turnstile',
  template: '<div #host class="turnstile"></div>',
})
export class TurnstileWidget {
  readonly sitekey = input.required<string>();
  private readonly turnstile = inject(TurnstileService);
  private readonly host = viewChild.required<ElementRef<HTMLElement>>('host');

  constructor() {
    afterNextRender(() => {
      void this.turnstile.mount(this.host().nativeElement, this.sitekey());
    });
    inject(DestroyRef).onDestroy(() => this.turnstile.unmount());
  }
}
