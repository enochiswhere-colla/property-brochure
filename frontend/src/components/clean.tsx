import {useEffect, useRef, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {Eraser, Check, RotateCcw, AlertTriangle, Loader2, Download} from 'lucide-react';
import {useQuery, useQueryClient} from '@tanstack/react-query';
import {useStore} from '../lib/store';
import {api, errToast} from '../lib/api';
import {fmtNum} from '../lib/utils';
import {
  cleanStatusOf, cleanConfidencePct, isFlagged, RIGHTS_OPTIONS,
  type CleanChoice,
} from '../lib/repair';
import {AuthImg} from './authimg';

// Photo cleaning (logo/watermark removal) UI.
//
// Backend contract (workstream C, implemented): image objects carry
// clean_status (none|pending|cleaned|flagged|kept_original|failed),
// clean_confidence, clean_progress (0..1), cleaned_url, original_url,
// rights_status, rights_confirmed, rights_notice, auto_clean. Endpoints:
//   POST  /api/images/{id}/clean         start / redo cleaning (202)
//   POST  /api/images/{id}/use-cleaned   accept the cleaned copy (flagged)
//   POST  /api/images/{id}/keep-original keep the original photo
//   GET   /api/images/{id}/clean-status  progress + full image object
//   PATCH /api/images/{id} {rights_status|auto_clean}
// Cleaning only runs with confirmed reuse rights; without them the server
// checks for a logo and returns a rights notice, which we show plainly.
// Only a 404/405 from POST /clean itself means "this server has no
// cleaning" (older server build). A 404 from polling or patching one
// image (e.g. it was just deleted) must NOT brand the whole draft
// unavailable — and a restored unavailable flag is re-probed once on
// mount and cleared when the server answers. Failure reasons come from
// the server's clean_error_code and are shown localized, never raw.

export type CleanUiState = {
  autoClean: Record<string, boolean>;       // per-image toggle overrides
  choices: Record<string, CleanChoice>;     // flagged choice per image
  unavailable: boolean;                      // server has no cleaning yet
};

export const emptyCleanState = (): CleanUiState => ({autoClean: {}, choices: {}, unavailable: false});

const isMissingEndpoint = (e: any) => e?.status === 404 || e?.status === 405;
// A cleaned copy that damaged the photo (damage gate failed, e.g. Fast
// cleaning erased real objects) is Needs-review / not usable: it must
// never be offered or auto-applied as the cleaned choice.
export const cleanedNotUsable = (img: any) =>
  img?.damage_gate_pass === false
  || img?.clean_error_code === 'damaged_not_usable'
  || img?.wm_evidence?.clean_gate?.damaged === true;
const pctOf = (v: any) => {
  const n = Number(v);
  return isNaN(n) ? null : Math.min(100, Math.max(0, n <= 1 ? n * 100 : n));
};

export function BrochureCleanToggle({enabled, onChange, flagged, lang}: {
  enabled: boolean; onChange: (v: boolean) => void; flagged: number; lang: string;
}) {
  const {t} = useTranslation();
  return (
    <div className="card !p-4">
      <div className="flex items-start gap-3">
        <Eraser className="text-brand-600 shrink-0 mt-0.5" size={22} aria-hidden />
        <div className="flex-1 min-w-0">
          <h3 className="font-bold">{t('cleanTitle')}</h3>
          <p className="text-sm text-slate-500 dark:text-slate-400 mt-0.5">{t('cleanHelp')}</p>
          <label className="flex items-center gap-3 mt-3 min-h-[44px] cursor-pointer font-semibold">
            <input type="checkbox" className="h-6 w-6 shrink-0" checked={enabled}
              onChange={(e) => onChange(e.target.checked)} />
            {t('autoCleanAll')}
          </label>
          <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">{t('cleanNote')}</p>
          {flagged > 0 && (
            <p className="text-sm font-semibold text-amber-700 dark:text-amber-300 mt-2" role="alert">
              {t('flaggedCount', {count: fmtNum(flagged, lang)})}
            </p>
          )}
        </div>
      </div>
    </div>
  );
}


// One-click AI model setup, shown where photo cleaning happens
// (not only in Settings): hard logos need the model to disappear
// fully; without it Fast cleaning may leave a faint outline and
// the photo stays flagged. Honest progress from the setup job.
export function AiCleanCard() {
  const {t} = useTranslation();
  const lang = useStore((s: any) => s.lang);
  const online = useStore((s: any) => s.online);
  const qc = useQueryClient();
  const q = useQuery({queryKey: ['ai-clean-status'],
    queryFn: () => api('/watermark/ai-status'),
    refetchInterval: (query: any) => {
      const st = query.state.data?.setup_status;
      return (st === 'queued' || st === 'running') ? 2000 : false;
    }});
  const d: any = q.data || {};
  const busy = d.setup_status === 'queued' || d.setup_status === 'running';
  const pct = Math.round((d.setup_progress || 0) * 100);
  const download = async () => {
    try {
      await api('/watermark/ai-setup', {method: 'POST', body: '{}'});
      qc.invalidateQueries({queryKey: ['ai-clean-status']});
    } catch (e) { errToast(e); }
  };
  if (q.isLoading) return null;
  // No such endpoint / no cleaning engine on this server: hide the card
  // instead of showing a dead feature. A plain load error keeps Retry.
  if (q.isError && ((q.error as any)?.status === 404 || (q.error as any)?.status === 405)) return null;
  if (d.engine_available === false) return null;
  // Models ship inside the installer: when ready there is no
  // setup/download card at all -- cleaning just works. A bundled copy
  // never prompts a download (download_needed=false from the server);
  // bundled-but-broken is a reinstall, shown below without a button.
  if (d.model_ready && !busy) return null;
  const downloadNeeded = d.download_needed === true && !d.bundled;
  return (
    <section className="card" aria-label={t('aiCleanTitle')}>
      <h3 className="font-bold mb-1">{t('aiCleanTitle')}</h3>
      <p className="text-sm text-slate-500 dark:text-slate-400">
        {t('aiCleanHelp', {size: fmtNum(Math.round(d.model_expected_size_mb || 225), lang)})}
      </p>
      {q.isError
        ? <p className="text-sm mt-3" role="alert">{t('loadError')}{' '}
            <button className="btn2 !px-3" onClick={() => q.refetch()}>{t('retry')}</button></p>
        : <>
              <p className="text-sm font-semibold mt-3" role="status">
                {d.model_ready ? t('aiCleanReady') : t('aiCleanNotReady')}
              </p>
              <p className="text-sm text-slate-500 dark:text-slate-400 mt-1">{t('aiFastWorks')}</p>
              {!d.runtime_available && (
                <p className="text-sm text-amber-700 dark:text-amber-300 mt-2" role="alert">{t('aiRuntimeMissing')}</p>)}
              {busy && (
                <div className="mt-3">
                  <div className="h-2.5 rounded bg-slate-200 dark:bg-slate-700" role="progressbar"
                    aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}
                    aria-label={t('aiDownloading', {percent: fmtNum(pct, lang)})}>
                    <div className="h-full rounded bg-brand-600 transition-all"
                      style={{width: `${Math.max(pct, 3)}%`}} />
                  </div>
                  <p className="text-sm mt-1" role="status">
                    {t('aiDownloading', {percent: fmtNum(pct, lang)})}
                  </p>
                </div>)}
              {d.setup_status === 'failed' && d.setup_error && (
                <p className="text-sm text-amber-700 dark:text-amber-300 mt-2" role="alert">{d.setup_error}</p>)}
              {d.bundled && !d.model_ready && (
                <p className="text-sm text-amber-700 dark:text-amber-300 mt-2" role="alert">
                  {d.first_cleaning_message || t('aiRuntimeMissing')}
                </p>)}
              {downloadNeeded && (
                <button className="btn mt-3 min-h-[44px]" disabled={!online || busy || !d.runtime_available}
                  title={!online ? t('onlineOnly') : ''} onClick={download}>
                  <Download size={16} />{t('aiDownload')}
                </button>)}
            </>}
    </section>
  );
}

