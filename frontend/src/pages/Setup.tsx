import {useEffect, useRef, useState} from 'react';
import {useNavigate} from 'react-router-dom';
import {useQuery, useQueryClient} from '@tanstack/react-query';
import {useTranslation} from 'react-i18next';
import {Upload, Building2, Check} from 'lucide-react';
import {api, errToast} from '../lib/api';
import {useStore} from '../lib/store';
import {asArray, contrast, fmtNum} from '../lib/utils';
import {emptyProfile, normalizeTemplates, profileCompleteness, DEFAULT_TEMPLATE_ID, type TemplateInfo} from '../lib/setup';
import {Mark, Skeleton} from '../components/ui';
import {PropertyLinkBox, TemplatePicker, type LinkAlternative} from '../components/setup';
import {AuthImg} from '../components/authimg';
import {applyLang} from '../lib/i18n';

export type SetupCallbacks = {
  onSaveProfile: (profile: any) => Promise<any>;
  onUploadLogo?: (profileId: any, file: File) => Promise<any>;
  onStartLink: (url: string) => void;
  onAlternative: (kind: LinkAlternative) => void;
  onFinish: () => void;
  onSkip: () => void;
};

/**
 * First-run setup wizard (view). Step 1 company details — only the name is
 * required. Step 2 default brochure style. Step 3 first property link,
 * with the paste-text / upload / manual alternatives. Everything can be
 * changed later in Company Profile.
 */
