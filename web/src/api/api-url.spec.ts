import { TestBed } from '@angular/core/testing';
import { API_BASE_URL, apiOrigin } from './api-url';

describe('apiOrigin', () => {
  it.each([
    { raw: 'http://localhost:9000', expected: 'http://localhost:9000' },
    { raw: 'http://localhost:9000/', expected: 'http://localhost:9000' },
    { raw: 'https://api.example.com/some/path?q=1#x', expected: 'https://api.example.com' },
    { raw: 'https://API.Example.com:443/', expected: 'https://api.example.com' },
  ])('keeps only the origin of $raw', ({ raw, expected }) => {
    expect(apiOrigin(raw)).toBe(expected);
  });

  it('throws a TypeError for a value that is not a URL', () => {
    expect(() => apiOrigin('not a url')).toThrow(TypeError);
  });
});

describe('API_BASE_URL', () => {
  it('defaults to the origin of the build-time WEB_DEFAULT_API', () => {
    expect(TestBed.inject(API_BASE_URL)).toBe('http://localhost:9000');
  });
});
