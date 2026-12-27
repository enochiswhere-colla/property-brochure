// Screenshot reading (OCR) with tesseract.js, fully on-device.
//
// English first: running English+Urdu together filled English listings
// and photo galleries with Urdu-script garbage (Waleed's 2026-12-27
// Zameen screenshots). Urdu runs only when the user selects it, or when
// the English pass finds almost no real words (detected Urdu) — and even
// then only if the retry truly read more words, so a photo gallery is
// honestly empty. Images are upscaled + contrast-stretched before OCR
// (small spec-chip text reads far better at ~2x) and the result is
// garbage-cleaned before it is shown. The backend cleans/reconciles
// again before parsing.
//
// The OCR engine files (worker, wasm cores, English + Urdu language data)
// ship with the app under public/ocr/. tesseract.js itself is loaded
// lazily (dynamic import) only when the user opens the Screenshot tab, so
// the rest of the app stays light on low-end PCs and phones. No network
// is used: worker, core and language files all resolve to same-origin
// /ocr/ assets.
import {cleanOcrText, needsUrduRetry, ocrTextScore} from './screenshots';
import type {OcrWordBox} from './photos';

export type OcrProgress = {status: string; progress: number};

const ocrBase = () => `${import.meta.env.BASE_URL || '/'}ocr`.replace(/\/{2,}/g, '/');

async function waitForServiceWorkerControl(): Promise<void> {
  // The service worker serves the OCR scripts with a CSP that allows
  // WebAssembly compilation. On a first visit it may not control the page
  // yet; give it a brief moment so the first read does not fail.
  try {
    if (!('serviceWorker' in navigator) || navigator.serviceWorker.controller) return;
    await Promise.race([
      new Promise((r) => navigator.serviceWorker.addEventListener('controllerchange', r, {once: true})),
      new Promise((r) => setTimeout(r, 2500)),
    ]);
  } catch { /* reading still attempted without it */ }
}

/**
 * Upscale small screenshots (~2x, capped at 3400px wide), stretch to
 * grayscale contrast, and add a white quiet-zone border. Measured on
 * real Zameen screenshots: "6Beds £5 5Baths / PKR273Lakh/mo" becomes
 * "6 Beds 5 Baths 5 Marla / PKR 2.73 Lakh/mo". Any failure (old browser,
 * undecodable image) falls back to the original file untouched.
 */
type Preprocessed = {blob: File | Blob; scale: number; border: number};

async function preprocessWithMeta(file: File | Blob): Promise<Preprocessed> {
  try {
    if (typeof createImageBitmap !== 'function' || typeof document === 'undefined')
      return {blob: file, scale: 1, border: 0};
    const bitmap = await createImageBitmap(file as Blob);
    const scale = Math.min(2, 3400 / Math.max(bitmap.width, 1));
    const origW = bitmap.width;
    const targetW = bitmap.width < 2400 && scale > 1.05
      ? Math.round(bitmap.width * scale) : bitmap.width;
    const targetH = Math.round(bitmap.height * (targetW / bitmap.width));
    const border = 16;
    const canvas = document.createElement('canvas');
    canvas.width = targetW + border * 2;
    canvas.height = targetH + border * 2;
    const ctx = canvas.getContext('2d', {willReadFrequently: true});
    if (!ctx) return {blob: file, scale: 1, border: 0};
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = 'high';
    ctx.drawImage(bitmap, border, border, targetW, targetH);
    bitmap.close?.();
    // Grayscale + contrast stretch (1% cutoff, like the backend).
    const img = ctx.getImageData(border, border, targetW, targetH);
    const px = img.data;
    const hist = new Array(256).fill(0);
    for (let i = 0; i < px.length; i += 4) {
      const g = Math.round(0.299 * px[i] + 0.587 * px[i + 1] + 0.114 * px[i + 2]);
      px[i] = px[i + 1] = px[i + 2] = g;
      hist[g]++;
    }
    const total = targetW * targetH;
    let lo = 0, hi = 255, seen = 0;
    while (lo < 255 && seen < total * 0.01) seen += hist[lo++];
    seen = 0;
    while (hi > 0 && seen < total * 0.01) seen += hist[hi--];
    if (hi > lo) {
      const range = hi - lo;
      for (let i = 0; i < px.length; i += 4) {
        const g = Math.max(0, Math.min(255, Math.round((px[i] - lo) * 255 / range)));
        px[i] = px[i + 1] = px[i + 2] = g;
      }
    }
    ctx.putImageData(img, border, border);
    const blob = await new Promise<Blob | null>((resolve) =>
      canvas.toBlob(resolve, 'image/png'));
    return blob
      ? {blob, scale: targetW / Math.max(origW, 1), border}
      : {blob: file, scale: 1, border: 0};
  } catch {
    return {blob: file, scale: 1, border: 0};
  }
}

