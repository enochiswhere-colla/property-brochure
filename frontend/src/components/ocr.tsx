import {useRef, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {Camera, ScanText, Loader2} from 'lucide-react';
import {ocrImage} from '../lib/ocr';
import {PasteTextSummary} from './setup';
import {useStore} from '../lib/store';

// "Read a screenshot" tab: choose a listing screenshot, read its words
// on-device (English + Urdu), let the user check/fix the words, then hand
// the text to the same extraction flow as pasted text.
export function ScreenshotOcrPanel({busy, onUseText}: {
  busy: boolean;
  onUseText: (text: string) => void;
}) {
  const {t} = useTranslation();
  const toast = useStore((s) => s.toast);
  const [lang, setLang] = useState<'eng+urd' | 'eng' | 'urd'>('eng+urd');
  const [reading, setReading] = useState(false);
  const [phase, setPhase] = useState('');
  const [pct, setPct] = useState(0);
  const [text, setText] = useState('');
  const [preview, setPreview] = useState('');
  const [failed, setFailed] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const read = async (file: File) => {
    setFailed(false); setText(''); setReading(true); setPct(0);
    setPhase(t('screenshotLoading'));
    try { setPreview(URL.createObjectURL(file)); } catch { setPreview(''); }
    try {
      const out = await ocrImage(file, lang, (p) => {
        setPct(Math.round(p.progress * 100));
        setPhase(p.status === 'recognizing text' ? t('screenshotReading') : t('screenshotLoading'));
      });
      if (!out) setFailed(true);
      setText(out);
    } catch {
      setFailed(true);
      toast(t('screenshotNone'), 'err');
    } finally {
      setReading(false); setPhase('');
    }
  };

  return (
    <div>
      <h2 className="font-extrabold text-lg">{t('screenshotTitle')}</h2>
      <p className="text-sm text-slate-500 dark:text-slate-400 mt-1 mb-3">{t('screenshotHelp')}</p>
      <div className="flex flex-wrap items-center gap-2 mb-3">
        <span className="label !mb-0">{t('screenshotLang')}</span>
        {([['eng+urd', t('langBoth')], ['eng', t('english')], ['urd', t('urdu')]] as const).map(([v, label]) => (
          <button key={v} type="button" aria-pressed={lang === v}
            className={lang === v ? 'btn !px-3' : 'btn2 !px-3'} onClick={() => setLang(v)}>
            {label}
          </button>
        ))}
      </div>
      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn" disabled={reading || busy} onClick={() => fileRef.current?.click()}>
          <ScanText size={16} />{t('screenshotChoose')}
        </button>
        <label className="btn2 cursor-pointer">
          <Camera size={16} />{t('camera')}
          <input type="file" accept="image/*" capture="environment" className="sr-only"
            aria-label={t('camera')}
            onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) read(f); }} />
        </label>
        <input ref={fileRef} type="file" accept="image/*" className="sr-only" aria-label={t('screenshotChoose')}
          onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) read(f); }} />
      </div>

      {preview && <img src={preview} alt="" className="mt-3 max-h-56 w-full object-contain rounded-xl ring-1 ring-slate-200 dark:ring-slate-700 bg-slate-50 dark:bg-slate-800" />}

      {reading && (
        <div className="mt-3" role="status" aria-live="polite">
          <p className="font-semibold text-sm flex items-center gap-2">
            <Loader2 size={16} className="animate-spin" aria-hidden />{phase}
          </p>
          <div className="h-2.5 rounded bg-slate-200 dark:bg-slate-700 mt-2" role="progressbar"
            aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct} aria-label={t('screenshotReading')}>
            <div className="h-full rounded bg-brand-600 transition-all" style={{width: `${Math.max(4, pct)}%`}} />
          </div>
        </div>
      )}

      {failed && !reading && (
        <p className="rounded-xl bg-amber-50 dark:bg-amber-900/30 p-3 text-sm mt-3" role="alert">{t('screenshotNone')}</p>
      )}

      {text && (
        <div className="mt-3">
          <label className="label" htmlFor="ocr-text">{t('screenshotText')}</label>
          <textarea id="ocr-text" rows={9} className="input !text-base" value={text}
            onChange={(e) => setText(e.target.value)} />
          <PasteTextSummary text={text} />
          <button type="button" className="btn mt-3" disabled={!text.trim() || busy}
            onClick={() => onUseText(text)}>
            {busy ? t('readingText') : t('screenshotUse')}
          </button>
        </div>
      )}
    </div>
  );
}
