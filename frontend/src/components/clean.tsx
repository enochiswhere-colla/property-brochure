import {useEffect, useRef, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {Eraser, Check, RotateCcw, AlertTriangle, Loader2, Download, Paintbrush, X, Undo2} from 'lucide-react';
import {useQuery, useQueryClient} from '@tanstack/react-query';
import {useStore} from '../lib/store';
import {api, errToast} from '../lib/api';
import {fmtNum} from '../lib/utils';
import {
  cleanStatusOf, cleanConfidencePct, isFlagged, RIGHTS_OPTIONS,
  type CleanChoice,
} from '../lib/repair';
import {AuthImg, useAuthImageUrl} from './authimg';

// Photo cleaning UI: tidy marks on a photo the user owns or has
// permission to edit. It is never offered as a way to remove another
// agency's marks — every clean/watermark action is gated by an explicit
// rights-confirmation checkbox, and the wording says so plainly.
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
// Polling must never run forever: after this long we stop, say so
// plainly, and offer Check again / Cancel.
export const CLEAN_POLL_TIMEOUT_MS = 120000;
const pctOf = (v: any) => {
  const n = Number(v);
  return isNaN(n) ? null : Math.min(100, Math.max(0, n <= 1 ? n * 100 : n));
};

export function BrochureCleanToggle({enabled, onChange, flagged, lang, onRightsAckChange}: {
  enabled: boolean; onChange: (v: boolean) => void; flagged: number; lang: string;
  onRightsAckChange?: (acked: boolean) => void;
}) {
  const {t} = useTranslation();
  // Explicit rights confirmation gates turning auto-clean on at all; the
  // per-photo panel repeats the check for each photo.
  const [rightsAck, setRightsAck] = useState(false);
  return (
    <div className="card !p-4">
      <div className="flex items-start gap-3">
        <Eraser className="text-brand-600 shrink-0 mt-0.5" size={22} aria-hidden />
        <div className="flex-1 min-w-0">
          <h3 className="font-bold">{t('photoCleanTitle', {defaultValue: 'Clean marks from your photos'})}</h3>
          <p className="text-sm text-slate-500 dark:text-slate-400 mt-0.5">
            {t('photoCleanHelp', {defaultValue: 'If a photo you own, or have permission to edit, has a mark on it, cleaning can tidy it. You check every result before it is used.'})}
          </p>
          <label className="flex items-start gap-3 mt-3 min-h-[44px] cursor-pointer font-semibold">
            <input type="checkbox" className="h-6 w-6 shrink-0 mt-0.5" checked={rightsAck}
              onChange={(e) => { setRightsAck(e.target.checked); onRightsAckChange?.(e.target.checked); }} />
            {t('cleanRightsAck', {defaultValue: 'I own these photos or have permission to edit them and remove marks from them.'})}
          </label>
          <label className="flex items-center gap-3 mt-1 min-h-[44px] cursor-pointer font-semibold">
            <input type="checkbox" className="h-6 w-6 shrink-0" checked={enabled}
              disabled={!rightsAck && !enabled}
              onChange={(e) => onChange(e.target.checked)} />
            {t('autoCleanAll')}
          </label>
          {!rightsAck && (
            <p className="text-xs text-slate-500 dark:text-slate-400 mt-1" role="status">
              {t('cleanRightsAckFirst', {defaultValue: 'Tick the box above first. Only clean marks from photos you own or have permission to edit.'})}
            </p>
          )}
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
  const cancelDownload = async () => {
    if (!d.setup_job_id) return;
    try {
      await api(`/jobs/${d.setup_job_id}/cancel`,
        {method: 'POST', body: '{}'});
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
                    {d.queue_position > 0 && (
                      <> — {t('queuePosition',
                        {n: fmtNum(d.queue_position, lang)})}</>)}
                  </p>
                  {d.setup_job_id && (
                    <button className="btn2 mt-2 min-h-[44px]"
                      onClick={cancelDownload}>
                      {t('cancelDownload')}
                    </button>)}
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
  // Same crop basis both sides: the working photo cleaning was
  // applied to (versioned URL, so a re-clean never shows stale),
  // not the uncropped original.
  const before = img.working_url || img.before_url || img.original_url || img.url;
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
        <button type="button" aria-pressed={pos === 100} className={pos === 100 ? 'btn !px-3' : 'btn2 !px-3'} onClick={() => setPos(100)}>{t('before')}</button>
        <button type="button" aria-pressed={pos === 0} className={pos === 0 ? 'btn !px-3' : 'btn2 !px-3'} onClick={() => setPos(0)}>{t('after')}</button>
      </div>
    </div>
  );
}

// Painted-area cleaning: the user paints over a mark on their own photo.
// Strokes are normalised (0..1) points + brush radius (fraction of width)
// so the server can rasterise the mask at full size:
//   POST /api/images/{id}/clean-mask
//   {confirm_rights: true, strokes: [{points: [{x, y}], radius}]}
// Until that endpoint exists the panel says so plainly and keeps the
// painted area — it never pretends the photo was cleaned.
export type MaskStroke = {points: Array<{x: number; y: number}>; radius: number};

export function BrushMaskEditor({img, disabled, busy, onApply}: {
  img: any; disabled: boolean; busy: boolean;
  onApply: (strokes: MaskStroke[]) => void;
}) {
  const {t} = useTranslation();
  const src = useAuthImageUrl(img.original_url || img.url || img.thumb_url);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  const drawingRef = useRef<MaskStroke | null>(null);
  const [strokes, setStrokes] = useState<MaskStroke[]>([]);
  const [brushPx, setBrushPx] = useState(28);

  const redraw = (list: MaskStroke[]) => {
    const canvas = canvasRef.current;
    const wrap = wrapRef.current;
    if (!canvas || !wrap) return;
    const w = wrap.clientWidth || 320, h = wrap.clientHeight || 176;
    if (canvas.width !== w) canvas.width = w;
    if (canvas.height !== h) canvas.height = h;
    let ctx: CanvasRenderingContext2D | null = null;
    try { ctx = canvas.getContext('2d'); } catch { ctx = null; }
    if (!ctx) return;
    ctx.clearRect(0, 0, w, h);
    ctx.strokeStyle = 'rgba(220,38,38,0.55)';
    ctx.fillStyle = 'rgba(220,38,38,0.55)';
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    for (const stroke of list) {
      ctx.lineWidth = Math.max(2, stroke.radius * 2 * w);
      ctx.beginPath();
      stroke.points.forEach((pt, i) => {
        const x = pt.x * w, y = pt.y * h;
        if (i === 0) { ctx.moveTo(x, y); ctx.arc(x, y, ctx.lineWidth / 2, 0, Math.PI * 2); ctx.fill(); ctx.beginPath(); ctx.moveTo(x, y); }
        else ctx.lineTo(x, y);
      });
      ctx.stroke();
    }
  };
  useEffect(() => { redraw(strokes); }, [strokes, src]); // eslint-disable-line

  const pointOf = (e: React.PointerEvent) => {
    const rect = wrapRef.current?.getBoundingClientRect();
    if (!rect || !rect.width || !rect.height) return null;
    return {
      x: Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width)),
      y: Math.min(1, Math.max(0, (e.clientY - rect.top) / rect.height)),
      width: rect.width,
    };
  };
  const canPaint = !disabled && !busy;

  return (
    <div className="mt-3">
      <p className="text-sm text-slate-500 dark:text-slate-400">
        {t('cleanBrushHelp', {defaultValue: 'Paint over the mark on your photo, then press Clean painted area. Paint a little wider than the mark.'})}
      </p>
      <div ref={wrapRef} className="relative h-44 rounded-xl overflow-hidden bg-slate-100 dark:bg-slate-800 mt-2" dir="ltr">
        {src
          ? <img src={src} alt={t('cleanBrushPhotoAlt', {defaultValue: 'Your photo to paint on'})}
              className="absolute inset-0 w-full h-full object-cover" draggable={false} />
          : <AuthImg src={img.original_url || img.url} alt="" className="absolute inset-0 w-full h-full object-cover" />}
        <canvas ref={canvasRef} data-testid="mask-canvas"
          role="img"
          aria-label={t('cleanBrushCanvas', {defaultValue: 'Painting area. Drag your finger or mouse over the mark.'})}
          aria-disabled={!canPaint}
          className={`absolute inset-0 w-full h-full touch-none ${canPaint ? 'cursor-crosshair' : 'cursor-not-allowed opacity-70'}`}
          onPointerDown={(e) => {
            if (!canPaint) return;
            const pt = pointOf(e);
            if (!pt) return;
            (e.target as Element).setPointerCapture?.(e.pointerId);
            drawingRef.current = {points: [{x: pt.x, y: pt.y}], radius: (brushPx / 2) / pt.width};
            setStrokes((prev) => [...prev, drawingRef.current!]);
          }}
          onPointerMove={(e) => {
            if (!canPaint || !drawingRef.current) return;
            const pt = pointOf(e);
            if (!pt) return;
            drawingRef.current.points.push({x: pt.x, y: pt.y});
            redraw([...strokes.slice(0, -1), drawingRef.current]);
          }}
          onPointerUp={() => { drawingRef.current = null; setStrokes((prev) => [...prev]); }}
          onPointerCancel={() => { drawingRef.current = null; }}
        />
      </div>
      <label className="label mt-2">
        {t('cleanBrushSize', {defaultValue: 'Brush size'})}
        <input type="range" min={8} max={80} step={2} value={brushPx}
          aria-label={t('cleanBrushSize', {defaultValue: 'Brush size'})}
          className="w-full min-h-[44px]" disabled={!canPaint}
          onChange={(e) => setBrushPx(Number(e.target.value))} />
      </label>
      <div className="flex flex-wrap gap-2 items-center">
        <button type="button" className="btn2 !px-3" disabled={!canPaint || !strokes.length}
          onClick={() => setStrokes((prev) => prev.slice(0, -1))}>
          <Undo2 size={15} aria-hidden />{t('undo')}
        </button>
        <button type="button" className="btn2 !px-3" disabled={!canPaint || !strokes.length}
          onClick={() => setStrokes([])}>
          {t('cleanBrushClear', {defaultValue: 'Clear painting'})}
        </button>
        <button type="button" className="btn !px-3" disabled={!canPaint || !strokes.length}
          onClick={() => onApply(strokes)}>
          <Paintbrush size={15} aria-hidden />
          {busy
            ? t('cleanWorking')
            : t('cleanBrushApply', {defaultValue: 'Clean painted area'})}
        </button>
        <span className="text-sm text-slate-500 dark:text-slate-400" role="status">
          {strokes.length
            ? t('cleanBrushPainted', {defaultValue: '{{count}} painted stroke(s)', count: strokes.length})
            : t('cleanBrushNone', {defaultValue: 'Nothing painted yet'})}
        </span>
      </div>
    </div>
  );
}

type BrushStroke = {points: [number, number][]; radius: number};

// Manual backup: paint over the logo, server cleans exactly that
// area (rights-gated there too). Automatic cleaning stays the main
// flow; this is for marks the detector missed.
function ManualBrush({img, rightsConfirmed, busy, onApply}: {
  img: any; rightsConfirmed: boolean; busy: boolean;
  onApply: (strokes: BrushStroke[]) => Promise<void>;
}) {
  const {t} = useTranslation();
  const [open, setOpen] = useState(false);
  const [strokes, setStrokes] = useState<BrushStroke[]>([]);
  const [size, setSize] = useState(40); // brush diameter, thousandths of width
  const drawingRef = useRef<BrushStroke | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const src = img.working_url || img.before_url || img.original_url || img.url;

  const redraw = (all: BrushStroke[]) => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext?.('2d');
    if (!canvas || !ctx) return;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.strokeStyle = 'rgba(220,38,38,0.55)';
    ctx.fillStyle = 'rgba(220,38,38,0.55)';
    ctx.lineCap = 'round'; ctx.lineJoin = 'round';
    for (const s of all) {
      ctx.lineWidth = Math.max(2, s.radius * 2 * canvas.width);
      ctx.beginPath();
      s.points.forEach(([x, y], i) => {
        const px = x * canvas.width, py = y * canvas.height;
        if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
      });
      ctx.stroke();
      const [fx, fy] = s.points[0] || [0, 0];
      ctx.beginPath();
      ctx.arc(fx * canvas.width, fy * canvas.height,
        Math.max(1, s.radius * canvas.width), 0, Math.PI * 2);
      ctx.fill();
    }
  };
  useEffect(() => { if (open) redraw(strokes); }, [open, strokes]); // eslint-disable-line

  const pointOf = (e: any): [number, number] => {
    const rect = canvasRef.current!.getBoundingClientRect();
    const x = rect.width ? (e.clientX - rect.left) / rect.width : 0;
    const y = rect.height ? (e.clientY - rect.top) / rect.height : 0;
    return [Math.min(1, Math.max(0, x)), Math.min(1, Math.max(0, y))];
  };
  const start = (e: any) => {
    if (busy) return;
    try { e.currentTarget.setPointerCapture?.(e.pointerId); } catch { /* noop */ }
    const stroke: BrushStroke = {points: [pointOf(e)], radius: size / 2000};
    drawingRef.current = stroke;
    setStrokes((prev) => [...prev, stroke]);
  };
  const move = (e: any) => {
    const cur = drawingRef.current;
    if (!cur) return;
    const p = pointOf(e);
    const last = cur.points[cur.points.length - 1];
    if (Math.abs(p[0] - last[0]) + Math.abs(p[1] - last[1]) < 0.004) return;
    cur.points = [...cur.points, p];
    setStrokes((prev) => [...prev.slice(0, -1), {...cur}]);
  };
  const end = () => { drawingRef.current = null; };

  if (!open) {
    return (
      <div className="mt-2">
        <button type="button" className="btn2 !px-3" disabled={!rightsConfirmed || busy}
          aria-expanded={false} onClick={() => setOpen(true)}>
          <Paintbrush size={15} />{t('brushTitle')}
        </button>
        {!rightsConfirmed && (
          <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">{t('brushRightsFirst')}</p>)}
      </div>
    );
  }
  const aspect = img.width && img.height ? `${img.width} / ${img.height}` : '4 / 3';
  return (
    <div className="mt-3">
      <p className="text-sm text-slate-500 dark:text-slate-400">{t('brushHelp')}</p>
      <div className="relative mt-2 rounded-xl overflow-hidden bg-slate-100 dark:bg-slate-800"
        style={{aspectRatio: aspect}} dir="ltr">
        <AuthImg src={src} alt={t('before')} className="absolute inset-0 w-full h-full object-cover" />
        <canvas ref={canvasRef} width={800} height={600} aria-label={t('brushArea')}
          className="absolute inset-0 w-full h-full touch-none cursor-crosshair"
          onPointerDown={start} onPointerMove={move}
          onPointerUp={end} onPointerCancel={end} onPointerLeave={end} />
      </div>
      <label className="label mt-2">{t('brushSize')}
        <input type="range" min={12} max={160} value={size} aria-label={t('brushSize')}
          className="w-full min-h-[44px]"
          onChange={(e) => setSize(Number(e.target.value))} />
      </label>
      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn !px-3" disabled={busy || strokes.length === 0}
          onClick={async () => { await onApply(strokes); setStrokes([]); setOpen(false); }}>
          <Eraser size={15} />{t('brushApply')}
        </button>
        <button type="button" className="btn2 !px-3" disabled={busy || strokes.length === 0}
          onClick={() => setStrokes((prev) => prev.slice(0, -1))}>
          <Undo2 size={15} />{t('brushUndo')}
        </button>
        <button type="button" className="btn2 !px-3" disabled={busy || strokes.length === 0}
          onClick={() => setStrokes([])}>
          {t('brushClear')}
        </button>
        <button type="button" className="btn2 !px-3" disabled={busy}
          aria-expanded={true} onClick={() => { setOpen(false); setStrokes([]); }}>
          <X size={15} />{t('cancel')}
        </button>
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
  const [jobId, setJobId] = useState<string | null>(
    img.clean_job_id || null);
  const [queuePos, setQueuePos] = useState<number>(
    img.clean_queue_position || 0);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [pollFailed, setPollFailed] = useState(false);
  const [pollTimedOut, setPollTimedOut] = useState(false);
  const pollRef = useRef<number | null>(null);
  const pollStartedRef = useRef(0);
  const [maskNotice, setMaskNotice] = useState('');
  const [showBrush, setShowBrush] = useState(false);
  // Request sequencing: every action/poll takes a token; a response whose
  // token is no longer current (a newer action started, the photo changed,
  // or the panel unmounted) is ignored instead of overwriting newer state.
  const seqRef = useRef(0);
  const imgIdRef = useRef(String(img.id));
  imgIdRef.current = String(img.id);
  const beginRequest = () => ({seq: ++seqRef.current, id: String(img.id)});
  const isCurrent = (tok: {seq: number; id: string}) =>
    tok.seq === seqRef.current && tok.id === imgIdRef.current;
  const status = cleanStatusOf(img);
  const pct = cleanConfidencePct(img);
  const perImage = state.autoClean[String(img.id)] ?? img.auto_clean ?? true;
  const effective = autoCleanAll && perImage;
  const choice = state.choices[String(img.id)];
  const rightsConfirmed = !!img.rights_confirmed
    || ['own', 'partner', 'permission', 'licensed'].includes(img.rights_status || '');
  // Explicit per-photo rights confirmation. Pre-ticked only when rights
  // were already confirmed for this photo; otherwise the user must tick it
  // before ANY clean/watermark action (auto toggle, clean, painted area,
  // use cleaned) is enabled.
  const [rightsAck, setRightsAck] = useState(rightsConfirmed);
  const ackRef = useRef(rightsAck);
  ackRef.current = rightsAck;
  const ackPhotoRef = useRef(String(img.id));
  useEffect(() => {
    if (ackPhotoRef.current !== String(img.id)) {
      ackPhotoRef.current = String(img.id);
      setRightsAck(rightsConfirmed);
      setShowBrush(false);
      setMaskNotice('');
      seqRef.current++; // responses for the previous photo are stale now
    } else if (rightsConfirmed) {
      setRightsAck(true);
    }
  }, [img.id, rightsConfirmed]);
  const canClean = rightsAck && !busy && status !== 'pending';

  const stopPoll = () => { if (pollRef.current) { window.clearInterval(pollRef.current); pollRef.current = null; } };

  const applyStatus = (d: any, tok?: {seq: number; id: string}) => {
    if (tok && !isCurrent(tok)) return {...img, ...(d?.image || {})};
    const merged = {...img, ...(d?.image || {})};
    if (d?.status) merged.clean_status = d.status;
    if (d?.confidence != null) merged.clean_confidence = d.confidence;
    if (d?.error_code != null) merged.clean_error_code = d.error_code;
    if (d?.error != null) merged.clean_error = d.error;
    setProgress(pctOf(d?.progress ?? merged.clean_progress));
    if (d?.job_id !== undefined) setJobId(d.job_id);
    if (d?.queue_position !== undefined) setQueuePos(d.queue_position || 0);
    if (merged.clean_job_id) setJobId(merged.clean_job_id);
    if (d?.rights_notice || merged.rights_notice) setNotice(d?.rights_notice || merged.rights_notice);
    onImageChange(merged);
    return merged;
  };

  const autoStartedRef = useRef(false);
  const choicesRef = useRef(state.choices);
  choicesRef.current = state.choices;
  const pollCountRef = useRef(0);
  const poll = () => {
    stopPoll();
    setPollTimedOut(false); setPollFailed(false);
    pollStartedRef.current = Date.now();
    pollCountRef.current = 0;
    const tok = beginRequest();
    pollRef.current = window.setInterval(async () => {
      // Never poll forever: stop after the timeout (or ~10 min of
      // polls) and let the user check again or cancel. The server
      // job itself is untouched.
      if (Date.now() - pollStartedRef.current > CLEAN_POLL_TIMEOUT_MS
          || ++pollCountRef.current > 400) {
        stopPoll(); setBusy(false); setPollTimedOut(true);
        setPollFailed(true); return;
      }
      try {
        const d = await api(`/images/${tok.id}/clean-status`);
        if (!isCurrent(tok)) { stopPoll(); return; }
        const merged = applyStatus(d, tok);
        const st = cleanStatusOf(merged);
        if (st !== 'pending') {
          stopPoll(); setBusy(false);
          // Detection-only pass finished without cleaning (rights were
          // confirmed after it started): kick off the real clean once.
          const rightsOk = !!merged.rights_confirmed
            || ['own', 'partner', 'permission', 'licensed'].includes(merged.rights_status || '');
          if ((st === 'none' || st === 'failed') && effective && rightsOk && ackRef.current && !autoStartedRef.current) {
            autoStartedRef.current = true;
            startClean();
          }
          if (st === 'flagged' && merged.cleaned_url && !cleanedNotUsable(merged) && ackRef.current
              && choicesRef.current[String(img.id)] === 'cleaned') {
            // The user already chose the cleaned photo; apply it now that
            // the cleaned copy exists.
            useCleaned();
          }
        }
      } catch (e: any) {
        if (!isCurrent(tok)) { stopPoll(); return; }
        // A poll failure (image deleted, brief network drop) is not proof
        // the server lacks cleaning: stop polling and offer a re-check
        // instead of leaving the photo pending forever.
        stopPoll(); setBusy(false); setPollFailed(true);
      }
    }, 1500);
  };

  useEffect(() => () => { seqRef.current++; stopPoll(); }, []); // eslint-disable-line
  useEffect(() => { if (status === 'pending' && !state.unavailable) poll(); }, [status]); // eslint-disable-line
  // A draft restored with unavailable=true may be stale (older server, one
  // transient 404): probe once and clear the flag when the server answers.
  const probedRef = useRef(false);
  useEffect(() => {
    if (!state.unavailable || probedRef.current) return;
    probedRef.current = true;
    const tok = beginRequest();
    api(`/images/${img.id}/clean-status`)
      .then((d) => { if (!isCurrent(tok)) return; onState({...state, unavailable: false}); applyStatus(d, tok); })
      .catch(() => { /* still unreachable: keep the honest notice */ });
  }, [state.unavailable]); // eslint-disable-line

  const startClean = async (strokes?: MaskStroke[]) => {
    if (!ackRef.current || busy) return; // rights checkbox gates cleaning
    const tok = beginRequest();
    setBusy(true);
    setMaskNotice('');
    try {
      const d = strokes?.length
        ? await api(`/images/${img.id}/clean-mask`, {
            method: 'POST',
            body: JSON.stringify({confirm_rights: true, strokes}),
          })
        : await api(`/images/${img.id}/clean`, {
            method: 'POST',
            body: JSON.stringify({confirm_rights: true}),
          });
      if (!isCurrent(tok)) return;
      const merged = applyStatus(d, tok);
      if (d?.message) setNotice(d.message);
      if (cleanStatusOf(merged) === 'pending') poll(); else setBusy(false);
    } catch (e: any) {
      if (!isCurrent(tok)) return;
      setBusy(false);
      if (strokes?.length && isMissingEndpoint(e)) {
        // Painted-area cleaning is not on this server yet: say so plainly,
        // keep the painting, change nothing.
        setMaskNotice(t('cleanBrushUnavailable', {
          defaultValue: 'Cleaning a painted area is not available on this server yet. Your painting is kept here and the photo was not changed.',
        }));
      } else if (!strokes?.length && isMissingEndpoint(e)) onState({...state, unavailable: true});
      else errToast(e);
    }
  };

  const keepOriginal = async () => {
    if (busy) return;
    const tok = beginRequest();
    onState({...state, choices: {...state.choices, [String(img.id)]: 'original'}});
    try {
      const d = await api(`/images/${img.id}/keep-original`, {method: 'POST', body: '{}'});
      if (isCurrent(tok)) applyStatus(d, tok);
    } catch (e: any) {
      errToast(e);
    }
  };

  // (useCleaned is referenced by poll above; function declaration order is
  // safe because poll only runs after render.)
  const useCleaned = async () => {
    if (!ackRef.current || busy) return; // rights checkbox gates this too
    if (cleanedNotUsable(img)) return; // damaged clean: not usable
    const tok = beginRequest();
    setBusy(true);
    onState({...state, choices: {...state.choices, [String(img.id)]: 'cleaned'}});
    try {
      if (!rightsConfirmed) {
        await api(`/images/${img.id}`, {
          method: 'PATCH', body: JSON.stringify({confirm_rights: true}),
        });
        if (!isCurrent(tok)) return;
      }
      const d = await api(`/images/${img.id}/use-cleaned`, {method: 'POST', body: '{}'});
      if (!isCurrent(tok)) return;
      setBusy(false);
      applyStatus(d, tok);
    } catch (e: any) {
      if (!isCurrent(tok)) return;
      setBusy(false);
      if (e?.status === 409) {
        // Flagged by the detection-only pass: no cleaned copy exists yet.
        // Rights are confirmed by now, so run the clean and keep polling;
        // the choice is remembered and applied when the copy is ready.
        startClean();
      } else errToast(e);
    }
  };

  const cancelClean = async () => {
    stopPoll();
    try {
      const d = await api(`/images/${img.id}/clean/cancel`,
        {method: 'POST', body: '{}'});
      if (jobId) {
        // Also cancel the queued job itself (idempotent): the
        // per-image call settles the photo, this settles the job row
        // even if it was queued after the photo status was read.
        await api(`/jobs/${jobId}/cancel`, {method: 'POST', body: '{}'})
          .catch(() => null);
      }
      applyStatus(d);
      setNotice(t('cleanCancelled'));
    } catch (e: any) {
      if (isMissingEndpoint(e) && jobId) {
        // Older server without the per-image cancel: cancel the job
        // itself, then re-read the photo so polling settles.
        try {
          await api(`/jobs/${jobId}/cancel`, {method: 'POST', body: '{}'});
          const d = await api(`/images/${img.id}/clean-status`)
            .catch(() => null);
          if (d) applyStatus(d);
          setNotice(t('cleanCancelled'));
        } catch (e2: any) { errToast(e2); }
      } else if (isMissingEndpoint(e)) {
        onState({...state, unavailable: true});
      } else errToast(e);
    } finally {
      setBusy(false); setPollTimedOut(false); setPollFailed(false);
    }
  };

  const applyBrush = async (strokes: BrushStroke[]) => {
    setBusy(true);
    try {
      const d = await api(`/images/${img.id}/manual-clean`,
        {method: 'POST', body: JSON.stringify({strokes, prefer: 'auto'})});
      applyStatus(d);
      if (d?.message) setNotice(d.message);
    } catch (e: any) {
      if (isMissingEndpoint(e)) onState({...state, unavailable: true});
      else errToast(e);
    } finally { setBusy(false); }
  };

  const setRights = async (rights: string) => {
    if (busy) return;
    const tok = beginRequest();
    const prev = img;
    onImageChange({...img, rights_status: rights});
    try {
      await api(`/images/${img.id}`, {method: 'PATCH', body: JSON.stringify({rights_status: rights})});
      if (!isCurrent(tok)) return;
      // Confirming rights may auto-start cleaning on the server: pick it up.
      const d = await api(`/images/${img.id}/clean-status`).catch(() => null);
      if (d && isCurrent(tok)) {
        const merged = applyStatus(d, tok);
        const st = cleanStatusOf(merged);
        if (st === 'pending') poll();
        else if (effective && ackRef.current && (st === 'none' || st === 'failed' || (st === 'flagged' && !merged.cleaned_url))) {
          // Rights were just confirmed but no clean was queued (e.g. the
          // detection pass finished first): start it now.
          startClean();
        }
      }
    } catch (e: any) {
      if (isCurrent(tok)) { onImageChange(prev); errToast(e); }
    }
  };

  const toggle = async (v: boolean) => {
    if (busy || (v && !ackRef.current)) return;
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
        <span className="font-bold text-sm">{t('photoCleanTitle', {defaultValue: 'Clean marks from your photos'})}</span>
        <span className={`badge ${status === 'cleaned' ? 'bg-emerald-100 text-emerald-800' : status === 'flagged' || status === 'failed' ? 'bg-amber-100 text-amber-800' : 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300'}`}
          role="status">
          {status === 'pending' && <Loader2 size={12} className="animate-spin" aria-hidden />}
          {statusLine}{pct != null && (status === 'cleaned' || status === 'flagged') ? ` · ${t('surePercent', {percent: fmtNum(pct, lang)})}` : ''}
        </span>
      </div>)}

      {status === 'pending' && (
        <>
        <div className="h-2.5 rounded bg-slate-200 dark:bg-slate-700 mt-2" role="progressbar"
          aria-valuemin={0} aria-valuemax={100}
          aria-valuenow={progress && progress > 0 ? progress : undefined}
          aria-label={t('cleanWorking')}>
          {progress && progress > 0
            ? <div className="h-full rounded bg-brand-600 transition-all"
                style={{width: `${progress}%`}} />
            : <div className="h-full w-full rounded bg-brand-600/60 animate-pulse" />}
        </div>
        {queuePos > 0 && (
          <p className="text-sm text-slate-500 dark:text-slate-400 mt-1"
            role="status">
            {t('cleanQueuePosition', {n: fmtNum(queuePos, lang)})}
          </p>)}
        </>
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

      <label className="flex items-start gap-3 mt-3 min-h-[44px] cursor-pointer font-semibold text-sm">
        <input type="checkbox" className="h-6 w-6 shrink-0 mt-0.5" checked={rightsAck}
          disabled={busy || status === 'pending'}
          onChange={(e) => setRightsAck(e.target.checked)} />
        {t('cleanRightsAckPhoto', {defaultValue: 'I own this photo or have permission to edit it and remove marks from it.'})}
      </label>
      {!rightsAck && (
        <p className="text-xs text-slate-500 dark:text-slate-400 mt-1" role="status">
          {t('cleanRightsAckFirst', {defaultValue: 'Tick the box above first. Only clean marks from photos you own or have permission to edit.'})}
        </p>
      )}

      {!state.unavailable && (
      <label className="flex items-center gap-3 mt-2 min-h-[44px] cursor-pointer font-semibold text-sm">
        <input type="checkbox" className="h-5 w-5 shrink-0" checked={perImage}
          disabled={!autoCleanAll || busy || status === 'pending' || (!rightsAck && !perImage)}
          onChange={(e) => toggle(e.target.checked)} />
        {t('autoCleanPhoto')}
      </label>)}

      {!state.unavailable && status === 'pending' && pollTimedOut && (
        <p className="text-sm text-amber-700 dark:text-amber-300 mt-2" role="alert">
          {t('cleanPollTimeout')}</p>
      )}
      {!state.unavailable && status === 'pending' && (pollFailed || pollTimedOut) && (
        <button type="button" className="btn2 !px-3 mt-2" disabled={busy}
          onClick={() => { setPollFailed(false); setBusy(true); poll(); }}>
          <RotateCcw size={15} />{t('cleanCheckAgain')}
        </button>
      )}
      {!state.unavailable && status === 'pending' && (
        <button type="button" className="btn2 !px-3 mt-2" onClick={cancelClean}>
          <X size={15} />{t('cleanCancel')}
        </button>
      )}
      {!state.unavailable && effective && (status === 'none' || status === 'failed') && (
        <button type="button" className="btn2 !px-3" disabled={!canClean} onClick={() => startClean()}>
          <Eraser size={15} />{status === 'failed' ? t('cleanAgain') : t('autoCleanPhoto')}
        </button>
      )}
      {!state.unavailable && (status === 'cleaned' || status === 'kept_original') && (
        <button type="button" className="btn2 !px-3" disabled={!canClean} onClick={() => startClean()}>
          <RotateCcw size={15} />{t('cleanAgain')}
        </button>
      )}

      {(status === 'cleaned' || status === 'flagged' || status === 'kept_original')
        && img.cleaned_url && <BeforeAfter img={img} />}

      {/* Undo both ways: a cleaned photo can go back to the
          original, and a kept original can switch to the cleaned
          copy (damaged copies stay unusable). */}
      {!state.unavailable && status === 'cleaned' && (
        <div className="flex flex-wrap gap-2 mt-2">
          <button type="button" className="btn2 !px-3" disabled={busy} onClick={keepOriginal}>
            <Undo2 size={15} />{t('useOriginal')}
          </button>
        </div>
      )}
      {!state.unavailable && status === 'kept_original' && img.cleaned_url
        && !cleanedNotUsable(img) && (
        <div className="flex flex-wrap gap-2 mt-2">
          <button type="button" className="btn2 !px-3" disabled={busy} onClick={useCleaned}>
            <Check size={15} />{t('useCleaned')}
          </button>
        </div>
      )}

      {!state.unavailable && (
        <div className="mt-2">
          <button type="button" className="btn2 !px-3" aria-expanded={showBrush}
            disabled={busy || status === 'pending'}
            onClick={() => setShowBrush((v) => !v)}>
            <Paintbrush size={15} aria-hidden />
            {t('cleanBrushTitle', {defaultValue: 'Paint over a mark'})}
          </button>
          {showBrush && (
            <BrushMaskEditor img={img} disabled={!rightsAck} busy={busy || status === 'pending'}
              onApply={(strokes) => startClean(strokes)} />
          )}
          {maskNotice && (
            <p className="text-sm text-amber-700 dark:text-amber-300 mt-2" role="alert">{maskNotice}</p>
          )}
        </div>
      )}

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
              aria-pressed={choice === 'cleaned'} disabled={!canClean} onClick={useCleaned}>
              <Check size={15} />{t('useCleaned')}
            </button>)}
            {cleanedNotUsable(img) && (
            <button type="button" className="btn2 !px-3" disabled={!canClean} onClick={() => startClean()}>
              <RotateCcw size={15} />{t('cleanAgain')}
            </button>)}
            <button type="button" className={choice === 'original' ? 'btn !px-3' : 'btn2 !px-3'}
              aria-pressed={choice === 'original'} disabled={busy || status === 'pending'} onClick={keepOriginal}>
              {t('useOriginal')}
            </button>
          </div>
        </div>
      )}

      <div className="mt-3">
        <label className="label" htmlFor={`rights-${img.id}`}>{t('rightsLabel')}</label>
        <select id={`rights-${img.id}`} className="input min-h-[44px]" value={img.rights_status || 'unknown'}
          disabled={busy || status === 'pending'}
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
