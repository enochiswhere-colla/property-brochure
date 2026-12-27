// Photo arranging logic (pure, unit-tested).
//
// One source of truth for order / cover / label / include / duplicates so
// the arranging UI, Create and any future screen agree. Invariants after
// every helper here:
//   * exactly one cover photo (is_main) whenever photos exist — the cover
//     is an included photo when any photo is included;
//   * sort_order matches array order (0..n-1);
//   * deleting or excluding the cover promotes the next included photo
//     (in order), never leaves the brochure coverless.
// Labels are stored on `label` (backend column to add — see coordinator
// report); `caption` (free text) is left untouched.

export const PHOTO_LABELS = [
  'front', 'lounge', 'bedroom', 'kitchen', 'bathroom', 'dining',
  'study', 'terrace', 'garden', 'parking', 'other',
] as const;
export type PhotoLabel = (typeof PHOTO_LABELS)[number];

/** English fallback text; i18n keys are `photoLabel<Capitalised>`. */
export const PHOTO_LABEL_TEXT: Record<PhotoLabel, string> = {
  front: 'Front', lounge: 'Lounge', bedroom: 'Bedroom', kitchen: 'Kitchen',
  bathroom: 'Bathroom', dining: 'Dining', study: 'Study', terrace: 'Terrace',
  garden: 'Garden', parking: 'Parking', other: 'Other',
};

export type ArrangePhoto = {
  id: string | number;
  url?: string; thumb_url?: string; source_url?: string;
  caption?: string; label?: string;
  included?: boolean; is_main?: boolean; sort_order?: number;
  content_hash?: string; hash?: string; phash?: string;
  [key: string]: any;
};

export const isPhotoLabel = (v: any): v is PhotoLabel =>
  (PHOTO_LABELS as readonly string[]).includes(String(v || ''));

/** Label for display: explicit label, else a caption that is exactly a label. */
export function photoLabelOf(p: ArrangePhoto): PhotoLabel | '' {
  if (isPhotoLabel(p?.label)) return p.label as PhotoLabel;
  const cap = String(p?.caption || '').trim().toLowerCase();
  return isPhotoLabel(cap) ? (cap as PhotoLabel) : '';
}

const withOrder = <T extends ArrangePhoto>(photos: T[]): T[] =>
  photos.map((p, i) => (p.sort_order === i ? p : {...p, sort_order: i}));

/**
 * Enforce exactly-one-cover. Preference: current cover if included, else
 * first included photo, else current cover, else first photo. This is what
 * promotes the next photo when the cover is deleted or excluded.
 */
export function normalizeCover<T extends ArrangePhoto>(photos: T[]): T[] {
  if (!photos.length) return photos;
  const included = photos.filter((p) => p.included !== false);
  const cover = included.find((p) => p.is_main) || included[0]
    || photos.find((p) => p.is_main) || photos[0];
  return withOrder(photos.map((p) => {
    const main = p === cover;
    return p.is_main === main ? p : {...p, is_main: main};
  }));
}

export const coverPhoto = <T extends ArrangePhoto>(photos: T[]): T | undefined =>
  normalizeCover(photos).find((p) => p.is_main);

export function movePhoto<T extends ArrangePhoto>(
  photos: T[], id: string | number, dir: -1 | 1,
): T[] {
  const i = photos.findIndex((p) => String(p.id) === String(id));
  const j = i + dir;
  if (i < 0 || j < 0 || j >= photos.length) return normalizeCover(photos);
  const next = [...photos];
  [next[i], next[j]] = [next[j], next[i]];
  return normalizeCover(next);
}

/** Drag-and-drop reorder: move `id` to the position of `overId`. */
export function reorderPhoto<T extends ArrangePhoto>(
  photos: T[], id: string | number, overId: string | number,
): T[] {
  const from = photos.findIndex((p) => String(p.id) === String(id));
  const to = photos.findIndex((p) => String(p.id) === String(overId));
  if (from < 0 || to < 0 || from === to) return normalizeCover(photos);
  const next = [...photos];
  const [moved] = next.splice(from, 1);
  next.splice(to, 0, moved);
  return normalizeCover(next);
}

/** Set the cover. A cover is always included (an excluded cover is useless). */
export function setCoverPhoto<T extends ArrangePhoto>(
  photos: T[], id: string | number,
): T[] {
  if (!photos.some((p) => String(p.id) === String(id))) return normalizeCover(photos);
  return normalizeCover(photos.map((p) => String(p.id) === String(id)
    ? {...p, is_main: true, included: true}
    : {...p, is_main: false}));
}

/** Delete a photo; deleting the cover promotes the next included photo. */
export function removePhoto<T extends ArrangePhoto>(
  photos: T[], id: string | number,
): T[] {
  return normalizeCover(photos.filter((p) => String(p.id) !== String(id)));
}

export function setPhotoLabel<T extends ArrangePhoto>(
  photos: T[], id: string | number, label: PhotoLabel | '',
): T[] {
  return normalizeCover(photos.map((p) => String(p.id) === String(id)
    ? {...p, label: label || undefined}
    : p));
}

