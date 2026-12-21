import { Component, input } from '@angular/core';
import { ICONS, type IconName } from './icons.gen';

@Component({
  selector: 'app-icon',
  host: { '[attr.data-icon]': 'name()' },
  styles: `
    :host {
      display: inline-flex;
      flex: none;
    }
  `,
  template: `
    <svg
      [attr.width]="size()"
      [attr.height]="size()"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      stroke-width="2"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      @for (node of icons[name()]; track $index) {
        @switch (node.tag) {
          @case ('path') {
            <svg:path [attr.d]="node.attrs.d" />
          }
        }
      }
    </svg>
  `,
})
export class Icon {
  readonly name = input.required<IconName>();
  readonly size = input(18);
  protected readonly icons = ICONS;
}