export async function preprocessScreenshot(file: File | Blob): Promise<File | Blob> {
  return (await preprocessWithMeta(file)).blob;
}


export class OcrCancelled extends Error {
  constructor() { super('ocrCancelled'); this.name = 'OcrCancelled'; }
}

async function ocrPass(
  image: File | Blob,
  langs: string,
  onProgress?: (p: OcrProgress) => void,
  signal?: AbortSignal,
): Promise<{text: string; words: any[]}> {
  if (signal?.aborted) throw new OcrCancelled();
  const {createWorker} = await import('tesseract.js');
  const base = ocrBase();
  const worker = await createWorker(langs, undefined, {
    workerPath: `${base}/worker.min.js`,
    corePath: base,
    langPath: `${base}/lang`,
    gzip: true,
    // Load the worker straight from its same-origin URL instead of a blob:
    // URL, so strict CSPs (script-src 'self') still allow it.
    workerBlobURL: false,
    logger: (m: any) => onProgress?.({status: String(m?.status || ''), progress: Number(m?.progress || 0)}),
  });
  const onAbort = () => { worker.terminate().catch(() => {}); };
  signal?.addEventListener('abort', onAbort);
  try {
    const recognize = worker.recognize(image as any);
    const data = signal
      ? await Promise.race([recognize.then((r: any) => r.data),
          new Promise<never>((_, reject) => {
            if (signal.aborted) reject(new OcrCancelled());
            signal.addEventListener('abort',
              () => reject(new OcrCancelled()), {once: true});
          })])
      : (await recognize).data;
    if (signal?.aborted) throw new OcrCancelled();
    return {text: (data?.text || '').trim(), words: (data as any)?.words || []};
  } finally {
    signal?.removeEventListener('abort', onAbort);
    await worker.terminate().catch(() => {});
  }
}

export type OcrDetailed = {text: string; boxes: OcrWordBox[]};

/**
 * OCR plus word boxes in ORIGINAL screenshot pixels. The boxes let the
 * backend photo detector reject text blocks inside a screenshot
 * (a rectangle full of OCR words is not a property photo).
 */
export async function ocrImageDetailed(
  file: File | Blob,
  langs: string,
  onProgress?: (p: OcrProgress) => void,
  signal?: AbortSignal,
): Promise<OcrDetailed> {
  if ((file as File).size && (file as File).size > 15 * 1024 * 1024) throw new Error('fileTooLarge');
  if (signal?.aborted) throw new OcrCancelled();
  await waitForServiceWorkerControl();
  const {blob: image, scale, border} = await preprocessWithMeta(file);
  if (signal?.aborted) throw new OcrCancelled();
  let pass = await ocrPass(image, langs, onProgress, signal);
  if (langs === 'eng' && needsUrduRetry(pass.text)) {
    // Detected-Urdu retry: keep it only if it truly read more real words.
    try {
      const retry = await ocrPass(image, 'eng+urd', onProgress, signal);
      if (ocrTextScore(retry.text) > ocrTextScore(pass.text)) pass = retry;
    } catch (e) {
      if (e instanceof OcrCancelled) throw e;
      /* English result (possibly empty) stands */
    }
  }
  const boxes: OcrWordBox[] = [];
  for (const w of pass.words || []) {
    const b = w?.bbox;
    if (!b || (w.confidence != null && w.confidence < 30)) continue;
    const x = Math.max(0, Math.round((b.x0 - border) / scale));
    const y = Math.max(0, Math.round((b.y0 - border) / scale));
    const width = Math.round((b.x1 - b.x0) / scale);
    const height = Math.round((b.y1 - b.y0) / scale);
    if (width > 2 && height > 2)
      boxes.push({x, y, w: width, h: height, text: String(w.text || '')});
  }
  return {text: cleanOcrText(pass.text), boxes};
}

export async function ocrImage(
  file: File | Blob,
  langs: string,
  onProgress?: (p: OcrProgress) => void,
  signal?: AbortSignal,
): Promise<string> {
  return (await ocrImageDetailed(file, langs, onProgress, signal)).text;
}
