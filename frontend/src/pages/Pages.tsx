import {useEffect,useRef,useState} from 'react';import {Link,useNavigate,useSearchParams} from 'react-router-dom';import {useQuery,useQueryClient} from '@tanstack/react-query';import {useTranslation} from 'react-i18next';
import {Plus,FileText,FolderOpen,Building2,Image as ImageIcon,HardDrive,Search,Download,Eye,Pencil,Copy,Trash2,Upload,Archive,RotateCcw,RefreshCw,X,Loader2} from 'lucide-react';
import {api,errToast,setToken} from '../lib/api';import {useStore,draftDb} from '../lib/store';import {asArray,fmtNum,fmtBytes,contrast,downloadBlob} from '../lib/utils';import {Skeleton,Empty,Modal} from '../components/ui';import {applyLang} from '../lib/i18n';
import {ContactControls,ProfileHint,contactSettingsFrom} from '../components/contact';
import {PropertyLinkBox,TemplatePicker,PropertyStylePreview,ProfileCompleteness} from '../components/setup';
import {emptyProfile,normalizeTemplates} from '../lib/setup';
import {AuthImg} from '../components/authimg';
import {draftKeyFor} from '../lib/repair';
import {AiCleanCard} from '../components/clean';

// "Remove my old logo" (Track C): save the previous company's logo once
// (upload it, or take it from one sample photo); every new photo is then
// searched for that exact logo automatically. Rights gate unchanged.
export function OldLogoCard(){const{t}=useTranslation();const lang=useStore(s=>s.lang);const online=useStore(s=>s.online);const toast=useStore(s=>s.toast);const qc=useQueryClient();
 const q=useQuery({queryKey:['old-logo'],queryFn:()=>api('/watermark/old-logo')});
 const d:any=q.data||{};
 const refresh=()=>qc.invalidateQueries({queryKey:['old-logo']});
 const upload=async(file:File,extract:boolean)=>{const fd=new FormData();fd.append('file',file);
  try{const r=await api(extract?'/watermark/old-logo/extract':'/watermark/old-logo',{method:'POST',body:fd});
   toast(t('saved'),'ok',lang==='ur'?r?.message_ur:r?.message);refresh()}catch(e){errToast(e)}};
 const toggle=async(v:boolean)=>{try{await api('/watermark/old-logo',{method:'PUT',body:JSON.stringify({enabled:v})});refresh()}catch(e){errToast(e)}};
 if((q.isError&&((q.error as any)?.status===404||(q.error as any)?.status===405))||d.engine_available===false)return null;
 const remove=async()=>{if(!confirm(t('confirmDeleteLogo')))return;
  try{await api('/watermark/old-logo',{method:'DELETE'});toast(t('saved'),'ok');refresh()}catch(e){errToast(e)}};
 return(<section className="card"><h2 className="font-bold mb-1">{t('oldLogoTitle')}</h2>
  <p className="text-sm text-slate-500 dark:text-slate-400">{t('oldLogoHelp')}</p>
  {q.isError?<p className="text-sm mt-3" role="alert">{t('loadError')} <button className="btn2 !px-3" onClick={()=>q.refetch()}>{t('retry')}</button></p>
  :<><div className="flex items-center gap-4 mt-3">
   {d.has_logo&&d.logo_url?<AuthImg src={d.logo_url} alt={t('oldLogoPreviewAlt')} className="h-16 w-24 object-contain rounded-xl ring-1 ring-slate-200"/>
   :<div className="h-16 w-24 rounded-xl bg-slate-100 dark:bg-slate-800 grid place-items-center"><ImageIcon/></div>}
   <div><p className="text-sm font-semibold" role="status">{d.has_logo?(d.enabled?t('oldLogoReady'):t('oldLogoSavedOff')):t('oldLogoNone')}</p>
   {d.has_logo&&<p className="text-xs text-slate-500 dark:text-slate-400 mt-1">{t('oldLogoSize',{w:fmtNum(d.width||0,lang),h:fmtNum(d.height||0,lang)})}</p>}</div></div>
   <div className="flex flex-wrap gap-2 mt-3">
    <label className="btn2 cursor-pointer"><Upload size={16}/>{d.has_logo?t('oldLogoReplace'):t('oldLogoUpload')}
     <input type="file" accept="image/*" className="sr-only" disabled={!online||q.isFetching} onChange={e=>{const f=e.target.files?.[0];e.target.value='';if(f)upload(f,false)}}/></label>
    <label className="btn2 cursor-pointer"><ImageIcon size={16}/>{t('oldLogoExtract')}
     <input type="file" accept="image/*" className="sr-only" disabled={!online||q.isFetching} onChange={e=>{const f=e.target.files?.[0];e.target.value='';if(f)upload(f,true)}}/></label>
    {d.has_logo&&<button className="btn2 !text-red-600" disabled={!online||q.isFetching} onClick={remove}><Trash2 size={16}/>{t('oldLogoDelete')}</button>}
   </div>
   <p className="text-xs text-slate-500 dark:text-slate-400 mt-2">{t('oldLogoExtractHelp')}</p>
   {d.has_logo&&<label className="flex items-center gap-3 mt-3 min-h-[44px] cursor-pointer font-semibold">
    <input type="checkbox" className="h-5 w-5 shrink-0" checked={!!d.enabled} disabled={!online||q.isFetching} onChange={e=>toggle(e.target.checked)}/>{t('oldLogoEnable')}</label>}
   <p className="text-xs text-slate-500 dark:text-slate-400 mt-2">{t('oldLogoNote')}</p>
  </>}
 </section>)}

// --- Export progress / cancel state machine (Agent B) -------------------
// One consistent set of states for heavy export work: queued -> running
// -> done | failed | cancelled | blocked. Progress never goes backwards,
// terminal states never change again, and cancel is a real request to
// the job endpoint (not just hiding the spinner).
export type ExportJobStatus='idle'|'queued'|'running'|'cancelling'|'done'|'failed'|'cancelled'|'blocked';
export interface ExportJobState{id?:string;status:ExportJobStatus;progress:number;message?:string}
export const EXPORT_TERMINAL:ExportJobStatus[]=['done','failed','cancelled','blocked'];
export function clampProgress(v:any,prev=0){const n=Number(v);if(!Number.isFinite(n))return prev;
 return Math.max(prev,Math.min(100,Math.max(0,Math.round(n))))}
