import {useMemo, useRef, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {
  AlertTriangle, ArrowLeft, ArrowRight, GripVertical, Star, Trash2,
} from 'lucide-react';
import {AuthImg} from './authimg';
import {
  PHOTO_LABELS, PHOTO_LABEL_TEXT, duplicateIds, findDuplicateGroups,
  movePhoto, normalizeCover, photoLabelOf, removeDuplicates, removePhoto,
  reorderPhoto, setCoverPhoto, setPhotoIncluded, setPhotoLabel,
  type ArrangePhoto, type PhotoLabel,
} from '../lib/photo-arrange';

// Arrange photos: order (drag, or move buttons for phone/keyboard), one
// cover photo, a plain room label, include/exclude, and duplicate warnings
// with one-tap removal. Controlled component: every change is handed back
// through onChange with the cover/order invariants already enforced (see
// lib/photo-arrange). Optional callbacks let the parent persist each kind
// of change (reorder / patch / delete) to the server.

export type PhotoArrangeCallbacks = {
  onReorder?: (photos: ArrangePhoto[]) => void;
  onPatch?: (photo: ArrangePhoto, patch: Record<string, any>) => void;
  onDelete?: (photo: ArrangePhoto, photos: ArrangePhoto[]) => void;
};

export function PhotoArrangePanel({photos, onChange, onReorder, onPatch, onDelete, disabled}: {
  photos: ArrangePhoto[];
  onChange: (photos: ArrangePhoto[]) => void;
} & PhotoArrangeCallbacks & {disabled?: boolean}) {
  const {t} = useTranslation();
  const [announce, setAnnounce] = useState('');
  const dragId = useRef<string | null>(null);
  const ordered = useMemo(() => normalizeCover(photos), [photos]);
  const groups = useMemo(() => findDuplicateGroups(ordered), [ordered]);
  const dupIds = useMemo(() => duplicateIds(ordered), [ordered]);
  const dupCount = dupIds.size;

  const labelText = (l: PhotoLabel) =>
    t(`photoLabel${l[0].toUpperCase()}${l.slice(1)}`, {defaultValue: PHOTO_LABEL_TEXT[l]});
  const nameOf = (p: ArrangePhoto, i: number) => {
    const l = photoLabelOf(p);
    return l ? labelText(l) : t('photoNumber', {defaultValue: 'Photo {{number}}', number: i + 1});
  };

  const applyOrder = (next: ArrangePhoto[], message: string) => {
    onChange(next); onReorder?.(next); setAnnounce(message);
  };

  if (!ordered.length) {
    return (
      <section aria-label={t('photoArrangeTitle', {defaultValue: 'Arrange photos'})}>
        <p className="text-sm text-slate-500 dark:text-slate-400" role="status">
          {t('photoArrangeEmpty', {defaultValue: 'No photos yet. Add photos first, then arrange them here.'})}
        </p>
      </section>
    );
  }

  return (
    <section aria-label={t('photoArrangeTitle', {defaultValue: 'Arrange photos'})} className="space-y-3">
      <div>
        <h3 className="font-bold">{t('photoArrangeTitle', {defaultValue: 'Arrange photos'})}</h3>
        <p className="text-sm text-slate-500 dark:text-slate-400 mt-0.5">
          {t('photoArrangeHelp', {defaultValue: 'Put the best photo first and mark it as the cover. Drag a photo, or use the move buttons. Name each room, and turn off any photo you do not want in the brochure.'})}
        </p>
      </div>

      {dupCount > 0 && (
        <div className="rounded-xl bg-amber-50 dark:bg-amber-900/30 ring-1 ring-amber-300 dark:ring-amber-700 p-3" role="alert">
          <p className="font-bold text-sm flex items-center gap-1.5">
            <AlertTriangle size={15} aria-hidden />
            {t('photoDuplicatesFound', {
              defaultValue: '{{count}} duplicate photo(s) found. Each photo should appear once.',
              count: dupCount,
            })}
          </p>
          <button type="button" className="btn2 !px-3 mt-2" disabled={disabled}
            onClick={() => {
              const next = removeDuplicates(ordered);
              onChange(next);
              groups.forEach((g) => g.duplicates.forEach((p) => onDelete?.(p, next)));
              setAnnounce(t('photoDuplicatesRemoved', {defaultValue: 'Duplicates removed. One copy of each photo is kept.'}));
            }}>
            {t('photoRemoveDuplicates', {defaultValue: 'Remove duplicates'})}
          </button>
        </div>
      )}

      <p className="sr-only" role="status" aria-live="polite">{announce}</p>

      <ol className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-3 list-none p-0 m-0">
        {ordered.map((p, i) => {
          const isCover = !!p.is_main;
          const included = p.included !== false;
          const isDup = dupIds.has(String(p.id));
          const name = nameOf(p, i);
          return (
            <li key={String(p.id)}
              data-photo-id={String(p.id)}
              draggable={!disabled}
              onDragStart={(e) => {
                dragId.current = String(p.id);
                e.dataTransfer?.setData('text/plain', String(p.id));
                if (e.dataTransfer) e.dataTransfer.effectAllowed = 'move';
              }}
              onDragOver={(e) => { if (dragId.current) e.preventDefault(); }}
              onDrop={(e) => {
                e.preventDefault();
                const from = dragId.current || e.dataTransfer?.getData('text/plain');
                dragId.current = null;
                if (from && from !== String(p.id)) {
                  applyOrder(reorderPhoto(ordered, from, p.id),
                    t('photoMoved', {defaultValue: '{{name}} moved.', name}));
                }
              }}
              onDragEnd={() => { dragId.current = null; }}
              className={`rounded-xl ring-1 p-2.5 ${isCover
                ? 'ring-brand-600 bg-brand-50/60 dark:bg-brand-900/20'
                : 'ring-slate-200 dark:ring-slate-700'} ${included ? '' : 'opacity-60'}`}>
              <div className="relative">
                <AuthImg src={p.thumb_url || p.url} alt={name}
                  className="w-full h-40 object-cover rounded-xl bg-slate-100 dark:bg-slate-800" />
                <span className="absolute top-2 start-2 badge bg-black/60 text-white" aria-hidden>
                  {i + 1}
                </span>
                {isCover && (
                  <span className="absolute top-2 end-2 badge bg-brand-600 text-white">
                    <Star size={12} aria-hidden />
                    {t('photoCover', {defaultValue: 'Cover photo'})}
                  </span>
                )}
                {isDup && (
                  <span className="absolute bottom-2 start-2 badge bg-amber-500 text-white">
                    {t('photoDuplicate', {defaultValue: 'Duplicate'})}
                  </span>
                )}
              </div>

              <label className="label mt-2" htmlFor={`photo-label-${p.id}`}>
                {t('photoLabel', {defaultValue: 'What is this photo of?'})}
              </label>
              <select id={`photo-label-${p.id}`} className="input min-h-[44px]"
                aria-label={t('photoLabelFor', {defaultValue: 'Label for {{name}}', name})}
                value={photoLabelOf(p)} disabled={disabled}
                onChange={(e) => {
                  const label = e.target.value as PhotoLabel | '';
                  onChange(setPhotoLabel(ordered, p.id, label));
                  onPatch?.(p, {label: label || null});
                }}>
                <option value="">{t('photoLabelNone', {defaultValue: 'Choose…'})}</option>
                {PHOTO_LABELS.map((l) => (
                  <option key={l} value={l}>{labelText(l)}</option>
                ))}
              </select>

              <div className="flex flex-wrap gap-1.5 mt-2">
                <span className="btn2 !px-2 cursor-grab" aria-hidden title={t('photoDragHint', {defaultValue: 'Drag to move'})}>
                  <GripVertical size={15} />
                </span>
                <button type="button" className="btn2 !px-3" disabled={disabled || i === 0}
                  aria-label={t('photoMoveEarlier', {defaultValue: 'Move {{name}} earlier', name})}
                  onClick={() => applyOrder(movePhoto(ordered, p.id, -1),
                    t('photoMovedEarlier', {defaultValue: '{{name}} moved earlier.', name}))}>
                  <ArrowLeft size={15} aria-hidden />
                  <span className="sr-only sm:not-sr-only">{t('photoEarlier', {defaultValue: 'Earlier'})}</span>
                </button>
                <button type="button" className="btn2 !px-3" disabled={disabled || i === ordered.length - 1}
                  aria-label={t('photoMoveLater', {defaultValue: 'Move {{name}} later', name})}
                  onClick={() => applyOrder(movePhoto(ordered, p.id, 1),
                    t('photoMovedLater', {defaultValue: '{{name}} moved later.', name}))}>
                  <span className="sr-only sm:not-sr-only">{t('photoLater', {defaultValue: 'Later'})}</span>
                  <ArrowRight size={15} aria-hidden />
                </button>
                <button type="button" aria-pressed={isCover}
                  className={isCover ? 'btn !px-3' : 'btn2 !px-3'} disabled={disabled || isCover}
                  aria-label={t('photoSetCover', {defaultValue: 'Make {{name}} the cover photo', name})}
                  onClick={() => {
                    const next = setCoverPhoto(ordered, p.id);
                    onChange(next);
                    onPatch?.(p, {is_main: true, included: true});
                    setAnnounce(t('photoCoverSet', {defaultValue: '{{name}} is now the cover photo.', name}));
                  }}>
                  <Star size={15} aria-hidden />{t('photoCoverShort', {defaultValue: 'Cover'})}
                </button>
                <label className="btn2 !px-3 cursor-pointer">
                  <input type="checkbox" className="h-5 w-5" checked={included} disabled={disabled}
                    aria-label={t('photoInclude', {defaultValue: 'Include {{name}} in the brochure', name})}
                    onChange={(e) => {
                      onChange(setPhotoIncluded(ordered, p.id, e.target.checked));
                      onPatch?.(p, {included: e.target.checked});
                    }} />
                  {t('include')}
                </label>
                <button type="button" className="btn2 !px-3 !text-red-600" disabled={disabled}
                  aria-label={t('photoDelete', {defaultValue: 'Delete {{name}}', name})}
                  onClick={() => {
                    const next = removePhoto(ordered, p.id);
                    onChange(next);
                    onDelete?.(p, next);
                    setAnnounce(isCover && next.length
                      ? t('photoCoverPromoted', {defaultValue: 'Cover photo deleted. The next photo is now the cover.'})
                      : t('photoDeleted', {defaultValue: '{{name}} deleted.', name}));
                  }}>
                  <Trash2 size={15} aria-hidden />{t('delete')}
                </button>
              </div>
              {!included && (
                <p className="text-xs text-slate-500 dark:text-slate-400 mt-1.5" role="status">
                  {t('photoExcludedNote', {defaultValue: 'Not in the brochure. Turn on Include to use it.'})}
                </p>
              )}
            </li>
          );
        })}
      </ol>
    </section>
  );
}
