import {useEffect, useRef, useState} from 'react';
import {Link} from 'react-router-dom';
import {useTranslation} from 'react-i18next';
import {ClipboardPaste, Eraser, Play, CheckCircle2, AlertTriangle} from 'lucide-react';
import {api} from '../lib/api';
import {useStore} from '../lib/store';
import {fieldVal, fmtNum} from '../lib/utils';
import {
  validatePropertyLink, summarizePastedText, profileCompleteness,
  type TemplateInfo,
} from '../lib/setup';
import {TemplateThumb} from './ui';
import {AuthImg} from './authimg';
import {blockedSiteForLink, readRichClipboard} from '../lib/repair';
import {
  BlockedLinkNotice, LinkRefusedNote, SearchingLinkNotice,
  useBlockedLinkAttempt,
} from './smartadd';

// --- Authenticated template thumbnail ------------------------------------
// GET /templates/{id}/thumb needs the login token, so a plain <img src>
// would fail. Fetch it as a blob (cached) and fall back to the drawn
// thumbnail if the server has no image for that style yet.
const thumbCache = new Map<string, Promise<string>>();

export function TemplateThumbImage({tpl, height = 150, full = false, url: urlProp}: {tpl: TemplateInfo; height?: number; full?: boolean; url?: string}) {
  const [src, setSrc] = useState('');
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let alive = true;
    const url = urlProp || tpl.thumb_url;
    if (!url) { setFailed(true); return; }
    if (!url.startsWith('/api/')) { setSrc(url); return; }
    if (!thumbCache.has(url)) {
      thumbCache.set(url, api(url.replace(/^\/api/, '')).then((b: any) =>
        b instanceof Blob ? URL.createObjectURL(b) : Promise.reject(new Error('not an image'))));
    }
    thumbCache.get(url)!.then((u) => { if (alive) setSrc(u); })
      .catch(() => { thumbCache.delete(url); if (alive) setFailed(true); });
    return () => { alive = false; };
  }, [tpl.thumb_url, urlProp]);
  if (failed || !src) return <TemplateThumb tpl={tpl} height={height} />;
  return (
    <img src={src} alt="" loading="lazy" onError={() => setFailed(true)}
      className="rounded-xl w-full object-cover ring-1 ring-slate-200 dark:ring-slate-700"
      style={full ? {aspectRatio: '794 / 1123'} : {height, objectPosition: 'top'}} />
  );
}

// --- Template picker (wizard, templates screen, create flow) -------------

export function TemplatePicker({
  templates, value, onChange, defaultId, onSetDefault, compact = false,
}: {
  templates: TemplateInfo[];
  value: string;
  onChange: (id: string) => void;
  defaultId?: string;
  onSetDefault?: (id: string) => void;
  compact?: boolean;
}) {
  const {t, i18n} = useTranslation();
  const ur = i18n.language === 'ur';
  return (
    <div className={`grid gap-3 ${compact ? 'grid-cols-2' : 'sm:grid-cols-2 xl:grid-cols-3'}`}
      role="radiogroup" aria-label={t('templates')}
      onKeyDown={(e) => {
        if (!['ArrowRight', 'ArrowLeft', 'ArrowDown', 'ArrowUp'].includes(e.key)) return;
        const radios = Array.from(e.currentTarget.querySelectorAll<HTMLElement>('[role="radio"]'));
        const i = radios.indexOf(document.activeElement as HTMLElement);
        if (i < 0) return;
        e.preventDefault();
        const rtl = document.documentElement.dir === 'rtl';
        const forward = e.key === 'ArrowDown' || (e.key === (rtl ? 'ArrowLeft' : 'ArrowRight'));
        const next = radios[(i + (forward ? 1 : -1) + radios.length) % radios.length];
        next.focus(); next.click();
      }}>
      {templates.map((tpl) => {
        const selected = value === tpl.id;
        const isDefault = defaultId === tpl.id;
        const name = (ur && tpl.name_ur) || tpl.name;
        const bestFor = (ur && tpl.description_ur) || tpl.description || t('templateDescFallback');
        return (
          <div key={tpl.id} data-template-id={tpl.id}
            className={`card !p-3 text-start ${selected ? 'ring-[3px] ring-brand-600' : ''}`}>
            <button type="button" role="radio" aria-checked={selected}
              tabIndex={selected || (!value && tpl === templates[0]) ? 0 : -1}
              aria-label={name} className="block w-full text-start min-h-[44px]"
              onClick={() => onChange(tpl.id)}>
              <span className="relative block">
                <TemplateThumbImage tpl={tpl} height={compact ? 90 : 150} />
                {tpl.gallery_thumb_url && (
                  <span className="absolute bottom-2 end-2 w-14 rounded-md overflow-hidden ring-2 ring-white shadow">
                    <TemplateThumbImage tpl={tpl} url={tpl.gallery_thumb_url} height={64} />
                  </span>
                )}
              </span>
              <span className="flex flex-wrap items-center gap-1.5 mt-2.5">
                <span className="font-bold">{name}</span>
                {isDefault && (
                  <span className="badge bg-emerald-100 text-emerald-800 dark:bg-emerald-900 dark:text-emerald-100">
                    {t('templateDefault')}
                  </span>
                )}
                {selected && <CheckCircle2 size={16} className="text-brand-600" aria-hidden />}
              </span>
              <span className="block text-sm text-slate-500 dark:text-slate-400 mt-0.5">
                {bestFor}
              </span>
              <span className="flex gap-1.5 mt-2">
                {(tpl.layouts || ['a4', 'digital']).map((l) => (
                  <span key={l} className="badge bg-brand-50 text-brand-700 dark:bg-slate-800 dark:text-brand-100">
                    {l === 'a4' ? 'A4' : 'Digital'}
                  </span>
                ))}
              </span>
            </button>
            {onSetDefault && !isDefault && (
              <button type="button" className="btn2 w-full mt-3" onClick={() => onSetDefault(tpl.id)}>
                {t('setAsDefault')}
              </button>
            )}
          </div>
        );
      })}
    </div>
  );
}

