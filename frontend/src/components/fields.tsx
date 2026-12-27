import {useState} from 'react';
import {useTranslation} from 'react-i18next';
import {AlertTriangle, Check, SearchX, X} from 'lucide-react';
import {fmtNum} from '../lib/utils';
import {
  fieldCheckState, missingFieldCards, EXPECTED_FIELDS, conflictChoices,
} from '../lib/repair';
import {FIELD_LABEL_KEY} from './extraction';

// Check-details (Step 2) field review, summary-first:
// - Details found with good confidence are auto-accepted: one compact
//   summary list, editable only when the user expands it. No per-field
//   Accept/Reject buttons to click through.
// - Only conflicts and low-confidence values get cards up front.
// - Missing details collapse into one section; their boxes stay EMPTY
//   (a missing value is never prefilled with an invented one).
// Editing a value (or clearing it) inside an expanded/card view is the
// only action needed; leaving a value as-is keeps it.

export function fieldLabel(t: (k: string) => string, name: string): string {
  return FIELD_LABEL_KEY[name] ? t(FIELD_LABEL_KEY[name]) : name.replace(/_/g, ' ');
}

function conflictValues(conflict: any): string[] {
  if (!conflict || typeof conflict === 'string') return [];
  const values = Array.isArray(conflict.values) ? conflict.values
    : conflict.value != null ? [conflict.value] : [];
  return values.map((v: any) => String(
    v != null && typeof v === 'object' ? (v.value ?? '') : v ?? ''))
    .filter(Boolean);
}