export function nextExportState(prev:ExportJobState,event:any):ExportJobState{
 if(EXPORT_TERMINAL.includes(prev.status))return prev;
 if(event?.type==='cancel')return prev.status==='queued'
  ?{...prev,status:'cancelled',message:'Cancelled'}:{...prev,status:'cancelling'};
 const status=(event?.status||prev.status) as ExportJobStatus;
 return{id:event?.id||event?.job_id||prev.id,
  status:prev.status==='cancelling'&&status==='running'?'cancelling':status,
  progress:status==='done'?100:clampProgress(event?.progress,prev.progress),
  message:event?.message||prev.message}}
export function ExportProgress({job,onCancel}:{job:ExportJobState;onCancel?:()=>void}){
 const{t}=useTranslation();const lang=useStore(s=>s.lang);
 if(job.status==='idle'||EXPORT_TERMINAL.includes(job.status))return null;
 const pct=clampProgress(job.progress);
 return(<div className="card !p-4 mb-4" data-testid="export-progress">
  <p className="text-sm font-semibold flex items-center gap-2" role="status">
   <Loader2 size={16} className="animate-spin" aria-hidden/>
   {job.message||t('rendering')} · {fmtNum(pct,lang)}%</p>
  <div className="h-2.5 rounded bg-slate-200 dark:bg-slate-700 mt-2" role="progressbar"
   aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct} aria-label={t('rendering')}>
   <div className="h-full rounded bg-brand-600 transition-all" style={{width:pct+'%'}}/></div>
  {onCancel&&<button className="btn2 mt-3" disabled={job.status==='cancelling'} onClick={onCancel}>
   <X size={16}/>{job.status==='cancelling'?t('loading'):t('cancelJob')}</button>}
 </div>)}

// --- PowerPoint-style live preview = export (Agent B) --------------------
// Clicking a style re-renders the FULL scrollable brochure pages from
// the same server rendering path/data as the PDF export
// (POST /templates/preview-html -> brochure.build_preview_html, which is
// build_html + a screen-only shell). Until that endpoint is wired in
// main.py (404/405) it falls back to the previous thumbnail preview
// instead of showing a dead panel. A new click cancels the previous
// request (AbortController), so fast clicking never queues stale work.
export function LiveStylePreview({property,tpl,companyName,lang}:{
 property:any;tpl?:any;companyName?:string;lang:string}){
 const{t}=useTranslation();
 const[html,setHtml]=useState('');const[phase,setPhase]=useState<'idle'|'loading'|'ready'|'fallback'|'error'|'cancelled'>('idle');
 const[docH,setDocH]=useState(1160);const[boxW,setBoxW]=useState(360);
 const ctrlRef=useRef<AbortController|null>(null);const boxRef=useRef<HTMLDivElement|null>(null);
 const frameRef=useRef<HTMLIFrameElement|null>(null);const[nonce,setNonce]=useState(0);
 useEffect(()=>{const el=boxRef.current;if(!el)return;const upd=()=>setBoxW(el.clientWidth||360);
  upd();window.addEventListener('resize',upd);return()=>window.removeEventListener('resize',upd)},[]);
 useEffect(()=>{
  if(!property?.id||!tpl?.id){setPhase('idle');return}
  const ctrl=new AbortController();ctrlRef.current=ctrl;setPhase('loading');
  // Debounce + yield: rapid style clicks collapse into one request and
  // the click itself never blocks on rendering work.
  const timer=setTimeout(async()=>{
   try{const d=await api('/templates/preview-html',{method:'POST',signal:ctrl.signal,
     body:JSON.stringify({property_id:property.id,template_id:tpl.id,layout:'a4',language:lang})});
    if(ctrl.signal.aborted)return;
    const text=typeof d==='string'?d:d instanceof Blob?await d.text():(d?.html||'');
    if(!text){setPhase('fallback');return}
    setHtml(text);setPhase('ready');
   }catch(e:any){if(ctrl.signal.aborted)return;
    if(e?.status===404||e?.status===405)setPhase('fallback');else setPhase('error')}} ,200);
  return()=>{clearTimeout(timer);ctrl.abort()};
 },[property?.id,tpl?.id,lang,nonce]); // eslint-disable-line
 if(!property||phase==='idle'||phase==='fallback')
  return <PropertyStylePreview property={property} tpl={tpl} companyName={companyName}/>;
 const scale=Math.min(1,(boxW||360)/820);
 return(<div>
  {phase==='loading'&&<div className="card !p-4" data-testid="preview-loading">
   <p className="text-sm font-semibold flex items-center gap-2" role="status">
    <Loader2 size={16} className="animate-spin" aria-hidden/>{t('makingPreview')}</p>
   <div className="h-2.5 rounded bg-slate-200 dark:bg-slate-700 mt-2" role="progressbar"
    aria-label={t('makingPreview')}><div className="h-full w-2/5 rounded bg-brand-600 animate-pulse"/></div>
   <button className="btn2 mt-3" onClick={()=>{ctrlRef.current?.abort();setPhase('cancelled')}}>
    <X size={16}/>{t('cancelJob')}</button></div>}
  {(phase==='error'||phase==='cancelled')&&<div className="card !p-4" role="alert">
   <p className="font-bold">{t('loadError')}</p>
   <button className="btn2 mt-3" onClick={()=>setNonce(n=>n+1)}>{t('retry')}</button></div>}
  {html&&<div ref={boxRef} data-testid="live-preview-scroll"
    className="overflow-y-auto overflow-x-hidden rounded-xl ring-1 ring-slate-200 dark:ring-slate-700 bg-[#e8e4dc]"
    style={{maxHeight:'75vh'}}>
   <div style={{height:Math.ceil(docH*scale),position:'relative'}}>
    <iframe ref={frameRef} title={t('livePreview')} srcDoc={html} sandbox="allow-same-origin"
     data-template-id={tpl?.id} scrolling="no"
     onLoad={()=>{try{const h=frameRef.current?.contentDocument?.body?.scrollHeight;
       if(h&&h>200)setDocH(h)}catch{}}}
     style={{width:820,height:docH,border:0,transform:`scale(${scale})`,
      transformOrigin:'top left',position:'absolute',left:0,top:0}}/>
   </div></div>}
 </div>)}

