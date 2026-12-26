import {useState} from 'react';import {Link,useNavigate,useSearchParams} from 'react-router-dom';import {useForm} from 'react-hook-form';import {zodResolver} from '@hookform/resolvers/zod';import {z} from 'zod';import {useTranslation} from 'react-i18next';import {api,setToken,errToast,getServerUrl,setServerUrl} from '../lib/api';import {useStore} from '../lib/store';import {Mark} from '../components/ui';import {applyLang} from '../lib/i18n';
const schema=z.object({org_name:z.string().optional(),name:z.string().optional(),email:z.string().optional(),password:z.string().optional()});
export function AuthPage({mode}:{mode:'login'|'register'|'reset'}){const{t}=useTranslation();const nav=useNavigate();const[sp]=useSearchParams();const set=useStore(s=>s.set);const toast=useStore(s=>s.toast);const[busy,setBusy]=useState(false);const[sent,setSent]=useState('');const[server,setServer]=useState(getServerUrl());
 const{register,handleSubmit,setError,formState:{errors}}=useForm({resolver:zodResolver(schema)});
 const token=sp.get('token');const[pastedToken,setPastedToken]=useState('');const effectiveToken=token||pastedToken.trim();
 const submit=async(v:any)=>{const needEmail=!(mode==='reset'&&effectiveToken);const needPw=mode!=='reset'||!!effectiveToken;if(needEmail&&!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(v.email||'')){setError('email',{message:'Enter a valid email'});return}if(needPw&&(v.password||'').length<8){setError('password',{message:'At least 8 characters'});return}setBusy(true);setServerUrl(server);try{
   if(mode==='reset'&&effectiveToken){await api('/auth/password-reset/confirm',{method:'POST',body:JSON.stringify({token:effectiveToken,new_password:v.password})});toast(t('saved'),'ok');nav('/login')}
   else if(mode==='reset'){const d=await api('/auth/password-reset/request',{method:'POST',body:JSON.stringify({email:v.email})});setSent(d.message||'If that email exists, reset instructions were sent.')}
   else{const d=await api(mode==='login'?'/auth/login':'/auth/register',{method:'POST',body:JSON.stringify(v)});setToken(d.access_token);set({user:d.user,org:d.organization});
     nav(mode==='register'?'/onboarding':'/')}
 }catch(e){errToast(e)}finally{setBusy(false)}};
 return(<main className="min-h-dvh grid place-items-center p-4"><div className="w-full max-w-md">
  <div className="flex justify-center mb-5"><Mark size={64}/></div><div className="flex justify-center gap-2 mb-4" role="group" aria-label="Language / زبان"><button type="button" className="btn2 !py-1.5" onClick={()=>{set({lang:'en'});applyLang('en')}}>English</button><button type="button" className="btn2 !py-1.5" onClick={()=>{set({lang:'ur'});applyLang('ur')}}>اردو</button></div>
  <div className="card"><h1 className="text-2xl font-extrabold">{mode==='login'?t('welcome'):mode==='register'?t('register'):t('reset')}</h1>
  <p className="text-slate-500 dark:text-slate-400 mt-1 mb-5">{mode==='login'?t('signIn'):mode==='register'?t('onboard3d'):t('forgot')}</p>
  {sent?<p className="rounded-xl bg-emerald-50 dark:bg-emerald-900/30 p-3 text-sm" role="status">{sent}</p>:
  <form onSubmit={handleSubmit(submit)} className="space-y-4" noValidate>
   {mode==='register'&&<><div><label className="label" htmlFor="org">{t('org')}</label><input id="org" className="input" autoComplete="organization" {...register('org_name',{required:true})}/></div>
   <div><label className="label" htmlFor="name">{t('name')}</label><input id="name" className="input" autoComplete="name" {...register('name',{required:true})}/></div></>}
   {!(mode==='reset'&&token)&&<div><label className="label" htmlFor="email">{t('email')}</label><input id="email" type="email" className="input" autoComplete="email" {...register('email')}/>{errors.email&&<p className="text-red-600 text-sm mt-1">{String(errors.email.message)}</p>}</div>}
   {mode==='reset'&&!token&&<div><label className="label" htmlFor="rstoken">{t('resetToken')}</label><input id="rstoken" className="input" dir="ltr" autoComplete="one-time-code" value={pastedToken} onChange={e=>setPastedToken(e.target.value)} placeholder={t('resetTokenHelp')}/></div>}
   {mode!=='reset'||effectiveToken?<div><label className="label" htmlFor="pw">{mode==='reset'?t('newPassword'):t('password')}</label><input id="pw" type="password" className="input" autoComplete={mode==='login'?'current-password':'new-password'} {...register('password')}/>{errors.password&&<p className="text-red-600 text-sm mt-1">{String(errors.password.message)}</p>}</div>:null}
   <details className="rounded-xl border border-slate-200 dark:border-slate-700 p-3" open={!!server||location.hostname==='appassets.androidplatform.net'}>
    <summary className="font-semibold text-sm cursor-pointer min-h-[44px] flex items-center">{t('serverAddress')}</summary>
    <input id="server" className="input mt-1" dir="ltr" inputMode="url" placeholder="http://192.168.1.10:8000" value={server} onChange={e=>setServer(e.target.value)} aria-label={t('serverAddress')}/>
    <p className="text-xs text-slate-500 dark:text-slate-400 mt-1.5">{t('serverAddressHelp')}</p></details>
   <button className="btn w-full" disabled={busy}>{busy?t('loading'):mode==='login'?t('signIn'):mode==='register'?t('register'):effectiveToken?t('reset'):t('sendReset')}</button>
  </form>}
  <div className="flex flex-wrap gap-x-4 gap-y-1 mt-5 text-sm font-semibold text-brand-600 dark:text-brand-300 [&_a]:inline-block [&_a]:py-2.5">
   {mode==='login'&&<><Link to="/register">{t('register')}</Link><Link to="/reset">{t('forgot')}</Link></>}
   {mode!=='login'&&<Link to="/login">{t('signIn')}</Link>}
  </div></div></div></main>)}