/** Include/exclude. Excluding the cover promotes the next included photo. */
export function setPhotoIncluded<T extends ArrangePhoto>(
  photos: T[], id: string | number, included: boolean,
): T[] {
  return normalizeCover(photos.map((p) => String(p.id) === String(id)
    ? {...p, included}
    : p));
}

// --- Duplicates -----------------------------------------------------------

const SIZE_PARAMS = /^(w|h|width|height|quality|q|fit|crop|auto|dpr|resize|thumb|thumbnail|utm_.*|fbclid|gclid)$/i;

/** URL identity ignoring size/tracking params, so resized copies match. */
export function normalizePhotoUrl(raw?: string | null): string {
  const s = String(raw || '').trim();
  if (!s) return '';
  try {
    const u = new URL(s, 'http://local.invalid');
    const keep: string[] = [];
    u.searchParams.forEach((v, k) => { if (!SIZE_PARAMS.test(k)) keep.push(`${k}=${v}`); });
    keep.sort();
    const host = u.hostname === 'local.invalid' ? '' : u.hostname.toLowerCase();
    return `${host}${u.pathname.replace(/\/+$/, '')}${keep.length ? '?' + keep.join('&') : ''}`;
  } catch {
    return s.split(/[?#]/)[0].replace(/\/+$/, '').toLowerCase();
  }
}

function phashDistance(a: string, b: string): number | null {
  if (!a || !b || a.length !== b.length || !/^[0-9a-f]+$/i.test(a) || !/^[0-9a-f]+$/i.test(b)) return null;
  let d = 0;
  for (let i = 0; i < a.length; i++) {
    let x = parseInt(a[i], 16) ^ parseInt(b[i], 16);
    while (x) { d += x & 1; x >>= 1; }
  }
  return d;
}

export type DuplicateGroup<T extends ArrangePhoto = ArrangePhoto> = {
  /** Photo kept by default: the cover if it is in the group, else the first. */
  keep: T;
  duplicates: T[];
  reason: 'same-file' | 'same-link' | 'looks-same';
};

/**
 * Duplicate groups by exact content hash, by (size-insensitive) link, or by
 * near-identical perceptual hash (Hamming distance <= 5, the backend rule).
 * A photo appears in at most one group; groups of one are not returned.
 */
export function findDuplicateGroups<T extends ArrangePhoto>(photos: T[]): DuplicateGroup<T>[] {
  const parent = photos.map((_, i) => i);
  const find = (i: number): number => (parent[i] === i ? i : (parent[i] = find(parent[i])));
  const union = (a: number, b: number) => { parent[find(a)] = find(b); };
  const reasons = new Map<string, DuplicateGroup['reason']>();
  const link = (a: number, b: number, reason: DuplicateGroup['reason']) => {
    union(a, b);
    const key = `${Math.min(a, b)}:${Math.max(a, b)}`;
    if (!reasons.has(key) || reason === 'same-file') reasons.set(key, reason);
  };
  for (let i = 0; i < photos.length; i++) {
    for (let j = i + 1; j < photos.length; j++) {
      const a = photos[i], b = photos[j];
      const ha = String(a.content_hash || a.hash || ''), hb = String(b.content_hash || b.hash || '');
      if (ha && ha === hb) { link(i, j, 'same-file'); continue; }
      const ua = normalizePhotoUrl(a.source_url || a.url), ub = normalizePhotoUrl(b.source_url || b.url);
      if (ua && ua === ub) { link(i, j, 'same-link'); continue; }
      const d = phashDistance(String(a.phash || ''), String(b.phash || ''));
      if (d !== null && d <= 5) link(i, j, 'looks-same');
    }
  }
  const byRoot = new Map<number, number[]>();
  photos.forEach((_, i) => {
    const r = find(i);
    byRoot.set(r, [...(byRoot.get(r) || []), i]);
  });
  const groups: DuplicateGroup<T>[] = [];
  for (const idxs of byRoot.values()) {
    if (idxs.length < 2) continue;
    const members = idxs.map((i) => photos[i]);
    const keep = members.find((p) => p.is_main && p.included !== false)
      || members.find((p) => p.included !== false) || members[0];
    let reason: DuplicateGroup['reason'] = 'looks-same';
    for (const [key, r] of reasons) {
      const [a, b] = key.split(':').map(Number);
      if (idxs.includes(a) && idxs.includes(b)) {
        if (r === 'same-file') { reason = r; break; }
        if (r === 'same-link') reason = r;
      }
    }
    groups.push({keep, duplicates: members.filter((p) => p !== keep), reason});
  }
  return groups;
}

/** Ids that are duplicates of another (kept) photo. */
export const duplicateIds = <T extends ArrangePhoto>(photos: T[]): Set<string> =>
  new Set(findDuplicateGroups(photos).flatMap((g) => g.duplicates.map((p) => String(p.id))));

/** Remove every duplicate, keeping one copy (the cover copy wins). */
export function removeDuplicates<T extends ArrangePhoto>(photos: T[]): T[] {
  const drop = duplicateIds(photos);
  return normalizeCover(photos.filter((p) => !drop.has(String(p.id))));
}
