import {useEffect, useRef, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {
  AlertTriangle, Bookmark, Camera, ClipboardPaste, Loader2, Upload,
} from 'lucide-react';
import {api, pollJob} from '../lib/api';
import {useStore} from '../lib/store';
import {fmtNum} from '../lib/utils';
import {
  classifySmartFile, classifySmartInput, extractImageLinksFromHtml,
  readRichClipboard, type SmartInput,
} from '../lib/repair';
import type {AlternativeKind} from './extraction';

// Friend prompt 2026-12-26 B + UI/UX, corrected by Waleed's PC test
// 2026-12-27 ("blocked before searching"): one Add-property screen.
// The big box auto-detects link / listing text / page HTML / capture
// JSON / dropped file and routes it. A policy-blocked site link
// (Zameen, Graana, OLX, PropertyOnline) is NOT refused on paste:
// pressing Start/Read first shows an honest Searching attempt -- the
// link really is submitted and the server checks whether direct
// reading is allowed (it never fetches a terms-blocked site, no
// bypass) -- and only then the blocked message with one-tap working
// methods. The method tabs stay below as the secondary route.

export function BlockedLinkNotice({site, onAlternative}: {
  site: string;
  onAlternative?: (k: AlternativeKind) => void;
}) {
  const {t} = useTranslation();
  return (
    <div className="rounded-2xl ring-2 ring-amber-400 dark:ring-amber-500 bg-amber-50 dark:bg-amber-900/30 p-4 mt-3"
      role="alert" data-testid="blocked-link-notice">
      <p className="font-extrabold flex items-start gap-2">
        <AlertTriangle size={20} className="shrink-0 mt-0.5 text-amber-600" aria-hidden />
        {t('blockedLinkTitle', {site})}
      </p>
      <p className="text-sm mt-1.5">{t('blockedLinkBody')}</p>
      {onAlternative && (
        <div className="flex flex-col sm:flex-row flex-wrap gap-2 mt-3">
          <button type="button" className="btn" onClick={() => onAlternative('bookmarklet')}>
            <Bookmark size={16} />{t('blockedUseSendOpen')}
          </button>
          <button type="button" className="btn2" onClick={() => onAlternative('paste')}>
            <ClipboardPaste size={16} />{t('blockedUsePasteText')}
          </button>
          <button type="button" className="btn2" onClick={() => onAlternative('upload')}>
            <Upload size={16} />{t('blockedUseUpload')}
          </button>
          <button type="button" className="btn2" onClick={() => onAlternative('screenshot')}>
            <Camera size={16} />{t('blockedUseScreenshot')}
          </button>
        </div>
      )}
    </div>
  );
}

/** Honest attempt state shown first when Start/Read is pressed on a
 * link whose site may refuse direct reading. */
export function SearchingLinkNotice({site, job, onCancel}: {
  site: string; job?: any; onCancel?: () => void;
}) {
  const {t} = useTranslation();
  const lang = useStore((s) => s.lang);
  const pct = job?.progress ? Math.min(100, Math.round(job.progress)) : null;
  return (
    <div className="rounded-2xl ring-2 ring-brand-400 dark:ring-brand-500 bg-brand-50 dark:bg-slate-800 p-4 mt-3"
      role="status" aria-live="polite" data-testid="searching-link-notice">
      <p className="font-extrabold flex items-start gap-2">
        <Loader2 size={20} className="shrink-0 mt-0.5 animate-spin text-brand-600" aria-hidden />
        {t('searchingLinkTitle', {site})}
        {pct != null && <> ({fmtNum(pct, lang)}%)</>}
      </p>
      <p className="text-sm mt-1.5">{t('searchingLinkBody', {site})}</p>
      <div className="h-2.5 rounded bg-slate-200 dark:bg-slate-700 mt-2"
        role="progressbar" aria-valuemin={0} aria-valuemax={100}
        aria-valuenow={pct ?? undefined} aria-label={t('searchingLinkTitle', {site})}>
        {pct != null
          ? <div className="h-full rounded bg-brand-600 transition-all"
              style={{width: `${pct}%`}} />
          : <div className="h-full w-full rounded bg-brand-600/60 animate-pulse" />}
      </div>
      {job?.status === 'queued' && job?.queue_position > 0 && (
        <p className="text-xs text-slate-500 mt-1.5">
          {t('queuePosition', {n: fmtNum(job.queue_position, lang)})}
        </p>)}
      {job?.id && onCancel && (
        <button type="button" className="btn2 mt-2" onClick={onCancel}>
          {t('cancelJob')}
        </button>)}
    </div>
  );
}

export type LinkAttemptPhase = 'idle' | 'searching' | 'blocked' | 'failed';

/** Searching-first attempt for a possibly-blocked link.
 *
 * attempt(url) submits the link to the server's extract job and
 * waits for its verdict: the server checks the site's terms/robots
 * before any fetch, so a terms-blocked site is refused without ever
 * being fetched. The Searching state stays visible at least ~1.1s
 * so the user can actually see the attempt happen before the
 * refusal. Returns 'blocked' | 'done' | 'failed' | 'stale'. */
export function useBlockedLinkAttempt() {
  const [phase, setPhase] = useState<LinkAttemptPhase>('idle');
  const [job, setJob] = useState<any>(null);
  const tokenRef = useRef(0);
  const jobIdRef = useRef<string | null>(null);
  useEffect(() => () => { tokenRef.current += 1; }, []);
  const reset = () => { tokenRef.current += 1; setPhase('idle'); setJob(null); };
  const cancel = async () => {
    if (!jobIdRef.current) return;
    try {
      await api(`/jobs/${jobIdRef.current}/cancel`,
        {method: 'POST', body: '{}'});
    } catch { /* poll will surface the cancelled state */ }
  };
  // Returns the finished job too: callers must REUSE its property
  // instead of submitting the same link a second time.
  const attempt = async (url: string, mergeIntoPropertyId?: string):
      Promise<{outcome: string; job?: any}> => {
    const token = ++tokenRef.current;
    setPhase('searching'); setJob(null);
    const started = Date.now();
    const settle = async (next: LinkAttemptPhase, outcome: string,
                          doneJob?: any) => {
      const wait = Math.max(0, 1100 - (Date.now() - started));
      if (wait) await new Promise((r) => setTimeout(r, wait));
      if (tokenRef.current !== token) return {outcome: 'stale'};
      setPhase(next);
      return {outcome, job: doneJob};
    };
    try {
      const d = await api('/extract/url',
        {method: 'POST', body: JSON.stringify(
          {url, merge_into_property_id: mergeIntoPropertyId || undefined})});
      let doneJob = d;
      if (d?.job_id) {
        jobIdRef.current = d.job_id;
        setJob({id: d.job_id, status: 'queued',
          queue_position: d.queue_position, progress: 0});
        doneJob = await pollJob(d.job_id, setJob);
      }
      return settle('idle', 'done', doneJob);
    } catch (err: any) {
      if (err?.code === 'cancelled') return settle('idle', 'cancelled');
      const blocked = err?.code === 'access_restricted'
        || err?.extraction?.block_type === 'site_terms'
        || err?.extraction?.status === 'access_restricted'
        || /blocks direct|access restricted|terms do not allow/i
          .test(String(err?.message || ''));
      return blocked ? settle('blocked', 'blocked')
        : settle('failed', 'failed');
    } finally {
      jobIdRef.current = null;
    }
  };
  return {phase, attempt, reset, cancel, job,
    searching: phase === 'searching'};
}

/** Plain note on every link box: press Start/Read and we search and
 * check whether the site allows direct reading; if it refuses, the
 * one-click "Send open page" route is shown. No refusal is shown
 * before the user has pressed Start/Read (PC test 2026-12-27). */
export function LinkRefusedNote() {
  const {t} = useTranslation();
  return (
    <p className="text-sm rounded-xl bg-amber-50 dark:bg-amber-900/30 p-3 mb-3"
      data-testid="link-refused-note">{t('linkRefusedNote')}</p>
  );
}

export type SmartRoute =
  | {kind: 'link'; url: string; job?: any}
  | {kind: 'text'; content: string}
  | {kind: 'html'; content: string; imageLinks: string[]}
  | {kind: 'capture-json'; content: string};

export function SmartAddBox({busy, disabled, initialValue = '', onRoute, onFiles, onAlternative, onBlockedLink, mergeIntoPropertyId}: {
  busy?: boolean;
  disabled?: boolean;
  /** Prefilled link/text (dashboard link box, phone share target). */
  initialValue?: string;
  onRoute: (route: SmartRoute) => void;
  /** Dropped/chosen files (saved page, capture JSON, screenshots). */
  onFiles: (files: File[]) => void;
  onAlternative: (k: AlternativeKind) => void;
  /** Keep the blocked link as the source for paste/upload routes. */
  onBlockedLink?: (url: string) => void;
  /** Add-more-details merge target for the searching attempt. */
  mergeIntoPropertyId?: string;
}) {
  const {t} = useTranslation();
  const lang = useStore((s) => s.lang);
  const [value, setValue] = useState(initialValue);
  const [note, setNote] = useState('');
  const [noteIsError, setNoteIsError] = useState(false);
  const [drag, setDrag] = useState(false);
  const boxRef = useRef<HTMLTextAreaElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const detected: SmartInput = classifySmartInput(value);
  const blocked = detected.kind === 'blocked-link';
  const {phase, attempt, reset: resetAttempt, searching, job, cancel} =
    useBlockedLinkAttempt();

  const say = (msg: string, isError = false) => { setNote(msg); setNoteIsError(isError); };

  const setContent = (content: string) => {
    resetAttempt();
    setValue(content);
    const d = classifySmartInput(content);
    if (d.kind === 'blocked-link' && d.url) onBlockedLink?.(d.url);
  };

  const routeFiles = (files: File[]) => {
    if (!files.length) return;
    const kinds = files.map((f) => classifySmartFile(f));
    if (kinds.every((k) => k === 'unknown')) {
      say(t('smartUnknownFile'), true);
      return;
    }
    if (kinds.includes('unknown')) say(t('smartUnknownFile'), true); else say('');
    onFiles(files.filter((_, i) => kinds[i] !== 'unknown'));
  };

  // Rich paste (Ctrl+V / long-press): keep the copied page's HTML so its
  // photo links survive; a copied screenshot goes to screenshot reading.
  // Plain text pastes behave exactly as before.
  const onPaste = (e: React.ClipboardEvent) => {
    const files = [...(e.clipboardData?.files || [])]
      .filter((f) => f.type.startsWith('image/'));
    if (files.length) {
      e.preventDefault();
      say(t('smartImageRouted'));
      onFiles(files);
      return;
    }
    const html = e.clipboardData?.getData('text/html') || '';
    if (html.trim() && /<(img|a|div|p|h[1-6]|table|ul|section|article)\b/i.test(html)) {
      e.preventDefault();
      setContent(html);
      const count = extractImageLinksFromHtml(html).length;
      say(count
        ? t('smartRichPaste', {count: fmtNum(count, lang)})
        : t('smartRichNoPhotos'));
    }
  };

  // Paste button: navigator.clipboard.read() for rich HTML where the
  // browser allows it, honest fallback guidance where it does not.
  const pasteButton = async () => {
    try {
      const rich = await readRichClipboard();
      if (rich.imageFile) {
        say(t('smartImageRouted'));
        onFiles([rich.imageFile]);
        return;
      }
      if (rich.html && /<(img|a|div|p|h[1-6]|table|ul|section|article)\b/i.test(rich.html)) {
        setContent(rich.html);
        const count = extractImageLinksFromHtml(rich.html).length;
        say(count
          ? t('smartRichPaste', {count: fmtNum(count, lang)})
          : t('smartRichNoPhotos'));
        return;
      }
      if (rich.text) { setContent(rich.text); say(''); }
    } catch (err: any) {
      say(t(err?.message === 'clipboardEmpty'
        ? 'smartClipboardEmpty' : 'smartClipboardDenied'), true);
      boxRef.current?.focus();
    }
  };

  const start = () => {
    if (blocked && detected.url) {
      // Searching first: really submit the link for the allowed-read
      // check, show the attempt, then the blocked message + one-click
      // route. Never a refusal before searching.
      onBlockedLink?.(detected.url);
      const url = detected.url;
      void attempt(url, mergeIntoPropertyId).then(({outcome, job: doneJob}) => {
        if (outcome === 'done') onRoute({kind: 'link', url, job: doneJob});
      });
      return;
    }
    if (detected.kind === 'link' && detected.url) {
      onRoute({kind: 'link', url: detected.url});
    } else if (detected.kind === 'html') {
      onRoute({kind: 'html', content: value, imageLinks: detected.imageLinks || []});
    } else if (detected.kind === 'capture-json') {
      onRoute({kind: 'capture-json', content: value});
    } else if (detected.kind === 'text') {
      onRoute({kind: 'text', content: value});
    }
  };

  const detectedNote = !value.trim() ? ''
    : detected.kind === 'link' || blocked ? t('smartDetectedLink')
    : detected.kind === 'text' ? t('smartDetectedText')
    : detected.kind === 'html'
      ? t('smartDetectedHtml', {count: fmtNum(detected.imageLinks?.length || 0, lang)})
    : detected.kind === 'capture-json' ? t('smartDetectedCapture')
    : '';

  return (
    <div className="card" data-testid="smart-add">
      <h2 className="font-extrabold text-xl">{t('smartTitle')}</h2>
      <p className="text-sm text-slate-500 dark:text-slate-400 mt-1 mb-3">{t('smartHelp')}</p>
      <LinkRefusedNote />
      <div className={`rounded-2xl border-2 border-dashed p-2 transition-colors ${drag
        ? 'border-brand-600 bg-brand-50 dark:bg-slate-800'
        : 'border-slate-300 dark:border-slate-600'}`}
        onDragEnter={(e) => { e.preventDefault(); setDrag(true); }}
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node)) setDrag(false);
        }}
        onDrop={(e) => {
          e.preventDefault(); setDrag(false);
          if (!busy && !searching) routeFiles([...(e.dataTransfer.files || [])]);
        }}>
        <label className="label !text-base" htmlFor="smart-add-box">{t('smartTitle')}</label>
        <textarea id="smart-add-box" ref={boxRef} rows={5} dir="auto"
          className="input !text-base !py-3.5" placeholder={t('smartPlaceholder')}
          value={value} disabled={disabled || busy}
          onChange={(e) => { setContent(e.target.value); say(''); }}
          onPaste={onPaste} />
        <p className="text-sm text-slate-500 dark:text-slate-400 mt-1.5 px-1" role="status">
          {t('smartDropHere')}
        </p>
      </div>
      {detectedNote && phase !== 'blocked' && !searching && (
        <p className="text-sm font-semibold text-brand-700 dark:text-brand-100 mt-2" role="status">
          {detectedNote}
        </p>
      )}
      {note && (
        <p className={`text-sm mt-2 ${noteIsError
          ? 'text-red-600 dark:text-red-400 font-semibold'
          : 'text-brand-700 dark:text-brand-100'}`}
          role={noteIsError ? 'alert' : 'status'}>{note}</p>
      )}
      {searching && detected.site && (
        <SearchingLinkNotice site={detected.site} job={job}
          onCancel={cancel} />
      )}
      {phase === 'failed' && blocked && (
        <p className="text-sm mt-3 font-semibold text-red-600 dark:text-red-400"
          role="alert">{t('searchingLinkFailed')}</p>
      )}
      {phase === 'blocked' && blocked && detected.site && (
        <BlockedLinkNotice site={detected.site}
          onAlternative={(k) => {
            if (detected.url) onBlockedLink?.(detected.url);
            onAlternative(k);
          }} />
      )}
      <div className="flex flex-wrap gap-2 mt-3">
        <button type="button" className="btn2" disabled={disabled || busy} onClick={pasteButton}>
          <ClipboardPaste size={17} />{t('pasteBtn')}
        </button>
        <button type="button" className="btn2" disabled={busy}
          onClick={() => fileRef.current?.click()}>
          <Upload size={17} />{t('smartChooseFile')}
        </button>
        <button type="button" className="btn flex-1 sm:flex-none sm:px-8"
          disabled={disabled || busy || searching || !value.trim()} onClick={start}>
          {searching ? t('searchingBtn')
            : busy ? t('loading') : t('smartContinue')}
        </button>
      </div>
      <input ref={fileRef} type="file" multiple
        accept=".html,.htm,.mhtml,.mht,.json,image/*" className="sr-only"
        aria-label={t('smartChooseFile')}
        onChange={(e) => {
          const fs = [...(e.target.files || [])];
          e.target.value = '';
          routeFiles(fs);
        }} />
    </div>
  );
}
