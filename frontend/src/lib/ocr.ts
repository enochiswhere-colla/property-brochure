// Screenshot reading (OCR) with tesseract.js, fully on-device.
//
// The OCR engine files (worker, wasm cores, English + Urdu language data)
// ship with the app under public/ocr/ — restored from the supplied v2.1
// app, which had screenshot reading that this source tree had lost.
// tesseract.js itself is loaded lazily (dynamic import) only when the user
// opens the Screenshot tab, so the rest of the app stays light on low-end
// PCs and phones. No network is used: worker, core and language files all
// resolve to same-origin /ocr/ assets.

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

export async function ocrImage(
  file: File | Blob,
  langs: string,
  onProgress?: (p: OcrProgress) => void,
): Promise<string> {
  if ((file as File).size && (file as File).size > 15 * 1024 * 1024) throw new Error('fileTooLarge');
  await waitForServiceWorkerControl();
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
  try {
    const {data} = await worker.recognize(file as any);
    return (data?.text || '').trim();
  } finally {
    await worker.terminate().catch(() => {});
  }
}
