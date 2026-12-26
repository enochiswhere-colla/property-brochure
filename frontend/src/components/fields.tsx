import {useState} from 'react';
import {useTranslation} from 'react-i18next';
import {Check, X, AlertTriangle, SearchX} from 'lucide-react';
import {fmtNum} from '../lib/utils';
import {fieldCheckState, missingFieldCards, EXPECTED_FIELDS} from '../lib/repair';
import {FIELD_LABEL_KEY} from './extraction';

// Check-details field cards. Fields the reader found are shown for checking;
// fields it could not find get their own clearly marked card with an EMPTY
// box for the user to fill in — a missing value is never prefilled with an
// invented one. Low-confidence values are marked "Please check".

export function fieldLabel(t: (k: string) => string, name: string): string {
  return FIELD_LABEL_KEY[name] ? t(FIELD_LABEL_KEY[name]) : name.replace(/_/g, ' ');
}

function FoundFieldCard({name, field, lang, onPatch}: {
  name: string; field: any; lang: string;
  onPatch: (name: string, patch: any) => void;
}) {
  const {t} = useTranslation();
  const state = fieldCheckState(field);
  const label = fieldLabel(t, name);
  const conf = field?.confidence != null
    ? Math.round(field.confidence <= 1 ? field.confidence * 100 : field.confidence) : null;
  const showOriginal = field?.original_text
    && String(field.original_text).trim() !== String(field?.value ?? '').trim();
  return (
    <div className={`card !p-4 ${state === 'check' ? 'ring-2 ring-amber-400 dark:ring-amber-500' : ''}`}
      data-field={name} data-state={state}>
      <div className="flex flex-wrap items-center gap-1.5 mb-2">
        <span className="font-bold">{label}</span>
        <span className="badge bg-brand-50 text-brand-700 dark:bg-slate-800 dark:text-brand-100">
          {field?.source === 'manual' ? t('sourceManual') : (field?.source || t('sourceManual'))}
        </span>
        {conf != null && (
          <span className={`badge ${conf >= 80 ? 'bg-emerald-100 text-emerald-800' : conf >= 50 ? 'bg-amber-100 text-amber-800' : 'bg-red-100 text-red-800'}`}>
            {fmtNum(conf, lang)}%
          </span>
        )}
        {field?.verified_by_user
          ? <span className="badge bg-emerald-600 text-white">✓ {t('looksOk')}</span>
          : state === 'check' && (
            <span className="badge bg-amber-500 text-white">
              <AlertTriangle size={12} aria-hidden /> {t('pleaseCheck')}
            </span>)}
      </div>
      {name.startsWith('description')
        ? <textarea aria-label={label} rows={5} className="input" defaultValue={field?.value ?? ''}
            key={String(field?.value)}
            onBlur={(e) => { if (String(e.target.value) !== String(field?.value ?? '')) onPatch(name, {value: e.target.value, verified_by_user: true}); }} />
        : <input aria-label={label} className="input" defaultValue={field?.value ?? ''}
            key={String(field?.value)}
            onBlur={(e) => { if (String(e.target.value) !== String(field?.value ?? '')) onPatch(name, {value: e.target.value, verified_by_user: true}); }} />}
      {showOriginal && (
        <details className="mt-1.5">
          <summary className="text-xs text-slate-500 cursor-pointer min-h-[44px] leading-[44px]">{t('descriptionOriginal')}</summary>
          <p className="text-xs text-slate-500 break-words">“{field.original_text}”</p>
        </details>
      )}
      <div className="flex gap-2 mt-2">
        {!field?.verified_by_user && (
          <button className="btn2 !px-3" onClick={() => onPatch(name, {value: field?.value, verified_by_user: true})}>
            <Check size={15} />{t('accept')}
          </button>
        )}
        <button className="btn2 !px-3 !text-red-600" onClick={() => onPatch(name, {value: '', verified_by_user: true})}>
          <X size={15} />{t('reject')}
        </button>
      </div>
    </div>
  );
}

function MissingFieldCard({name, onPatch}: {
  name: string; onPatch: (name: string, patch: any) => void;
}) {
  const {t} = useTranslation();
  const [value, setValue] = useState('');
  const label = fieldLabel(t, name);
  const save = () => {
    if (!value.trim()) return;
    onPatch(name, {value: value.trim(), source: 'manual', confidence: 1, verified_by_user: true});
    setValue('');
  };
  return (
    <div className="card !p-4 ring-2 ring-dashed ring-amber-400 bg-amber-50/60 dark:bg-amber-900/20 dark:ring-amber-500"
      data-field={name} data-state="missing">
      <div className="flex flex-wrap items-center gap-1.5 mb-1.5">
        <span className="font-bold">{label}</span>
        <span className="badge bg-amber-500 text-white"><SearchX size={12} aria-hidden /> {t('notFound')}</span>
      </div>
      <p className="text-sm text-slate-600 dark:text-slate-300 mb-2">{t('notFoundHelp')}</p>
      {name.startsWith('description')
        ? <textarea aria-label={label} rows={3} className="input" value={value}
            placeholder={label} onChange={(e) => setValue(e.target.value)} />
        : <input aria-label={label} className="input" value={value}
            placeholder={label} onChange={(e) => setValue(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); save(); } }} />}
      <button className="btn mt-2" disabled={!value.trim()} onClick={save}>
        <Check size={15} />{t('fillIn')}
      </button>
    </div>
  );
}

export function FieldCards({property, lang, onPatch}: {
  property: any; lang: string;
  onPatch: (name: string, patch: any) => void;
}) {
  const fields = property?.fields || {};
  const missing = new Set(missingFieldCards(property));
  // Expected fields in a stable order first, then any extra found fields.
  const ordered = [
    ...EXPECTED_FIELDS.filter((k) => fields[k] || missing.has(k)),
    ...Object.keys(fields).filter((k) => !(EXPECTED_FIELDS as readonly string[]).includes(k)),
  ];
  return (
    <div className="grid md:grid-cols-2 gap-3">
      {ordered.map((name) => missing.has(name)
        ? <MissingFieldCard key={name} name={name} onPatch={onPatch} />
        : <FoundFieldCard key={name} name={name} field={fields[name]} lang={lang} onPatch={onPatch} />)}
    </div>
  );
}
