import {useRef, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {ShieldCheck, Check, AlertTriangle, Loader2, Replace, Sparkles, GraduationCap, X} from 'lucide-react';
import {api, errToast} from '../lib/api';
import {fmtNum} from '../lib/utils';
import {
  checkerCounts, deriveCheckerState, filterCounts, replaceMatchVerdict,
  type CheckerFilter, type CheckerStatus,
} from '../lib/checker';
import {AuthImg} from './authimg';

// Image Quality & Watermark Checker (Track F).
//
// Backend contract (documented, mock-guarded in lib/checker.ts):
// per photo wm_status / wm_class / wm_confidence / replacement /
// enhanced; POST /images/{id}/replace-original (multipart file, or
// JSON {candidate_id}) returning {image, match_confidence} and a 422
// with code low_match when the photo does not match; PATCH
// /images/{id} {enhanced}. Where the server does not support an action
// yet (404/405, or the field missing from the reply) the panel hides
// itself instead of showing a dead feature — no fake buttons, and no
// "not available on this server" panels.
// "Teach this logo": remove-teaching uses the existing old-logo
// template endpoint (POST /watermark/old-logo/extract with image_id);
// keep-teaching tries PATCH {wm_class:'own_branding'} and falls back
// to an honest on-device mark when the server cannot store it yet.

const isMissing = (e: any) => e?.status === 404 || e?.status === 405;

// Consistent progress math (Agent B): clamped 0..100, never NaN, shared
// by the checker bar and tests. Cancel buttons below abort the actual
// request (AbortController) or call the parent's job-cancel handler.
export function progressPercent(done: number, total: number): number {
  if (!total || total <= 0) return 0;
  return Math.max(0, Math.min(100, Math.round((done / total) * 100)));
}

const CHIP_KEY: Record<CheckerStatus, string> = {
  clean: 'chipClean', replaced: 'chipReplaced',
  watermarked_cleaned: 'chipWatermarkedCleaned',
  manual_review: 'chipWatermarkedReview',
  own_branding: 'chipOwnBranding', processing: 'chipProcessing',
  unchecked: 'chipUnchecked',
};
const CHIP_CLASS: Record<CheckerStatus, string> = {
  clean: 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900 dark:text-emerald-100',
  replaced: 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900 dark:text-emerald-100',
  watermarked_cleaned: 'bg-teal-100 text-teal-800 dark:bg-teal-900 dark:text-teal-100',
  manual_review: 'bg-amber-100 text-amber-800 dark:bg-amber-900 dark:text-amber-100',
  own_branding: 'bg-sky-100 text-sky-800 dark:bg-sky-900 dark:text-sky-100',
  processing: 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300',
  unchecked: 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300',
};
const CLASS_KEY = {platform: 'classPlatform', own_branding: 'classOwnBranding', uncertain: 'classUncertain'} as const;

export function CheckerStatusChip({img, lang}: {img: any; lang: string}) {
  const {t} = useTranslation();
  const s = deriveCheckerState(img);
  return (
    <span className="inline-flex flex-wrap items-center gap-1.5" data-checker-status={s.status}>
      <span className={`badge ${CHIP_CLASS[s.status]} !py-1 !px-2`} role="status">
        {s.status === 'processing' && <Loader2 size={12} className="animate-spin me-1" aria-hidden />}
        {s.status === 'manual_review' && <AlertTriangle size={12} className="me-1" aria-hidden />}
        {t(CHIP_KEY[s.status])}
        {s.confidencePct != null && (s.status === 'watermarked_cleaned' || s.status === 'manual_review')
          ? ` · ${t('surePercent', {percent: fmtNum(s.confidencePct, lang)})}` : ''}
      </span>
      {s.wmClass !== 'none' && s.status !== 'own_branding' && (
        <span className="badge bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300 !py-1 !px-2">
          {t(CLASS_KEY[s.wmClass])}
        </span>
      )}
      {s.enhanced && (
        <span className="badge bg-violet-100 text-violet-800 dark:bg-violet-900 dark:text-violet-100 !py-1 !px-2">
          <Sparkles size={12} className="me-1" aria-hidden />{t('chipEnhanced')}
        </span>
      )}
    </span>
  );
}

export function CheckerSection({images, lang, filter, onFilter, enhance, onEnhance, enhanceNote, onCancel, cancelling}: {
  images: any[]; lang: string;
  filter: CheckerFilter; onFilter: (f: CheckerFilter) => void;
  enhance: boolean; onEnhance: (v: boolean) => void; enhanceNote?: string;
  onCancel?: () => void; cancelling?: boolean;
}) {
  const {t} = useTranslation();
  const c = checkerCounts(images);
  const fc = filterCounts(images);
  const preview = (images || []).find((x: any) => x.thumb_url || x.url);
  const stats: [string, number][] = [
    ['statTotal', c.total], ['statClean', c.clean], ['statWatermarked', c.watermarked],
    ['statReplacement', c.replacementNeeded], ['statReview', c.needsReview],
  ];
  const tabs: [CheckerFilter, string][] = [
    ['all', 'filterAll'], ['clean', 'filterClean'],
    ['watermarked', 'filterWatermarked'], ['manual_review', 'filterReview'],
  ];
  return (
    <div className="card !p-4" data-testid="checker-section">
      <div className="flex items-start gap-3">
        <ShieldCheck className="text-brand-600 shrink-0 mt-0.5" size={22} aria-hidden />
        <div className="flex-1 min-w-0">
          <h3 className="font-bold">{t('checkerTitle')}</h3>
          <p className="text-sm text-slate-500 dark:text-slate-400 mt-0.5">{t('checkerHelp')}</p>
        </div>
      </div>

      <div className="flex flex-wrap gap-1.5 mt-3" aria-label={t('checkerTitle')}>
        {stats.map(([k, v]) => (
          <span key={k} className="badge bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-200 !py-1.5 !px-2.5"
            data-stat={k}>
            {t(k)}: <strong className="ms-1">{fmtNum(v, lang)}</strong>
          </span>
        ))}
      </div>

      {c.processing > 0 ? (
        <div className="mt-3">
          <p className="text-sm font-semibold" role="status">
            {t('checkerProgress', {done: fmtNum(c.done, lang), total: fmtNum(c.total, lang)})}
          </p>
          <div className="h-2.5 rounded bg-slate-200 dark:bg-slate-700 mt-1.5" role="progressbar"
            aria-valuemin={0} aria-valuemax={100}
            aria-valuenow={progressPercent(c.done, c.total)}
            aria-label={t('checkerProgress', {done: c.done, total: c.total})}>
            <div className="h-full rounded bg-brand-600 transition-all"
              style={{width: `${progressPercent(c.done, c.total)}%`}} />
          </div>
          {onCancel && (
            <button type="button" className="btn2 mt-2" disabled={!!cancelling}
              onClick={onCancel}>
              <X size={15} aria-hidden />{cancelling ? t('loading') : t('cancelJob')}
            </button>
          )}
        </div>
      ) : c.total > 0 && c.done >= c.total && (
        <p className="text-sm font-semibold text-emerald-700 dark:text-emerald-300 mt-3" role="status">
          {t('checkerAllDone')}
        </p>
      )}

      <div className="flex flex-wrap gap-2 mt-3" role="group" aria-label={t('checkerTitle')}>
        {tabs.map(([k, label]) => (
          <button key={k} type="button" aria-pressed={filter === k}
            className={filter === k ? 'btn !px-3' : 'btn2 !px-3'} onClick={() => onFilter(k)}>
            {t(label)} ({fmtNum(fc[k], lang)})
          </button>
        ))}
      </div>

      <div className="mt-4 rounded-xl ring-1 ring-slate-200 dark:ring-slate-700 p-3">
        <label className="flex items-center gap-3 min-h-[44px] cursor-pointer font-semibold">
          <input type="checkbox" className="h-6 w-6 shrink-0" checked={enhance}
            onChange={(e) => onEnhance(e.target.checked)} />
          <Sparkles size={18} className="text-brand-600 shrink-0" aria-hidden />
          {t('enhanceTitle')}
        </label>
        <p className="text-sm text-slate-500 dark:text-slate-400 mt-0.5">{t('enhanceHelp')}</p>
        {enhance && preview && (
          <div className="grid grid-cols-2 gap-2 mt-2" dir="ltr">
            <figure>
              <AuthImg src={preview.thumb_url || preview.url} alt={t('before')}
                className="w-full h-28 object-cover rounded-xl bg-slate-100 dark:bg-slate-800" />
              <figcaption className="text-xs font-semibold mt-1">{t('before')}</figcaption>
            </figure>
            <figure>
              <AuthImg src={preview.enhanced_url || preview.thumb_url || preview.url} alt={t('after')}
                className="w-full h-28 object-cover rounded-xl bg-slate-100 dark:bg-slate-800"
                style={preview.enhanced_url ? undefined : {filter: 'brightness(1.08) contrast(1.06) saturate(1.05)'}} />
              <figcaption className="text-xs font-semibold mt-1">{t('after')}</figcaption>
            </figure>
          </div>
        )}
        {enhance && <p className="text-xs text-slate-500 dark:text-slate-400 mt-2" role="status">{t('enhancePreviewNote')}</p>}
        {enhanceNote && <p className="text-sm text-amber-700 dark:text-amber-300 mt-1" role="status">{enhanceNote}</p>}
      </div>
    </div>
  );
}

export function ReplaceOriginalPanel({img, lang, onImageChange}: {
  img: any; lang: string; onImageChange: (img: any) => void;
}) {
  const {t} = useTranslation();
  const s = deriveCheckerState(img);
  const fileRef = useRef<HTMLInputElement>(null);
  const [phase, setPhase] = useState<'idle' | 'busy' | 'done' | 'low' | 'unavailable' | 'cancelled'>('idle');
  const ctrlRef = useRef<AbortController | null>(null);
  const [matchPct, setMatchPct] = useState<number | null>(s.matchConfidencePct);

  const applyResult = (d: any) => {
    const merged = {...img, ...(d?.image || d || {})};
    const verdict = replaceMatchVerdict(d?.match_confidence ?? merged?.replacement?.match_confidence);
    if (verdict === 'low' && !merged?.replaced && !merged?.replacement?.applied) {
      setPhase('low'); return;
    }
    const conf=d?.match_confidence ?? merged?.replacement?.match_confidence;setMatchPct((p) => p ?? (typeof conf==='number' ? Math.round(conf<=1?conf*100:conf) : null));
    onImageChange({...merged, replaced: true, wm_status: 'clean',
      replacement: {...(merged.replacement || {}), applied: true, available: false}});
    setPhase('done');
  };

  const send = async (body: any, json = false) => {
    setPhase('busy');
    const ctrl = new AbortController(); ctrlRef.current = ctrl;
    try {
      const d = await api(`/images/${img.id}/replace-original`,
        {method: 'POST', body: json ? JSON.stringify(body) : body, signal: ctrl.signal});
      if (ctrl.signal.aborted) { setPhase('cancelled'); return; }
      applyResult(d);
    } catch (e: any) {
      if (ctrl.signal.aborted) setPhase('cancelled');
      else if (isMissing(e)) setPhase('unavailable');
      else if (e?.status === 422 || e?.code === 'low_match') setPhase('low');
      else { setPhase('idle'); errToast(e); }
    }
  };

  const onFile = (f: File | undefined) => {
    if (!f) return;
    if (!confirm(t('replaceConfirm'))) return;
    const fd = new FormData(); fd.append('file', f);
    send(fd);
  };

  if (phase === 'unavailable') return null; // dead on this server: hide, don't advertise
  if (!s.needsReplacement && (phase === 'idle' || phase === 'cancelled')) return null;
  return (
    <div className="mt-3 rounded-xl ring-1 ring-slate-200 dark:ring-slate-700 p-3" data-testid="replace-panel">
      <p className="font-bold text-sm flex items-center gap-1.5">
        <Replace size={15} aria-hidden />{t('replaceTitle')}
      </p>
      <p className="text-sm text-slate-500 dark:text-slate-400 mt-1">{t('replaceHelp')}</p>
      {matchPct != null && phase !== 'low' && (
        <p className="text-sm font-semibold text-emerald-700 dark:text-emerald-300 mt-1" role="status">
          {t('replaceMatch', {percent: fmtNum(matchPct, lang)})}
        </p>
      )}
      {phase === 'done' && (
        <p className="text-sm font-semibold text-emerald-700 dark:text-emerald-300 mt-2" role="status">
          <Check size={15} className="inline me-1" aria-hidden />{t('replaceDone')}
        </p>
      )}
      {phase === 'low' && (
        <p className="text-sm font-semibold text-amber-700 dark:text-amber-300 mt-2" role="alert">{t('replaceLowMatch')}</p>
      )}
      {phase !== 'done' && (
        <div className="flex flex-wrap gap-2 mt-2">
          {s.replacementAvailable && img?.replacement?.candidate_id && (
            <button type="button" className="btn !px-3" disabled={phase === 'busy'}
              onClick={() => send({candidate_id: img.replacement.candidate_id}, true)}>
              {phase === 'busy' ? <Loader2 size={15} className="animate-spin" aria-hidden /> : <Replace size={15} aria-hidden />}
              {t('replaceUseSuggested')}
            </button>
          )}
          <button type="button" className="btn2 !px-3" disabled={phase === 'busy'}
            onClick={() => fileRef.current?.click()}>
            {phase === 'busy' ? t('replaceChecking') : t('replaceBtn')}
          </button>
          {phase === 'busy' && (
            <button type="button" className="btn2 !px-3"
              onClick={() => ctrlRef.current?.abort()}>
              <X size={15} aria-hidden />{t('cancelJob')}
            </button>
          )}
          <input ref={fileRef} type="file" accept="image/*" className="sr-only"
            aria-label={t('replaceChoose')}
            onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; onFile(f); }} />
        </div>
      )}
    </div>
  );
}