export function Dashboard(){const{t}=useTranslation();const lang=useStore(s=>s.lang);const online=useStore(s=>s.online);const nav=useNavigate();
 const q=useQuery({queryKey:['dashboard'],queryFn:()=>api('/dashboard')});
 const profilesQ=useQuery({queryKey:['profiles'],queryFn:()=>api('/profiles')});const profile=asArray(profilesQ.data)[0];
 const d=q.data||{};const counts=d.counts||{};
 const cards=[{k:'totalBrochures',v:counts.brochures??0,icon:FileText,to:'/brochures'},{k:'drafts',v:counts.drafts??0,icon:FolderOpen,to:'/brochures?status=draft'},{k:'properties',v:counts.properties??0,icon:Building2,to:'/properties'},{k:'images',v:counts.images??0,icon:ImageIcon,to:''}];
 const recent=asArray(d.recent_brochures);
 const user=useStore(s=>s.user);
 const startLink=async(url:string,job?:any)=>{
  if(job?.property_id){try{const p=await api('/properties/'+job.property_id);
    await draftDb.save(draftKeyFor(user),{property:p,step:1,attested:false});
    nav('/create');return}catch{}}
  localStorage.setItem('app_shared_url',url);nav('/create')};
 return(<div className="space-y-6"><div className="flex flex-wrap items-center justify-between gap-3"><h1 className="text-2xl sm:text-3xl font-extrabold">{t('dashboard')}</h1><Link to="/create" className="btn"><Plus size={18}/>{t('quickCreate')}</Link></div>
 <section className="card !p-5 sm:!p-6 ring-2 ring-brand-100 dark:ring-slate-700" aria-label={t('quickCreate')}>
  <PropertyLinkBox disabled={!online} onStart={startLink} onAlternative={kind=>nav('/create?mode='+kind)}/>
  {!online&&<p className="text-sm text-amber-700 dark:text-amber-300 mt-2">{t('onlineOnly')} — {t('altBlocked')} / {t('altManual')}</p>}
 </section>
 {profile&&<ProfileCompleteness profile={profile}/>}
 {q.isLoading?<div className="grid grid-cols-2 lg:grid-cols-4 gap-3">{[1,2,3,4].map(i=><Skeleton key={i} h={110}/>)}</div>:
 q.isError?<Empty title={t('couldNotLoad')} body={(q.error as any)?.fix||(q.error as any)?.message} action={<button className="btn2" onClick={()=>q.refetch()}>{t('retry')}</button>}/>:
 <><div className="grid grid-cols-2 lg:grid-cols-4 gap-3">{cards.map(c=>{const inner=<><c.icon className="text-brand-600 mb-2"/><p className="text-3xl font-extrabold">{fmtNum(c.v,lang)}</p><p className="text-sm text-slate-500 dark:text-slate-400">{t(c.k)}</p></>;return c.to?<Link key={c.k} to={c.to} className="card hover:ring-2 ring-brand-500">{inner}</Link>:<div key={c.k} className="card cursor-default" aria-label={t(c.k)}>{inner}</div>})}</div>
 <div className="card flex items-center gap-3"><HardDrive className="text-brand-600"/><div><p className="font-bold">{t('storage')}: {fmtBytes(d.usage?.storage_bytes||0,lang)}</p></div></div></>}
 <section><h2 className="font-bold text-lg mb-3">{t('recent')}</h2>
 {q.isLoading?<div className="grid sm:grid-cols-2 xl:grid-cols-3 gap-3">{[1,2,3].map(i=><Skeleton key={i} h={90}/>)}</div>:q.isError?null:recent.length? <div className="grid sm:grid-cols-2 xl:grid-cols-3 gap-3">{recent.map((b:any)=>(<Link key={b.id} to={`/brochures?open=${b.id}`} className="card hover:ring-2 ring-brand-500"><p className="font-bold truncate" title={b.title||b.settings?.title_override||''}>{b.title||b.settings?.title_override||t('brochures')}</p><p className="text-sm text-slate-600 dark:text-slate-300">{t(b.status==='final'?'final':'draft')} · {(b.template_id||'').replace(/-/g,' ')}</p></Link>))}</div>
 :<Empty title={t('empty')} body={t('emptyBrochures')} action={<Link className="btn" to="/create"><Plus size={18}/>{t('create')}</Link>}/>}</section>
 </div>)}

export function PropertiesPage(){const{t}=useTranslation();const lang=useStore(s=>s.lang);const user=useStore(s=>s.user);const toast=useStore(s=>s.toast);const nav=useNavigate();const qc=useQueryClient();
 const q=useQuery({queryKey:['properties'],queryFn:()=>api('/properties')});
 const list=asArray(q.data);const[busyId,setBusyId]=useState<any>(null);
 const titleOf=(p:any)=>p.fields?.title?.value||p.title||t('propertiesTitle');
 const open=async(p:any)=>{await draftDb.save(draftKeyFor(user),{property:p,step:1,attested:false});nav('/create')};
 const remove=async(p:any)=>{if(busyId!=null||!confirm(t('confirmDeleteProperty')))return;setBusyId(p.id);
  try{await api('/properties/'+p.id,{method:'DELETE'});toast(t('delete'),'info');
   qc.invalidateQueries({queryKey:['properties']});qc.invalidateQueries({queryKey:['dashboard']})}
  catch(e){errToast(e)}finally{setBusyId(null)}};
 return(<div><div className="flex flex-wrap justify-between gap-3 mb-5"><h1 className="text-2xl sm:text-3xl font-extrabold">{t('propertiesTitle')}</h1><Link to="/create" className="btn"><Plus size={18}/>{t('create')}</Link></div>
 {q.isLoading?<div className="grid sm:grid-cols-2 gap-3">{[1,2,3,4].map(i=><Skeleton key={i} h={130}/>)}</div>:
 q.isError?<div className="card" role="alert"><p className="font-bold">{t('loadError')}</p><button className="btn2 mt-3" onClick={()=>q.refetch()}>{t('retry')}</button></div>:
 !list.length?<Empty title={t('empty')} body={t('noPropertiesYet')} action={<Link className="btn" to="/create">{t('create')}</Link>}/>:
 <div className="grid sm:grid-cols-2 xl:grid-cols-3 gap-3">{list.map((p:any)=>(<article key={p.id} className="card">
  <p className="font-bold truncate" title={titleOf(p)}>{titleOf(p)}</p>
  <p className="text-sm text-slate-600 dark:text-slate-300">{[p.fields?.city?.value,p.fields?.area_name?.value].filter(Boolean).join(' · ')||'—'}</p>
  <p className="text-sm text-slate-500 dark:text-slate-400 mt-1">{t('propertyPhotos',{count:fmtNum((p.images||[]).length,lang)})}</p>
  <div className="flex flex-wrap gap-1.5 mt-4">
   <button className="btn2 !px-3" disabled={busyId!=null} onClick={()=>open(p)}><Eye size={16}/>{t('openProperty')}</button>
   <button className="btn2 !px-3 !text-red-600" disabled={busyId!=null} aria-busy={busyId===p.id} onClick={()=>remove(p)}><Trash2 size={16}/>{t('delete')}</button>
  </div></article>))}</div>}
 </div>)}