function FoundFieldCard({name, field, lang, onPatch, conflict, onPickConflict}: {
  name: string; field: any; lang: string;
  onPatch: (name: string, patch: any) => void;
  conflict?: any;
  onPickConflict?: (name: string, value: string) => void;
}) {
  const {t} = useTranslation();
  const state = fieldCheckState(field);
  const label = fieldLabel(t, name);
  const conf = field?.confidence != null
    ? Math.round(field.confidence <= 1 ? field.confidence * 100 : field.confidence) : null;
  const showOriginal = field?.original_text
    && String(field.original_text).trim() !== String(field?.value ?? '').trim();
  const others = conflictValues(conflict)
    .filter((v) => v.trim() !== String(field?.value ?? '').trim());
  return (
    <div className={`card !p-4 ${state === 'check' || conflict ? 'ring-2 ring-amber-400 dark:ring-amber-500' : ''}`}
      data-field={name} data-state={conflict ? 'conflict' : state}>
      <div className="flex flex-wrap items-center gap-1.5 mb-2">
        <span className="font-bold">{label}</span>
        <span className="badge bg-brand-50 text-brand-700 dark:bg-slate-800 dark:text-brand-100">
          {field?.source === 'manual' || !field?.source ? t('sourceManual') : String(field.source).replace(/_/g, ' ')}
        </span>
        {conf != null && (
          <span className={`badge ${conf >= 80 ? 'bg-emerald-100 text-emerald-800' : conf >= 50 ? 'bg-amber-100 text-amber-800' : 'bg-red-100 text-red-800'}`}>
            {fmtNum(conf, lang)}%
          </span>
        )}
        {conflict
          ? <span className="badge bg-red-600 text-white">
              <AlertTriangle size={12} aria-hidden /> {t('conflictBadge')}
            </span>
          : field?.verified_by_user
            ? <span className="badge bg-emerald-700 text-white">✓ {t('looksOk')}</span>
            : state === 'check' && (
              <span className="badge bg-amber-700 text-white">
                <AlertTriangle size={12} aria-hidden /> {t('pleaseCheck')}
              </span>)}
      </div>
      {others.length > 0 && (
        <p className="text-sm text-red-700 dark:text-red-300 mb-2">
          {t('conflictOtherValue')}: {others.join(' / ')}
        </p>
      )}
      {conflict && onPickConflict && conflictChoices(field, conflict).length > 1 && (
        <div className="mb-3" data-conflict-pick={name}>
          <p className="text-sm font-bold mb-2">{t('conflictPickTitle')}</p>
          <div className="flex flex-col gap-2">
            {conflictChoices(field, conflict).map((choice) => (
              <button key={choice.value} type="button"
                className={choice.current ? 'btn justify-start text-start' : 'btn2 justify-start text-start'}
                aria-label={t('conflictUseThis', {value: choice.value})}
                onClick={() => onPickConflict(name, choice.value)}>
                <Check size={16} aria-hidden />
                <span className="min-w-0">
                  <span className="block break-words">{choice.value}</span>
                  <span className="block text-xs font-normal opacity-80">
                    {choice.source
                      ? (choice.source === 'manual' ? t('sourceManual') : String(choice.source).replace(/_/g, ' '))
                      : choice.current ? t('conflictFromSaved') : t('conflictFromPage')}
                  </span>
                </span>
              </button>
            ))}
          </div>
        </div>
      )}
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
        <button className="btn2 !px-3 !text-red-600"
          onClick={() => onPatch(name, {value: '', verified_by_user: true})}>
          <X size={15} />{t('clearBtn')}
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
        <span className="badge bg-amber-700 text-white"><SearchX size={12} aria-hidden /> {t('notFound')}</span>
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

const summaryValue = (field: any): string => {
  const value = String(field?.value ?? '').trim();
  return value.length > 140 ? `${value.slice(0, 140)}…` : value;
};

export function FieldCards({property, lang, onPatch, conflicts}: {
  property: any; lang: string;
  onPatch: (name: string, patch: any) => void;
  conflicts?: any[];
}) {
  const {t} = useTranslation();
  const fields = property?.fields || {};
  const missing = new Set(missingFieldCards(property));
  // One-tap pick: the chosen value is patched as user-verified and the
  // other value is dismissed at once (the parent also drops the
  // conflict from its summary state).
  const [dismissed, setDismissed] = useState<Set<string>>(new Set());
  const pickConflict = (name: string, value: string) => {
    setDismissed((prev) => new Set(prev).add(name));
    onPatch(name, {value, verified_by_user: true});
  };
  const conflictByField = new Map<string, any>();
  for (const c of conflicts || property?.conflicts || []) {
    if (c && typeof c === 'object' && c.field && !dismissed.has(String(c.field))) {
      conflictByField.set(String(c.field), c);
    }
  }
  // Expected fields in a stable order first, then any extra found fields.
  const ordered = [
    ...EXPECTED_FIELDS.filter((k) => fields[k] || missing.has(k)),
    ...Object.keys(fields).filter((k) => !(EXPECTED_FIELDS as readonly string[]).includes(k)),
  ];
  const auto: string[] = [];      // good confidence: summary only
  const attention: string[] = []; // conflict or low confidence: card
  const missingList: string[] = [];
  for (const name of ordered) {
    if (missing.has(name) && !conflictByField.has(name)) missingList.push(name);
    else if (conflictByField.has(name) || fieldCheckState(fields[name]) === 'check') attention.push(name);
    else if (missing.has(name)) missingList.push(name);
    else auto.push(name);
  }
  return (
    <div className="space-y-4">
      {attention.length > 0 && (
        <section aria-label={t('detailsCheckTitle')} data-section="attention">
          <h2 className="font-extrabold text-lg">{t('detailsCheckTitle')}</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400 mb-3">{t('detailsCheckHelp')}</p>
          <div className="grid md:grid-cols-2 gap-3">
            {attention.map((name) => missing.has(name)
              ? <MissingFieldCard key={name} name={name} onPatch={onPatch} />
              : <FoundFieldCard key={name} name={name} field={fields[name]} lang={lang}
                  onPatch={onPatch} conflict={conflictByField.get(name)}
                  onPickConflict={pickConflict} />)}
          </div>
        </section>
      )}
      {auto.length > 0 && (
        <section className="card" aria-label={t('detailsAutoTitle')} data-section="auto">
          <h2 className="font-extrabold text-lg">
            ✓ {t('detailsAutoTitle', {count: fmtNum(auto.length, lang)})}
          </h2>
          <p className="text-sm text-slate-500 dark:text-slate-400 mt-1">{t('detailsAutoHelp')}</p>
          <ul className="mt-3 grid sm:grid-cols-2 gap-x-6 gap-y-1.5 text-sm">
            {auto.map((name) => (
              <li key={name} className="flex gap-2 min-w-0" data-summary-field={name}>
                <span className="font-semibold shrink-0">{fieldLabel(t, name)}:</span>
                <span className="break-words min-w-0">{summaryValue(fields[name])}</span>
              </li>
            ))}
          </ul>
          <details className="mt-3">
            <summary className="btn2 cursor-pointer list-none justify-center sm:justify-start">
              {t('detailsShowEdit')}
            </summary>
            <div className="grid md:grid-cols-2 gap-3 mt-3">
              {auto.map((name) => (
                <FoundFieldCard key={name} name={name} field={fields[name]}
                  lang={lang} onPatch={onPatch} />
              ))}
            </div>
          </details>
        </section>
      )}
      {missingList.length > 0 && (
        <details className="card" data-section="missing">
          <summary className="cursor-pointer min-h-[44px] flex flex-wrap items-center gap-2">
            <span className="font-extrabold text-lg">
              {t('detailsMissingTitle', {count: fmtNum(missingList.length, lang)})}
            </span>
            <span className="badge bg-amber-700 text-white">{t('notFound')}</span>
          </summary>
          <p className="text-sm text-slate-500 dark:text-slate-400 mt-2">{t('detailsMissingHelp')}</p>
          <div className="grid md:grid-cols-2 gap-3 mt-3">
            {missingList.map((name) => (
              <MissingFieldCard key={name} name={name} onPatch={onPatch} />
            ))}
          </div>
        </details>
      )}
    </div>
  );
}
