import {useRef, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {ImagePlus, Loader2} from 'lucide-react';
import {
  extractScreenshotPhotos, screenshotProblem,
  type ScreenshotPhoto, type ScreenshotPhotosResult,
} from '../lib/screenshots';

// "Take photos out of a screenshot": pick a listing screenshot, the server
// (or this device, as fallback) cuts out the photos shown in it, and the
// result is handed to the parent to add like normal photos. The message
// shown is always the honest outcome — found, none found, or unavailable.

export function ScreenshotPhotosPanel({propertyId, onPhotos, disabled, extractImpl}: {
  propertyId?: string | number;
  onPhotos: (photos: ScreenshotPhoto[], result: ScreenshotPhotosResult) => void;
  disabled?: boolean;
  /** Test seam. */
  extractImpl?: typeof extractScreenshotPhotos;
}) {
  const {t} = useTranslation();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const seqRef = useRef(0);

  const run = async (file: File) => {
    if (screenshotProblem(file)) {
      setMessage(t('screenshotPanelBadFile', {
        defaultValue: 'That file cannot be read as a screenshot. Choose a picture file.',
      }));
      return;
    }
    const seq = ++seqRef.current;
    setBusy(true);
    setMessage('');
    try {
      const result = await (extractImpl || extractScreenshotPhotos)(file, {propertyId});
      if (seq !== seqRef.current) return; // a newer pick replaced this one
      setMessage(t(result.messageKey, {defaultValue: result.message, count: result.photos.length}));
      if (result.photos.length) onPhotos(result.photos, result);
    } catch {
      if (seq === seqRef.current) {
        setMessage(t('screenshotPanelUnavailable', {
          defaultValue: 'The photos could not be taken out of this screenshot. Add the photos by hand.',
        }));
      }
    } finally {
      if (seq === seqRef.current) setBusy(false);
    }
  };

  return (
    <section className="card !p-4" aria-label={t('screenshotPanelTitle', {defaultValue: 'Photos from a screenshot'})}>
      <h3 className="font-bold">{t('screenshotPanelTitle', {defaultValue: 'Photos from a screenshot'})}</h3>
      <p className="text-sm text-slate-500 dark:text-slate-400 mt-0.5">
        {t('screenshotPanelHelp', {defaultValue: 'If your screenshot shows the property photos, pick it here and we will take those photos out for the brochure. Check each one after.'})}
      </p>
      <label className={`btn2 mt-3 ${disabled || busy ? 'opacity-50 pointer-events-none' : 'cursor-pointer'}`}>
        {busy ? <Loader2 size={16} className="animate-spin" aria-hidden /> : <ImagePlus size={16} aria-hidden />}
        {busy
          ? t('screenshotPanelWorking', {defaultValue: 'Taking photos out…'})
          : t('screenshotPanelChoose', {defaultValue: 'Choose screenshot'})}
        <input type="file" accept="image/*" className="sr-only"
          aria-label={t('screenshotPanelChoose', {defaultValue: 'Choose screenshot'})}
          disabled={disabled || busy}
          onChange={(e) => {
            const f = e.target.files?.[0];
            e.target.value = '';
            if (f) run(f);
          }} />
      </label>
      {message && <p className="text-sm font-semibold mt-2" role="status">{message}</p>}
    </section>
  );
}