// --- Live preview of the user's own property in a chosen style -----------

export function PropertyStylePreview({property, tpl, companyName}: {
  property: any; tpl?: TemplateInfo; companyName?: string;
}) {
  const {t, i18n} = useTranslation();
  if (!property) {
    return (
      <div className="card text-center py-10">
        <p className="font-bold">{t('livePreview')}</p>
        <p className="text-sm text-slate-500 dark:text-slate-400 mt-1">{t('previewNoProperty')}</p>
      </div>
    );
  }
  const title = fieldVal(property, 'title') || t('title');
  const price = [fieldVal(property, 'price_currency'), fieldVal(property, 'price_amount')]
    .filter(Boolean).join(' ');
  const place = [fieldVal(property, 'area_name'), fieldVal(property, 'city')]
    .filter(Boolean).join(', ');
  const stats = [
    fieldVal(property, 'bedrooms') && `${fieldVal(property, 'bedrooms')} ${t('bedrooms')}`,
    fieldVal(property, 'bathrooms') && `${fieldVal(property, 'bathrooms')} ${t('bathrooms')}`,
    fieldVal(property, 'area_value') && `${fieldVal(property, 'area_value')} ${fieldVal(property, 'area_unit')}`,
  ].filter(Boolean) as string[];
  return (
    <div aria-label={t('livePreview')}>
      {tpl
        ? <TemplateThumbImage tpl={tpl} full />
        : <div className="card text-center py-10"><p className="font-bold">{t('livePreview')}</p></div>}
      <div className="card mt-3 space-y-1.5">
        {companyName && <p className="text-sm font-semibold">{companyName}</p>}
        <p className="font-extrabold leading-snug">{title}</p>
        {price && <p className="font-bold">{price}</p>}
        {place && <p className="text-sm text-slate-500 dark:text-slate-400">{place}</p>}
        {stats.length > 0 && (
          <p className="flex flex-wrap gap-1.5 pt-1">
            {stats.map((x) => (
              <span key={x} className="badge bg-slate-100 dark:bg-slate-800 !py-1 !px-2.5">{x}</span>
            ))}
          </p>
        )}
        {tpl?.name && <p className="text-xs text-slate-500 pt-1">{(i18n.language === 'ur' && tpl.name_ur) || tpl.name}</p>}
      </div>
      <p className="text-sm text-slate-500 dark:text-slate-400 mt-2">{t('changeStyleNote')}</p>
    </div>
  );
}

// --- Big "Paste property link" box ----------------------------------------

export type LinkAlternative = 'paste' | 'upload' | 'manual' | 'bookmarklet' | 'screenshot';

