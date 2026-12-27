// Multi-screenshot helpers (pure, unit-tested).
//
// A listing rarely fits in one screenshot, so the Screenshot tab collects
// several: multi-file upload, drag & drop, camera, and paste-from-clipboard
// (each paste accumulates). Every screenshot is OCR'd on-device (English first; Urdu only
// when selected or detected) and its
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

/**
 * OCR garbage rejection (mirror of backend app/screenshot_ocr.py).
 *
 * English listings must not come back full of Urdu-script fragments, icon
 * digits, home-loan figures and browser chrome, and a photo-gallery
 * screenshot must read as honestly empty instead of symbol soup. Real
 * Urdu lines are kept whole. The backend cleans again before parsing, so
 * this mainly keeps the words shown to the user truthful and editable.
 */
const OCR_ABBREV = new Set(['pkr', 'cbs', 'dha', 'cd', 'tv', 'ac', 'ups', 'cctv', 'id', 'sq', 'ft', 'yd']);
const OCR_KEYWORDS = /\b(details?|description|amenities|features?|bedrooms?|bathrooms?|beds|baths|property|purpose|posted|price|demand|rent|marla|kanal|crore|lakh|lac|house|plot|flat|apartment|villa|portion|penthouse|townhouse|farmhouse|for sale|for rent|location|parking|flooring|drawing room|community|mosque|maintenance|security|electricity|gated|kitchen|lounge|terrace|balcony|garden|lawn|barbeque|barbecue|facilities|rooms|area|kitchens?|floors?|storeys?|servant|drawing|dining|study|basement|rooftop|furnished|solar|generator|water|gas available|sui gas)\b|قیمت|کروڑ|لاکھ|مرلہ|مرلے|کنال|بیڈ|باتھ|مکان|فروخت|کرایہ|رقبہ|شہر|علاقہ|تفصیل|خصوصیات/i;
const OCR_SPEC = /(\d+(?:\.\d+)?\s*(?:beds?|baths?|marla|kanal|crore|lakh|lac|sq\.?\s*(?:ft|yd|m)|square\s+(?:feet|yards|meters|metres)|acres?)\b|\bpkr\s*[\d,]+(?:\.\d+)?|\b(?:bedrooms?|bathrooms?|kitchens?|floors?|parking(?:\s+spaces?)?|area|property\s+(?:type|id)|purpose|posted\s+on)\s*:?\s*\d)/i;
const OCR_CHROME = /(import\s+favou?rites|send\s+page|report\s+this\s+property|safety\s+tips|show\s+(?:less|all)\b|https?:\/\/|www\.|\.com\/|\.pk\/)/i;

function latinRealWords(line: string): string[] {
  return (line.match(/[A-Za-z]+/g) || []).filter((tok) =>
    (tok.length >= 3 && (/[aeiouy]/i.test(tok) || OCR_ABBREV.has(tok.toLowerCase())))
    || OCR_ABBREV.has(tok.toLowerCase()));
}
function arabicRealWords(line: string): string[] {
  // Arabic-script letters only (the block also holds digits/punctuation).
  return (line.match(/[\u0621-\u064A\u066E-\u06D3]+/g) || []).filter((t) => t.length >= 3);
}

function stripLoanFigures(line: string): string {
  if (!/home\s*loan|down\s*payment|lakh\s*\/\s*mo/i.test(line)) return line;
  return line
    .replace(/pkr\s*[\d.]+\s*lakh\s*\/\s*mo/gi, ' ')
    .replace(/down\s*payment\s*\(\d+%\)/gi, ' ')
    .replace(/home\s*loan/gi, ' ')
    .replace(/pkr\s*[\d.]+\s*lakh\b/gi, ' ')
    .replace(/\s+/g, ' ').trim().replace(/^[ .|&]+|[ .|&]+$/g, '');
}