export function TemplatesPage(){const{t}=useTranslation();const lang=useStore(s=>s.lang);const nav=useNavigate();const toast=useStore(s=>s.toast);const qc=useQueryClient();
 const q=useQuery({queryKey:['templates'],queryFn:()=>api('/templates')});
 const list=normalizeTemplates(q.data);
 const profilesQ=useQuery({queryKey:['profiles'],queryFn:()=>api('/profiles')});const profile=asArray(profilesQ.data)[0];
 const propsQ=useQuery({queryKey:['properties'],queryFn:()=>api('/properties')});
 const property=asArray(propsQ.data)[0]||null;
 const defaultId=profile?.default_template||localStorage.getItem('app_template')||'';
 const[selected,setSelected]=useState('');
 const selectedId=selected||(list.some(x=>x.id===defaultId)?defaultId:list[0]?.id||'');
 const tpl=list.find(x=>x.id===selectedId);
 const setDefault=async(id:string)=>{if(!id)return;setSelected(id);localStorage.setItem('app_template',id);
  if(profile?.id){try{const body={...profile,default_template:id};delete body.logo_url;
   await api('/profiles/'+profile.id,{method:'PUT',body:JSON.stringify(body)});
   qc.invalidateQueries({queryKey:['profiles']});toast(t('saved'),'ok')}catch(e){errToast(e)}}
  else toast(t('saved'),'ok')};
 return(<div><h1 className="text-2xl sm:text-3xl font-extrabold mb-1">{t('templates')}</h1>
 <p className="text-sm text-slate-500 dark:text-slate-400 mb-5">{t('defaultStyleHelp')}</p>
 <div className="flex flex-col xl:grid xl:grid-cols-[1fr_360px] gap-5 items-start">
 <div>{q.isLoading?<div className="grid sm:grid-cols-2 gap-4">{[1,2,3,4,5,6].map(i=><Skeleton key={i} h={230}/>)}</div>:
 (q.isError||!list.length)?<div className="card" role="alert"><p className="font-bold">{t('templatesLoadError')}</p><button className="btn2 mt-3" onClick={()=>q.refetch()}>{t('retry')}</button></div>:
 <TemplatePicker templates={list} value={selectedId} onChange={setSelected} defaultId={defaultId} onSetDefault={setDefault}/>}</div>
 <aside className="order-first xl:order-none xl:sticky xl:top-4 bg-[#faf6ef] dark:bg-[#14100c] pb-2 w-full">
  <h2 className="font-bold text-lg mb-1">{t('livePreview')}</h2>
  <p className="text-sm text-slate-500 dark:text-slate-400 mb-3">{t('livePreviewHelp')}</p>
  <LiveStylePreview property={property} tpl={tpl} companyName={profile?.name} lang={lang}/>
  <button className="btn w-full mt-4" disabled={!selectedId} onClick={()=>{localStorage.setItem('app_template',selectedId);nav('/create')}}>{t('useThisStyle')}</button>
  {selectedId&&selectedId!==defaultId&&<button className="btn2 w-full mt-2" onClick={()=>setDefault(selectedId)}>{t('setAsDefault')}</button>}
 </aside></div></div>)}

