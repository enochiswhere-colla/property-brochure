import {useRef, useState} from 'react';
import {useTranslation} from 'react-i18next';
import {
  AlertTriangle, Bookmark, Camera, ClipboardPaste, Upload,
} from 'lucide-react';
import {useStore} from '../lib/store';
import {fmtNum} from '../lib/utils';
import {
  classifySmartFile, classifySmartInput, extractImageLinksFromHtml,
  readRichClipboard, type SmartInput,
} from '../lib/repair';
import type {AlternativeKind} from './extraction';

// Friend prompt 2026-12-26 B + UI/UX: one Add-property screen. The big
// box auto-detects link / listing text / page HTML / capture JSON /
// dropped file and routes it; a policy-blocked site link (Zameen,
// Graana, OLX, PropertyOnline) gets an instant plain notice with
// one-tap working methods — no submit, no server wait. The method tabs
// stay below as the secondary route.

export function BlockedLinkNotice({site, onAlternative}: {
  site: string;
  onAlternative?: (k: AlternativeKind) => void;
}) {
  const {t} = useTranslation();
  return (
    <div className="rounded-2xl ring-2 ring-amber-400 dark:ring-amber-500 bg-amber-50 dark:bg-amber-900/30 p-4 mt-3"
      role="alert" data-testid="blocked-link-notice">
      <p className="font-extrabold flex items-start gap-2">
        <AlertTriangle size={20} className="shrink-0 mt-0.5 text-amber-600" aria-hidden />
        {t('blockedLinkTitle', {site})}
      </p>
      <p className="text-sm mt-1.5">{t('blockedLinkBody')}</p>
      {onAlternative && (
        <div className="flex flex-col sm:flex-row flex-wrap gap-2 mt-3">
          <button type="button" className="btn" onClick={() => onAlternative('bookmarklet')}>
            <Bookmark size={16} />{t('blockedUseSendOpen')}
          </button>
          <button type="button" className="btn2" onClick={() => onAlternative('paste')}>
            <ClipboardPaste size={16} />{t('blockedUsePasteText')}
          </button>
          <button type="button" className="btn2" onClick={() => onAlternative('upload')}>
            <Upload size={16} />{t('blockedUseUpload')}
          </button>
          <button type="button" className="btn2" onClick={() => onAlternative('screenshot')}>
            <Camera size={16} />{t('blockedUseScreenshot')}
          </button>
        </div>
      )}
    </div>
  );
}

/** Always-visible plain note on every link box: the four big sites
 * refuse direct link reading under their terms, and one click on
 * "Send open page" on the user's own open listing sends the details
 * and photos here and opens Check details. Said upfront, before the
 * user pastes a link that can never be read directly. */
export function LinkRefusedNote() {
  const {t} = useTranslation();
  return (
    <p className="text-sm rounded-xl bg-amber-50 dark:bg-amber-900/30 p-3 mb-3"
      data-testid="link-refused-note">{t('linkRefusedNote')}</p>
  );
}

export type SmartRoute =
  | {kind: 'link'; url: string}
  | {kind: 'text'; content: string}
  | {kind: 'html'; content: string; imageLinks: string[]}
  | {kind: 'capture-json'; content: string};