function normalizeOcrLine(raw: string): string {
  let ln = stripLoanFigures(String(raw || '').replace(/[\u200e\u200f\u202a-\u202e\u2066-\u2069\ufffd]/g, '').trim());
  ln = ln.replace(/(?<![A-Za-z0-9])[£#]\d+\s+(?=\d+\s*(?:beds|baths|marla|kanal)\b|bedrooms|bathrooms|area\b|posted|purpose|property)/gi, '');
  ln = ln.replace(/(?<![A-Za-z0-9])[©®™](?![A-Za-z0-9])/g, ' ').replace(/([A-Za-z])™/g, '$1');
  ln = ln.replace(/(\d)(beds|baths|marla|kanal|crore|lakh)\b/gi, '$1 $2')
    .replace(/\b(pkr)(\d)/gi, '$1 $2')
    .replace(/\b([A-Z]{2,})([A-Z][a-z]{2,})\b/g, '$1 $2');
  // Bed/bath icon read as a digit before the label, when the real value
  // also appears ("2 Bedrooms 6 Beds"); never strip "Bedrooms: 6" itself.
  ln = ln.replace(/(^|\s)\(?\d{1,2}\s+(?=(?:bedrooms|bathrooms)\s*:?\s*\d)/gi,
    (m, pre, offset) => (/(?:bedrooms|bathrooms)\s*:$/i.test(ln.slice(0, offset).trimEnd()) ? m : pre));
  ln = ln.replace(/^\d{1,2}\s+(?=(?:property\s+type|purpose|posted\s+on|property\s+id|area)\b)/i, '');
  if (latinRealWords(ln).length >= 2 && arabicRealWords(ln).length < 3) {
    ln = ln.replace(/[\u0600-\u06FF]+\d*/g, ' ');
  }
  const tokens: string[] = [];
  for (const tok of ln.split(/\s+/).filter(Boolean)) {
    if (/^[$#£]\d{1,2}$|^\[\d+\]$|^\d+\($|^@[A-Za-z]{1,2}$|^[A-Za-z]=$|^[A-Za-z]\d$|^\d[A-Za-z]$/.test(tok)) continue;
    if (/[A-Za-z0-9\u0600-\u06FF]/.test(tok)) tokens.push(tok.replace(/^[|~^`]+|[|~^`]+$/g, ''));
    else if (['-', '•', '*', '**', '&', ':', '/', '(', ')', '+', '%'].includes(tok)) tokens.push(tok);
  }
  return tokens.filter(Boolean).join(' ').replace(/\s+/g, ' ').trim();
}

function trimLeadingJunk(line: string): string {
  if (arabicRealWords(line).length >= 3) return line;
  const tokens = line.split(' ');
  if (tokens.length < 3) return line;
  for (let i = 0; i < tokens.length; i++) {
    const core = tokens[i].replace(/^[-*•:.,()]+|[-*•:.,()]+$/g, '');
    const next = (tokens[i + 1] || '').replace(/^[-*•:.,()]+|[-*•:.,()]+$/g, '');
    const isReal = latinRealWords(core).length > 0
      || (/^\d+(?:\.\d+)?$/.test(core)
        && /^(beds|baths|marla|kanal|crore|lakh|minutes|bedrooms|bathrooms)$/i.test(next));
    const isMarker = ['-', '•', '*'].includes(tokens[i]) || tokens[i].startsWith('**');
    if (isReal || isMarker) {
      const rest = tokens.slice(i).join(' ');
      return latinRealWords(rest).length >= 2 || OCR_SPEC.test(rest) ? rest : line;
    }
  }
  return line;
}

function keepOcrLine(line: string): boolean {
  if (!line) return false;
  if (/^\d{1,4}$/.test(line)) return true; // spec-grid value on its own line
  const low = line.toLowerCase();
  if (OCR_CHROME.test(line)) return false;
  if (['description', 'amenities', 'location', 'agency details', 'home loan']
    .filter((t) => low.includes(t)).length >= 3) return false; // tab bar
  if (/^(?:\S+\s+)?call$/.test(low) && latinRealWords(line).length <= 2) return false;
  if (/\b\d{1,2}:\d{2}\s*(?:am|pm)\b/.test(low) && latinRealWords(line).length <= 3) return false;
  const arabic = arabicRealWords(line);
  const latin = latinRealWords(line);
  if (arabic.length >= 3 && latin.length <= arabic.length) return true; // real Urdu
  if (arabic.length >= 2 && latin.length === 0) {
    const nonSpace = line.replace(/\s/g, '');
    const alpha = (line.match(/[\u0621-\u064A\u066E-\u06D3]/g) || []).length;
    if (nonSpace.length > 0 && alpha / nonSpace.length >= 0.5) return true;
  }
  // Glued all-caps gibberish token ("FORSALEINTH") = tab/taskbar noise.
  if ((line.match(/[A-Za-z]+/g) || []).some((w) =>
    w.length >= 9 && w === w.toUpperCase() && !OCR_ABBREV.has(w.toLowerCase()))) return false;
  if (OCR_SPEC.test(line) || OCR_KEYWORDS.test(line)) {
    const nonSpace = line.replace(/\s/g, '');
    const alpha = (line.match(/[A-Za-z\u0600-\u06FF]/g) || []).length;
    return nonSpace.length > 0 && alpha / nonSpace.length >= 0.4;
  }
  const tokens = line.split(' ');
  if (latin.length >= 3 && latin.length / Math.max(tokens.length, 1) >= 0.35) {
    const gibberish = latin.filter((w) => /[a-z][A-Z]/.test(w)
      || (w === w.toUpperCase() && w.length >= 3
        && !OCR_ABBREV.has(w.toLowerCase()) && !OCR_KEYWORDS.test(w))).length;
    return gibberish < latin.length / 2;
  }
  if (latin.length === 2 && tokens.length <= 3) {
    const words = line.match(/[A-Za-z]+/g) || [];
    const nonSpace = line.replace(/\s/g, '');
    const alpha = (line.match(/[A-Za-z]/g) || []).length;
    return words.length === 2 && alpha / Math.max(nonSpace.length, 1) >= 0.75
      && words.some((w) => /^[A-Z][a-z]+$/.test(w))
      && words.every((w) => /^[A-Z][a-z]+$/.test(w) || OCR_ABBREV.has(w.toLowerCase()));
  }
  return false;
}

/** Raw OCR -> only lines that look like real listing words ("" for photos). */
export function cleanOcrText(text: string): string {
  return String(text || '').split(/\r?\n/)
    .map((raw) => trimLeadingJunk(normalizeOcrLine(raw)))
    .filter(keepOcrLine)
    .join('\n').trim();
}

/** Real-word count of the cleaned OCR result (English or Urdu). */
export function ocrTextScore(text: string): number {
  let score = 0;
  for (const line of cleanOcrText(text).split('\n')) {
    if (!line) continue;
    score += latinRealWords(line).length;
    const arabic = arabicRealWords(line);
    if (arabic.length >= 3) score += arabic.length;
  }
  return score;
}

/**
 * English-first policy: Urdu OCR runs only when the user selects it, or
 * when the English pass found almost no real words (detected Urdu — or a
 * photo, whose retry is then discarded by score and reported empty).
 */
export function needsUrduRetry(englishText: string): boolean {
  return ocrTextScore(englishText) < 4;
}

// --- Photos inside screenshots -------------------------------------------
//
// A screenshot of a listing often shows the property photos themselves.
// Two routes, in order:
//   1. Server: POST /api/screenshots/photos (multipart: file, optional
//      property_id) -> {photos: [{id?, url?, label?, ...}], message?}
//      (also accepts {images: [...]}). Coordinator adds this endpoint.
//   2. On this device: find large photo-like regions on a canvas (colourful,
//      varied areas, unlike flat white/grey page background and text) and
//      crop them out as image blobs the caller can upload like normal photos.
// If neither route can run, the result says so plainly and returns no
// photos — it never invents a photo or claims success.

export type PhotoRegion = {
  /** Normalised 0..1 box within the screenshot. */
  x: number; y: number; w: number; h: number;
  /** 0..1: how photo-like the region looked (area + colour variety). */
  score: number;
};

export type ScreenshotPhoto = {
  id?: string | number;
  url?: string;
  label?: string;
  region?: PhotoRegion;
  /** Cropped image, when found on this device (upload it like a photo). */
  blob?: Blob;
  [key: string]: any;
};

export type ScreenshotPhotosResult = {
  source: 'server' | 'device' | 'none';
  photos: ScreenshotPhoto[];
  /** Plain, honest message for the user (English fallback; see i18n keys). */
  message: string;
  messageKey: string;
};

type PixelData = {data: ArrayLike<number>; width: number; height: number};

/**
 * Find large photo-like regions in raw pixels. The image is reduced to a
 * grid of cells; a cell is photo-like when it is colourful or varied
 * (photos), not flat near-white/grey/black page background. Connected
 * photo-like cells form regions; small/thin regions (icons, buttons, text
 * lines) are dropped and overlapping boxes merged.
 */
export function detectPhotoRegions(pixels: PixelData, opts: {
  maxRegions?: number; minAreaFraction?: number;
} = {}): PhotoRegion[] {
  const {data, width, height} = pixels || ({} as PixelData);
  if (!data || !width || !height || data.length < width * height * 4) return [];
  const cols = Math.min(64, Math.max(8, Math.round(width / 16)));
  const rows = Math.min(64, Math.max(8, Math.round(height / 16)));
  const cellW = width / cols, cellH = height / rows;
  const photoLike = new Array<boolean>(cols * rows).fill(false);
  const cellScore = new Array<number>(cols * rows).fill(0);

  for (let cy = 0; cy < rows; cy++) {
    for (let cx = 0; cx < cols; cx++) {
      // Sample up to 5x5 points inside the cell.
      let n = 0, sumL = 0, sumL2 = 0, sumSat = 0, flat = 0;
      for (let sy = 0; sy < 5; sy++) {
        for (let sx = 0; sx < 5; sx++) {
          const px = Math.min(width - 1, Math.floor((cx + (sx + 0.5) / 5) * cellW));
          const py = Math.min(height - 1, Math.floor((cy + (sy + 0.5) / 5) * cellH));
          const o = (py * width + px) * 4;
          const r = data[o], g = data[o + 1], b = data[o + 2];
          const max = Math.max(r, g, b), min = Math.min(r, g, b);
          const lum = (r + g + b) / 3;
          sumL += lum; sumL2 += lum * lum;
          sumSat += max === 0 ? 0 : (max - min) / max;
          if ((min > 235) || (max < 25) || (max - min < 12 && lum > 200)) flat++;
          n++;
        }
      }
      const mean = sumL / n;
      const variance = Math.max(0, sumL2 / n - mean * mean);
      const sat = sumSat / n;
      const flatRatio = flat / n;
      // Photos: colour and/or strong local variety, not mostly flat page.
      const score = Math.min(1, sat * 1.4 + Math.sqrt(variance) / 90) * (1 - flatRatio * 0.7);
      cellScore[cy * cols + cx] = score;
      photoLike[cy * cols + cx] = flatRatio < 0.75 && (sat > 0.12 || variance > 900);
    }
  }

  const seen = new Array<boolean>(cols * rows).fill(false);
  const boxes: Array<{x0: number; y0: number; x1: number; y1: number; cells: number; score: number}> = [];
  for (let start = 0; start < cols * rows; start++) {
    if (!photoLike[start] || seen[start]) continue;
    const queue = [start];
    seen[start] = true;
    let x0 = cols, y0 = rows, x1 = -1, y1 = -1, cells = 0, scoreSum = 0;
    while (queue.length) {
      const i = queue.pop()!;
      const cx = i % cols, cy = Math.floor(i / cols);
      x0 = Math.min(x0, cx); y0 = Math.min(y0, cy);
      x1 = Math.max(x1, cx); y1 = Math.max(y1, cy);
      cells++; scoreSum += cellScore[i];
      for (const [nx, ny] of [[cx + 1, cy], [cx - 1, cy], [cx, cy + 1], [cx, cy - 1]] as const) {
        if (nx < 0 || ny < 0 || nx >= cols || ny >= rows) continue;
        const ni = ny * cols + nx;
        if (photoLike[ni] && !seen[ni]) { seen[ni] = true; queue.push(ni); }
      }
    }
    boxes.push({x0, y0, x1, y1, cells, score: cells ? scoreSum / cells : 0});
  }

  const minArea = opts.minAreaFraction ?? 0.03;
  let regions: PhotoRegion[] = boxes
    .map((b) => ({
      x: b.x0 / cols, y: b.y0 / rows,
      w: (b.x1 - b.x0 + 1) / cols, h: (b.y1 - b.y0 + 1) / rows,
      score: Math.round(Math.min(1, b.score) * 100) / 100,
      fill: b.cells / ((b.x1 - b.x0 + 1) * (b.y1 - b.y0 + 1)),
    }))
    // A real photo fills most of its box and is not a thin strip/icon.
    .filter((r) => r.w * r.h >= minArea && r.w >= 0.18 && r.h >= 0.08 && r.fill >= 0.45)
    .map(({fill: _fill, ...r}) => r);

  // Merge boxes that overlap or nearly touch (one photo split by a badge).
  let merged = true;
  while (merged) {
    merged = false;
    outer: for (let i = 0; i < regions.length; i++) {
      for (let j = i + 1; j < regions.length; j++) {
        const a = regions[i], b = regions[j], pad = 0.02;
        if (a.x - pad < b.x + b.w && b.x - pad < a.x + a.w
          && a.y - pad < b.y + b.h && b.y - pad < a.y + a.h) {
          const x = Math.min(a.x, b.x), y = Math.min(a.y, b.y);
          regions[i] = {
            x, y,
            w: Math.max(a.x + a.w, b.x + b.w) - x,
            h: Math.max(a.y + a.h, b.y + b.h) - y,
            score: Math.max(a.score, b.score),
          };
          regions.splice(j, 1);
          merged = true;
          break outer;
        }
      }
    }
  }
  regions = regions.filter((r) => r.w * r.h >= minArea);
  regions.sort((a, b) => b.w * b.h - a.w * a.h);
  return regions.slice(0, opts.maxRegions ?? 8);
}

async function loadBitmap(file: Blob): Promise<any> {
  const g: any = globalThis as any;
  if (typeof g.createImageBitmap === 'function') return g.createImageBitmap(file);
  if (typeof Image === 'undefined' || typeof URL?.createObjectURL !== 'function') {
    throw new Error('no image decoder');
  }
  const url = URL.createObjectURL(file);
  try {
    return await new Promise((resolve, reject) => {
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => reject(new Error('could not read image'));
      img.src = url;
    });
  } finally {
    // Keep the URL alive only until decode; bitmap/img keeps its pixels.
    setTimeout(() => { try { URL.revokeObjectURL(url); } catch { /* noop */ } }, 0);
  }
}

function makeCanvas(w: number, h: number): any {
  if (typeof document === 'undefined') return null;
  const c = document.createElement('canvas');
  c.width = Math.max(1, Math.round(w));
  c.height = Math.max(1, Math.round(h));
  return c.getContext && c.getContext('2d') ? c : null;
}

/** Crop photo regions out of a screenshot on this device. */
export async function cropScreenshotPhotos(
  file: Blob, opts: {maxRegions?: number} = {},
): Promise<ScreenshotPhoto[]> {
  const bmp = await loadBitmap(file);
  const width = bmp.width || bmp.naturalWidth, height = bmp.height || bmp.naturalHeight;
  if (!width || !height) throw new Error('could not read image size');
  // Detect on a reduced copy (fast on phones), crop from the full image.
  const scale = Math.min(1, 800 / Math.max(width, height));
  const small = makeCanvas(width * scale, height * scale);
  if (!small) throw new Error('canvas unavailable');
  const sctx = small.getContext('2d');
  sctx.drawImage(bmp, 0, 0, small.width, small.height);
  const pixels = sctx.getImageData(0, 0, small.width, small.height);
  const regions = detectPhotoRegions(pixels, opts);
  const out: ScreenshotPhoto[] = [];
  for (const region of regions) {
    const cw = Math.round(region.w * width), ch = Math.round(region.h * height);
    const canvas = makeCanvas(cw, ch);
    if (!canvas) continue;
    canvas.getContext('2d').drawImage(
      bmp, region.x * width, region.y * height, cw, ch, 0, 0, cw, ch);
    const blob: Blob | null = await new Promise((resolve) => {
      if (typeof canvas.toBlob === 'function') canvas.toBlob(resolve, 'image/jpeg', 0.9);
      else resolve(null);
    });
    if (blob) out.push({blob, region});
  }
  try { bmp.close?.(); } catch { /* noop */ }
  return out;
}

export const SCREENSHOT_PHOTOS_PATH = '/screenshots/photos';

/**
 * Get the photos shown in a screenshot: server first, device crop as
 * fallback, honest empty result when neither works.
 */
export async function extractScreenshotPhotos(file: File | Blob, opts: {
  propertyId?: string | number;
  fetchImpl?: typeof fetch;
  apiBaseUrl?: string;
  token?: string;
  /** Test seam / opt-out for the on-device crop fallback. */
  cropImpl?: (file: Blob) => Promise<ScreenshotPhoto[]>;
} = {}): Promise<ScreenshotPhotosResult> {
  const fetchImpl = opts.fetchImpl || (typeof fetch === 'function' ? fetch : undefined);
  let serverProblem = '';
  if (fetchImpl) {
    try {
      let base = opts.apiBaseUrl;
      let token = opts.token;
      if (base === undefined || token === undefined) {
        // Lazy import keeps this module usable without the app store.
        const api = await import('./api').catch(() => null);
        if (base === undefined) base = api ? api.apiBase() : '/api';
        if (token === undefined) token = api ? api.getToken() : '';
      }
      const fd = new FormData();
      fd.append('file', file as any, (file as File).name || 'screenshot.png');
      if (opts.propertyId != null && opts.propertyId !== '') {
        fd.append('property_id', String(opts.propertyId));
      }
      const res = await fetchImpl(`${base}${SCREENSHOT_PHOTOS_PATH}`, {
        method: 'POST',
        body: fd,
        credentials: 'include',
        headers: token ? {Authorization: `Bearer ${token}`} : undefined,
      });
      if (res.ok) {
        const d: any = await res.json().catch(() => ({}));
        const list = Array.isArray(d?.photos) ? d.photos
          : Array.isArray(d?.images) ? d.images : [];
        const photos = list.filter((p: any) => p && (p.url || p.id != null));
        return {
          source: 'server',
          photos,
          message: d?.message || (photos.length
            ? `${photos.length} photo(s) taken from the screenshot. Check them below.`
            : 'No clear photo was found in this screenshot. Add the photos by hand if you have them.'),
          messageKey: photos.length ? 'screenshotPhotosFound' : 'screenshotPhotosNone',
        };
      }
      serverProblem = (res.status === 404 || res.status === 405)
        ? 'not-available' : `server-${res.status}`;
    } catch {
      serverProblem = 'unreachable';
    }
  }

  // Fallback: crop photo-like regions on this device.
  try {
    const photos = await (opts.cropImpl || cropScreenshotPhotos)(file);
    if (photos.length) {
      return {
        source: 'device',
        photos,
        message: `${photos.length} photo(s) cut out of the screenshot on this device. Check each one — a cut-out can include buttons or text.`,
        messageKey: 'screenshotPhotosCutOut',
      };
    }
    return {
      source: 'none',
      photos: [],
      message: 'No clear photo was found in this screenshot. Add the photos by hand if you have them.',
      messageKey: 'screenshotPhotosNone',
    };
  } catch {
    return {
      source: 'none',
      photos: [],
      message: serverProblem === 'not-available'
        ? 'Taking photos out of screenshots is not available on this server yet, and this device could not cut them out. Add the photos by hand.'
        : 'The photos could not be taken out of this screenshot. Add the photos by hand.',
      messageKey: 'screenshotPhotosUnavailable',
    };
  }
}
