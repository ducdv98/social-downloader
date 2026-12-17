// cobalt Omnibox.svelte:183 (`maxlength="512"`).
export const MAX_LINK_LENGTH = 512;

// cobalt Omnibox.svelte:90: the first http(s) link in a pasted text.
const PASTED_LINK = /https?:\/\/[^\s]+/;

// A full-width comma ends a link in Chinese share texts (Omnibox.svelte:93).
const FULL_WIDTH_COMMA = '\uFF0C';

// cobalt Omnibox.svelte:38-42, plus the length cap on every path.
export function isValidLink(text: string): boolean {
  if (text.length > MAX_LINK_LENGTH) {
    return false;
  }
  let url: URL;
  try {
    url = new URL(text);
  } catch {
    return false;
  }
  return url.protocol === 'http:' || url.protocol === 'https:';
}

// cobalt Omnibox.svelte:87-93; unlike cobalt, the result is checked.
export function linkFromPaste(text: string): string | null {
  const match = PASTED_LINK.exec(text);
  if (match === null) {
    return null;
  }
  const link = match[0].split(FULL_WIDTH_COMMA)[0];
  return isValidLink(link) ? link : null;
}

// cobalt Omnibox.svelte:52-68; unlike cobalt, a broken `%` escape gives null.
export function linkFromHash(hash: string): string | null {
  const raw = hash.startsWith('#') ? hash.slice(1) : hash;
  if (raw === '') {
    return null;
  }
  let link: string;
  try {
    link = decodeURIComponent(raw);
  } catch {
    return null;
  }
  return isValidLink(link) ? link : null;
}