export function PropertyLinkBox({
  initialUrl = '', busy = false, disabled = false, onStart, onAlternative, showAlternatives = true,
}: {
  initialUrl?: string;
  busy?: boolean;
  disabled?: boolean;
  onStart: (url: string, job?: any) => void;
  onAlternative?: (kind: LinkAlternative) => void;
  showAlternatives?: boolean;
}) {
  const {t} = useTranslation();
  const [value, setValue] = useState(initialUrl);
  const [error, setError] = useState('');
  const [note, setNote] = useState('');
  const inputRef = useRef<HTMLInputElement>(null);
  const check = value.trim() ? validatePropertyLink(value) : null;
  // No refusal before searching (PC test 2026-12-27): a link to a
  // site that blocks direct reading still gets a real Searching
  // attempt on Start; only then the blocked message + one-click way.
  const blockedSite = value.trim() ? blockedSiteForLink(value) : null;
  const {phase, attempt, reset: resetAttempt, searching, job, cancel} =
    useBlockedLinkAttempt();

  const start = () => {
    const result = validatePropertyLink(value);
    if (!result.ok) {
      setError(t(result.error === 'empty' ? 'linkEmpty'
        : result.error === 'notHttp' ? 'linkNotHttp' : 'linkInvalid'));
      inputRef.current?.focus();
      return;
    }
    setError('');
    setValue(result.url);
    if (blockedSite) {
      void attempt(result.url).then(({outcome, job: doneJob}) => {
        if (outcome === 'done') onStart(result.url, doneJob);
      });
      return;
    }
    onStart(result.url);
  };

  const pasteFromClipboard = async () => {
    setError(''); setNote('');
    try {
      // Rich clipboard first: a copied listing link often arrives as
      // HTML with the real address in an href.
      const rich = await readRichClipboard();
      const fromHtml = rich.html?.match(/href=["'](https?:\/\/[^"']+)["']/i)?.[1] || '';
      const text = (rich.text || fromHtml).trim();
      if (!text) { setNote(t('clipboardEmpty')); return; }
      resetAttempt();
      setValue(text);
      if (!blockedSiteForLink(text)) {
        const result = validatePropertyLink(text);
        if (!result.ok) setError(t(result.error === 'notHttp' ? 'linkNotHttp' : 'linkInvalid'));
      }
    } catch (err: any) {
      // Permission denied / insecure context / older browser: the user can
      // still paste into the box themselves.
      setNote(t(err?.message === 'clipboardEmpty' ? 'clipboardEmpty' : 'clipboardDenied'));
      inputRef.current?.focus();
    }
  };

  return (
    <div>
      <label className="label !text-base" htmlFor="property-link">{t('pasteLinkTitle')}</label>
      <p className="text-sm text-slate-500 dark:text-slate-400 mb-2.5">{t('pasteLinkHelp')}</p>
      <LinkRefusedNote />
      <input
        id="property-link" ref={inputRef} type="url" inputMode="url" autoComplete="off"
        dir="ltr" className="input !py-3.5 !text-base" placeholder={t('linkPlaceholder')}
        value={value} disabled={disabled || busy}
        aria-invalid={!!error} aria-describedby="property-link-msg"
        onChange={(e) => { resetAttempt(); setValue(e.target.value); setError(''); setNote(''); }}
        onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); start(); } }}
      />
      <div id="property-link-msg" aria-live="polite">
        {error
          ? <p className="flex gap-1.5 items-start text-sm text-red-600 dark:text-red-400 mt-2" role="alert">
              <AlertTriangle size={16} className="shrink-0 mt-0.5" />{error}</p>
          : note
            ? <p className="text-sm text-amber-700 dark:text-amber-300 mt-2" role="status">{note}</p>
            : check?.ok && !blockedSite
              ? <p className="flex gap-1.5 items-center text-sm text-emerald-700 dark:text-emerald-300 mt-2">
                  <CheckCircle2 size={16} />{t('linkReady')}</p>
              : null}
      </div>
      {searching && blockedSite && (
        <SearchingLinkNotice site={blockedSite.label} job={job}
          onCancel={cancel} />
      )}
      {phase === 'failed' && blockedSite && (
        <p className="text-sm mt-3 font-semibold text-red-600 dark:text-red-400"
          role="alert">{t('searchingLinkFailed')}</p>
      )}
      {phase === 'blocked' && blockedSite && (
        <BlockedLinkNotice site={blockedSite.label} onAlternative={onAlternative} />
      )}
      <div className="flex flex-wrap gap-2 mt-3">
        <button type="button" className="btn2" disabled={disabled || busy} onClick={pasteFromClipboard}>
          <ClipboardPaste size={17} />{t('pasteBtn')}
        </button>
        <button type="button" className="btn2" disabled={!value || busy || disabled}
          onClick={() => { resetAttempt(); setValue(''); setError(''); setNote(''); inputRef.current?.focus(); }}>
          <Eraser size={17} />{t('clearBtn')}
        </button>
        <button type="button" className="btn flex-1 sm:flex-none sm:px-8"
          disabled={disabled || busy || searching}
          onClick={start}>
          <Play size={17} />{searching ? t('searchingBtn')
            : busy ? t('loading') : t('startBtn')}
        </button>
      </div>
      {showAlternatives && onAlternative && (
        <div className="mt-4 pt-4 border-t border-slate-200 dark:border-slate-700">
          <p className="text-sm font-semibold text-slate-500 dark:text-slate-400 mb-2">{t('otherWays')}</p>
          <div className="flex flex-col sm:flex-row flex-wrap gap-2">
            <button type="button" className="btn2" onClick={() => onAlternative('paste')}>{t('altBlocked')}</button>
            <button type="button" className="btn2" onClick={() => onAlternative('upload')}>{t('altUpload')}</button>
            <button type="button" className="btn2" onClick={() => onAlternative('bookmarklet')}>{t('bookmarklet')}</button>
            <button type="button" className="btn2" onClick={() => onAlternative('screenshot')}>{t('altScreenshot')}</button>
            <button type="button" className="btn2" onClick={() => onAlternative('manual')}>{t('altManual')}</button>
          </div>
        </div>
      )}
    </div>
  );
}