export function BrochuresPage(){const{t}=useTranslation();const toast=useStore(s=>s.toast);const online=useStore(s=>s.online);const qc=useQueryClient();
 const[sp,setSp]=useSearchParams();const[search,setSearch]=useState('');const[debounced,setDebounced]=useState('');const[status,setStatus]=useState(sp.get('status')||'');useEffect(()=>{const id=setTimeout(()=>setDebounced(search),300);return()=>clearTimeout(id)},[search]);useEffect(()=>{setStatus(sp.get('status')||'')},[sp]);const[preview,setPreview]=useState<any>(null);const[editing,setEditing]=useState<any>(null);const[title,setTitle]=useState('');const[contact,setContact]=useState<any>(null);const[regenBusy,setRegenBusy]=useState(false);const[busyId,setBusyId]=useState<any>(null);const[saveBusy,setSaveBusy]=useState(false);
 const[exportJob,setExportJob]=useState<ExportJobState>({status:'idle',progress:0});
 const previewCtrlRef=useRef<AbortController|null>(null);
 const q=useQuery({queryKey:['brochures',debounced,status],queryFn:()=>api(`/brochures?search=${encodeURIComponent(debounced)}&status=${status}`)});
 const list=asArray(q.data);
 const profilesQ=useQuery({queryKey:['profiles'],queryFn:()=>api('/profiles')});const profileList=asArray(profilesQ.data);
 const openEdit=(b:any)=>{setEditing(b);setTitle(b.title||b.settings?.title_override||'');setContact(contactSettingsFrom(b.settings))};
 const saveEdit=async()=>{const b=editing;const settings={...(b.settings||{}),title_override:title,...contact,footer:contact.footer_override};
  await api(`/brochures/${b.id}`,{method:'PATCH',body:JSON.stringify({title,settings})});
  qc.invalidateQueries({queryKey:['brochures']});qc.invalidateQueries({queryKey:['dashboard']})};
 const regenerateProfile=async()=>{const b=editing;setRegenBusy(true);
  try{await saveEdit();await api(`/brochures/${b.id}/regenerate-profile`,{method:'POST'});
   qc.invalidateQueries({queryKey:['brochures']});qc.invalidateQueries({queryKey:['profiles']});
   setEditing(null);await doPreview(b);toast(t('regenerateProfile'),'ok')}
  catch(e:any){if(e?.status===404||e?.status===405)toast(t('regenerateProfile'),'err',t('regenerateUnavailable'));else errToast(e)}
  finally{setRegenBusy(false)}};
 const act=async(fn:()=>Promise<any>,msg=t('saved'),id?:any)=>{if(busyId!=null)return;setBusyId(id??'act');try{await fn();toast(msg,'ok');qc.invalidateQueries({queryKey:['brochures']});qc.invalidateQueries({queryKey:['dashboard']})}catch(e){errToast(e)}finally{setBusyId(null)}};
 const cancelExport=async()=>{const id=exportJob.id;setExportJob(s=>nextExportState(s,{type:'cancel'}));
  if(id){try{await api('/jobs/'+id+'/cancel',{method:'POST',body:'{}'})}catch(e){errToast(e)}}};
 const download=async(b:any)=>{if(busyId!=null)return;setBusyId(b.id);
  setExportJob({status:'queued',progress:0,message:t('rendering')});
  try{let blob;try{blob=await api(`/brochures/${b.id}/download?format=pdf`)}
   catch(e:any){if(e?.code!=='not_rendered')throw e;
    const j=await api(`/brochures/${b.id}/render`,{method:'POST',body:JSON.stringify({format:'pdf'})});
    if(j.job_id){setExportJob(s=>nextExportState(s,{id:j.job_id,status:'queued',progress:1}));
     // Chunked polling: each wait yields to the UI (no freeze), progress
     // is shown live, and Cancel posts to the job endpoint; the server
     // renderer checks between stages/pages and stops.
     for(let i=0;i<400;i++){await new Promise(r=>setTimeout(r,800));
      const job=await api('/jobs/'+j.job_id);
      setExportJob(s=>nextExportState(s,job));
      if(job.status==='cancelled'){toast(t('cancelJob'),'info');return}
      if(job.status==='done')break;
      if(job.status==='failed'||job.status==='blocked')
       throw Object.assign(new Error(job.error||job.message||t('loadError')),{fix:job.fix});
      if(i===399)throw new Error(t('loadError'))}}
    blob=await api(`/brochures/${b.id}/download?format=pdf`)}
   setExportJob(s=>nextExportState(s,{status:'done',progress:100}));
   downloadBlob(blob instanceof Blob?blob:new Blob([JSON.stringify(blob)]),`brochure-${b.id}.pdf`)}
  catch(e){setExportJob(s=>nextExportState(s,{status:'failed'}));errToast(e)}
  finally{setBusyId(null);setTimeout(()=>setExportJob({status:'idle',progress:0}),600)}};
 const previewSeqRef=useRef(0);
 const doPreview=async(b:any)=>{if(busyId!=null)return;const seq=++previewSeqRef.current;try{setPreview({b,pages:[],loading:true});
  let d=await api(`/brochures/${b.id}/preview`,{method:'POST',body:JSON.stringify({background:true})});
  if(d?.job_id){const {pollJob}=await import('../lib/api');const j=await pollJob(d.job_id);d=j.result||{}}
  if(seq!==previewSeqRef.current)return;  // a newer preview won
  setPreview({b,pages:d.pages||[]})}catch(e:any){if(seq!==previewSeqRef.current)return;
  if(e?.code!=='cancelled')errToast(e);setPreview(null)}};
 useEffect(()=>{const openId=sp.get('open');if(!openId||q.isLoading)return;const next=new URLSearchParams(sp);next.delete('open');setSp(next,{replace:true});doPreview({id:openId})},[sp,q.isLoading]); // eslint-disable-line
 return(<div><div className="flex flex-wrap justify-between gap-3 mb-5"><h1 className="text-2xl sm:text-3xl font-extrabold">{t('brochures')}</h1><Link to="/create" className="btn"><Plus size={18}/>{t('create')}</Link></div>
 <div className="flex flex-col sm:flex-row gap-3 mb-4"><label className="relative flex-1"><Search className="absolute start-3 top-3 text-slate-400" size={18}/><input type="search" enterKeyHint="search" aria-label={t('search')} className="input !ps-10" value={search} onChange={e=>setSearch(e.target.value)} placeholder={t('search')}/></label>
 <ExportProgress job={exportJob} onCancel={cancelExport}/>
 <select aria-label={t('statusFilter')} className="input sm:w-44" value={status} onChange={e=>{setStatus(e.target.value);setSp(e.target.value?{status:e.target.value}:{})}}><option value="">{t('all')}</option><option value="draft">{t('draft')}</option><option value="final">{t('final')}</option></select></div>
 {q.isLoading?<div className="grid sm:grid-cols-2 gap-3">{[1,2,3,4].map(i=><Skeleton key={i} h={130}/>)}</div>:
 q.isError?<div className="card" role="alert"><p className="font-bold">{t('loadError')}</p><button className="btn2 mt-3" onClick={()=>q.refetch()}>{t('retry')}</button></div>:
 !list.length?(debounced||status?<Empty title={t('noResults')} body={t('noResultsHelp')} action={<button className="btn2" onClick={()=>{setSearch('');setStatus('');setSp({})}}>{t('clearSearch')}</button>}/>:<Empty title={t('empty')} body={t('emptyBrochures')} action={<Link className="btn" to="/create">{t('create')}</Link>}/>):
 <div className="grid sm:grid-cols-2 xl:grid-cols-3 gap-3">{list.map((b:any)=>(<article key={b.id} className="card"><p className="font-bold truncate" title={b.title||b.settings?.title_override||''}>{b.title||b.settings?.title_override||t('brochures')}</p><p className="text-sm text-slate-600 dark:text-slate-300">{t(b.status==='final'?'final':'draft')} · {(b.template_id||'').replace(/-/g,' ')} · {b.layout||'a4'}</p>
 <div className="flex flex-wrap gap-1.5 mt-4">
  <button className="btn2 !px-3" disabled={!online||busyId!=null} title={!online?t('onlineOnly'):''} onClick={()=>doPreview(b)}><Eye size={16}/>{t('preview')}</button>
  <button className="btn2 !px-3" disabled={!online||busyId!=null} title={!online?t('onlineOnly'):''} aria-busy={busyId===b.id} onClick={()=>download(b)}><Download size={16}/>{busyId===b.id?t('loading'):t('download')}</button>
  <button className="btn2 !px-3" aria-label={t('edit')} title={t('edit')} onClick={()=>openEdit(b)}><Pencil size={16}/></button>
  <button className="btn2 !px-3" aria-label={t('duplicate')} title={t('duplicate')} disabled={busyId!=null} onClick={()=>act(()=>api(`/brochures/${b.id}/duplicate`,{method:'POST'}),t('duplicate'),b.id)}><Copy size={16}/></button>
  <button className="btn2 !px-3 !text-red-600" aria-label={t('delete')} title={t('delete')} disabled={busyId!=null} onClick={async()=>{if(!confirm(t('confirmDelete')))return;setBusyId(b.id);try{await api(`/brochures/${b.id}`,{method:'DELETE'});qc.invalidateQueries({queryKey:['brochures']});toast(t('delete'),'info',undefined,{label:t('undo'),fn:()=>act(()=>api(`/brochures/${b.id}/restore-delete`,{method:'POST'}),t('saved'),b.id)})}catch(e){errToast(e)}finally{setBusyId(null)}}}><Trash2 size={16}/></button>
 </div></article>))}</div>}
 {preview&&<Modal title={t('preview')} onClose={()=>{previewSeqRef.current++;previewCtrlRef.current?.abort();setPreview(null)}}>{preview.loading?<div><Skeleton h={400}/><p className="text-sm font-semibold mt-3 flex items-center gap-2" role="status"><Loader2 size={16} className="animate-spin" aria-hidden/>{t('makingPreview')}</p><button className="btn2 mt-3" onClick={()=>{previewSeqRef.current++;previewCtrlRef.current?.abort();setPreview(null)}}><X size={16}/>{t('cancelJob')}</button></div>:preview.pages.length?preview.pages.map((p:any,i:number)=><AuthImg key={i} src={p.image_url||p.url} alt={t('pageOf',{current:i+1,total:preview.pages.length})} className="w-full rounded-xl mb-3 ring-1 ring-slate-200"/>):<p className="text-slate-500">{t('empty')}</p>}</Modal>}
 {editing&&contact&&<Modal title={t('edit')} onClose={()=>setEditing(null)}><div className="space-y-4"><div><label className="label" htmlFor="brochure-title">{t('title')}</label><input id="brochure-title" className="input" value={title} onChange={e=>setTitle(e.target.value)}/></div><ContactControls value={contact} idPrefix="brochure" profile={profileList.find((p:any)=>String(p.id)===String(editing.profile_id))||profileList[0]} onChange={setContact}/><button className="btn w-full" disabled={regenBusy||saveBusy} aria-busy={saveBusy} onClick={async()=>{setSaveBusy(true);try{await saveEdit();toast(t('saved'),'ok');setEditing(null)}catch(e){errToast(e)}finally{setSaveBusy(false)}}}>{saveBusy?t('loading'):t('save')}</button><button className="btn2 w-full" disabled={!online||regenBusy} title={!online?t('onlineOnly'):''} onClick={regenerateProfile}><RefreshCw size={16}/>{regenBusy?t('rendering'):t('regenerateProfile')}</button></div></Modal>}
 </div>)}