export function SetupWizardView({
  initialProfile, templates, templatesLoading = false, templatesError = false,
  onRetryTemplates, callbacks,
}: {
  initialProfile?: any;
  templates: TemplateInfo[];
  templatesLoading?: boolean;
  templatesError?: boolean;
  onRetryTemplates?: () => void;
  callbacks: SetupCallbacks;
}) {
  const {t} = useTranslation();
  const lang = useStore((s) => s.lang);
  const toast = useStore((s) => s.toast);
  const [step, setStep] = useState(0);
  const [f, setF] = useState<any>(() => ({
    ...emptyProfile(), ...(initialProfile || {}),
    colors: {...emptyProfile().colors, ...(initialProfile?.colors || {})},
    social: {...(initialProfile?.social || {})},
    phones: initialProfile?.phones?.length ? initialProfile.phones : [''],
  }));
  const [logoFile, setLogoFile] = useState<File | null>(null);
  const [logoPreview, setLogoPreview] = useState('');
  const [nameError, setNameError] = useState('');
  const [fieldError, setFieldError] = useState('');
  const headingRef = useRef<HTMLHeadingElement>(null);
  const prevStepRef = useRef(0);
  useEffect(() => { if (prevStepRef.current === step) return; prevStepRef.current = step; window.scrollTo({top: 0}); headingRef.current?.focus({preventScroll: true}); }, [step]);
  const [busy, setBusy] = useState(false);
  const [savedProfile, setSavedProfile] = useState<any>(initialProfile?.id ? initialProfile : null);

  useEffect(() => {
    if (initialProfile && !f.id && (initialProfile.id || initialProfile.name)) {
      setF((s: any) => ({
        ...s, ...initialProfile,
        colors: {...s.colors, ...(initialProfile.colors || {})},
        social: {...(initialProfile.social || {})},
        phones: initialProfile.phones?.length ? initialProfile.phones : [''],
      }));
      if (initialProfile.id) setSavedProfile(initialProfile);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialProfile?.id]);

  useEffect(() => {
    if (!f.default_template && templates.length) {
      const preferred = templates.find((x) => x.id === DEFAULT_TEMPLATE_ID) || templates[0];
      setF((s: any) => (s.default_template ? s : {...s, default_template: preferred.id}));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [templates.length]);

  const up = (k: string, v: any) => setF((s: any) => ({...s, [k]: v}));
  const completeness = profileCompleteness({...f, logo_url: logoPreview || f.logo_url});
  const ratio = contrast(f.colors.primary || '#0f55bd', '#ffffff');

  const save = async (): Promise<any> => {
    const body = {...f, name: (f.name || '').trim(), phones: (f.phones || []).filter(Boolean)};
    const saved = await callbacks.onSaveProfile(body);
    const profile = saved?.id ? saved : {...body, id: savedProfile?.id};
    setSavedProfile(profile);
    setF((s: any) => ({...s, id: profile.id}));
    if (logoFile && profile.id && callbacks.onUploadLogo) {
      const d = await callbacks.onUploadLogo(profile.id, logoFile);
      if (d?.logo_url) up('logo_url', d.logo_url);
      setLogoFile(null);
    }
    return profile;
  };

  const nextFromCompany = async () => {
    if (!(f.name || '').trim()) { setNameError(t('companyNameRequired')); return; }
    if (f.email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(f.email)) { setFieldError(t('invalidEmail')); return; }
    if (f.website && !/^(https?:\/\/)?[\w-]+(\.[\w-]+)+/.test(f.website)) { setFieldError(t('invalidWebsite')); return; }
    setFieldError('');
    setNameError('');
    setBusy(true);
    try { await save(); toast(t('setupSaved'), 'ok'); setStep(1); }
    catch (e) { errToast(e); } finally { setBusy(false); }
  };

  const nextFromStyle = async () => {
    setBusy(true);
    try {
      await save();
      if (f.default_template) localStorage.setItem('app_template', f.default_template);
      setStep(2);
    } catch (e) { errToast(e); } finally { setBusy(false); }
  };

  const steps = [t('setupStep1'), t('setupStep2'), t('setupStep3')];
  const optional = <span className="text-slate-400 font-normal">({t('optional')})</span>;

  return (
    <main className="min-h-dvh p-4 sm:p-6">
      <div className="max-w-3xl mx-auto">
        <div className="flex items-center gap-3 mb-2"><Mark size={44} />
          <span className="ms-auto flex gap-1" role="group" aria-label="Language / زبان">
            <button type="button" aria-pressed={lang === 'en'} className={(lang === 'en' ? 'btn' : 'btn2') + ' !px-2.5 !py-1.5 text-sm'} onClick={() => { useStore.setState({lang: 'en'}); applyLang('en'); }}>EN</button>
            <button type="button" aria-pressed={lang === 'ur'} className={(lang === 'ur' ? 'btn' : 'btn2') + ' !px-2.5 !py-1.5 text-sm'} aria-label="اردو" onClick={() => { useStore.setState({lang: 'ur'}); applyLang('ur'); }}>اردو</button>
          </span>
          <div>
            <h1 ref={headingRef} tabIndex={-1} className="text-2xl font-extrabold">{t('setupWelcome')}</h1>
            <p className="text-sm text-slate-500 dark:text-slate-400">{t('setupIntro')}</p>
          </div>
        </div>

        <div className="mt-5" aria-label={t('stepOf', {current: step + 1, total: 3})}>
          <p className="text-sm font-bold text-brand-600">
            {t('stepOf', {current: fmtNum(step + 1, lang), total: fmtNum(3, lang)})} — {steps[step]}
          </p>
          <ol className="flex gap-1.5 mt-2">
            {steps.map((label, i) => (
              <li key={label} className="flex-1">
                <span className={`block h-2 rounded-full ${i <= step ? 'bg-brand-600' : 'bg-slate-300 dark:bg-slate-700'}`} />
                <span className={`block text-xs font-semibold mt-1.5 ${i === step ? '' : 'text-slate-400'}`}>
                  {i < step ? '✓ ' : ''}{label}
                </span>
              </li>
            ))}
          </ol>
        </div>

        <section className="card mt-4">
          {step === 0 && (
            <div className="space-y-4">
              <h2 className="font-extrabold text-lg">{t('setupStep1')}</h2>
              <p className="text-sm text-slate-500 dark:text-slate-400">{t('onlyNameRequired')} {t('editLaterNote')}</p>
              <div className="flex items-center gap-4">
                {logoPreview || f.logo_url
                  ? <AuthImg src={logoPreview || f.logo_url} alt={t('logo')}
                      className="h-16 w-16 object-contain rounded-xl ring-1 ring-slate-200" />
                  : <div className="h-16 w-16 rounded-xl bg-slate-100 dark:bg-slate-800 grid place-items-center"><Building2 /></div>}
                <div>
                  <label className="btn2 cursor-pointer"><Upload size={16} />{t('logo')} {optional}
                    <input type="file" accept="image/*" className="sr-only" aria-label={t('logo')}
                      onChange={(e) => {
                        const file = e.target.files?.[0];
                        e.target.value = '';
                        if (!file) return;
                        setLogoFile(file);
                        setLogoPreview(URL.createObjectURL(file));
                      }} />
                  </label>
                  <p className="text-xs text-slate-500 mt-1.5">{t('logoHelp')}</p>
                </div>
              </div>
              <div>
                <label className="label" htmlFor="setup-name">{t('companyName')} *</label>
                <input id="setup-name" className="input !py-3" autoComplete="organization"
                  value={f.name || ''} aria-invalid={!!nameError}
                  onChange={(e) => { up('name', e.target.value); setNameError(''); }} />
                {nameError && <p className="text-red-600 text-sm mt-1" role="alert">{nameError}</p>}
                {fieldError && <p className="text-red-600 text-sm mt-1" role="alert">{fieldError}</p>}
              </div>
              <div className="grid sm:grid-cols-2 gap-4">
                <div><label className="label" htmlFor="setup-tagline">{t('tagline')} {optional}</label>
                  <input id="setup-tagline" className="input" value={f.tagline || ''} onChange={(e) => up('tagline', e.target.value)} /></div>
                <div><label className="label" htmlFor="setup-phone">{t('phoneNumber')} {optional}</label>
                  <input id="setup-phone" className="input" type="tel" autoComplete="tel"
                    value={(f.phones || [])[0] || ''}
                    onChange={(e) => up('phones', [e.target.value, ...(f.phones || []).slice(1)])} /></div>
                <div><label className="label" htmlFor="setup-whatsapp">WhatsApp {optional}</label>
                  <input id="setup-whatsapp" className="input" type="tel" value={f.whatsapp || ''} onChange={(e) => up('whatsapp', e.target.value)} /></div>
                <div><label className="label" htmlFor="setup-email">{t('email')} {optional}</label>
                  <input id="setup-email" className="input" type="email" autoComplete="email" value={f.email || ''} onChange={(e) => up('email', e.target.value)} /></div>
                <div><label className="label" htmlFor="setup-website">{t('website')} {optional}</label>
                  <input id="setup-website" className="input" type="url" dir="ltr" placeholder="https://…" value={f.website || ''} onChange={(e) => up('website', e.target.value)} /></div>
                <div><label className="label" htmlFor="setup-address">{t('address')} {optional}</label>
                  <input id="setup-address" className="input" autoComplete="street-address" value={f.address || ''} onChange={(e) => up('address', e.target.value)} /></div>
                {[['facebook', 'Facebook'], ['instagram', 'Instagram'], ['x', 'X'], ['linkedin', 'LinkedIn']].map(([k, label]) => (
                  <div key={k}><label className="label" htmlFor={'setup-social-' + k}>{label} {optional}</label>
                    <input id={'setup-social-' + k} className="input" dir="ltr" value={f.social?.[k] || ''}
                      onChange={(e) => up('social', {...f.social, [k]: e.target.value})} /></div>
                ))}
              </div>
              <fieldset>
                <legend className="label">{t('brandColors')} {optional}</legend>
                <div className="grid grid-cols-1 min-[420px]:grid-cols-3 gap-3">
                  {(['primary', 'secondary', 'accent'] as const).map((k) => (
                    <label key={k} className="text-sm font-semibold">{t(k)}
                      <input type="color" aria-label={t(k)} className="input !p-1 h-12 mt-1"
                        value={f.colors[k]} onChange={(e) => up('colors', {...f.colors, [k]: e.target.value})} />
                      <span className="text-xs text-slate-500">{f.colors[k]}</span>
                    </label>
                  ))}
                </div>
                <p className="text-sm mt-2" role="status">{t('contrast')}: <strong>{ratio.toFixed(2)}:1</strong> —{' '}
                  {ratio >= 4.5
                    ? <span className="text-emerald-600 font-bold">{t('good')}</span>
                    : <span className="text-red-600 font-bold">{t('low')}</span>}</p>
                <div className="rounded-xl p-4 mt-2 font-bold" style={{background: f.colors.primary, color: '#fff'}}>
                  {f.name || t('companyName')} <span style={{color: f.colors.secondary}}>●</span>
                </div>
              </fieldset>
              <div>
                <div className="flex justify-between text-sm font-semibold">
                  <span>{t('profileCompleteness')}</span><span>{fmtNum(completeness.percent, lang)}%</span>
                </div>
                <div className="h-2.5 rounded bg-slate-200 dark:bg-slate-700 mt-1.5" role="progressbar"
                  aria-valuenow={completeness.percent} aria-valuemin={0} aria-valuemax={100}
                  aria-label={t('profileCompleteness')}>
                  <div className="h-full rounded bg-brand-600 transition-all" style={{width: `${completeness.percent}%`}} />
                </div>
                {(completeness.missing.includes('logo') || completeness.missing.includes('phone')) && (
                  <p className="text-sm text-slate-500 dark:text-slate-400 mt-1.5">{t('addLogoPhoneHint')}</p>
                )}
              </div>
            </div>
          )}

          {step === 1 && (
            <div>
              <h2 className="font-extrabold text-lg">{t('chooseDefaultStyle')}</h2>
              <p className="text-sm text-slate-500 dark:text-slate-400 mt-1 mb-4">{t('defaultStyleHelp')}</p>
              {templatesLoading
                ? <div className="grid sm:grid-cols-2 gap-3">{[1, 2, 3, 4].map((i) => <Skeleton key={i} h={220} />)}</div>
                : (templatesError || !templates.length)
                ? <div role="alert"><p className="font-bold">{t('templatesLoadError')}</p>
                    {onRetryTemplates && <button className="btn2 mt-3" onClick={onRetryTemplates}>{t('retry')}</button>}</div>
                : <TemplatePicker templates={templates} value={f.default_template || ''}
                    defaultId={f.default_template || undefined}
                    onChange={(id) => up('default_template', id)} />}
            </div>
          )}

          {step === 2 && (
            <div>
              <h2 className="font-extrabold text-lg">{t('firstPropertyTitle')}</h2>
              <p className="text-sm text-slate-500 dark:text-slate-400 mt-1 mb-4">{t('firstPropertyHelp')}</p>
              <PropertyLinkBox onStart={callbacks.onStartLink} onAlternative={callbacks.onAlternative} />
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-2 mt-6 pt-4 border-t border-slate-200 dark:border-slate-700">
            <div className="flex gap-2">
              {step > 0 && <button className="btn2" disabled={busy} onClick={() => setStep(step - 1)}>{t('back')}</button>}
              <button className="btn2" disabled={busy} onClick={callbacks.onSkip}>{t('skipSetup')}</button>
            </div>
            {step === 0 && (
              <button className="btn" disabled={busy} onClick={nextFromCompany}>
                {busy ? t('loading') : t('saveAndContinue')}
              </button>
            )}
            {step === 1 && (
              <button className="btn" disabled={busy} onClick={nextFromStyle}>
                {busy ? t('loading') : t('saveAndContinue')}
              </button>
            )}
            {step === 2 && (
              <button className="btn" disabled={busy} onClick={callbacks.onFinish}>
                <Check size={17} />{t('finishSetup')}
              </button>
            )}
          </div>
          <p className="text-xs text-slate-500 dark:text-slate-400 mt-3">{t('editLaterNote')}</p>
        </section>
      </div>
    </main>
  );
}

/** Container: loads the existing profile + templates, wires real API calls. */
export function SetupPage() {
  const {t} = useTranslation();
  const nav = useNavigate();
  const qc = useQueryClient();
  const org = useStore((s) => s.org);
  const profilesQ = useQuery({queryKey: ['profiles'], queryFn: () => api('/profiles')});
  const templatesQ = useQuery({queryKey: ['templates'], queryFn: () => api('/templates')});
  const existing = asArray(profilesQ.data)[0];
  const initial = existing || (org?.name ? {name: org.name} : undefined);

  const done = (to: string) => {
    localStorage.setItem('app_onboarded', '1');
    sessionStorage.removeItem('app_setup_skipped');
    qc.invalidateQueries({queryKey: ['profiles']});
    qc.invalidateQueries({queryKey: ['dashboard']});
    nav(to);
  };

  if (profilesQ.isLoading) {
    return (<main className="min-h-dvh p-4 sm:p-6" role="status" aria-label={t('loading')}>
      <div className="max-w-3xl mx-auto space-y-3"><Skeleton h={70} /><Skeleton h={380} /></div></main>);
  }
  if (profilesQ.isError) {
    return (<main className="min-h-dvh grid place-items-center p-4">
      <div className="card max-w-md w-full text-center" role="alert">
        <p className="font-bold">{t('couldNotLoad')}</p>
        <button className="btn2 mt-3" onClick={() => profilesQ.refetch()}>{t('retry')}</button>
      </div></main>);
  }
  return (
    <SetupWizardView
      key={existing?.id || 'new'}
      initialProfile={initial}
      templates={normalizeTemplates(templatesQ.data)}
      templatesLoading={templatesQ.isLoading}
      templatesError={templatesQ.isError}
      onRetryTemplates={() => templatesQ.refetch()}
      callbacks={{
        onSaveProfile: async (profile) => {
          const body = {...profile};
          delete body.logo_url;
          const saved = body.id
            ? await api('/profiles/' + body.id, {method: 'PUT', body: JSON.stringify(body)})
            : await api('/profiles', {method: 'POST', body: JSON.stringify(body)});
          qc.invalidateQueries({queryKey: ['profiles']});
          return saved;
        },
        onUploadLogo: async (profileId, file) => {
          const fd = new FormData();
          fd.append('file', file);
          return api(`/profiles/${profileId}/logo`, {method: 'POST', body: fd});
        },
        onStartLink: (url) => {
          localStorage.setItem('app_shared_url', url);
          done('/create');
        },
        onAlternative: (kind) => done(`/create?mode=${kind}`),
        onFinish: () => done('/'),
        onSkip: () => {
          // Skipping must not trap the user in a redirect loop; the wizard
          // is offered again next session while no company name is saved.
          sessionStorage.setItem('app_setup_skipped', '1');
          nav('/');
        },
      }}
    />
  );
}
