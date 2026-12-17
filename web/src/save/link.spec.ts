import { MAX_LINK_LENGTH, isValidLink, linkFromHash, linkFromPaste } from './link';

// A valid https link of exactly `length` characters.
function linkOfLength(length: number): string {
  const prefix = 'https://example.com/';
  return prefix + 'a'.repeat(length - prefix.length);
}

describe('MAX_LINK_LENGTH', () => {
  it("is cobalt's maxlength", () => {
    expect(MAX_LINK_LENGTH).toBe(512);
  });
});

describe('isValidLink', () => {
  it.each([
    'https://x.com/user/status/123',
    'http://example.com',
    'HTTPS://Example.com/Path',
    'https:example.com',
    'http://localhost:9000/',
  ])('accepts %s', (text) => {
    expect(isValidLink(text)).toBe(true);
  });

  it.each([
    '',
    'example.com',
    'not a url',
    'ftp://example.com/file',
    'javascript:alert(1)',
    'data:text/plain,hi',
    'file:///etc/passwd',
    'https://',
  ])('rejects %j', (text) => {
    expect(isValidLink(text)).toBe(false);
  });

  it('accepts a link of exactly MAX_LINK_LENGTH characters', () => {
    expect(isValidLink(linkOfLength(MAX_LINK_LENGTH))).toBe(true);
  });

  it('rejects a link one character over MAX_LINK_LENGTH', () => {
    expect(isValidLink(linkOfLength(MAX_LINK_LENGTH + 1))).toBe(false);
  });
});

describe('linkFromPaste', () => {
  it.each([
    { text: 'https://x.com/user/status/123', expected: 'https://x.com/user/status/123' },
    { text: '  https://x.com/a  \n', expected: 'https://x.com/a' },
    { text: 'look at this https://x.com/a it is great', expected: 'https://x.com/a' },
    { text: 'first http://a.com/1 then https://b.com/2', expected: 'http://a.com/1' },
    { text: 'line one\nhttps://x.com/a\nline three', expected: 'https://x.com/a' },
    {
      text: '7.43 复制打开抖音 https://v.douyin.com/abc/，看看作品',
      expected: 'https://v.douyin.com/abc/',
    },
    { text: 'https://x.com/a，https://x.com/b', expected: 'https://x.com/a' },
  ])('finds $expected in $text', ({ text, expected }) => {
    expect(linkFromPaste(text)).toBe(expected);
  });

  it.each([
    '',
    'no link here',
    'example.com/video',
    'ftp://example.com/file',
    // cobalt's regex is case-sensitive.
    'HTTPS://X.COM/A',
    // The match is "https://，x", cut to "https://", which is not a valid URL.
    'https://，x.com',
  ])('gives null for %j', (text) => {
    expect(linkFromPaste(text)).toBeNull();
  });

  it('gives null when the pasted link is over MAX_LINK_LENGTH', () => {
    expect(linkFromPaste(`see ${linkOfLength(MAX_LINK_LENGTH + 1)} now`)).toBeNull();
  });
});

describe('linkFromHash', () => {
  it.each([
    {
      hash: '#https%3A%2F%2Fx.com%2Fuser%2Fstatus%2F123',
      expected: 'https://x.com/user/status/123',
    },
    { hash: '#https://x.com/a', expected: 'https://x.com/a' },
    { hash: 'https://x.com/a', expected: 'https://x.com/a' },
    { hash: '#https://x.com/a#b', expected: 'https://x.com/a#b' },
    { hash: '#https%3A%2F%2Fx.com%2Fa%3Fq%3D1%26r%3D2', expected: 'https://x.com/a?q=1&r=2' },
  ])('decodes $hash to $expected', ({ hash, expected }) => {
    expect(linkFromHash(hash)).toBe(expected);
  });

  it.each([
    '',
    '#',
    '#not a link',
    '#ftp%3A%2F%2Fexample.com',
    '#javascript%3Aalert(1)',
    // Only one leading # is removed.
    '##https://x.com/a',
    // A broken escape makes decodeURIComponent throw a URIError.
    '#https://x.com/%E0%A4%A',
    '#https://x.com/100%',
  ])('gives null for %j', (hash) => {
    expect(linkFromHash(hash)).toBeNull();
  });

  it('gives null when the decoded link is over MAX_LINK_LENGTH', () => {
    const link = linkOfLength(MAX_LINK_LENGTH + 1);
    expect(linkFromHash(`#${encodeURIComponent(link)}`)).toBeNull();
  });
});