export function TeachLogoPanel({img, onImageChange}: {
  img: any; onImageChange: (img: any) => void;
}) {
  const {t} = useTranslation();
  const s = deriveCheckerState(img);
  const [busy, setBusy] = useState('');
  const [note, setNote] = useState('');
  const [hidden, setHidden] = useState(false);
  const ctrlRef = useRef<AbortController | null>(null);

  const teachRemove = async () => {
    setBusy('remove'); setNote('');
    const ctrl = new AbortController(); ctrlRef.current = ctrl;
    try {
      const fd = new FormData(); fd.append('image_id', String(img.id));
      await api('/watermark/old-logo/extract', {method: 'POST', body: fd, signal: ctrl.signal});
      if (ctrl.signal.aborted) return;
      setNote(t('teachRemoveDone'));
    } catch (e: any) {
      if (ctrl.signal.aborted) return;
      if (isMissing(e)) setHidden(true);
      else if (e?.status === 422 || e?.code === 'logo_not_found') setNote(t('teachFailed'));
      else errToast(e);
    } finally { setBusy(''); }
  };

  const teachKeep = async () => {
    setBusy('keep'); setNote('');
    const ctrl = new AbortController(); ctrlRef.current = ctrl;
    try {
      const d = await api(`/images/${img.id}`,
        {method: 'PATCH', body: JSON.stringify({wm_class: 'own_branding'}), signal: ctrl.signal});
      if (ctrl.signal.aborted) return;
      const merged = {...img, ...(d?.image || d || {})};
      if (merged.wm_class === 'own_branding') {
        onImageChange(merged); setNote(t('teachKeepDone'));
      } else {
        // Server cannot store keep-marks: keep the local mark for this
        // brochure and hide the panel instead of advertising a dead
        // server feature.
        onImageChange({...img, wm_class: 'own_branding'});
        setNote(t('teachKeepLocal'));
      }
    } catch (e: any) {
      if (ctrl.signal.aborted) return;
      if (isMissing(e)) {
        onImageChange({...img, wm_class: 'own_branding'});
        setNote(t('teachKeepLocal'));
      } else errToast(e);
    } finally { setBusy(''); }
  };

  if (hidden) return null;
  if (!(s.watermarked || s.wmClass === 'uncertain' || s.status === 'manual_review')) return null;
  return (
    <div className="mt-3 rounded-xl ring-1 ring-slate-200 dark:ring-slate-700 p-3" data-testid="teach-panel">
      <p className="font-bold text-sm flex items-center gap-1.5">
        <GraduationCap size={15} aria-hidden />{t('teachTitle')}
      </p>
      <p className="text-sm text-slate-500 dark:text-slate-400 mt-1">{t('teachHelp')}</p>
      <div className="flex flex-wrap gap-2 mt-2">
        <button type="button" className="btn2 !px-3" disabled={!!busy} onClick={teachRemove}>
          {busy === 'remove' && <Loader2 size={15} className="animate-spin" aria-hidden />}{t('teachRemove')}
        </button>
        <button type="button" className="btn2 !px-3" disabled={!!busy} onClick={teachKeep}>
          {busy === 'keep' && <Loader2 size={15} className="animate-spin" aria-hidden />}{t('teachKeep')}
        </button>
        {!!busy && (
          <button type="button" className="btn2 !px-3"
            onClick={() => ctrlRef.current?.abort()}>
            <X size={15} aria-hidden />{t('cancelJob')}
          </button>
        )}
      </div>
      {note && <p className="text-sm font-semibold text-emerald-700 dark:text-emerald-300 mt-2" role="status">{note}</p>}
    </div>
  );
}