export function SmartAddBox({busy, disabled, initialValue = '', onRoute, onFiles, onAlternative, onBlockedLink}: {
  busy?: boolean;
  disabled?: boolean;
  /** Prefilled link/text (dashboard link box, phone share target). */
  initialValue?: string;
  onRoute: (route: SmartRoute) => void;
  /** Dropped/chosen files (saved page, capture JSON, screenshots). */
  onFiles: (files: File[]) => void;
  onAlternative: (k: AlternativeKind) => void;
  /** Keep the blocked link as the source for paste/upload routes. */
  onBlockedLink?: (url: string) => void;
}) {
  const {t} = useTranslation();
  const lang = useStore((s) => s.lang);
  const [value, setValue] = useState(initialValue);
  const [note, setNote] = useState('');
  const [noteIsError, setNoteIsError] = useState(false);
  const [drag, setDrag] = useState(false);
  const boxRef = useRef<HTMLTextAreaElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const detected: SmartInput = classifySmartInput(value);
  const blocked = detected.kind === 'blocked-link';

  const say = (msg: string, isError = false) => { setNote(msg); setNoteIsError(isError); };

  const setContent = (content: string) => {
    setValue(content);
    const d = classifySmartInput(content);
    if (d.kind === 'blocked-link' && d.url) onBlockedLink?.(d.url);
  };

  const routeFiles = (files: File[]) => {
    if (!files.length) return;
    const kinds = files.map((f) => classifySmartFile(f));
    if (kinds.every((k) => k === 'unknown')) {
      say(t('smartUnknownFile'), true);
      return;
    }
    if (kinds.includes('unknown')) say(t('smartUnknownFile'), true); else say('');
    onFiles(files.filter((_, i) => kinds[i] !== 'unknown'));
  };

  // Rich paste (Ctrl+V / long-press): keep the copied page's HTML so its
  // photo links survive; a copied screenshot goes to screenshot reading.
  // Plain text pastes behave exactly as before.
  const onPaste = (e: React.ClipboardEvent) => {
    const files = [...(e.clipboardData?.files || [])]
      .filter((f) => f.type.startsWith('image/'));
    if (files.length) {
      e.preventDefault();
      say(t('smartImageRouted'));
      onFiles(files);
      return;
    }
    const html = e.clipboardData?.getData('text/html') || '';
    if (html.trim() && /<(img|a|div|p|h[1-6]|table|ul|section|article)\b/i.test(html)) {
      e.preventDefault();
      setContent(html);
      const count = extractImageLinksFromHtml(html).length;
      say(count
        ? t('smartRichPaste', {count: fmtNum(count, lang)})
        : t('smartRichNoPhotos'));
    }
  };

  // Paste button: navigator.clipboard.read() for rich HTML where the
  // browser allows it, honest fallback guidance where it does not.
  const pasteButton = async () => {
    try {
      const rich = await readRichClipboard();
      if (rich.imageFile) {
        say(t('smartImageRouted'));
        onFiles([rich.imageFile]);
        return;
      }
      if (rich.html && /<(img|a|div|p|h[1-6]|table|ul|section|article)\b/i.test(rich.html)) {
        setContent(rich.html);
        const count = extractImageLinksFromHtml(rich.html).length;
        say(count
          ? t('smartRichPaste', {count: fmtNum(count, lang)})
          : t('smartRichNoPhotos'));
        return;
      }
      if (rich.text) { setContent(rich.text); say(''); }
    } catch (err: any) {
      say(t(err?.message === 'clipboardEmpty'
        ? 'smartClipboardEmpty' : 'smartClipboardDenied'), true);
      boxRef.current?.focus();
    }
  };

  const start = () => {
    if (blocked) {
      // No wasted wait: never send a blocked link to the server.
      if (detected.url) onBlockedLink?.(detected.url);
      return;
    }
    if (detected.kind === 'link' && detected.url) {
      onRoute({kind: 'link', url: detected.url});
    } else if (detected.kind === 'html') {
      onRoute({kind: 'html', content: value, imageLinks: detected.imageLinks || []});
    } else if (detected.kind === 'capture-json') {
      onRoute({kind: 'capture-json', content: value});
    } else if (detected.kind === 'text') {
      onRoute({kind: 'text', content: value});
    }
  };

  const detectedNote = !value.trim() ? ''
    : detected.kind === 'link' ? t('smartDetectedLink')
    : detected.kind === 'text' ? t('smartDetectedText')
    : detected.kind === 'html'
      ? t('smartDetectedHtml', {count: fmtNum(detected.imageLinks?.length || 0, lang)})
    : detected.kind === 'capture-json' ? t('smartDetectedCapture')
    : '';

  return (
    <div className="card" data-testid="smart-add">
      <h2 className="font-extrabold text-xl">{t('smartTitle')}</h2>
      <p className="text-sm text-slate-500 dark:text-slate-400 mt-1 mb-3">{t('smartHelp')}</p>
      <LinkRefusedNote />
      <div className={`rounded-2xl border-2 border-dashed p-2 transition-colors ${drag
        ? 'border-brand-600 bg-brand-50 dark:bg-slate-800'
        : 'border-slate-300 dark:border-slate-600'}`}
        onDragEnter={(e) => { e.preventDefault(); setDrag(true); }}
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node)) setDrag(false);
        }}
        onDrop={(e) => {
          e.preventDefault(); setDrag(false);
          routeFiles([...(e.dataTransfer.files || [])]);
        }}>
        <label className="label !text-base" htmlFor="smart-add-box">{t('smartTitle')}</label>
        <textarea id="smart-add-box" ref={boxRef} rows={5} dir="auto"
          className="input !text-base !py-3.5" placeholder={t('smartPlaceholder')}
          value={value} disabled={disabled || busy}
          onChange={(e) => { setContent(e.target.value); say(''); }}
          onPaste={onPaste} />
        <p className="text-sm text-slate-500 dark:text-slate-400 mt-1.5 px-1" role="status">
          {t('smartDropHere')}
        </p>
      </div>
      {detectedNote && !blocked && (
        <p className="text-sm font-semibold text-brand-700 dark:text-brand-100 mt-2" role="status">
          {detectedNote}
        </p>
      )}
      {note && (
        <p className={`text-sm mt-2 ${noteIsError
          ? 'text-red-600 dark:text-red-400 font-semibold'
          : 'text-brand-700 dark:text-brand-100'}`}
          role={noteIsError ? 'alert' : 'status'}>{note}</p>
      )}
      {blocked && detected.site && (
        <BlockedLinkNotice site={detected.site}
          onAlternative={(k) => {
            if (detected.url) onBlockedLink?.(detected.url);
            onAlternative(k);
          }} />
      )}
      <div className="flex flex-wrap gap-2 mt-3">
        <button type="button" className="btn2" disabled={disabled || busy} onClick={pasteButton}>
          <ClipboardPaste size={17} />{t('pasteBtn')}
        </button>
        <button type="button" className="btn2" disabled={busy}
          onClick={() => fileRef.current?.click()}>
          <Upload size={17} />{t('smartChooseFile')}
        </button>
        <button type="button" className="btn flex-1 sm:flex-none sm:px-8"
          disabled={disabled || busy || !value.trim() || blocked} onClick={start}>
          {busy ? t('loading') : t('smartContinue')}
        </button>
      </div>
      <input ref={fileRef} type="file" multiple
        accept=".html,.htm,.mhtml,.mht,.json,image/*" className="sr-only"
        aria-label={t('smartChooseFile')}
        onChange={(e) => {
          const fs = [...(e.target.files || [])];
          e.target.value = '';
          routeFiles(fs);
        }} />
    </div>
  );
}
