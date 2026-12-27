import {useCallback, useEffect, useRef, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {Camera, ClipboardPaste, Loader2, RotateCw, ScanText, Trash2, X} from 'lucide-react';
import * as ocrLib from '../lib/ocr';
import {api} from '../lib/api';
import {ScreenshotPhotoReview} from './photos';
import type {DetectedCrop, OcrWordBox, ScreenshotSubmission} from '../lib/photos';
import {
  MAX_SCREENSHOTS, mergeScreenshotTexts, screenshotFileKey,
  screenshotFilesFromClipboard, screenshotProblem, type ScreenshotProblem,
} from '../lib/screenshots';
import {PasteTextSummary} from './setup';
import {useStore} from '../lib/store';
import {fmtNum} from '../lib/utils';

// "Read screenshots" tab: a listing rarely fits in one screenshot, so the
// user can add several — choose multiple files, drag & drop, take photos,
// or paste from the clipboard again and again (pastes accumulate). Each
// screenshot is read on-device (English first; Urdu only when selected
// or detected), its words stay editable
// per screenshot, and the texts are handed over in order; the backend
// parses each one and merges the fields into Check details (first
// non-empty wins, longest description wins, conflicts flagged).
type ItemStatus = 'waiting' | 'reading' | 'done' | 'empty' | 'error' | 'cancelled';
type ScreenshotItem = {
  id: number;
  file: File;
  preview: string;
  status: ItemStatus;
  text: string;
  pct: number;
  problem: ScreenshotProblem | 'failed' | null;
  boxes: OcrWordBox[];
  candidates: DetectedCrop[] | null;
  detectStatus: 'idle' | 'finding' | 'done' | 'failed';
};

let nextId = 1;

export function ScreenshotOcrPanel({busy, onUseTexts, onUseScreenshots, initialFiles, onInitialFilesConsumed}: {
  busy: boolean;
  onUseTexts: (texts: string[]) => void;
  /** Full submission: image files + words + reviewed photo crops.
   * When provided, photos inside screenshots are detected for review
   * and the files themselves are sent to the backend on continue. */
  onUseScreenshots?: (items: ScreenshotSubmission[]) => void;
  /** Screenshots dropped/pasted in the smart Add-property box. */
  initialFiles?: File[];
  onInitialFilesConsumed?: () => void;
}) {
  const {t} = useTranslation();
  const toast = useStore((s) => s.toast);
  const uiLang = useStore((s) => s.lang);
  const [lang, setLang] = useState<'eng' | 'urd' | 'eng+urd'>('eng');
  const [items, setItems] = useState<ScreenshotItem[]>([]);
  const fileRef = useRef<HTMLInputElement>(null);
  const processingRef = useRef<Set<number>>(new Set());
  const abortRef = useRef<Map<number, AbortController>>(new Map());
  const itemsRef = useRef<ScreenshotItem[]>([]);
  itemsRef.current = items;

  const num = (n: number) => fmtNum(n, uiLang);

  const addFiles = useCallback((files: File[]) => {
    if (!files.length) return;
    const current = itemsRef.current;
    const known = new Set(current.map((i) => screenshotFileKey(i.file)));
    const fresh: ScreenshotItem[] = [];
    let duplicates = 0;
    for (const file of files) {
      const key = screenshotFileKey(file);
      if (known.has(key)) { duplicates++; continue; }
      known.add(key);
      const problem = screenshotProblem(file);
      let preview = '';
      if (problem !== 'notImage') {
        try { preview = URL.createObjectURL(file); } catch { preview = ''; }
      }
      fresh.push({
        id: nextId++, file, preview, text: '', pct: 0, problem,
        status: problem ? 'error' : 'waiting',
        boxes: [], candidates: null, detectStatus: 'idle',
      });
    }
    const room = Math.max(0, MAX_SCREENSHOTS - current.length);
    if (fresh.length > room) {
      fresh.splice(room).forEach((i) => { if (i.preview) URL.revokeObjectURL(i.preview); });
      toast(t('screenshotTooMany', {max: num(MAX_SCREENSHOTS)}), 'err');
    }
    if (duplicates) toast(t('screenshotDuplicate'), 'info');
    if (fresh.length) setItems((prev) => [...prev, ...fresh].slice(0, MAX_SCREENSHOTS));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [t, toast, uiLang]);

  // Screenshots handed over from the smart box start reading at once.
  const initialConsumedRef = useRef(false);
  useEffect(() => {
    if (initialConsumedRef.current || !initialFiles?.length) return;
    initialConsumedRef.current = true;
    addFiles(initialFiles);
    onInitialFilesConsumed?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialFiles]);

  // Paste-from-clipboard: while this tab is open, pasting a copied
  // screenshot anywhere adds it (and pasting again adds another). Text
  // pastes carry no image files and are left completely alone.
  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      const files = screenshotFilesFromClipboard(e.clipboardData);
      if (!files.length) return;
      e.preventDefault();
      addFiles(files);
    };
    window.addEventListener('paste', onPaste);
    return () => window.removeEventListener('paste', onPaste);
  }, [addFiles]);

  // Revoke thumbnail URLs when the tab closes.
  useEffect(() => () => {
    itemsRef.current.forEach((i) => { if (i.preview) URL.revokeObjectURL(i.preview); });
  }, []);

  const pasteFromClipboard = async () => {
    try {
      const read = (navigator as any).clipboard?.read;
      if (!read) throw new Error('unavailable');
      const clipboardItems = await read.call(navigator.clipboard);
      const files: File[] = [];
      for (const item of clipboardItems || []) {
        const type = (item.types || []).find((x: string) => x.startsWith('image/'));
        if (!type) continue;
        const blob = await item.getType(type);
        const ext = type.split('/')[1] || 'png';
        files.push(new File([blob], `pasted-screenshot-${Date.now()}-${files.length}.${ext}`, {type}));
      }
      if (!files.length) { toast(t('screenshotPasteEmpty'), 'info'); return; }
      addFiles(files);
    } catch {
      toast(t('screenshotPasteDenied'), 'err');
    }
  };

  // Read waiting screenshots one at a time (OCR is heavy on low-end PCs).
  useEffect(() => {
    if (processingRef.current.size) return;
    const next = items.find((i) => i.status === 'waiting');
    if (!next) return;
    processingRef.current.add(next.id);
    const ctrl = new AbortController();
    abortRef.current.set(next.id, ctrl);
    // A stuck read must not block the queue forever.
    const timer = window.setTimeout(() => ctrl.abort(), 180000);
    setItems((prev) => prev.map((i) => i.id === next.id ? {...i, status: 'reading', pct: 0} : i));
    (async () => {
      try {
        const onPct = (p: {progress: number}) => {
          setItems((prev) => prev.map((i) => i.id === next.id
            ? {...i, pct: Math.round(p.progress * 100)} : i));
        };
        let detailed: any;
        try { detailed = (ocrLib as any).ocrImageDetailed; }
        catch { detailed = undefined; }
        const out = typeof detailed === 'function'
          ? await detailed(next.file, lang, onPct, ctrl.signal)
          : {text: await ocrLib.ocrImage(next.file, lang, onPct, ctrl.signal), boxes: []};
        setItems((prev) => prev.map((i) => i.id === next.id
          ? {...i, status: out.text ? 'done' : 'empty', text: out.text,
             boxes: out.boxes || [], pct: 100, problem: null}
          : i));
      } catch (e) {
        const cancelled = (e as any)?.name === 'OcrCancelled'
          || itemsRef.current.find((i) => i.id === next.id)?.status === 'cancelled';
        setItems((prev) => prev.map((i) => i.id === next.id
          ? (cancelled
            ? {...i, status: 'cancelled', problem: null}
            : {...i, status: 'error', problem: 'failed'})
          : i));
      } finally {
        window.clearTimeout(timer);
        abortRef.current.delete(next.id);
        processingRef.current.delete(next.id);
        // Nudge the queue even if this item was removed while reading.
        setItems((prev) => [...prev]);
      }
    })();
  }, [items, lang]);

  // Photo detection for the review grid, once words are read (OCR word
  // boxes help the backend reject text blocks). Only when the parent
  // accepts full screenshot submissions; failure is honest and the
  // backend auto-detects on continue instead.
  const detectingRef = useRef<Set<number>>(new Set());
  useEffect(() => {
    if (!onUseScreenshots) return;
    for (const item of items) {
      if ((item.status !== 'done' && item.status !== 'empty')
          || item.candidates !== null || item.detectStatus !== 'idle'
          || detectingRef.current.has(item.id)) continue;
      detectingRef.current.add(item.id);
      setItems((prev) => prev.map((i) => i.id === item.id
        ? {...i, detectStatus: 'finding'} : i));
      (async () => {
        try {
          const fd = new FormData();
          fd.append('files', item.file);
          fd.append('ocr_boxes', JSON.stringify([item.boxes || []]));
          const d = await api('/extract/screenshot-photos/detect',
            {method: 'POST', body: fd});
          const cands = (d?.screenshots?.[0]?.candidates || []).map(
            (c: any) => ({...c, keep: !!c.suggested}));
          setItems((prev) => prev.map((i) => i.id === item.id
            ? {...i, candidates: cands, detectStatus: 'done'} : i));
        } catch {
          setItems((prev) => prev.map((i) => i.id === item.id
            ? {...i, candidates: null, detectStatus: 'failed'} : i));
        } finally {
          detectingRef.current.delete(item.id);
        }
      })();
    }
  }, [items, onUseScreenshots]);

  const cancelItem = (id: number) => {
    abortRef.current.get(id)?.abort();
    setItems((prev) => prev.map((i) => i.id === id
      && (i.status === 'reading' || i.status === 'waiting')
      ? {...i, status: 'cancelled', problem: null} : i));
  };
  const removeItem = (id: number) => {
    abortRef.current.get(id)?.abort();
    const item = itemsRef.current.find((i) => i.id === id);
    if (item?.preview) URL.revokeObjectURL(item.preview);
    setItems((prev) => prev.filter((i) => i.id !== id));
  };
  const clearAll = () => {
    abortRef.current.forEach((c) => c.abort());
    itemsRef.current.forEach((i) => { if (i.preview) URL.revokeObjectURL(i.preview); });
    setItems([]);
  };
  const retryItem = (id: number) => setItems((prev) => prev.map((i) =>
    i.id === id ? {...i, status: 'waiting', problem: null, pct: 0} : i));
  const setItemText = (id: number, text: string) => setItems((prev) => prev.map((i) =>
    i.id === id ? {...i, text} : i));

  const usable = items.filter((i) => (i.status === 'done' || i.status === 'empty') && i.text.trim());
  const submittable = items.filter(
    (i) => i.status === 'done' || i.status === 'empty');
  const keptCrops = submittable.reduce((n, i) => n
    + (i.candidates || []).filter((c) => c.keep).length, 0);
  const detectFailed = submittable.some((i) => i.detectStatus === 'failed');
  const detecting = submittable.some((i) => i.detectStatus === 'finding');
  const submit = () => {
    if (onUseScreenshots) {
      onUseScreenshots(submittable.map((i) => ({
        file: i.file,
        text: i.text,
        boxes: i.boxes || [],
        acceptedCrops: i.candidates === null ? null
          : i.candidates.filter((c) => c.keep)
              .map((c) => ({bbox: c.bbox, confidence: c.confidence})),
      })));
    } else {
      onUseTexts(usable.map((i) => i.text));
    }
  };
  const failed = items.filter((i) =>
    i.status === 'error' || (i.status === 'empty' && !i.text.trim()));
  const reading = items.some((i) => i.status === 'reading' || i.status === 'waiting');
  const mergedText = mergeScreenshotTexts(usable.map((i) => i.text));
  const canSubmit = !reading && !detecting && (onUseScreenshots
    ? submittable.length > 0
      && (usable.length > 0 || keptCrops > 0 || detectFailed)
    : usable.length > 0);

  const waitingIds = items.filter((i) => i.status === 'waiting')
    .map((i) => i.id);
  const statusLine = (item: ScreenshotItem, index: number) => {
    switch (item.status) {
      case 'waiting': return t('screenshotQueuePosition',
        {n: num(waitingIds.indexOf(item.id) + 1)});
      case 'cancelled': return t('screenshotCancelled');
      case 'reading': return t('screenshotReadingOne', {n: num(index + 1)});
      case 'done': return t('screenshotDone');
      case 'empty': return t('screenshotEmptyOne');
      case 'error':
        return item.problem === 'notImage' ? t('screenshotNotImage')
          : item.problem === 'tooLarge' ? t('screenshotTooLarge')
          : t('screenshotFailedOne');
    }
  };

  return (
    <div onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => { e.preventDefault(); addFiles([...(e.dataTransfer.files || [])]); }}>
      <h2 className="font-extrabold text-lg">{t('screenshotTitleMulti')}</h2>
      <p className="text-sm text-slate-500 dark:text-slate-400 mt-1 mb-3">{t('screenshotHelpMulti')}</p>
      <div className="flex flex-wrap items-center gap-2 mb-3">
        <span className="label !mb-0">{t('screenshotLang')}</span>
        {([['eng', t('english')], ['urd', t('urdu')], ['eng+urd', t('langBoth')]] as const).map(([v, label]) => (
          <button key={v} type="button" aria-pressed={lang === v}
            className={lang === v ? 'btn !px-3' : 'btn2 !px-3'} onClick={() => setLang(v)}>
            {label}
          </button>
        ))}
      </div>
      <p className="text-sm font-semibold mb-2">{t('screenshotDropHint')}</p>
      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn" disabled={busy} onClick={() => fileRef.current?.click()}>
          <ScanText size={16} />{t('screenshotChooseMulti')}
        </button>
        <button type="button" className="btn2" disabled={busy} onClick={pasteFromClipboard}>
          <ClipboardPaste size={16} />{t('screenshotPaste')}
        </button>
        <label className={`btn2 ${busy ? 'opacity-50 pointer-events-none' : 'cursor-pointer'}`}>
          <Camera size={16} />{t('camera')}
          <input type="file" accept="image/*" capture="environment" className="sr-only" disabled={busy}
            aria-label={t('camera')}
            onChange={(e) => { const fs = [...(e.target.files || [])]; e.target.value = ''; addFiles(fs); }} />
        </label>
        <input ref={fileRef} type="file" accept="image/*" multiple className="sr-only"
          aria-label={t('screenshotChooseMulti')}
          onChange={(e) => { const fs = [...(e.target.files || [])]; e.target.value = ''; addFiles(fs); }} />
      </div>
      <p className="text-sm text-slate-500 dark:text-slate-400 mt-2">{t('screenshotPasteHint')}</p>

      {items.length > 0 && (
        <div className="mt-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="font-bold text-sm" role="status">
              {t('screenshotAddedCount', {count: num(items.length)})}
            </p>
            <button type="button" className="btn2 !px-3" disabled={busy} onClick={clearAll}>
              <Trash2 size={15} />{t('screenshotClearAll')}
            </button>
          </div>
          <ul className="grid sm:grid-cols-2 gap-3 mt-2">
            {items.map((item, index) => (
              <li key={item.id}
                className="rounded-xl ring-1 ring-slate-200 dark:ring-slate-700 p-3">
                <div className="flex items-start justify-between gap-2">
                  <p className="font-bold text-sm min-w-0">
                    {t('screenshotNumber', {n: num(index + 1)})}
                    <span className="block font-normal text-xs text-slate-500 dark:text-slate-400 break-all">
                      {item.file.name}
                    </span>
                  </p>
                  <button type="button" className="btn2 !px-2 shrink-0" disabled={busy}
                    aria-label={t('screenshotRemove', {n: num(index + 1)})}
                    onClick={() => removeItem(item.id)}>
                    <X size={15} />
                  </button>
                </div>
                {item.preview
                  ? <img src={item.preview} alt=""
                      className="mt-2 h-36 w-full object-contain rounded-lg bg-slate-50 dark:bg-slate-800" />
                  : <div className="mt-2 h-36 w-full grid place-items-center rounded-lg bg-slate-50 dark:bg-slate-800 text-slate-400">
                      <ScanText size={28} aria-hidden />
                    </div>}
                <p className={`text-sm mt-2 flex items-center gap-2 ${
                  item.status === 'error' || item.status === 'empty'
                    ? 'text-amber-700 dark:text-amber-300 font-semibold' : ''}`}
                  role={item.status === 'error' || item.status === 'empty' ? 'alert' : 'status'}>
                  {item.status === 'reading' && <Loader2 size={15} className="animate-spin shrink-0" aria-hidden />}
                  {statusLine(item, index)}
                </p>
                {item.status === 'reading' && (
                  <div className="h-2.5 rounded bg-slate-200 dark:bg-slate-700 mt-2" role="progressbar"
                    aria-valuemin={0} aria-valuemax={100} aria-valuenow={item.pct}
                    aria-label={t('screenshotReadingOne', {n: num(index + 1)})}>
                    <div className="h-full rounded bg-brand-600 transition-all"
                      style={{width: `${Math.max(4, item.pct)}%`}} />
                  </div>
                )}
                {(item.status === 'reading' || item.status === 'waiting') && (
                  <button type="button" className="btn2 !px-3 mt-2"
                    onClick={() => cancelItem(item.id)}>
                    <X size={15} />{t('cancelReading')}
                  </button>
                )}
                {(item.status === 'empty' || item.status === 'cancelled' || (item.status === 'error' && item.problem === 'failed')) && (
                  <button type="button" className="btn2 !px-3 mt-2" disabled={busy}
                    onClick={() => retryItem(item.id)}>
                    <RotateCw size={15} />{t('screenshotRetry')}
                  </button>
                )}
                {(item.status === 'done' || item.status === 'empty')
                  && onUseScreenshots && (
                  item.detectStatus === 'finding'
                    ? <p className="text-sm mt-2 flex items-center gap-2" role="status">
                        <Loader2 size={15} className="animate-spin shrink-0" aria-hidden />
                        {t('screenshotPhotosFinding')}
                      </p>
                    : item.detectStatus === 'failed'
                    ? <p className="text-sm mt-2 text-amber-700 dark:text-amber-300" role="status">
                        {t('screenshotPhotosFailed')}
                      </p>
                    : item.candidates !== null && item.candidates.length === 0
                    ? <p className="text-sm mt-2 text-slate-500" role="status">
                        {t('screenshotPhotosNone')}
                      </p>
                    : item.candidates
                    ? <ScreenshotPhotoReview candidates={item.candidates}
                        preview={item.preview}
                        onChange={(next) => setItems((prev) => prev.map(
                          (i) => i.id === item.id
                            ? {...i, candidates: next} : i))} />
                    : null)}
                {(item.status === 'done' || item.status === 'empty') && (
                  <div className="mt-2">
                    <label className="label" htmlFor={`ocr-text-${item.id}`}>
                      {t('screenshotTextOne', {n: num(index + 1)})}
                    </label>
                    <textarea id={`ocr-text-${item.id}`} rows={5} className="input !text-base"
                      value={item.text}
                      onChange={(e) => setItemText(item.id, e.target.value)} />
                  </div>
                )}
              </li>
            ))}
          </ul>

          {failed.length > 0 && usable.length > 0 && !reading && (
            <p className="rounded-xl bg-amber-50 dark:bg-amber-900/30 p-3 text-sm mt-3" role="alert">
              {t('screenshotSomeFailed', {count: num(failed.length)})}
            </p>
          )}
          {mergedText && <PasteTextSummary text={mergedText} />}
          <button type="button" className="btn mt-3"
            disabled={!canSubmit || busy}
            onClick={submit}>
            {busy ? t('readingText')
              : !usable.length && keptCrops > 0
              ? t('screenshotUsePhotos', {count: num(keptCrops)})
              : t('screenshotUseCount', {count: num(usable.length)})}
          </button>
        </div>
      )}
    </div>
  );
}
