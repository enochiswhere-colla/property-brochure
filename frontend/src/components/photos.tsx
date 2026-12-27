import {useState} from 'react';
import {useTranslation} from 'react-i18next';
import Cropper from 'react-easy-crop';
import {Crop, X} from 'lucide-react';
import {Modal} from './ui';
import {
  ROOM_LABELS, normalizeRoomLabel, roomLabelKey,
  type DetectedCrop, type RoomLabel,
} from '../lib/photos';
import {useStore} from '../lib/store';
import {fmtNum} from '../lib/utils';

/** Room-label dropdown (EN/Urdu), separate from the free-text caption. */
export function RoomLabelSelect({value, onChange, disabled}: {
  value: string;
  onChange: (label: RoomLabel) => void;
  disabled?: boolean;
}) {
  const {t} = useTranslation();
  return (
    <label className="block mt-2">
      <span className="label">{t('roomLabel')}</span>
      <select aria-label={t('roomLabel')} className="input" disabled={disabled}
        value={normalizeRoomLabel(value)}
        onChange={(e) => onChange(e.target.value as RoomLabel)}>
        {ROOM_LABELS.map((label) => (
          <option key={label} value={label}>{t(roomLabelKey(label))}</option>
        ))}
      </select>
    </label>
  );
}

/**
 * Review grid for photos detected inside one screenshot: keep/reject
 * each crop, or adjust it with the same Cropper used for saved photos
 * (initial crop = detected bbox on the full screenshot). Nothing is
 * saved until the user continues with the screenshots.
 */
export function ScreenshotPhotoReview({candidates, preview, onChange}: {
  candidates: DetectedCrop[];
  /** Object URL of the full screenshot, for crop adjustment. */
  preview: string;
  onChange: (next: DetectedCrop[]) => void;
}) {
  const {t} = useTranslation();
  const uiLang = useStore((s) => s.lang);
  const [adjusting, setAdjusting] = useState<number | null>(null);
  const [crop, setCrop] = useState({x: 0, y: 0});
  const [zoom, setZoom] = useState(1);
  const [cropArea, setCropArea] = useState<any>(null);

  const patch = (i: number, next: Partial<DetectedCrop>) =>
    onChange(candidates.map((c, j) => (j === i ? {...c, ...next} : c)));

  const openAdjust = (i: number) => {
    // Fresh crop state per photo (never carry the last photo's crop).
    setCrop({x: 0, y: 0});
    setZoom(1);
    setCropArea(null);
    setAdjusting(i);
  };

  if (!candidates.length) return null;
  const current = adjusting != null ? candidates[adjusting] : null;
  return (
    <div className="mt-3">
      <p className="font-bold text-sm">{t('screenshotPhotosTitle')}</p>
      <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
        {t('screenshotPhotosHelp')}
      </p>
      <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 mt-2">
        {candidates.map((cand, i) => (
          <div key={i}
            className={`rounded-xl ring-1 p-2 ${cand.keep
              ? 'ring-brand-500' : 'ring-slate-200 dark:ring-slate-700 opacity-60'}`}>
            {cand.thumb_data_url
              ? <img src={cand.thumb_data_url} alt=""
                  className="h-24 w-full object-cover rounded-lg bg-slate-100" />
              : <div className="h-24 w-full rounded-lg bg-slate-100" />}
            <p className="text-xs font-semibold mt-1.5">
              {t('screenshotPhotoConfidence',
                {percent: fmtNum(Math.round(cand.confidence * 100), uiLang)})}
            </p>
            <label className="flex items-center gap-2 min-h-[44px] cursor-pointer">
              <input type="checkbox" className="h-5 w-5" checked={cand.keep}
                aria-label={t('screenshotPhotoKeep')}
                onChange={(e) => patch(i, {keep: e.target.checked})} />
              <span className="text-sm font-semibold">
                {t('screenshotPhotoKeep')}
              </span>
            </label>
            <div className="flex flex-wrap gap-1.5">
              <button type="button" className="btn2 !px-2.5"
                aria-label={t('screenshotPhotoAdjust')}
                title={t('screenshotPhotoAdjust')}
                disabled={!preview} onClick={() => openAdjust(i)}>
                <Crop size={15} />{t('screenshotPhotoAdjust')}
              </button>
              <button type="button" className="btn2 !px-2.5 !text-red-600"
                aria-label={t('screenshotPhotoReject')}
                title={t('screenshotPhotoReject')}
                onClick={() => patch(i, {keep: false})}>
                <X size={15} />{t('screenshotPhotoReject')}
              </button>
            </div>
          </div>
        ))}
      </div>
      {current && adjusting != null && (
        <Modal title={t('screenshotPhotoAdjust')}
          onClose={() => setAdjusting(null)}>
          <div className="relative h-72 rounded-xl overflow-hidden bg-black">
            <Cropper image={preview} crop={crop} zoom={zoom}
              initialCroppedAreaPixels={{
                x: current.bbox.x, y: current.bbox.y,
                width: current.bbox.w, height: current.bbox.h,
              }}
              onCropChange={setCrop} onZoomChange={setZoom}
              onCropComplete={(_a: any, b: any) => setCropArea(b)} />
          </div>
          <label className="label mt-3">{t('zoom')}
            <input type="range" min={1} max={3} step={0.1} value={zoom}
              onChange={(e) => setZoom(Number(e.target.value))}
              className="w-full" />
          </label>
          <button type="button" className="btn w-full mt-2" disabled={!cropArea}
            onClick={() => {
              patch(adjusting, {
                keep: true,
                bbox: {
                  x: Math.round(cropArea.x), y: Math.round(cropArea.y),
                  w: Math.round(cropArea.width),
                  h: Math.round(cropArea.height),
                },
              });
              setAdjusting(null);
            }}>
            {t('apply')}
          </button>
        </Modal>
      )}
    </div>
  );
}
