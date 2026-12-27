import {useEffect, useRef, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {ChevronLeft, ChevronRight, Maximize, Minimize} from 'lucide-react';
import {AuthImg} from './authimg';
import {fmtNum} from '../lib/utils';

// PowerPoint-style slide viewer: one large slide, a thumbnail rail
// (left on desktop, bottom strip on phone), Previous/Next, keyboard
// arrows, touch swipe, "Slide X of Y" counter and fullscreen.
// Slides are the server-rendered page images, so what is shown here is
// exactly what the PDF contains (fonts/layout/gradients included).
// `cacheKey` changes on every fresh render: page URLs are reused by the
// server across styles, and the authenticated-image cache is keyed by
// URL, so without busting it the previous style's slide could stay on
// screen after switching — the "styles weren't applying" failure.

export type SlidePage = {image_url?: string; url?: string};
// Print-time warnings (e.g. a photo still watermarked), from
// watermark_service.brochure_photo_warnings via the API photo_warnings
// field; Create passes them here so they show before download/print.
export type SlideWarning = {code?: string; message: string};

export function slideSrc(page: SlidePage, cacheKey?: string | number): string {
  const raw = page?.image_url || page?.url || '';
  if (!raw || cacheKey === undefined || cacheKey === '') return raw;
  if (/^(data|blob):/i.test(raw)) return raw; // already unique; a query would corrupt it
  return raw + (raw.includes('?') ? '&' : '?') + 'v=' + encodeURIComponent(String(cacheKey));
}

export function SlideViewer({pages, cacheKey, label, warnings}: {
  pages: SlidePage[];
  cacheKey?: string | number;
  label?: string;
  warnings?: SlideWarning[];
}) {
  const {t, i18n} = useTranslation();
  const rtl = i18n.language === 'ur';
  const [index, setIndex] = useState(0);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const touchX = useRef<number | null>(null);
  const total = pages.length;

  // A fresh render (new style / re-render) starts again at slide 1.
  useEffect(() => { setIndex(0); }, [cacheKey]);
  useEffect(() => {
    if (index > total - 1) setIndex(Math.max(0, total - 1));
  }, [total, index]);
  useEffect(() => {
    const onChange = () => setIsFullscreen(!!document.fullscreenElement);
    document.addEventListener('fullscreenchange', onChange);
    return () => document.removeEventListener('fullscreenchange', onChange);
  }, []);

  const warningBanner = warnings && warnings.length ? (
    <div role="alert" data-testid="brochure-photo-warnings"
      className="rounded-xl bg-amber-50 dark:bg-amber-900/30 ring-1 ring-amber-300 dark:ring-amber-700 p-3 mb-3">
      {warnings.map((w, i) => (
        <p key={i} className="text-sm font-semibold text-amber-800 dark:text-amber-200">{w.message}</p>
      ))}
    </div>) : null;
  if (!total) return warningBanner;
  const current = Math.min(index, total - 1);
  const go = (next: number) => setIndex(Math.min(total - 1, Math.max(0, next)));
  const prev = () => go(current - 1);
  const next = () => go(current + 1);

  const onKeyDown = (e: React.KeyboardEvent) => {
    // In RTL the "forward" arrow points left, as in PowerPoint.
    const forwardKey = rtl ? 'ArrowLeft' : 'ArrowRight';
    const backKey = rtl ? 'ArrowRight' : 'ArrowLeft';
    if (e.key === forwardKey) { e.preventDefault(); next(); }
    else if (e.key === backKey) { e.preventDefault(); prev(); }
    else if (e.key === 'Home') { e.preventDefault(); go(0); }
    else if (e.key === 'End') { e.preventDefault(); go(total - 1); }
  };

  const onTouchStart = (e: React.TouchEvent) => {
    touchX.current = e.touches[0]?.clientX ?? null;
  };
  const onTouchEnd = (e: React.TouchEvent) => {
    const start = touchX.current;
    touchX.current = null;
    const end = e.changedTouches[0]?.clientX;
    if (start == null || end == null) return;
    const dx = end - start;
    if (Math.abs(dx) < 40) return;
    // Swipe towards the reading direction = next slide.
    if ((dx < 0) !== rtl) next(); else prev();
  };

  const toggleFullscreen = async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await rootRef.current?.requestFullscreen?.();
    } catch { /* fullscreen unsupported/blocked: viewer keeps working */ }
  };

  const PrevIcon = rtl ? ChevronRight : ChevronLeft;
  const NextIcon = rtl ? ChevronLeft : ChevronRight;

  return (
    <div ref={rootRef} data-testid="slide-viewer"
      className="rounded-2xl bg-slate-100 dark:bg-slate-800 p-3 sm:p-4 fullscreen:bg-slate-900"
      role="region" aria-roledescription="carousel"
      aria-label={label || t('slideViewer')}>
      {warningBanner}
      <div className="flex flex-col md:flex-row gap-3">
        {/* Thumbnail rail: bottom strip on phone, left column on desktop
            (inline-start, so it mirrors correctly in RTL). */}
        <div data-testid="slide-rail"
          className="order-2 md:order-1 flex md:flex-col gap-2 overflow-x-auto md:overflow-x-visible md:overflow-y-auto md:max-h-[70vh] pb-1 md:pb-0 md:pe-1 shrink-0"
          role="group" aria-label={t('slideThumbnails')}>
          {pages.map((p, i) => (
            <button key={i} type="button" onClick={() => go(i)}
              aria-label={t('goToSlide', {number: fmtNum(i + 1, i18n.language)})}
              aria-current={i === current ? 'true' : undefined}
              className={`shrink-0 min-h-[44px] min-w-[44px] rounded-lg overflow-hidden ring-2 ${
                i === current ? 'ring-brand-600' : 'ring-transparent opacity-70 hover:opacity-100'}`}>
              <AuthImg src={slideSrc(p, cacheKey)} alt=""
                className="h-20 w-14 md:h-24 md:w-[68px] object-cover object-top bg-white" />
              <span className="sr-only">{fmtNum(i + 1, i18n.language)}</span>
            </button>
          ))}
        </div>

        <div className="order-1 md:order-2 flex-1 min-w-0">
          <div tabIndex={0} onKeyDown={onKeyDown}
            onTouchStart={onTouchStart} onTouchEnd={onTouchEnd}
            data-testid="slide-stage"
            aria-label={t('slideOf', {
              current: fmtNum(current + 1, i18n.language),
              total: fmtNum(total, i18n.language),
            })}
            className="rounded-xl overflow-hidden ring-1 ring-slate-200 dark:ring-slate-700 bg-white touch-pan-y select-none min-h-[320px] grid place-items-center">
            <AuthImg key={`${cacheKey ?? ''}-${current}`}
              src={slideSrc(pages[current], cacheKey)}
              alt={t('slideOf', {
                current: fmtNum(current + 1, i18n.language),
                total: fmtNum(total, i18n.language),
              })}
              className="w-full max-h-[75vh] min-h-[320px] object-contain bg-white" />
          </div>

          <div className="flex items-center justify-between gap-2 mt-3">
            <button type="button" className="btn2 min-h-[44px]" onClick={prev}
              disabled={current === 0} aria-label={t('previousSlide')}>
              <PrevIcon size={18} aria-hidden /><span className="hidden sm:inline">{t('previousSlide')}</span>
            </button>
            <p className="font-bold text-sm sm:text-base whitespace-nowrap" role="status" aria-live="polite"
              data-testid="slide-counter">
              {t('slideOf', {
                current: fmtNum(current + 1, i18n.language),
                total: fmtNum(total, i18n.language),
              })}
            </p>
            <div className="flex gap-2">
              {typeof document !== 'undefined' && document.fullscreenEnabled !== false && (
              <button type="button" className="btn2 min-h-[44px] !px-3"
                onClick={toggleFullscreen}
                aria-label={isFullscreen ? t('exitFullscreen') : t('fullscreen')}>
                {isFullscreen
                  ? <Minimize size={18} aria-hidden />
                  : <Maximize size={18} aria-hidden />}
                <span className="hidden sm:inline">
                  {isFullscreen ? t('exitFullscreen') : t('fullscreen')}
                </span>
              </button>)}
              <button type="button" className="btn2 min-h-[44px]" onClick={next}
                disabled={current === total - 1} aria-label={t('nextSlide')}>
                <span className="hidden sm:inline">{t('nextSlide')}</span><NextIcon size={18} aria-hidden />
              </button>
            </div>
          </div>
          <p className="text-xs text-slate-500 dark:text-slate-400 mt-2">{t('slideHint')}</p>
        </div>
      </div>
    </div>
  );
}