export function ProfilePage(){const{t}=useTranslation();const toast=useStore(s=>s.toast);const qc=useQueryClient();
 const q=useQuery({queryKey:['profiles'],queryFn:()=>api('/profiles')});const list=asArray(q.data);
 const templatesQ=useQuery({queryKey:['templates'],queryFn:()=>api('/templates')});const templateList=normalizeTemplates(templatesQ.data);
 const[f,setF]=useState<any>(()=>emptyProfile());const[warn,setWarn]=useState<string[]>([]);const[formError,setFormError]=useState('');const[busy,setBusy]=useState(false);
 useEffect(()=>{if(list[0]&&!f.id)setF({...emptyProfile(),...list[0],colors:{...emptyProfile().colors,...list[0].colors}})},[q.data]); // eslint-disable-line
 const up=(k:string,v:any)=>setF((s:any)=>({...s,[k]:v}));
 const save=async()=>{if(busy)return;if(!(f.name||'').trim()){setFormError(t('profileNameRequired'));return}if(f.email&&!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(f.email)){setFormError(t('invalidEmail'));return}if(f.website&&!/^(https?:\/\/)?[\w-]+(\.[\w-]+)+/.test(f.website)){setFormError(t('invalidWebsite'));return}setFormError('');setBusy(true);try{const body={...f,name:f.name.trim()};const body3={...body,phones:(f.phones||[]).filter(Boolean)};const d=f.id?await api('/profiles/'+f.id,{method:'PUT',body:JSON.stringify(body3)}):await api('/profiles',{method:'POST',body:JSON.stringify(body3)});setF({...emptyProfile(),...d});toast(t('saved'),'ok');qc.invalidateQueries({queryKey:['profiles']})}catch(e){errToast(e)}finally{setBusy(false)}};
 const logo=async(file:File)=>{if(!f.id){toast(t('saveFirstLogo'),'err');return}
   const fd=new FormData();fd.append('file',file);try{const d=await api(`/profiles/${f.id}/logo`,{method:'POST',body:fd});setWarn(d.warnings||(d.has_transparency?[]:[]));up('logo_url',d.logo_url);toast(t('saved'),'ok')}catch(e){errToast(e)}};
 const ratio=contrast(f.colors.primary,'#ffffff');
 return(<div className="max-w-3xl"><h1 className="text-2xl sm:text-3xl font-extrabold mb-5">{t('profile')}</h1>
 {q.isLoading?<div className="space-y-3"><Skeleton h={90}/><Skeleton h={320}/></div>:q.isError?<Empty title={t('couldNotLoad')} body={(q.error as any)?.fix||(q.error as any)?.message} action={<button className="btn2" onClick={()=>q.refetch()}>{t('retry')}</button>}/>:<>
 <ProfileCompleteness profile={f}/><ProfileHint profile={f}/>
 <div className="flex flex-wrap gap-2 mb-4">{list.map((p:any)=><button key={p.id} aria-pressed={String(f.id)===String(p.id)} className={String(f.id)===String(p.id)?'btn':'btn2'} onClick={()=>setF({...emptyProfile(),...p,colors:{...emptyProfile().colors,...p.colors}})}>{p.name||'#'+p.id}</button>)}<button className="btn2" disabled={busy} onClick={()=>setF(emptyProfile())}><Plus size={16}/>{t('addProfile')}</button></div>
 <div className="card space-y-4">
  <div className="flex items-center gap-4">{f.logo_url?<AuthImg src={f.logo_url} alt={t('logo')} className="h-16 w-16 object-contain rounded-xl ring-1 ring-slate-200"/>:<div className="h-16 w-16 rounded-xl bg-slate-100 dark:bg-slate-800 grid place-items-center"><Building2/></div>}
   <label className="btn2 cursor-pointer"><Upload size={16}/>{t('logo')}<input type="file" accept="image/*" className="sr-only" onChange={e=>{const file=e.target.files?.[0];e.target.value='';if(file)logo(file)}}/></label></div>
  {warn.map((w,i)=><p key={i} className="rounded-xl bg-amber-50 dark:bg-amber-900/30 p-3 text-sm" role="alert">{w}</p>)}
  <div className="grid sm:grid-cols-2 gap-4">
   {[['name',t('org'),'text','organization',''],['tagline',t('tagline'),'text','',''],['whatsapp','WhatsApp','tel','tel','ltr'],['email',t('email'),'email','email','ltr'],['website',t('website'),'url','url','ltr'],['address',t('address'),'text','street-address',''],['footer',t('footer'),'text','','']].map(([k,l,ty,ac,dir])=>(<div key={k}><label className="label" htmlFor={'p-'+k}>{l}</label><input id={'p-'+k} type={ty} autoComplete={ac||undefined} dir={dir||undefined} className="input" value={f[k]||''} onChange={e=>up(k,e.target.value)}/></div>))}
   <div><label className="label" htmlFor="p-phones">{t('phonesLabel')}</label><input id="p-phones" type="tel" dir="ltr" className="input" value={(f.phones||[]).join(', ')} onChange={e=>up('phones',e.target.value.split(',').map((s:string)=>s.trim()))}/></div>
   <div><label className="label" htmlFor="p-font">{t('font')}</label><select id="p-font" className="input" value={f.font} onChange={e=>up('font',e.target.value)}>{['Inter','Montserrat','Playfair Display','Cormorant Garamond','Noto Nastaliq Urdu'].map(x=><option key={x}>{x}</option>)}</select></div>
   <div><label className="label" htmlFor="p-language">{t('language')}</label><select id="p-language" className="input" value={f.language} onChange={e=>up('language',e.target.value)}><option value="en">{t('english')}</option><option value="ur">{t('urdu')}</option></select></div>
   <div><label className="label" htmlFor="p-template">{t('template')}</label><select id="p-template" className="input" value={f.default_template} onChange={e=>up('default_template',e.target.value)}>{!f.default_template&&<option value="">—</option>}{templateList.map(x=><option key={x.id} value={x.id}>{x.name}</option>)}</select></div>
   {[['facebook','Facebook'],['instagram','Instagram'],['x','X'],['linkedin','LinkedIn']].map(([k,l])=>(<div key={k}><label className="label" htmlFor={'p-social-'+k}>{l}</label><input id={'p-social-'+k} dir="ltr" className="input" value={f.social?.[k]||''} onChange={e=>up('social',{...f.social,[k]:e.target.value})}/></div>))}
  </div>
  <fieldset><legend className="label">{t('colors')}</legend><div className="grid grid-cols-1 min-[420px]:grid-cols-3 gap-3">
   {(['primary','secondary','accent'] as const).map(k=>(<label key={k} className="text-sm font-semibold">{t(k)}<input type="color" aria-label={t(k)} className="input !p-1 h-12 mt-1" value={f.colors[k]} onChange={e=>up('colors',{...f.colors,[k]:e.target.value})}/><span className="text-xs text-slate-500" dir="ltr">{f.colors[k]}</span></label>))}
  </div><p className="text-sm mt-2" role="status">{t('contrast')} ({t('primary')} on white): <strong>{ratio.toFixed(2)}:1</strong> — {ratio>=4.5?<span className="text-emerald-600 font-bold">{t('good')}</span>:<span className="text-red-600 font-bold">{t('low')}</span>}</p>
  <div className="rounded-xl p-4 mt-2 font-bold" style={{background:f.colors.primary,color:'#fff'}}>{f.name||t('profile')} <span style={{color:f.colors.secondary}}>●</span></div></fieldset>
  {formError&&<p className="text-red-600 font-semibold" role="alert">{formError}</p>}
  {(templatesQ.isError||(templatesQ.isSuccess&&!templateList.length))&&<p className="text-sm text-amber-700 dark:text-amber-300" role="alert">{t('templatesLoadError')} <button className="font-bold underline" onClick={()=>templatesQ.refetch()}>{t('retry')}</button></p>}
  <div className="flex flex-wrap gap-2"><button className="btn" disabled={busy} aria-busy={busy} onClick={save}>{busy?t('loading'):t('save')}</button>
  {f.id&&<button className="btn2 !text-red-600" disabled={busy} onClick={async()=>{if(confirm(t('confirmDeleteProfile'))){setBusy(true);try{await api('/profiles/'+f.id,{method:'DELETE'});setF(emptyProfile());qc.invalidateQueries({queryKey:['profiles']})}catch(e){errToast(e)}finally{setBusy(false)}}}}><Trash2 size={16}/>{t('delete')}</button>}</div>
 </div></>}</div>)}

