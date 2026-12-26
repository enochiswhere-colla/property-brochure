// Image Quality & Watermark Checker helpers (Track F).
//
// Backend contract (another track): each photo may carry
//   wm_status: clean|watermarked|manual_review|processing
//   wm_class: platform|own_branding|uncertain|none
//   wm_confidence: 0..1
//   replacement: {available, candidate_id, match_confidence, applied?}
//   enhanced: bool, replaced?: bool
// Those fields are NOT in image_json yet, so everything here is
// mock-guarded: when wm_* are absent we derive the same states from the
// existing clean fields (clean_status / clean_checked / logo_found /
// clean_regions). Wording is generic — platform watermark / own
// branding / uncertain mark — never tied to one listing site.
import {cleanStatusOf, cleanConfidencePct} from './repair';

export type CheckerStatus =
  | 'clean' | 'replaced' | 'watermarked_cleaned' | 'manual_review'
  | 'own_branding' | 'processing' | 'unchecked';

export type CheckerFilter = 'all' | 'clean' | 'watermarked' | 'manual_review';

export type CheckerState = {
  status: CheckerStatus;
  /** Filter bucket this photo belongs to ('unchecked' shows only in All). */
  bucket: CheckerFilter | 'unchecked';
  wmClass: 'platform' | 'own_branding' | 'uncertain' | 'none';
  confidencePct: number | null;
  watermarked: boolean;
  needsReplacement: boolean;
  enhanced: boolean;
  replacementAvailable: boolean;
  matchConfidencePct: number | null;
};

export const REPLACE_MATCH_THRESHOLD = 0.6;

const pct = (v: any): number | null => {
  if (v == null || isNaN(Number(v))) return null;
  const n = Number(v);
  return Math.round(Math.min(100, Math.max(0, n <= 1 ? n * 100 : n)));
};

export function wmClassOf(img: any): CheckerState['wmClass'] {
  const c = String(img?.wm_class || '').toLowerCase();
  if (c === 'platform' || c === 'own_branding' || c === 'uncertain') return c;
  if (img?.logo_found) return 'platform';
  return 'none';
}

export function isReplaced(img: any): boolean {
  return !!(img?.replaced || img?.replacement?.applied
    || img?.clean_method === 'replaced' || img?.wm_status === 'replaced');
}

export function deriveCheckerState(img: any): CheckerState {
  const clean = cleanStatusOf(img);
  const wmStatus = String(img?.wm_status || '').toLowerCase();
  const wmClass = wmClassOf(img);
  const confidencePct = pct(img?.wm_confidence) ?? cleanConfidencePct(img);
  const replacementAvailable = !!(img?.replacement?.available || img?.replacement?.candidate_id);
  const matchConfidencePct = pct(img?.replacement?.match_confidence);
  const enhanced = !!(img?.enhanced || img?.enhancement_applied);
  const base = {wmClass, confidencePct, enhanced, replacementAvailable, matchConfidencePct};

  if (isReplaced(img)) {
    return {...base, status: 'replaced', bucket: 'clean', watermarked: false, needsReplacement: false};
  }
  if (wmStatus === 'processing' || clean === 'pending') {
    return {...base, status: 'processing', bucket: 'unchecked', watermarked: false, needsReplacement: false};
  }
  if (wmClass === 'own_branding') {
    return {...base, status: 'own_branding', bucket: 'clean', watermarked: false, needsReplacement: false};
  }
  if (wmStatus === 'clean') {
    return {...base, status: 'clean', bucket: 'clean', watermarked: false, needsReplacement: false};
  }
  if (wmStatus === 'manual_review' || wmClass === 'uncertain') {
    return {...base, status: 'manual_review', bucket: 'manual_review',
      watermarked: true, needsReplacement: true};
  }
  if (wmStatus === 'watermarked') {
    return clean === 'cleaned'
      ? {...base, status: 'watermarked_cleaned', bucket: 'watermarked', watermarked: true, needsReplacement: false}
      : {...base, status: 'manual_review', bucket: 'manual_review', watermarked: true, needsReplacement: true};
  }
  // Fallback: derive from the existing clean fields.
  const logoSeen = !!(img?.logo_found
    || (Array.isArray(img?.clean_regions) && img.clean_regions.length > 0));
  switch (clean) {
    case 'cleaned':
      return {...base, status: 'watermarked_cleaned', bucket: 'watermarked', watermarked: true, needsReplacement: false};
    case 'flagged':
      return {...base, status: 'manual_review', bucket: 'manual_review', watermarked: true, needsReplacement: true};
    case 'failed':
      return {...base, status: 'manual_review', bucket: 'manual_review', watermarked: logoSeen, needsReplacement: true};
    case 'kept_original':
      return logoSeen
        ? {...base, status: 'manual_review', bucket: 'manual_review', watermarked: true, needsReplacement: true}
        : {...base, status: 'clean', bucket: 'clean', watermarked: false, needsReplacement: false};
    default: // none
      if (img?.clean_checked || img?.clean_error_code === 'none_found') {
        return {...base, status: 'clean', bucket: 'clean', watermarked: false, needsReplacement: false};
      }
      return {...base, status: 'unchecked', bucket: 'unchecked', watermarked: false, needsReplacement: false};
  }
}

export type CheckerCounts = {
  total: number; clean: number; watermarked: number;
  replacementNeeded: number; needsReview: number; processing: number;
  done: number;
};

export function checkerCounts(images: any[]): CheckerCounts {
  const c: CheckerCounts = {total: 0, clean: 0, watermarked: 0,
    replacementNeeded: 0, needsReview: 0, processing: 0, done: 0};
  for (const img of images || []) {
    const s = deriveCheckerState(img);
    c.total += 1;
    if (s.bucket === 'clean') c.clean += 1;
    if (s.watermarked) c.watermarked += 1;
    if (s.needsReplacement) c.replacementNeeded += 1;
    if (s.status === 'manual_review') c.needsReview += 1;
    if (s.status === 'processing') c.processing += 1;
    if (s.status !== 'processing' && s.status !== 'unchecked') c.done += 1;
  }
  return c;
}

export function filterImages(images: any[], filter: CheckerFilter): any[] {
  if (filter === 'all') return images || [];
  return (images || []).filter((img) => deriveCheckerState(img).bucket === filter);
}

export function filterCounts(images: any[]): Record<CheckerFilter, number> {
  const out: Record<CheckerFilter, number> = {all: 0, clean: 0, watermarked: 0, manual_review: 0};
  for (const img of images || []) {
    out.all += 1;
    const b = deriveCheckerState(img).bucket;
    if (b !== 'unchecked') out[b] += 1;
  }
  return out;
}

/** Verdict for a replace-original match confidence (0..1 or 0..100). */
export function replaceMatchVerdict(confidence: any): 'ok' | 'low' | 'unknown' {
  const p = pct(confidence);
  if (p == null) return 'unknown';
  return p >= REPLACE_MATCH_THRESHOLD * 100 ? 'ok' : 'low';
}
