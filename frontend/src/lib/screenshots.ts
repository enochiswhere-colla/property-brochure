// Multi-screenshot helpers (pure, unit-tested).
//
// A listing rarely fits in one screenshot, so the Screenshot tab collects
// several: multi-file upload, drag & drop, camera, and paste-from-clipboard
// (each paste accumulates). Every screenshot is OCR'd on-device and its
// words stay editable per screenshot; the backend then parses each one and
// merges the extracted fields (first non-empty wins, longest description
// wins — see backend extract_from_screenshots). Nothing here invents data:
// these helpers only collect files and combine the words already read.

export const MAX_SCREENSHOTS = 12;
export const MAX_SCREENSHOT_BYTES = 15 * 1024 * 1024; // matches lib/ocr.ts

export type ScreenshotProblem = 'notImage' | 'tooLarge' | null;

const IMAGE_EXT = /\.(png|jpe?g|webp|bmp|gif|heic|heif)$/i;

/** Why a chosen/pasted file cannot be read as a screenshot, or null. */
export function screenshotProblem(file: {type?: string; name?: string; size?: number}): ScreenshotProblem {
  const type = file.type || '';
  const looksImage = type.startsWith('image/') || (!type && IMAGE_EXT.test(file.name || ''));
  if (!looksImage) return 'notImage';
  if ((file.size || 0) > MAX_SCREENSHOT_BYTES) return 'tooLarge';
  return null;
}

/**
 * Image files carried by a paste event. Clipboard screenshots arrive as
 * items (kind 'file', type 'image/png') and/or in the files list; text
 * pastes return [] so normal text pasting is never hijacked.
 */
export function screenshotFilesFromClipboard(clipboard: {
  items?: ArrayLike<{kind?: string; type?: string; getAsFile?: () => File | null}> | null;
  files?: ArrayLike<File> | null;
} | null | undefined): File[] {
  if (!clipboard) return [];
  const out: File[] = [];
  const seen = new Set<string>();
  const push = (f: File | null | undefined) => {
    if (!f) return;
    if (!(f.type || '').startsWith('image/') && !IMAGE_EXT.test(f.name || '')) return;
    const key = `${f.name}:${f.size}:${f.lastModified || 0}`;
    if (seen.has(key)) return;
    seen.add(key);
    out.push(f);
  };
  if (clipboard.items) {
    for (let i = 0; i < clipboard.items.length; i++) {
      const item = clipboard.items[i];
      if (item && item.kind === 'file' && (item.type || '').startsWith('image/')) {
        try { push(item.getAsFile ? item.getAsFile() : null); } catch { /* unreadable item: skip */ }
      }
    }
  }
  if (!out.length && clipboard.files) {
    for (let i = 0; i < clipboard.files.length; i++) push(clipboard.files[i]);
  }
  return out;
}

/**
 * Combine the words read from several screenshots into one text for the
 * "found in your text" summary. Scrolling screenshots overlap, so repeated
 * lines are kept once (first occurrence wins, order preserved). Short or
 * purely numeric lines (spec-grid values like "3") are never de-duplicated:
 * "Bedrooms 3" and "Bathrooms 3" must both survive.
 */
export function mergeScreenshotTexts(texts: string[]): string {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const text of texts || []) {
    for (const rawLine of String(text || '').split(/\r?\n/)) {
      const line = rawLine.replace(/[ \t]+/g, ' ').trim();
      if (!line) continue;
      const key = line.toLowerCase();
      const dedupeable = line.length >= 4 && /[A-Za-z\u0600-\u06FF]/.test(line);
      if (dedupeable && seen.has(key)) continue;
      if (dedupeable) seen.add(key);
      out.push(line);
    }
  }
  return out.join('\n');
}

/** Identity used to refuse adding the exact same file twice. */
export function screenshotFileKey(file: {name?: string; size?: number; lastModified?: number}): string {
  return `${file.name || ''}:${file.size || 0}:${file.lastModified || 0}`;
}