function BeforeAfter({img}: {img: any}) {
  const {t} = useTranslation();
  const [pos, setPos] = useState(50);
  const before = img.original_url || img.url;
  const after = img.cleaned_url;
  if (!after || !before) return null;
  return (
    <div className="mt-2">
      <div className="relative h-44 rounded-xl overflow-hidden bg-slate-100 dark:bg-slate-800" dir="ltr">
        <AuthImg src={after} alt={t('after')} className="absolute inset-0 w-full h-full object-cover" />
        <div className="absolute inset-0 overflow-hidden" style={{clipPath: `inset(0 ${100-pos}% 0 0)`}}>
          <AuthImg src={before} alt={t('before')} className="absolute inset-0 w-full h-full object-cover" />
        </div>
        <span className="absolute top-2 start-2 badge bg-black/60 text-white">{t('before')}</span>
        <span className="absolute top-2 end-2 badge bg-black/60 text-white">{t('after')}</span>
        <span aria-hidden className="absolute inset-y-0 w-0.5 bg-white shadow" style={{left: `${pos}%`}} />
      </div>
      <label className="label mt-2">{t('comparePhotos')}
        <input type="range" min={0} max={100} value={pos} aria-label={t('comparePhotos')}
          className="w-full min-h-[44px]" onChange={(e) => setPos(Number(e.target.value))} />
      </label>
      <div className="flex gap-2">
        <button type="button" className={pos === 100 ? 'btn !px-3' : 'btn2 !px-3'} onClick={() => setPos(100)}>{t('before')}</button>
        <button type="button" className={pos === 0 ? 'btn !px-3' : 'btn2 !px-3'} onClick={() => setPos(0)}>{t('after')}</button>
      </div>
    </div>
  );
}