export function SettingsPage(){const{t}=useTranslation();const{theme,lang,user,set}=useStore();const toast=useStore(s=>s.toast);const online=useStore(s=>s.online);const nav=useNavigate();const qc=useQueryClient();
 const q=useQuery({queryKey:['settings'],queryFn:()=>api('/settings')});const dash=useQuery({queryKey:['dashboard'],queryFn:()=>api('/dashboard')});
 const backupsQ=useQuery({queryKey:['backups'],queryFn:()=>api('/backups')});
 const[wmPref,setWmPref]=useState<any>(null);
 const wm=wmPref??q.data?.watermark??{auto_clean:true,prefer:'auto'};
 const saveWm=async(patch:any)=>{const next={...wm,...patch};setWmPref(next);
  try{await api('/settings',{method:'PUT',body:JSON.stringify({watermark:patch})});toast(t('saved'),'ok')}
  catch(e){setWmPref(null);errToast(e)}};
 const[pw,setPw]=useState('');const[busy,setBusy]=useState('');const restoreRef=useRef<HTMLInputElement>(null);
 const saveSettings=async(patch:any)=>{try{await api('/settings',{method:'PUT',body:JSON.stringify(patch)});toast(t('saved'),'ok')}catch(e){errToast(e)}};
 const setTheme=(v:string)=>{localStorage.setItem('app_theme',v);document.documentElement.classList.toggle('dark',v==='dark');set({theme:v});saveSettings({theme:v})};
 const setLang=(v:string)=>{set({lang:v});applyLang(v);saveSettings({language:v})};
 return(<div className="max-w-3xl space-y-4"><h1 className="text-2xl sm:text-3xl font-extrabold">{t('settings')}</h1>
 {q.isError&&<div className="card" role="alert"><p className="font-bold">{t('loadError')}</p><button className="btn2 mt-3" onClick={()=>q.refetch()}>{t('retry')}</button></div>}
 <section className="card"><h2 className="font-bold mb-2">{t('account')}</h2><p className="text-sm text-slate-500">{user?.name} · {user?.email}</p>
  <button className="btn2 mt-3" onClick={async()=>{try{await api('/auth/logout',{method:'POST'})}catch{}await draftDb.clear(draftKeyFor(user));await draftDb.clear('create_draft');localStorage.removeItem('app_shared_url');setToken('');qc.clear();set({user:null,org:null});nav('/login')}}>{t('signOut')}</button></section>
 <section className="card"><h2 className="font-bold mb-3">{t('appearance')}</h2><div className="flex gap-2" role="group" aria-label={t('appearance')}>
  {['light','dark'].map(v=><button key={v} aria-pressed={theme===v} className={theme===v?'btn':'btn2'} onClick={()=>setTheme(v)}>{t(v)}</button>)}</div>
  <h3 className="font-bold mt-5 mb-2">{t('language')}</h3><div className="flex gap-2">
  <button aria-pressed={lang==='en'} className={lang==='en'?'btn':'btn2'} onClick={()=>setLang('en')}>{t('english')}</button>
  <button aria-pressed={lang==='ur'} className={lang==='ur'?'btn':'btn2'} onClick={()=>setLang('ur')}>{t('urdu')}</button></div></section>
 <section className="card"><h2 className="font-bold mb-1">{t('cleanPrefTitle')}</h2>
  <p className="text-sm text-slate-500 dark:text-slate-400">{t('cleanPrefHelp')}</p>
  <label className="flex items-center gap-3 mt-3 min-h-[44px] cursor-pointer font-semibold">
   <input type="checkbox" className="h-5 w-5 shrink-0" checked={wm.auto_clean!==false}
    disabled={!online||q.isLoading} onChange={e=>saveWm({auto_clean:e.target.checked})}/>
   {t('autoCleanAll')}</label>
  <label className="label mt-3" htmlFor="clean-prefer">{t('cleanPrefer')}</label>
  <select id="clean-prefer" className="input max-w-sm" value={wm.prefer||'auto'}
   disabled={!online||q.isLoading} onChange={e=>saveWm({prefer:e.target.value})}>
   <option value="auto">{t('preferAuto')}</option>
   <option value="fast">{t('preferFast')}</option>
   <option value="ai">{t('preferAi')}</option>
  </select></section>
 <AiCleanCard/>
 {/* OldLogoCard hidden 2026-12-27: batch clean measured 42s single /
     >900s batch on the dev VM -- not proven seconds/photo, so it is
     not shipped (zero tolerance). Component/code/tests kept; restore
     this line only after a bounded fast proof. See feature matrix. */}
 <section className="card"><h2 className="font-bold mb-1">{t('backup')}</h2><p className="text-sm text-slate-500 mb-3">{t('storage')}: {fmtBytes(dash.data?.usage?.storage_bytes||0,lang)}</p>
  <div className="flex flex-wrap gap-2">
   <button className="btn2" disabled={!online||!!busy} title={!online?t('onlineOnly'):''} aria-busy={busy==='export'} onClick={async()=>{setBusy('export');try{const b=await api('/export');downloadBlob(b instanceof Blob?b:new Blob([JSON.stringify(b)]),'brochures-export.zip')}catch(e){errToast(e)}finally{setBusy('')}}}><Archive size={16}/>{busy==='export'?t('loading'):t('exportData')}</button>
   <button className="btn2" disabled={!online||!!busy} title={!online?t('onlineOnly'):''} onClick={()=>restoreRef.current?.click()}><RotateCcw size={16}/>{busy==='restore'?t('loading'):t('restore')}</button>
   <input ref={restoreRef} type="file" accept=".zip" className="sr-only" aria-label={t('restore')} onChange={async e=>{const f=e.target.files?.[0];e.target.value='';if(!f)return;if(!confirm(t('restoreConfirm')))return;const fd=new FormData();fd.append('file',f);setBusy('restore');try{await api('/restore',{method:'POST',body:fd});qc.invalidateQueries();toast(t('saved'),'ok')}catch(err){errToast(err)}finally{setBusy('')}}}/>
   <button className="btn2" disabled={!online||!!busy} title={!online?t('onlineOnly'):''} aria-busy={busy==='backup'} onClick={async()=>{setBusy('backup');try{await api('/backup',{method:'POST'});toast(t('saved'),'ok');qc.invalidateQueries({queryKey:['backups']})}catch(e){errToast(e)}finally{setBusy('')}}}>{busy==='backup'?t('loading'):t('makeBackup')}</button>
  </div>
  <h3 className="font-bold mt-4 mb-2">{t('backupsList')}</h3>
  {backupsQ.isLoading?<Skeleton h={40}/>:asArray(backupsQ.data).length?
   <ul className="text-sm space-y-1">{asArray(backupsQ.data).map((b:any)=>(<li key={b.id} className="flex justify-between gap-3"><span>{b.created_at?new Date(b.created_at).toLocaleString(lang==='ur'?'ur-PK':'en-GB'):''}</span><span className="text-slate-500">{fmtBytes(b.bytes||0,lang)}</span></li>))}</ul>
   :<p className="text-sm text-slate-500 dark:text-slate-400">{t('noBackupsYet')}</p>}
 </section>
 <section className="card !ring-red-200"><h2 className="font-bold text-red-600 mb-2">{t('deleteAccount')}</h2>
  <label className="label" htmlFor="delpw">{t('password')}</label><input id="delpw" type="password" dir="ltr" autoComplete="current-password" className="input max-w-sm" value={pw} onChange={e=>setPw(e.target.value)}/>
  <button className="btn !bg-red-600 mt-3" disabled={!pw||busy==='delete'} aria-busy={busy==='delete'} onClick={async()=>{if(!confirm(t('confirmDeleteAccount')))return;setBusy('delete');try{await api('/auth/account',{method:'DELETE',body:JSON.stringify({password:pw})});await draftDb.clear(draftKeyFor(user));await draftDb.clear('create_draft');localStorage.removeItem('app_shared_url');setToken('');qc.clear();set({user:null,org:null});nav('/login')}catch(e){errToast(e)}finally{setBusy('')}}}>{busy==='delete'?t('loading'):t('deleteAccount')}</button></section>
 </div>)}
