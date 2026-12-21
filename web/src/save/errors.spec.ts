import { TIMED_OUT, UNREACHABLE } from '../api/api.service';
import { CAPTCHA_TOO_LONG } from '../auth/session.service';
import { ERROR_MESSAGES, GENERIC, TUNNEL_PROBE, UNKNOWN_RESPONSE, errorMessage } from './errors';

import { LOCAL_ERROR_CODES } from './local/error-codes';

it.each(LOCAL_ERROR_CODES)('explains local processing failure %s', (code) => {
  expect(ERROR_MESSAGES.has(code)).toBe(true);
  const text = errorMessage({ code });
  expect(text).toBeTruthy();
  expect(text).not.toContain(GENERIC_TEXT);
});

// Step 10.6: error code to English text (cobalt web/i18n/en/error/api.json and
// error.json). That every code the server sends has a text is checked by
// tests/test_web_error_messages.py, which reads the server's enums.

const GENERIC_TEXT =
  "something went wrong and i couldn't get anything for you, try again in a few seconds. if the issue sticks, please report it!";

describe('client codes', () => {
  it("uses cobalt's codes where cobalt has one", () => {
    expect(UNKNOWN_RESPONSE).toBe('error.api.unknown_response');
    expect(TUNNEL_PROBE).toBe('error.tunnel.probe');
    expect(GENERIC).toBe('error.api.generic');
  });

  it.each([UNREACHABLE, TIMED_OUT, UNKNOWN_RESPONSE, TUNNEL_PROBE, CAPTCHA_TOO_LONG])(
    'has a text for %s',
    (code) => {
      expect(ERROR_MESSAGES.has(code)).toBe(true);
    },
  );
});

describe('ERROR_MESSAGES', () => {
  it('keys every text by a full code', () => {
    for (const code of ERROR_MESSAGES.keys()) {
      expect(code).toMatch(/^(error\.((api|tunnel)\.)?|queue\.)[a-z_.]+$/);
    }
  });

  it('explains why paid content cannot be saved', () => {
    expect(errorMessage({ code: 'error.api.content.paid' })).toBe(
      "this content requires purchase. cobalt can't download paid content. try a different link!",
    );
  });

  it('uses only placeholders the server fills', () => {
    for (const text of ERROR_MESSAGES.values()) {
      for (const [, name] of text.matchAll(/\{\{\s*(\w+)\s*\}\}/g)) {
        expect(['service', 'limit']).toContain(name);
      }
    }
  });
});

describe('errorMessage', () => {
  it.each([
    {
      name: 'a plain code',
      error: { code: 'error.api.fetch.empty' },
      text: "couldn't find any media that i could download for you. are you sure you pasted the right link?",
    },
    {
      name: 'service from context',
      error: { code: 'error.api.link.unsupported', context: { service: 'twitter' } },
      text: "twitter is supported, but i couldn't recognize your link. have you pasted the right one?",
    },
    {
      name: 'a number limit from context',
      error: { code: 'error.api.rate_exceeded', context: { limit: 60 } },
      text: "you're making too many requests. try again in 60 seconds.",
    },
    {
      name: 'a limit of 0',
      error: { code: 'error.api.rate_exceeded', context: { limit: 0 } },
      text: "you're making too many requests. try again in 0 seconds.",
    },
    {
      name: 'service in fetch.fail',
      error: { code: 'error.api.fetch.fail', context: { service: 'tiktok' } },
      text: "something went wrong when fetching info from tiktok and i couldn't get anything for you. if this issue sticks, please report it!",
    },
    {
      name: 'a context the text does not use',
      error: { code: 'error.api.fetch.empty', context: { service: 'twitter' } },
      text: "couldn't find any media that i could download for you. are you sure you pasted the right link?",
    },
  ])('fills $name', ({ error, text }) => {
    expect(errorMessage(error)).toBe(text);
  });

  it('leaves a placeholder as written when the context is missing', () => {
    expect(errorMessage({ code: 'error.api.link.unsupported' })).toBe(
      "{{ service }} is supported, but i couldn't recognize your link. have you pasted the right one?",
    );
  });

  it('leaves a placeholder as written when the context lacks that key', () => {
    expect(errorMessage({ code: 'error.api.rate_exceeded', context: { service: 'x' } })).toBe(
      "you're making too many requests. try again in {{ limit }} seconds.",
    );
  });

  it('shows the generic text with the code for an unknown code', () => {
    expect(errorMessage({ code: 'error.api.unrecognized_code' })).toBe(
      `${GENERIC_TEXT} (error.api.unrecognized_code)`,
    );
  });

  it.each(['constructor', 'toString', '__proto__', 'hasOwnProperty'])(
    'treats %s as an unknown code',
    (code) => {
      expect(errorMessage({ code })).toBe(`${GENERIC_TEXT} (${code})`);
    },
  );

  it.each([
    ['error.api.header.accept'],
    ['error.api.header.content_type'],
    ['error.api.invalid_body'],
  ])('tells the user to reload for %s', (code) => {
    expect(errorMessage({ code })).toContain('reload the app');
  });

  it('has the tunnel probe text', () => {
    expect(errorMessage({ code: TUNNEL_PROBE })).toBe(
      "couldn't test this tunnel. your browser or network configuration may be blocking access to one of the processing servers. are you sure you don't have any weird browser extensions?",
    );
  });
});