export function ImageCleanPanel({img, lang, autoCleanAll, state, onState, onImageChange}: {
  img: any; lang: string; autoCleanAll: boolean;
  state: CleanUiState; onState: (s: CleanUiState) => void;
  onImageChange: (img: any) => void;
}) {
  const {t} = useTranslation();
  const [progress, setProgress] = useState<number | null>(pctOf(img.clean_progress));
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [pollFailed, setPollFailed] = useState(false);
  const pollRef = useRef<number | null>(null);
  const status = cleanStatusOf(img);
  const pct = cleanConfidencePct(img);
  const perImage = state.autoClean[String(img.id)] ?? img.auto_clean ?? true;
  const effective = autoCleanAll && perImage;
  const choice = state.choices[String(img.id)];
  const rightsConfirmed = !!img.rights_confirmed
    || ['own', 'partner', 'permission', 'licensed'].includes(img.rights_status || '');

  const stopPoll = () => { if (pollRef.current) { window.clearInterval(pollRef.current); pollRef.current = null; } };

  const applyStatus = (d: any) => {
    const merged = {...img, ...(d?.image || {})};
    if (d?.status) merged.clean_status = d.status;
    if (d?.confidence != null) merged.clean_confidence = d.confidence;
    if (d?.error_code != null) merged.clean_error_code = d.error_code;
    if (d?.error != null) merged.clean_error = d.error;
    setProgress(pctOf(d?.progress ?? merged.clean_progress));
    if (d?.rights_notice || merged.rights_notice) setNotice(d?.rights_notice || merged.rights_notice);
    onImageChange(merged);
    return merged;
  };

  const autoStartedRef = useRef(false);
  const choicesRef = useRef(state.choices);
  choicesRef.current = state.choices;
  const poll = () => {
    stopPoll();
    pollRef.current = window.setInterval(async () => {
      try {
        const d = await api(`/images/${img.id}/clean-status`);
        const merged = applyStatus(d);
        const st = cleanStatusOf(merged);
        if (st !== 'pending') {
          stopPoll(); setBusy(false);
          // Detection-only pass finished without cleaning (rights were
          // confirmed after it started): kick off the real clean once.
          const rightsOk = !!merged.rights_confirmed
            || ['own', 'partner', 'permission', 'licensed'].includes(merged.rights_status || '');
          if ((st === 'none' || st === 'failed') && effective && rightsOk && !autoStartedRef.current) {
            autoStartedRef.current = true;
            startClean();
          }
          if (st === 'flagged' && merged.cleaned_url && !cleanedNotUsable(merged)
              && choicesRef.current[String(img.id)] === 'cleaned') {
            // The user already chose the cleaned photo; apply it now that
            // the cleaned copy exists.
            useCleaned();
          }
        }
      } catch (e: any) {
        // A poll failure (image deleted, brief network drop) is not proof
        // the server lacks cleaning: stop polling and offer a re-check
        // instead of leaving the photo pending forever.
        stopPoll(); setBusy(false); setPollFailed(true);
      }
    }, 1500);
  };

  useEffect(() => () => stopPoll(), []); // eslint-disable-line
  useEffect(() => { if (status === 'pending' && !state.unavailable) poll(); }, [status]); // eslint-disable-line
  // A draft restored with unavailable=true may be stale (older server, one
  // transient 404): probe once and clear the flag when the server answers.
  const probedRef = useRef(false);
  useEffect(() => {
    if (!state.unavailable || probedRef.current) return;
    probedRef.current = true;
    api(`/images/${img.id}/clean-status`)
      .then((d) => { onState({...state, unavailable: false}); applyStatus(d); })
      .catch(() => { /* still unreachable: keep the honest notice */ });
  }, [state.unavailable]); // eslint-disable-line

  const startClean = async () => {
    setBusy(true);
    try {
      const d = await api(`/images/${img.id}/clean`, {method: 'POST', body: '{}'});
      const merged = applyStatus(d);
      if (d?.message) setNotice(d.message);
      if (cleanStatusOf(merged) === 'pending') poll(); else setBusy(false);
    } catch (e: any) {
      setBusy(false);
      if (isMissingEndpoint(e)) onState({...state, unavailable: true});
      else errToast(e);
    }
  };

  const keepOriginal = async () => {
    onState({...state, choices: {...state.choices, [String(img.id)]: 'original'}});
    try {
      const d = await api(`/images/${img.id}/keep-original`, {method: 'POST', body: '{}'});
      applyStatus(d);
    } catch (e: any) {
      errToast(e);
    }
  };

  // (useCleaned is referenced by poll above; function declaration order is
  // safe because poll only runs after render.)
  const useCleaned = async () => {
    if (cleanedNotUsable(img)) return; // damaged clean: not usable
    onState({...state, choices: {...state.choices, [String(img.id)]: 'cleaned'}});
    try {
      const d = await api(`/images/${img.id}/use-cleaned`, {method: 'POST', body: '{}'});
      applyStatus(d);
    } catch (e: any) {
      if (e?.status === 409) {
        // Flagged by the detection-only pass: no cleaned copy exists yet.
        // Rights are confirmed by now, so run the clean and keep polling;
        // the choice is remembered and applied when the copy is ready.
        startClean();
      } else errToast(e);
    }
  };

  const setRights = async (rights: string) => {
    const prev = img;
    onImageChange({...img, rights_status: rights});
    try {
      await api(`/images/${img.id}`, {method: 'PATCH', body: JSON.stringify({rights_status: rights})});
      // Confirming rights may auto-start cleaning on the server: pick it up.
      const d = await api(`/images/${img.id}/clean-status`).catch(() => null);
      if (d) {
        const merged = applyStatus(d);
        const st = cleanStatusOf(merged);
        if (st === 'pending') poll();
        else if (effective && (st === 'none' || st === 'failed' || (st === 'flagged' && !merged.cleaned_url))) {
          // Rights were just confirmed but no clean was queued (e.g. the
          // detection pass finished first): start it now.
          startClean();
        }
      }
    } catch (e: any) {
      onImageChange(prev); errToast(e);
    }
  };

  const toggle = async (v: boolean) => {
    onState({...state, autoClean: {...state.autoClean, [String(img.id)]: v}});
    try {
      await api(`/images/${img.id}`, {method: 'PATCH', body: JSON.stringify({auto_clean: v})});
    } catch (e: any) {
      errToast(e);
    }
    if (v && autoCleanAll && (status === 'none' || status === 'failed' || status === 'kept_original')) startClean();
  };

  const errorCode = String(img.clean_error_code || '');
  const checkedNone = status === 'none'
    && (errorCode === 'none_found' || img.clean_checked);
  const statusLine = status === 'pending' ? t('cleanWorking')
    : status === 'cleaned' ? (pct != null && pct >= 80 ? t('cleanDoneSure') : t('cleanDone'))
    : status === 'flagged' ? t('cleanFlagged')
    : status === 'kept_original' ? t('cleanKept')
    : status === 'failed' ? t('cleanFailed')
    : checkedNone ? t('cleanNoneFound')
    : t('cleanNone');
  // Plain localized reason for a failed clean (server sends a stable code;
  // its plain-English sentence is the fallback for unknown codes).
  const failureReason = status !== 'failed' ? ''
    : errorCode === 'engine_missing' ? t('cleanEngineMissing')
    : errorCode === 'file_missing' || errorCode === 'file_unreadable' ? t('cleanFileProblem')
    : errorCode === 'engine_error' || errorCode === 'write_failed' ? t('cleanEngineError')
    : (img.clean_error || t('cleanEngineError'));
  const logoFound = !!img.logo_found
    || (Array.isArray(img.clean_regions)
      && img.clean_regions.some((r: any) => r?.type === 'exact_logo'));
  const rightsNoticeText = (errorCode === 'rights_needed' || notice || img.rights_notice)
    ? (logoFound ? t('oldLogoRights') : t('cleanRightsNotice')) : '';
  const logoLine = !logoFound || state.unavailable ? ''
    : status === 'cleaned' ? t('oldLogoRemoved')
    : status === 'flagged' && img.cleaned_url ? t('oldLogoFoundCheck')
    : '';

  return (
    <div className="mt-3 rounded-xl ring-1 ring-slate-200 dark:ring-slate-700 p-3" data-clean-status={status}>
      {/* Cleaning unavailable on this server: hide the cleaning header,
          status and toggles (dead feature). The rights gate and the
          Needs-review / Use cleaned choice below stay untouched. */}
      {!state.unavailable && (
      <div className="flex flex-wrap items-center gap-2">
        <Eraser size={16} className="text-brand-600" aria-hidden />
        <span className="font-bold text-sm">{t('cleanTitle')}</span>
        <span className={`badge ${status === 'cleaned' ? 'bg-emerald-100 text-emerald-800' : status === 'flagged' || status === 'failed' ? 'bg-amber-100 text-amber-800' : 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300'}`}
          role="status">
          {status === 'pending' && <Loader2 size={12} className="animate-spin" aria-hidden />}
          {statusLine}{pct != null && (status === 'cleaned' || status === 'flagged') ? ` · ${t('surePercent', {percent: fmtNum(pct, lang)})}` : ''}
        </span>
      </div>)}

      {status === 'pending' && (
        <div className="h-2.5 rounded bg-slate-200 dark:bg-slate-700 mt-2" role="progressbar"
          aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress ?? undefined} aria-label={t('cleanWorking')}>
          <div className="h-full rounded bg-brand-600 transition-all" style={{width: `${progress ?? 35}%`}} />
        </div>
      )}

      {logoLine && (
        <p className="text-sm font-semibold text-emerald-700 dark:text-emerald-300 mt-2" role="status">{logoLine}</p>
      )}
      {rightsNoticeText && !state.unavailable && status === 'flagged' && (
        <p className="text-sm text-amber-700 dark:text-amber-300 mt-2" role="status">{rightsNoticeText}</p>
      )}
      {failureReason && !state.unavailable && (
        <p className="text-sm text-amber-700 dark:text-amber-300 mt-2" role="alert">{failureReason}</p>
      )}
      {!rightsConfirmed && effective && status === 'none' && !state.unavailable && (
        <p className="text-sm text-slate-500 dark:text-slate-400 mt-2">{t('rightsNeeded')}</p>
      )}

      {!state.unavailable && (
      <label className="flex items-center gap-3 mt-2 min-h-[44px] cursor-pointer font-semibold text-sm">
        <input type="checkbox" className="h-5 w-5 shrink-0" checked={perImage} disabled={!autoCleanAll}
          onChange={(e) => toggle(e.target.checked)} />
        {t('autoCleanPhoto')}
      </label>)}

      {!state.unavailable && status === 'pending' && pollFailed && (
        <button type="button" className="btn2 !px-3 mt-2" disabled={busy}
          onClick={() => { setPollFailed(false); setBusy(true); poll(); }}>
          <RotateCcw size={15} />{t('cleanCheckAgain')}
        </button>
      )}
      {!state.unavailable && effective && (status === 'none' || status === 'failed') && (
        <button type="button" className="btn2 !px-3" disabled={busy} onClick={startClean}>
          <Eraser size={15} />{status === 'failed' ? t('cleanAgain') : t('autoCleanPhoto')}
        </button>
      )}
      {!state.unavailable && (status === 'cleaned' || status === 'kept_original') && (
        <button type="button" className="btn2 !px-3" disabled={busy} onClick={startClean}>
          <RotateCcw size={15} />{t('cleanAgain')}
        </button>
      )}

      {(status === 'cleaned' || status === 'flagged') && img.cleaned_url && <BeforeAfter img={img} />}

      {isFlagged(img) && (
        <div className="mt-3 rounded-xl bg-amber-50 dark:bg-amber-900/30 p-3" role="alert">
          <p className="font-bold text-sm flex items-center gap-1.5">
            <AlertTriangle size={15} aria-hidden />{t('cleanFlagged')}
          </p>
          <p className="text-sm mt-1">{cleanedNotUsable(img)
            ? 'Needs review — this cleaned copy damaged the photo (parts were erased), so it is not usable. Keep the original or clean again.'
            : t('cleanFlaggedHelp')}</p>
          <div className="flex flex-wrap gap-2 mt-2">
            {!cleanedNotUsable(img) && (
            <button type="button" className={choice === 'cleaned' ? 'btn !px-3' : 'btn2 !px-3'}
              aria-pressed={choice === 'cleaned'} disabled={busy} onClick={useCleaned}>
              <Check size={15} />{t('useCleaned')}
            </button>)}
            {cleanedNotUsable(img) && (
            <button type="button" className="btn2 !px-3" disabled={busy} onClick={startClean}>
              <RotateCcw size={15} />{t('cleanAgain')}
            </button>)}
            <button type="button" className={choice === 'original' ? 'btn !px-3' : 'btn2 !px-3'}
              aria-pressed={choice === 'original'} disabled={busy} onClick={keepOriginal}>
              {t('useOriginal')}
            </button>
          </div>
        </div>
      )}

      <div className="mt-3">
        <label className="label" htmlFor={`rights-${img.id}`}>{t('rightsLabel')}</label>
        <select id={`rights-${img.id}`} className="input" value={img.rights_status || 'unknown'}
          onChange={(e) => setRights(e.target.value)}>
          {RIGHTS_OPTIONS.map((r) => (
            <option key={r} value={r}>
              {t(r === 'own' ? 'rightsOwn' : r === 'partner' ? 'rightsPartner'
                : r === 'permission' ? 'rightsPermission' : r === 'licensed' ? 'rightsLicensed' : 'rightsUnknown')}
            </option>
          ))}
        </select>
        <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">{t('cleanNote')}</p>
      </div>
    </div>
  );
}
