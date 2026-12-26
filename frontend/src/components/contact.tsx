import {Link} from 'react-router-dom';
import {useTranslation} from 'react-i18next';

// Per-brochure controls for the company profile details that print
// automatically on every brochure. Stored in brochure settings as:
//   contact_visibility: {logo,name,tagline,phone,whatsapp,email,address,website,socials,qr}
//   qr_target: 'whatsapp' | 'phone' | 'website' | 'source'
//   footer_override / tagline_override: string ('' = use the company profile text)

export const CONTACT_KEYS = [
  'logo', 'name', 'tagline', 'phone', 'whatsapp',
  'email', 'address', 'website', 'socials', 'qr',
] as const;
export type ContactKey = (typeof CONTACT_KEYS)[number];
export type ContactVisibility = Record<ContactKey, boolean>;

export const QR_TARGETS = ['whatsapp', 'phone', 'website', 'source'] as const;
export type QrTarget = (typeof QR_TARGETS)[number];

export const defaultContactVisibility = (): ContactVisibility =>
  Object.fromEntries(CONTACT_KEYS.map((k) => [k, true])) as ContactVisibility;

/** Missing keys default to shown; only an explicit `false` hides a detail. */
export function normalizeContactVisibility(v: any): ContactVisibility {
  const out = defaultContactVisibility();
  if (v && typeof v === 'object') {
    for (const k of CONTACT_KEYS) if (v[k] === false) out[k] = false;
  }
  return out;
}

export function normalizeQrTarget(v: any): QrTarget {
  return (QR_TARGETS as readonly string[]).includes(v) ? v : 'whatsapp';
}

export type ContactSettings = {
  contact_visibility: ContactVisibility;
  qr_target: QrTarget;
  footer_override: string;
  tagline_override: string;
};

export const contactSettingsFrom = (settings: any): ContactSettings => ({
  contact_visibility: normalizeContactVisibility(settings?.contact_visibility),
  qr_target: normalizeQrTarget(settings?.qr_target),
  footer_override: settings?.footer_override ?? settings?.footer ?? '',
  tagline_override: settings?.tagline_override ?? '',
});

const LABEL_KEYS: Record<ContactKey, string> = {
  logo: 'logo', name: 'companyName', tagline: 'tagline', phone: 'phone',
  whatsapp: 'whatsapp', email: 'email', address: 'address',
  website: 'website', socials: 'socials', qr: 'qrCode',
};

export function ContactControls({
  value, onChange, profile, idPrefix = 'contact',
}: {
  value: Partial<ContactSettings> | any;
  onChange: (next: ContactSettings) => void;
  profile?: any;
  idPrefix?: string;
}) {
  const {t} = useTranslation();
  const current: ContactSettings = {
    contact_visibility: normalizeContactVisibility(value?.contact_visibility),
    qr_target: normalizeQrTarget(value?.qr_target),
    footer_override: value?.footer_override ?? '',
    tagline_override: value?.tagline_override ?? '',
  };
  const toggle = (k: ContactKey, shown: boolean) =>
    onChange({...current, contact_visibility: {...current.contact_visibility, [k]: shown}});

  return (
    <fieldset className="space-y-3">
      <legend className="font-bold">{t('contactOnBrochure')}</legend>
      <p className="text-sm text-slate-500 dark:text-slate-400">{t('contactAutoNote')}</p>
      <div className="grid grid-cols-2 gap-x-3">
        {CONTACT_KEYS.map((k) => (
          <label key={k} className="flex items-center gap-2 min-h-[44px] cursor-pointer">
            <input
              type="checkbox"
              className="h-5 w-5 shrink-0"
              checked={current.contact_visibility[k]}
              onChange={(e) => toggle(k, e.target.checked)}
            />
            <span>{t(LABEL_KEYS[k])}</span>
          </label>
        ))}
      </div>
      <div>
        <label className="label" htmlFor={`${idPrefix}-qr-target`}>{t('qrTarget')}</label>
        <select
          id={`${idPrefix}-qr-target`}
          className="input"
          value={current.qr_target}
          disabled={!current.contact_visibility.qr}
          onChange={(e) => onChange({...current, qr_target: normalizeQrTarget(e.target.value)})}
        >
          <option value="whatsapp">{t('whatsapp')}</option>
          <option value="phone">{t('phone')}</option>
          <option value="website">{t('website')}</option>
          <option value="source">{t('qrSource')}</option>
        </select>
      </div>
      <div>
        <label className="label" htmlFor={`${idPrefix}-tagline-override`}>{t('taglineOverride')}</label>
        <input
          id={`${idPrefix}-tagline-override`}
          className="input"
          value={current.tagline_override}
          placeholder={profile?.tagline || t('overrideHint')}
          onChange={(e) => onChange({...current, tagline_override: e.target.value})}
        />
      </div>
      <div>
        <label className="label" htmlFor={`${idPrefix}-footer-override`}>{t('footerOverride')}</label>
        <input
          id={`${idPrefix}-footer-override`}
          className="input"
          value={current.footer_override}
          placeholder={profile?.footer || t('overrideHint')}
          onChange={(e) => onChange({...current, footer_override: e.target.value})}
        />
        <p className="text-xs text-slate-500 mt-1">{t('overrideHint')}</p>
      </div>
    </fieldset>
  );
}

// --- Complete-profile reminder -------------------------------------------

const blank = (v: any) => v == null || String(v).trim() === '';

/** Profile fields worth reminding about; empty array means complete enough. */
export function missingProfileFields(profile: any): string[] {
  const phones = Array.isArray(profile?.phones)
    ? profile.phones.filter((p: any) => !blank(p))
    : blank(profile?.phone) ? [] : [profile.phone];
  const missing: string[] = [];
  if (blank(profile?.logo_url) && blank(profile?.logo)) missing.push('logo');
  if (!phones.length) missing.push('phone');
  if (blank(profile?.whatsapp)) missing.push('whatsapp');
  if (blank(profile?.email)) missing.push('email');
  if (blank(profile?.website)) missing.push('website');
  return missing;
}

/** Gentle, non-blocking hint. Renders nothing when the profile is complete. */
export function ProfileHint({profile}: {profile: any}) {
  const {t} = useTranslation();
  const missing = missingProfileFields(profile);
  if (!missing.length) return null;
  return (
    <div
      className="rounded-xl bg-amber-50 dark:bg-amber-900/30 p-3.5 text-sm mb-4"
      role="note"
    >
      <p>
        <strong>{t('profileIncomplete')}</strong>{' '}
        {missing.map((k) => t(k)).join(', ')}. {t('profileIncompleteHint')}
      </p>
      <Link to="/profile" className="text-brand-600 dark:text-brand-100 font-bold inline-block mt-1 min-h-[44px] leading-[44px]">
        {t('completeProfile')}
      </Link>
    </div>
  );
}
