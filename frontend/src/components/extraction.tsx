import {useEffect, useRef, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {AlertTriangle, CheckCircle2, ClipboardPaste, Copy, Upload} from 'lucide-react';
import {useStore} from '../lib/store';
import {fmtNum} from '../lib/utils';
import {
  buildBookmarkletCode, parseCapture, FAILURE_STATUSES,
  type Capture, type ExtractionMeta,
} from '../lib/repair';

export type AlternativeKind = 'paste' | 'upload' | 'manual' | 'bookmarklet' | 'screenshot';

const STATUS_KEY: Record<string, string> = {
  successful: 'statusSuccessful', partial: 'statusPartial',
  manual_review: 'statusManualReview', access_restricted: 'statusAccessRestricted',
  unsupported: 'statusUnsupported', invalid_url: 'statusInvalidUrl',
  failed: 'statusFailed',
};
const METHOD_KEY: Record<string, string> = {
  url: 'methodUrl', link: 'methodUrl', paste: 'methodPaste',
  paste_text: 'methodPaste', pasted_text: 'methodPaste',
  paste_html: 'methodPasteHtml', pasted_html: 'methodPasteHtml',
  upload: 'methodUpload',
  upload_html: 'methodUpload', saved_html: 'methodUpload', manual: 'methodManual',
  capture: 'methodCapture', bookmarklet: 'methodBookmarklet',
  screenshot_ocr: 'methodScreenshotOcr', screenshot: 'methodScreenshotOcr',
  bookmarklet_capture: 'methodBookmarklet',
};
export const FIELD_LABEL_KEY: Record<string, string> = {
  title: 'title', category: 'category', purpose: 'purpose',
  price_amount: 'priceAmount', price_currency: 'priceCurrency', city: 'city',
  area_name: 'areaName', address: 'address', area_value: 'areaValue',
  area_unit: 'areaUnit', covered_area: 'coveredArea',
  bedrooms: 'bedrooms', bathrooms: 'bathrooms',
  price_period: 'pricePeriod', listing_id: 'listingId', agent_name: 'agentName',
  agent_phone: 'agentPhone', agent_agency: 'agentAgency', construction_year: 'constructionYear',
  construction_status: 'constructionStatus', finish: 'finishLevel',
  covered_area_unit: 'coveredAreaUnit', price_per_unit: 'pricePerUnit',
  dimension: 'dimension', facing: 'facing', possession: 'possession',
  kitchens: 'kitchens', lounges: 'lounges', drawing_rooms: 'drawingRooms',
  servant_rooms: 'servantRooms', floors: 'floors', parking: 'parking',
  description_clean: 'descriptionClean', description_original: 'descriptionOriginal',
  agency_name: 'agencyName', latitude: 'latitude', longitude: 'longitude', map_url: 'mapUrl',
};

function Alternatives({onAlternative}: {onAlternative?: (k: AlternativeKind) => void}) {
  const {t} = useTranslation();
  if (!onAlternative) return null;
  return (
    <div className="mt-3">
      <p className="text-sm font-semibold mb-2">{t('failureAlternatives')}</p>
      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn" onClick={() => onAlternative('bookmarklet')}>{t('oneClickCapture')}</button>
        <button type="button" className="btn2" onClick={() => onAlternative('paste')}>{t('altBlocked')}</button>
        <button type="button" className="btn2" onClick={() => onAlternative('upload')}>{t('altUpload')}</button>
        <button type="button" className="btn2" onClick={() => onAlternative('screenshot')}>{t('altScreenshot')}</button>
        <button type="button" className="btn2" onClick={() => onAlternative('manual')}>{t('altManual')}</button>
      </div>
    </div>
  );
}

export function ExtractionResultPanel({meta, onAlternative}: {
  meta: ExtractionMeta; onAlternative?: (k: AlternativeKind) => void;
}) {
  const {t} = useTranslation();
  const lang = useStore((s) => s.lang);
  const failed = FAILURE_STATUSES.includes(meta.status);
  const ok = meta.status === 'successful';
  return (
    <div className={`card ${failed ? '!ring-red-300 dark:!ring-red-800' : ''}`}
      role={failed ? 'alert' : 'status'} aria-label={t('extractionResult')}>
      <p className="font-extrabold flex items-center gap-2">
        {ok ? <CheckCircle2 className="text-emerald-600" size={20} />
          : <AlertTriangle className={failed ? 'text-red-600' : 'text-amber-600'} size={20} />}
        {t('extractionResult')}: {t(STATUS_KEY[meta.status] || 'statusFailed')}
      </p>
      <dl className="grid sm:grid-cols-2 gap-x-4 gap-y-1.5 text-sm mt-3">
        {meta.site && <div><dt className="inline font-bold">{t('siteDetected')}: </dt><dd className="inline break-all">{meta.site}</dd></div>}
        {meta.adapter && <div><dt className="inline font-bold">{t('adapterLabel')}: </dt><dd className="inline">{meta.adapter}</dd></div>}
        {meta.method && <div><dt className="inline font-bold">{t('methodLabel')}: </dt>
          <dd className="inline">{METHOD_KEY[meta.method] ? t(METHOD_KEY[meta.method]) : meta.method}</dd></div>}
        <div><dt className="inline font-bold">{t('fieldsFound')}: </dt><dd className="inline">{fmtNum(meta.fields_count, lang)}</dd></div>
        <div><dt className="inline font-bold">{t('photosFound')}: </dt><dd className="inline">{fmtNum(meta.photos_count, lang)}</dd></div>
        {meta.error_code && <div><dt className="inline font-bold">{t('errorCode')}: </dt><dd className="inline break-all">{meta.error_code}</dd></div>}
      </dl>
      {meta.error_message && <p className="text-sm mt-2 break-words">{meta.error_message}</p>}
      {(meta.warnings || []).map((w, i) => (
        <p key={i} className="rounded-xl bg-amber-50 dark:bg-amber-900/30 p-3 text-sm mt-2">{w}</p>
      ))}
      <div className="mt-3">
        <p className="text-sm font-bold">{t('missingFields')}</p>
        {meta.missing.length ? (
          <p className="flex flex-wrap gap-1.5 mt-1.5">{meta.missing.map((f) => (
            <span key={f} className="badge bg-amber-100 text-amber-900 dark:bg-amber-900 dark:text-amber-100 !py-1 !px-2.5">
              {FIELD_LABEL_KEY[f] ? t(FIELD_LABEL_KEY[f]) : f.replace(/_/g, ' ')}
            </span>))}</p>
        ) : <p className="text-sm text-emerald-700 dark:text-emerald-300 mt-1">{t('noneMissing')}</p>}
      </div>
      {meta.conflicts.length > 0 && (
        <div className="mt-3">
          <p className="text-sm font-bold text-red-600">{t('conflicts')}</p>
          {meta.conflicts.map((c: any, i: number) => (
            <p key={i} className="text-sm mt-1 break-all">
              {typeof c === 'string' ? c
                : `${FIELD_LABEL_KEY[c.field] ? t(FIELD_LABEL_KEY[c.field]) : c.field || ''}: ${
                    Array.isArray(c.values) ? c.values.map((v: any) =>
                      typeof v === 'object' ? (v.value ?? JSON.stringify(v)) : v).join(' / ')
                    : JSON.stringify(c.values ?? c)}`}
            </p>
          ))}
        </div>
      )}
      {failed && <p className="text-sm mt-3">{t('restrictionNote')}</p>}
      {!ok && <Alternatives onAlternative={onAlternative} />}
    </div>
  );
}

export function CaptureImport({onImport, busy = false}: {
  onImport: (c: Capture) => void; busy?: boolean;
}) {
  const {t} = useTranslation();
  const lang = useStore((s) => s.lang);
  const [capture, setCapture] = useState<Capture | null>(null);
  const [pasted, setPasted] = useState('');
  const [error, setError] = useState('');
  const fileRef = useRef<HTMLInputElement>(null);

  const accept = (input: string) => {
    try { setCapture(parseCapture(input)); setError(''); }
    catch (e: any) { setCapture(null); setError(t(e?.message === 'captureEmpty' ? 'captureEmpty' : 'captureInvalidJson')); }
  };
  const readFile = async (f?: File | null) => { if (f) accept(await f.text()); };

  return (
    <div className="mt-5 pt-5 border-t border-slate-200 dark:border-slate-700">
      <h3 className="font-extrabold">{t('captureTitle')}</h3>
      <p className="text-sm text-slate-500 dark:text-slate-400 mt-1 mb-3">{t('captureGuide')}</p>
      <div className="rounded-xl border-2 border-dashed border-slate-300 dark:border-slate-600 p-4 text-center"
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => { e.preventDefault(); readFile(e.dataTransfer.files?.[0]); }}>
        <p className="text-sm font-semibold mb-2">{t('captureDrop')}</p>
        <button type="button" className="btn2" onClick={() => fileRef.current?.click()}>
          <Upload size={16} />{t('captureTitle')}
        </button>
        <input ref={fileRef} type="file" accept=".json,application/json" className="sr-only"
          aria-label={t('captureTitle')}
          onChange={(e) => { readFile(e.target.files?.[0]); e.target.value = ''; }} />
      </div>
      <label className="label mt-3" htmlFor="capture-paste">{t('capturePaste')}</label>
      <textarea id="capture-paste" rows={4} className="input" dir="ltr" value={pasted}
        onChange={(e) => setPasted(e.target.value)} />
      <button type="button" className="btn2 mt-2" disabled={!pasted.trim()}
        onClick={() => accept(pasted)}>
        <ClipboardPaste size={16} />{t('capturePreview')}
      </button>
      {error && <p className="text-sm text-red-600 mt-2" role="alert">{error}</p>}
      {capture && (
        <div className="rounded-xl bg-brand-50 dark:bg-slate-800 p-4 mt-3" role="status">
          <p className="font-bold">{t('capturePreview')}</p>
          <div className="grid sm:grid-cols-2 gap-3 mt-2">
            <div><label className="label" htmlFor="capture-title">{t('title')}</label>
              <input id="capture-title" className="input" value={capture.title}
                onChange={(e) => setCapture({...capture, title: e.target.value})} /></div>
            <div><label className="label" htmlFor="capture-url">{t('source')}</label>
              <input id="capture-url" className="input" dir="ltr" value={capture.source_url}
                onChange={(e) => setCapture({...capture, source_url: e.target.value})} /></div>
          </div>
          <p className="text-sm mt-2">
            {fmtNum(capture.image_urls.length, lang)} {t('captureImages')}
            {capture.text ? ` · ${fmtNum(capture.text.length, lang)} ${t('captureTextChars')}` : ''}
            {capture.html ? ` · ${t('captureHasHtml')}` : ''}
          </p>
          <button type="button" className="btn mt-3" disabled={busy}
            onClick={() => onImport(capture)}>
            {busy ? t('loading') : t('captureImportBtn')}
          </button>
        </div>
      )}
    </div>
  );
}