// --- Paste-listing-text guidance + found-details summary ------------------

export function PasteTextSummary({text}: {text: string}) {
  const {t} = useTranslation();
  const lang = useStore((s) => s.lang);
  if (!text.trim()) return null;
  const summary = summarizePastedText(text);
  const labels: Record<string, string> = {
    title: t('title'), price: t('priceAmount'), bedrooms: t('bedrooms'), bathrooms: t('bathrooms'),
    area: t('areaValue'), phone: t('phone'), link: t('source'),
  };
  return (
    <div className="rounded-xl bg-brand-50 dark:bg-slate-800 p-3.5 mt-3" role="status">
      <p className="text-sm font-bold">
        {t('foundInText')} · {t('textSize', {words: fmtNum(summary.words, lang)})}
      </p>
      {summary.found.length ? (
        <ul className="mt-1.5 space-y-1 text-sm">
          {summary.found.map((f) => (
            <li key={f.key}><strong>{labels[f.key] || f.key}:</strong>{' '}
              <span className="break-words">{f.value}</span></li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-slate-500 dark:text-slate-400 mt-1">{t('foundNothing')}</p>
      )}
    </div>
  );
}

// --- Profile completeness indicator ---------------------------------------

export function ProfileCompleteness({profile}: {profile: any}) {
  const {t} = useTranslation();
  const lang = useStore((s) => s.lang);
  const {percent, missing} = profileCompleteness(profile);
  const labels: Record<string, string> = {
    name: t('companyName'), logo: t('logo'), phone: t('phone'), whatsapp: t('whatsapp'),
    email: t('email'), website: t('website'), address: t('address'), tagline: t('tagline'),
  };
  return (
    <div className="card !p-4 mb-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="font-bold">{t('profileCompleteness')}</p>
        <p className="font-extrabold text-brand-600">{fmtNum(percent, lang)}%</p>
      </div>
      <div className="h-2.5 rounded bg-slate-200 dark:bg-slate-700 mt-2" role="progressbar"
        aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}
        aria-label={t('profileCompleteness')}>
        <div className="h-full rounded bg-brand-600 transition-all" style={{width: `${percent}%`}} />
      </div>
      {missing.length > 0 ? (
        <p className="text-sm text-slate-500 dark:text-slate-400 mt-2">
          {t('profileIncomplete')} {missing.map((k) => labels[k] || k).join(', ')}.{' '}
          {(missing.includes('logo') || missing.includes('phone')) && t('addLogoPhoneHint')}
        </p>
      ) : (
        <p className="text-sm text-emerald-700 dark:text-emerald-300 mt-2">{t('profileComplete')}</p>
      )}
      {missing.length > 0 && (
        <Link to="/profile" className="text-brand-600 dark:text-brand-100 font-bold inline-block mt-1 min-h-[44px] leading-[44px]">
          {t('completeProfile')}
        </Link>
      )}
    </div>
  );
}
