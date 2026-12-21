import { TestBed } from '@angular/core/testing';
import { Icon } from './icon';

it('draws a decorative SVG at the default or requested size', () => {
  const fixture = TestBed.createComponent(Icon);
  fixture.componentRef.setInput('name', 'check');
  fixture.detectChanges();
  const svg = (fixture.nativeElement as HTMLElement).querySelector('svg');
  expect(svg?.querySelector('path')?.namespaceURI).toBe('http://www.w3.org/2000/svg');
  expect(svg?.getAttribute('aria-hidden')).toBe('true');
  expect(svg?.getAttribute('focusable')).toBe('false');
  expect(svg?.getAttribute('width')).toBe('18');
  expect(svg?.getAttribute('height')).toBe('18');
  fixture.componentRef.setInput('size', 24);
  fixture.detectChanges();
  expect(svg?.getAttribute('width')).toBe('24');
  expect(svg?.getAttribute('height')).toBe('24');
});