export function BookmarkletPanel({onImport, busy = false, appOrigin}: {
  onImport: (c: Capture) => void; busy?: boolean; appOrigin?: string;
}) {
  const {t} = useTranslation();
  const toast = useStore((s) => s.toast);
  // Banner labels ride inside the bookmarklet in the language chosen
  // here, so the listing page speaks the user's language too. Changing
  // language means re-dragging the bookmark (old copies keep old code).
  const code = buildBookmarkletCode(appOrigin || window.location.origin, {
    working: t('bookmarkletBannerWorking'),
    openingApp: t('bookmarkletBannerOpening'),
    popupBlocked: t('bookmarkletBannerPopupBlocked'),
    collecting: t('bookmarkletBannerCollecting'),
    sending: t('bookmarkletBannerSending'),
    sent: t('bookmarkletBannerSent'),
    downloadReady: t('bookmarkletBannerDownload'),
    downloadBtn: t('bookmarkletBannerDownloadBtn'),
    failed: t('bookmarkletBannerFailed'),
    close: t('bookmarkletBannerClose'),
    already: t('bookmarkletBannerAlready'),
  });
  const dragRef = useRef<HTMLAnchorElement>(null);
  const codeRef = useRef<HTMLTextAreaElement>(null);

  // React blocks javascript: URLs in href, so set it imperatively via ref.
  useEffect(() => { dragRef.current?.setAttribute('href', code); }, [code]);

  const copy = async () => {
    try { await navigator.clipboard.writeText(code); toast(t('bookmarkletCopied'), 'ok'); }
    catch { codeRef.current?.select(); document.execCommand?.('copy'); toast(t('bookmarkletCopied'), 'ok'); }
  };

  return (
    <div>
      <h2 className="font-extrabold text-lg">{t('bookmarkletTitle')}</h2>
      <p className="text-sm text-slate-500 dark:text-slate-400 mt-1">{t('bookmarkletGuide')}</p>
      <ol className="list-decimal ms-5 mt-3 space-y-1.5 text-sm">
        <li>{t('bookmarkletStep1')}</li><li>{t('bookmarkletStep2')}</li>
        <li>{t('bookmarkletStep3')}</li><li>{t('bookmarkletStep4')}</li>
      </ol>
      <p className="text-sm text-amber-700 dark:text-amber-300 mt-3">{t('bookmarkletOldCopy')}</p>
      <p className="text-sm text-amber-700 dark:text-amber-300 mt-2">{t('bookmarkletPopupNote')}</p>
      <p className="text-sm text-amber-700 dark:text-amber-300 mt-2">{t('bookmarkletMobile')}</p>
      <div className="flex flex-wrap items-center gap-3 mt-4">
        {/* href intentionally not set through React (it would be blocked);
            the effect above sets the real bookmarklet code via ref. */}
        <a ref={dragRef} className="btn" draggable
          onClick={(e) => { e.preventDefault(); toast(t('bookmarkletDragHint'), 'info'); }}>
          {t('bookmarkletDrag')}
        </a>
        <button type="button" className="btn2" onClick={copy}>
          <Copy size={16} />{t('bookmarkletCopy')}
        </button>
      </div>
      <p className="text-xs text-slate-500 mt-1.5">{t('bookmarkletDragHint')}</p>
      <label className="label mt-4" htmlFor="bookmarklet-code">{t('bookmarkletCode')}</label>
      <textarea id="bookmarklet-code" ref={codeRef} readOnly rows={4} dir="ltr"
        className="input !text-xs break-all" value={code}
        onFocus={(e) => e.target.select()} />
      <CaptureImport onImport={onImport} busy={busy} />
    </div>
  );
}
