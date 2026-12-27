import {useEffect,useMemo,useRef,useState} from 'react';import {useTranslation} from 'react-i18next';import {useQuery} from '@tanstack/react-query';import {useSearchParams} from 'react-router-dom';
import {useForm} from 'react-hook-form';import {zodResolver} from '@hookform/resolvers/zod';import {z} from 'zod';
import {DndContext,closestCenter} from '@dnd-kit/core';import {SortableContext,useSortable,rectSortingStrategy,arrayMove} from '@dnd-kit/sortable';import {CSS} from '@dnd-kit/utilities';
import Cropper from 'react-easy-crop';import {motion,useReducedMotion} from 'framer-motion';
import {Upload,PencilLine,Bookmark,ScanText,Check,X,Star,Trash2,RotateCw,Crop,Camera,Download,Share2,MessageCircle,ChevronUp,ChevronDown,GripVertical,Sparkles,RefreshCw,Loader2,AlertTriangle} from 'lucide-react';
import {api,errToast,pollJob,uploadWithProgress} from '../lib/api';import {useStore,draftDb} from '../lib/store';import {asArray,fieldVal,downloadBlob,fmtNum} from '../lib/utils';import {Modal,Skeleton,Empty} from '../components/ui';
import {ContactControls,ProfileHint,defaultContactVisibility,normalizeContactVisibility,normalizeQrTarget} from '../components/contact';
import {TemplatePicker,PropertyStylePreview} from '../components/setup';
import {normalizeTemplates,validatePropertyLink,DEFAULT_TEMPLATE_ID} from '../lib/setup';
import {SlideViewer} from '../components/slides';
import {brochureRenderKey} from '../lib/render-key';
import {AuthImg,useAuthImageUrl} from '../components/authimg';
import {ExtractionResultPanel,BookmarkletPanel,ImportSummary,type AlternativeKind,type ImportFixKind} from '../components/extraction';
import {SmartAddBox,type SmartRoute} from '../components/smartadd';
import {FieldCards} from '../components/fields';
import {AiCleanCard,BrochureCleanToggle,ImageCleanPanel,emptyCleanState,type CleanUiState} from '../components/clean';
import {CheckerSection,CheckerStatusChip,ReplaceOriginalPanel,TeachLogoPanel} from '../components/checker';
import {filterImages,type CheckerFilter} from '../lib/checker';
import {ScreenshotOcrPanel} from '../components/ocr';
import {RoomLabelSelect} from '../components/photos';
import type {ScreenshotSubmission} from '../lib/photos';
import {normalizeExtraction,failureMeta,canGoToStep,mapLegacyStep,CREATE_STEPS,draftKeyFor,initialEditColorsFont,parseImageUploadResult,captureRequest,parseCapture,validateCaptureMessage,peekQueuedCapture,takeQueuedCapture,CAPTURE_QUEUED_EVENT,fieldStateCounts,flaggedCount,cleanDisplayUrl,parseManualPrice,parseManualPositive,parseManualCount,splitManualList,classifySmartFile,jobStageKey,type Capture} from '../lib/repair';

// Four plain steps: Add property → Check details → Choose design → Download.
// Check details holds the field checks, the photos (with logo cleaning) and
// the company-details step; Choose design holds the style picker plus the
// preview & edit controls.
const BLOCKS=['cover','hero','stats','overview','specs','features','description','gallery','map','qr','contact'];
const BLOCK_LABEL:Record<string,string>={cover:'blockCover',hero:'blockHero',stats:'blockStats',overview:'blockOverview',specs:'blockSpecs',features:'blockFeatures',description:'blockDescription',gallery:'blockGallery',map:'blockMap',qr:'blockQr',contact:'blockContact'};
const FONTS=['Inter','Montserrat','Playfair Display','Cormorant Garamond','Poppins','Anton','Space Grotesk','JetBrains Mono','Caveat','Archivo Black','Noto Nastaliq Urdu'];
const DEFAULT_EDIT={title_override:'',description_override:'',footer:'',footer_override:'',tagline_override:'',contact_visibility:defaultContactVisibility(),qr_target:'whatsapp',font:'',bleed:false,colors:{primary:'',secondary:'',accent:''}};
// Manual entry is validated inline (message = i18n key, shown under the
// field) and mirrored on the server: trimmed title of 3+ letters, price
// and areas more than 0 (price also accepts "2.5 crore" / "85 lakh"),
// room counts whole numbers from 0 up.
const optManual=(parse:(v:string)=>number|null,msg:string)=>z.string().optional().refine(v=>!v?.trim()||parse(v)!=null,msg);
const manualPrice=optManual(parseManualPrice,'manualPriceInvalid');
const manualPositive=optManual(parseManualPositive,'manualPositiveNumber');
const manualCount=optManual(parseManualCount,'manualWholeNumber');
const manualSchema=z.object({title:z.string().trim().min(3,'manualTitleTooShort'),category:z.string().optional(),purpose:z.string().optional(),price_amount:manualPrice,price_currency:z.string().optional(),price_period:z.string().optional(),city:z.string().optional(),area_name:z.string().optional(),address:z.string().optional(),area_value:manualPositive,area_unit:z.string().optional(),covered_area:manualPositive,covered_area_unit:z.string().optional(),bedrooms:manualCount,bathrooms:manualCount,floors:manualCount,parking:manualCount,kitchens:manualCount,lounges:manualCount,drawing_rooms:manualCount,servant_rooms:manualCount,description_clean:z.string().optional(),features:z.string().optional(),amenities:z.string().optional(),nearby:z.string().optional()});
const BUSY_LABEL:Record<string,string>={extract:'readingLink',paste:'readingText',html:'readingText',capture:'readingText',manual:'workingNow',img:'uploadingPhotos',ai:'workingNow',brand:'workingNow',apply:'workingNow',preview:'makingPreview',regen:'makingPreview',save:'workingNow',rot:'workingNow',crop:'workingNow',final:'workingNow'};

function SortableImg({img,children}:{img:any;children:React.ReactNode}){const{attributes,listeners,setNodeRef,transform,transition}=useSortable({id:String(img.id)});
 return(<div ref={setNodeRef} style={{transform:CSS.Transform.toString(transform),transition}} className="card !p-3">
 <button {...attributes} {...listeners} aria-label={useTranslation().t('dragReorder')} className="min-h-[44px] min-w-[44px] grid place-items-center text-slate-400 cursor-grab"><GripVertical/></button>{children}</div>)}

export function BusyBanner({label,job,onCancel,uploadPct}:{label:string;job:any;onCancel?:()=>void;uploadPct?:number|null}){const{t}=useTranslation();const uiLang=useStore(s=>s.lang);
 const stage=job?t(jobStageKey(job.message||'',job.progress||0)):'';
 const pct=uploadPct!=null?uploadPct:(job?.progress?Math.min(100,Math.round(job.progress)):null);
 return(<div className="card mt-3" role="status" aria-live="polite" data-testid="job-progress">
  <p className="font-bold flex items-center gap-2"><Loader2 size={18} className="animate-spin" aria-hidden/>{label}{stage?` — ${stage}`:''}{pct!=null?` (${fmtNum(pct,uiLang)}%)`:''}</p>
  <div className="h-2.5 rounded bg-slate-200 dark:bg-slate-700 mt-2" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct??undefined} aria-label={label}>
  {pct!=null?<div className="h-full rounded bg-brand-600 transition-all" style={{width:`${pct}%`}}/>
   :<div className="h-full w-full rounded bg-brand-600/60 animate-pulse"/>}</div>
  {job?.status==='queued'&&job?.queue_position>0
   ?<p className="text-xs text-slate-500 mt-1.5">{t('queuePosition',{n:fmtNum(job.queue_position,uiLang)})}</p>
   :<p className="text-xs text-slate-500 mt-1.5">{uploadPct!=null?t('uploadingPercent',{percent:fmtNum(uploadPct,uiLang)}):t('jobProgress')}</p>}
  {job?.id&&onCancel&&<button className="btn2 mt-2" onClick={onCancel}>{t('cancelJob')}</button>}</div>)}

export function CreatePage(){const{t}=useTranslation();const toast=useStore(s=>s.toast);const online=useStore(s=>s.online);const user=useStore(s=>s.user);const uiLang=useStore(s=>s.lang);const reduce=useReducedMotion();const draftKey=draftKeyFor(user);
 const[sp]=useSearchParams();const[step,setStep]=useState(0);const[tab,setTab]=useState(['upload','manual','bookmarklet','screenshot'].includes(sp.get('mode')||'')?sp.get('mode')!:'');const[url,setUrl]=useState(localStorage.getItem('app_shared_url')||'');
 const[paste,setPaste]=useState('');const[pasteKind,setPasteKind]=useState<'text'|'html'>('text');const[uploadDrag,setUploadDrag]=useState(false);const[busy,setBusy]=useState('');const[job,setJob]=useState<any>(null);const[meta,setMeta]=useState<any>(null);const[failure,setFailure]=useState<any>(null);const[imageErrors,setImageErrors]=useState<string[]>([]);const[uploadName,setUploadName]=useState('');const[editCustom,setEditCustom]=useState({colors:false,font:false});const busyRef=useRef('');const[uploadPct,setUploadPct]=useState<number|null>(null);const genRef=useRef(0);const runGenRef=useRef(0);const previewSeqRef=useRef(0);const renderedKeyRef=useRef('');const previewHashRef=useRef('');const captureIdsRef=useRef<Set<string>>(new Set());const captureStartedRef=useRef(false);const[capturePhotoFailures,setCapturePhotoFailures]=useState<any[]>([]);const[pendingScreenshots,setPendingScreenshots]=useState<File[]>([]);
 const[property,setProperty]=useState<any>(null);const[attested,setAttested]=useState(false);const[mergeMode,setMergeMode]=useState(false);const[mergeReport,setMergeReport]=useState<any>(null);
 const[profileId,setProfileId]=useState<any>('');const[templateId,setTemplateId]=useState(localStorage.getItem('app_template')||'');
 const[layout,setLayout]=useState('a4');const[lang,setLang]=useState('en');const[changes,setChanges]=useState<any[]>([]);const[selChanges,setSelChanges]=useState<string[]>([]);
 const[sourceCredit,setSourceCredit]=useState(true);const[brochure,setBrochure]=useState<any>(null);const[pages,setPages]=useState<any[]>([]);const[photoWarnings,setPhotoWarnings]=useState<any[]|null>(null);
 const[blocks,setBlocks]=useState<string[]>(BLOCKS);const[edit,setEdit]=useState<any>(DEFAULT_EDIT);
 const[autoCleanAll,setAutoCleanAll]=useState(true);const[cleanRightsAck,setCleanRightsAck]=useState(false);const[cleanState,setCleanState]=useState<CleanUiState>(emptyCleanState());
 const[previewVersion,setPreviewVersion]=useState(0);const pendingStyleRef=useRef<any>(null);const autoPreviewRef=useRef('');
 const[checkerFilter,setCheckerFilter]=useState<CheckerFilter>('all');const[enhancePhotos,setEnhancePhotos]=useState(false);const[enhanceNote,setEnhanceNote]=useState('');
 const[cropImg,setCropImg]=useState<any>(null);const[crop,setCrop]=useState({x:0,y:0});const[zoom,setZoom]=useState(1);const[cropArea,setCropArea]=useState<any>(null);
 const fileRef=useRef<HTMLInputElement>(null);const headingRef=useRef<HTMLHeadingElement>(null);const prevStepRef=useRef(step);useEffect(()=>{if(prevStepRef.current===step)return;prevStepRef.current=step;window.scrollTo({top:0});headingRef.current?.focus({preventScroll:true})},[step]);const htmlRef=useRef<HTMLInputElement>(null);const lastSavedRef=useRef('');const[saveState,setSaveState]=useState('');
 useEffect(()=>{const guard=(e:DragEvent)=>{if(e.dataTransfer?.types?.includes('Files'))e.preventDefault()};
  window.addEventListener('dragover',guard);window.addEventListener('drop',guard);
  return()=>{window.removeEventListener('dragover',guard);window.removeEventListener('drop',guard)}},[]);
 const profiles=useQuery({queryKey:['profiles'],queryFn:()=>api('/profiles')});const profileList=asArray(profiles.data);
 const templatesQ=useQuery({queryKey:['templates'],queryFn:()=>api('/templates')});
 // Optional AI text help is hidden unless the server settings say it is
 // enabled (no provider is configured for the user by default).
 const settingsQ=useQuery({queryKey:['settings'],queryFn:()=>api('/settings')});const aiPolishEnabled=settingsQ.data?.ai?.enabled===true;
 const templateList=normalizeTemplates(templatesQ.data);
 useEffect(()=>{if(profileList[0]&&!profileId)setProfileId(profileList[0].id)},[profiles.data]); // eslint-disable-line
 useEffect(()=>{if(!templateList.length)return;if(templateId&&templateList.some(x=>x.id===templateId))return;
  const fromProfile=profileList[0]?.default_template;
  const pick=[fromProfile,localStorage.getItem('app_template'),DEFAULT_TEMPLATE_ID].find(id=>id&&templateList.some(x=>x.id===id))||templateList[0]?.id;
  if(pick&&pick!==templateId)setTemplateId(pick)},[templatesQ.data,profiles.data,templateId]); // eslint-disable-line
 useEffect(()=>{draftDb.load(draftKey).then(async d=>{if(captureStartedRef.current)return;if(d?.property?.id){try{const fresh=await api('/properties/'+d.property.id);d={...d,property:fresh}}catch(e:any){if(e?.status===404){await draftDb.clear(draftKey);return}}}if(d?.property){setProperty(d.property);setAttested(!!d.attested);setMeta(d.meta||normalizeExtraction(d.property,d.method||''));const s=mapLegacyStep(d.step||1);setStep(canGoToStep(s,true,!!d.attested)?s:1);if(d.templateId)setTemplateId(d.templateId);setLayout(d.layout||'a4');setLang(d.lang||uiLang||'en');if(d.profileId)setProfileId(d.profileId);if(d.brochureId)setBrochure({id:d.brochureId});if(d.changes)setChanges(d.changes);if(d.selChanges)setSelChanges(d.selChanges);if(d.sourceCredit!=null)setSourceCredit(d.sourceCredit);if(d.editCustom)setEditCustom(d.editCustom);if(d.autoCleanAll!=null)setAutoCleanAll(d.autoCleanAll);if(d.enhancePhotos!=null)setEnhancePhotos(d.enhancePhotos);if(d.cleanState)setCleanState({...d.cleanState,unavailable:false});if(d.edit)setEdit({...DEFAULT_EDIT,...d.edit,contact_visibility:normalizeContactVisibility(d.edit.contact_visibility),qr_target:normalizeQrTarget(d.edit.qr_target),footer_override:d.edit.footer_override??d.edit.footer??'',tagline_override:d.edit.tagline_override??''});if(d.blocks)setBlocks(d.blocks)}})},[draftKey]); // eslint-disable-line
 useEffect(()=>{if(property)draftDb.save(draftKey,{step,property,templateId,layout,lang,edit,blocks,attested,meta,profileId,brochureId:brochure?.id||null,changes,selChanges,sourceCredit,editCustom,autoCleanAll,cleanState,enhancePhotos})},[draftKey,step,property,templateId,layout,lang,edit,blocks,attested,meta,profileId,brochure?.id,changes,selChanges,sourceCredit,editCustom,autoCleanAll,cleanState,enhancePhotos]);
 const manual=useForm({resolver:zodResolver(manualSchema),defaultValues:{} as any});
 const run=async(label:string,fn:()=>Promise<void>,extract?:{method:string;url?:string})=>{if(busyRef.current)return;busyRef.current=label;runGenRef.current=genRef.current;setBusy(label);try{await fn()}catch(e:any){if(e?.code==='cancelled'){toast(t('cancelledJob'),'info')}else{if(extract)setFailure(failureMeta(e,extract.method,extract.url||url));errToast(e)}}finally{busyRef.current='';setBusy('');setJob(null);setUploadPct(null)}};
 // Background-job responses ({job_id}) and direct responses (older
 // server) both land here; polling shows real progress + Cancel.
 const jobResult=async(d:any)=>{if(!d?.job_id)return d;setJob({id:d.job_id,status:d.status||'queued',queue_position:d.queue_position,progress:0});const j=await pollJob(d.job_id,setJob);return j.result&&Object.keys(j.result).length?j.result:j};
 const freshEdit=()=>{const tplNow=templateList.find(x=>x.id===templateId)||templateList[0];const prof=profileList.find((x:any)=>String(x.id)===String(profileId))||profileList[0];const cf=initialEditColorsFont(tplNow,prof);return{...DEFAULT_EDIT,contact_visibility:defaultContactVisibility(),colors:cf.colors,font:cf.font}};
 const gotProperty=(p:any,method='')=>{if(runGenRef.current!==genRef.current)return;const prop=p?.property||p;const m=normalizeExtraction(p,method);
  // Merging into the open property: keep attestation, design and edits;
  // only the details/photos changed. Show the plain merge report.
  if(mergeMode&&property?.id&&prop?.id===property.id){setProperty(prop);setMeta(m);setFailure(null);setMergeReport(prop.merge_report||p?.merge_report||null);setMergeMode(false);setPages([]);renderedKeyRef.current='';setStep(1);toast(t('mergeDone'),'ok');return}
  setMergeReport(null);setProperty(prop);setMeta(m);setFailure(null);setAttested(false);setBrochure(null);setPages([]);setPhotoWarnings(null);renderedKeyRef.current='';setChanges([]);setSelChanges([]);setBlocks(BLOCKS);setEditCustom({colors:false,font:false});setEdit(freshEdit());setSourceCredit(true);setImageErrors([]);setAutoCleanAll(true);setCleanRightsAck(false);setCleanState(emptyCleanState());setStep(1);toast(t('saved'),'ok')};
 const discardDraft=async()=>{if(busyRef.current)return;if(!confirm(t('discardDraftConfirm')))return;genRef.current++;previewSeqRef.current++;await draftDb.clear(draftKey);await draftDb.clear('create_draft');localStorage.removeItem('app_shared_url');setProperty(null);setMeta(null);setFailure(null);setAttested(false);setBrochure(null);setPages([]);setPhotoWarnings(null);setChanges([]);setSelChanges([]);setBlocks(BLOCKS);setEdit(freshEdit());setEditCustom({colors:false,font:false});setAutoCleanAll(true);setCleanRightsAck(false);setCleanState(emptyCleanState());setCapturePhotoFailures([]);captureStartedRef.current=false;setUrl('');setPaste('');setImageErrors([]);setCheckerFilter('all');setEnhancePhotos(false);setEnhanceNote('');setPendingScreenshots([]);manual.reset();setMergeMode(false);setMergeReport(null);setStep(0);setTab('')};
 const extractUrl=(link?:string)=>run('extract',async()=>{const check=validatePropertyLink(link||url);
   if(!check.ok)throw new Error(t(check.error==='notHttp'?'linkNotHttp':check.error==='empty'?'linkEmpty':'linkInvalid'));
   setUrl(check.url);localStorage.removeItem('app_shared_url');
   const d=await api('/extract/url',{method:'POST',body:JSON.stringify({url:check.url,merge_into_property_id:mergeMode?property?.id:undefined})});
   if(d.property)return gotProperty(d,'url');const j=await pollJob(d.job_id,setJob);const p=await api('/properties/'+j.property_id);gotProperty({property:{...p,merge_report:j.result?.merge_report||j.merge_report||p.merge_report},extraction:j.extraction||p.extraction},'url')},{method:'url',url:link||url});
 const doPaste=(content?:string,kind?:'text'|'html')=>run('paste',async()=>gotProperty(await jobResult(await api('/extract/paste',{method:'POST',body:JSON.stringify({content:content??paste,kind:kind??pasteKind,source_url:url||undefined,merge_into_property_id:mergeMode?property?.id:undefined,background:true})})),'paste'),{method:'paste',url});
 // Several screenshots of one listing: each was read on-device; the server
 // parses each and merges the fields (first non-empty / longest
 // description), then Check details shows the merged result to verify.
 const doScreenshots=(texts:string[])=>run('paste',async()=>gotProperty(await jobResult(await api('/extract/screenshots',{method:'POST',body:JSON.stringify({ocr_texts:texts,source_url:url||undefined,merge_into_property_id:mergeMode?property?.id:undefined,background:true})})),'screenshot_ocr'),{method:'screenshot_ocr',url});
 // Screenshots with their image files: words + the photos inside them.
 // Reviewed crops are sent as bboxes (backend re-crops from the file);
 // screenshots whose on-device detection failed are auto-detected
 // server-side via auto_photo_indexes.
 const doScreenshotsUpload=(items:ScreenshotSubmission[])=>run('paste',async()=>{
   const fd=new FormData();
   items.forEach(it=>fd.append('files',it.file));
   fd.append('ocr_texts',JSON.stringify(items.map(it=>it.text)));
   fd.append('ocr_boxes',JSON.stringify(items.map(it=>it.boxes||[])));
   const accepted:any[]=[];const autoIdx:number[]=[];
   items.forEach((it,idx)=>{if(it.acceptedCrops===null)autoIdx.push(idx);
     else it.acceptedCrops.forEach(c=>accepted.push({screenshot_index:idx,bbox:c.bbox,confidence:c.confidence}))});
   fd.append('accepted_crops',JSON.stringify(accepted));
   fd.append('auto_photo_indexes',JSON.stringify(autoIdx));
   if(url)fd.append('source_url',url);
   if(mergeMode&&property?.id)fd.append('merge_into_property_id',property.id);
   gotProperty(await api('/extract/screenshots-upload',{method:'POST',body:fd}),'screenshot_ocr')},{method:'screenshot_ocr',url});
 const uploadHtml=(f:File)=>{setUploadName(`${f.name} (${Math.round(f.size/1024)} KB)`);return run('html',async()=>{
   if(/\.json$/i.test(f.name)){let capture:Capture;
     try{capture=parseCapture(await f.text())}
     catch(e:any){throw new Error(t(e?.message==='captureEmpty'?'captureEmpty':'captureInvalidJson'))}
     return importCaptureInner(capture)}
   const fd=new FormData();fd.append('file',f);if(url)fd.append('source_url',url);if(mergeMode&&property?.id)fd.append('merge_into_property_id',property.id);fd.append('background','true');setUploadPct(0);const d=await uploadWithProgress('/extract/upload-html',fd,setUploadPct);setUploadPct(null);gotProperty(await jobResult(d),'upload')},{method:'upload',url})};
 // One saved page at a time: extra dropped/chosen files are named in a
 // toast instead of being silently ignored.
 const uploadHtmlFiles=(files:File[])=>{if(!files.length)return;
   const images=files.filter(f=>classifySmartFile(f)==='image');
   const rest=files.filter(f=>classifySmartFile(f)!=='image');
   if(images.length&&!rest.length){setPendingScreenshots(images);setTab('screenshot');toast(t('smartImageRouted'),'info');return}
   if(rest.length>1)toast(t('uploadOneFileOnly'),'info');
   uploadHtml(rest[0])};
 const importCaptureInner=async(c:Capture)=>{captureStartedRef.current=true;setCapturePhotoFailures(c.photo_failures||[]);try{gotProperty(await jobResult(await api('/extract/capture',{method:'POST',body:JSON.stringify({...captureRequest(c),merge_into_property_id:mergeMode?property?.id:undefined,background:true})})),'capture')}
  catch(e:any){if(e?.status!==404&&e?.status!==405)throw e;
   gotProperty(await api('/extract/paste',{method:'POST',body:JSON.stringify({content:c.html||c.text||c.title,kind:c.html?'html':'text',source_url:c.source_url||undefined,merge_into_property_id:mergeMode?property?.id:undefined})}),'capture')}};
 const importCapture=(c:Capture)=>run('capture',async()=>importCaptureInner(c),{method:'capture',url:c.source_url});
 // One smart Add-property box: route whatever was pasted/dropped to the
 // existing method that handles it. Blocked links get a Searching
 // attempt inside the box first, then the blocked message + one-click
 // route; they only reach here if the server allows the read.
 const smartRoute=(route:SmartRoute)=>{
   if(route.kind==='link'&&route.job?.property_id){
     // Searching attempt already read it: reuse, never extract twice.
     setUrl(route.url);
     run('extract',async()=>{const p=await api('/properties/'+route.job.property_id);
       gotProperty({property:{...p,merge_report:route.job.result?.merge_report||p.merge_report},extraction:route.job.extraction||p.extraction},'url')},{method:'url',url:route.url})}
   else if(route.kind==='link'){setUrl(route.url);extractUrl(route.url)}
   else if(route.kind==='capture-json'){try{importCapture(parseCapture(route.content))}catch{errToast(new Error(t('captureInvalidJson')))}}
   else{setPaste(route.content);setPasteKind(route.kind);
     doPaste(route.content,route.kind)}};
 const smartFiles=(files:File[])=>{
   const images=files.filter(f=>classifySmartFile(f)==='image');
   const pages=files.filter(f=>classifySmartFile(f)!=='image');
   if(pages.length){setTab('upload');uploadHtmlFiles(pages);return}
   if(images.length){setPendingScreenshots(images);setTab('screenshot');toast(t('smartImageRouted'),'info')}};
 const fixImportProblem=(kind:ImportFixKind)=>{
   const target=kind==='missing'?document.querySelector('[data-section="missing"]')
     :kind==='photos'?document.getElementById('photos-section')
     :document.querySelector('[data-section="attention"]')||document.querySelector('[data-section="auto"]');
   if(target instanceof HTMLDetailsElement)target.open=true;
   target?.scrollIntoView({behavior:'smooth',block:'start'});
   if(kind==='photos')document.getElementById('add-photos-btn')?.focus({preventScroll:true});
   if(kind==='missing')(target?.querySelector('input,textarea') as HTMLElement|null)?.focus({preventScroll:true})};
 // One-click capture: the App root receiver acks + queues the capture
 // before splash/sign-in can lose it; this page imports the queued
 // capture exactly once (on mount, when a new one is queued while this
 // page is open, or when current work finishes). The direct listener is
 // kept as a second path if a capture arrives while Create is open.
 const consumeQueuedCapture=()=>{const queued=peekQueuedCapture();if(!queued)return;
   if(queued.id&&captureIdsRef.current.has(queued.id)){takeQueuedCapture();return}
   if(busyRef.current)return; // stays queued; retried when busy clears
   const entry=takeQueuedCapture();if(!entry)return;
   try{const capture=parseCapture(entry.payload);
    if(entry.id)captureIdsRef.current.add(entry.id);
    setTab('bookmarklet');importCapture(capture)}
   catch{errToast(new Error(t('captureInvalidJson')))}};
 useEffect(()=>{consumeQueuedCapture();
   const onQueued=()=>consumeQueuedCapture();
   window.addEventListener(CAPTURE_QUEUED_EVENT,onQueued);
   return()=>window.removeEventListener(CAPTURE_QUEUED_EVENT,onQueued)},[]); // eslint-disable-line
 useEffect(()=>{if(!busy)consumeQueuedCapture()},[busy]); // eslint-disable-line
 useEffect(()=>{const onMsg=(e:MessageEvent)=>{
   const msg=validateCaptureMessage(e);
   if(!msg)return;
   const ack=()=>{try{(e.source as Window|null)?.postMessage({type:'brochure-capture-ack',id:msg.id},e.origin)}catch{}};
   // The App root already acked + queued this one: import from the queue
   // (once) instead of importing the same capture twice.
   const queued=peekQueuedCapture();
   if(msg.id&&queued&&queued.id===msg.id){ack();consumeQueuedCapture();return}
   // Re-posts of an already-imported capture: ack again, import once.
   if(msg.id&&captureIdsRef.current.has(msg.id)){ack();return}
   // Busy with something else: do not ack — the bookmarklet keeps
   // re-posting and finally falls back to the capture file, so the
   // capture is never silently lost behind a false success.
   if(busyRef.current)return;
   try{const capture=parseCapture(msg.payload);
    if(msg.id)captureIdsRef.current.add(msg.id);
    ack();importCapture(capture)}
   catch{errToast(new Error(t('captureInvalidJson')))}};
  window.addEventListener('message',onMsg);return()=>window.removeEventListener('message',onMsg)},[]); // eslint-disable-line
 const doManual=(v:any)=>run('manual',async()=>{const fields:any={};
   const numeric:Record<string,(x:string)=>number|null>={price_amount:parseManualPrice,area_value:parseManualPositive,covered_area:parseManualPositive,bedrooms:parseManualCount,bathrooms:parseManualCount,kitchens:parseManualCount,lounges:parseManualCount,drawing_rooms:parseManualCount,servant_rooms:parseManualCount,floors:parseManualCount,parking:parseManualCount};
   Object.entries(v).forEach(([k,val]:any)=>{if(k==='features'||k==='amenities'||k==='nearby')return;
     const text=typeof val==='string'?val.trim():val;if(text===''||text==null)return;
     fields[k]=numeric[k]?numeric[k](String(text)):text});
   gotProperty(await api('/extract/manual',{method:'POST',body:JSON.stringify({fields,features:splitManualList(v.features),amenities:splitManualList(v.amenities),nearby:splitManualList(v.nearby),merge_into_property_id:mergeMode?property?.id:undefined})}),'manual')},{method:'manual'});
 const patchField=async(name:string,patch:any)=>{const prev=property;const prevMeta=meta;
   // One-tap conflict pick (verified patch): the other value is dismissed
   // from the property + summary state at once, not just the card.
   const dropConflict=(list:any[])=>patch.verified_by_user?(list||[]).filter((c:any)=>!(c&&typeof c==='object'&&String(c.field)===name)):(list||[]);
   const next={...property,conflicts:dropConflict(property.conflicts),fields:{...property.fields,[name]:{...(property.fields[name]||{source:'manual',confidence:1}),...patch}}};setProperty(next);
   try{await api('/properties/'+property.id,{method:'PATCH',body:JSON.stringify({fields:{[name]:patch}})});
    setMeta((m:any)=>m?normalizeExtraction({property:next,extraction:{...m,conflicts:dropConflict(m.conflicts),missing:undefined,fields_count:undefined,photos_count:undefined}},m.method):m)}
   catch(e){setProperty(prev);setMeta(prevMeta);errToast(e)}};
 const attest=async(v:boolean)=>{setAttested(v);if(v&&property?.id)try{await api(`/properties/${property.id}/attest`,{method:'POST',body:JSON.stringify({authorized:true})})}catch(e){setAttested(false);errToast(e)}};
 const images=property?.images||[];
 const setImages=(imgs:any[])=>setProperty((p:any)=>({...p,images:imgs}));
 const refreshProperty=async()=>{try{setProperty(await api('/properties/'+property.id))}catch{}};
 const uploadImages=(files:File[])=>run('img',async()=>{const fd=new FormData();files.forEach(f=>fd.append('files',f));
   setUploadPct(0);const d=await uploadWithProgress(`/properties/${property.id}/images`,fd,setUploadPct);setUploadPct(null);
   const{images:added,errors}=parseImageUploadResult(d);setImageErrors(errors);
   if(added.length&&added[0]?.id){const byId=new Map(images.map((x:any)=>[x.id,x]));
     added.forEach((a:any)=>byId.set(a.id,a));
     setImages([...byId.values()].sort((a:any,b:any)=>(a.sort_order??0)-(b.sort_order??0)))}
   else await refreshProperty();
   if(errors.length)toast(t('imageUploadErrors'),'err',errors.join(' · '));else toast(t('saved'),'ok')});
 const patchImage=async(img:any,patch:any)=>{const prev=images;setImages(images.map((x:any)=>x.id===img.id?{...x,...patch}:patch.is_main?{...x,is_main:false}:x));
   try{await api('/images/'+img.id,{method:'PATCH',body:JSON.stringify(patch)});
     // Label/caption/included can re-order + re-choose the cover server-side.
     if(patch.room_label||patch.caption!==undefined||patch.included!==undefined)await refreshProperty()}
   catch(e){setImages(prev);errToast(e)}};
 const applyAutoCleanAll=async(v:boolean)=>{if(v&&!cleanRightsAck){toast(t('cleanRightsAckFirst',{defaultValue:'First tick the confirmation that these are your own photos or you have permission to edit them.'}),'err');return}setAutoCleanAll(v);let failed=0;
   for(const img of images){try{await api('/images/'+img.id,{method:'PATCH',body:JSON.stringify({auto_clean:v})});
     if(v&&['none','failed'].includes(img.clean_status||'none'))await api(`/images/${img.id}/clean`,{method:'POST',body:JSON.stringify({confirm_rights:true})})}catch{failed++}}
   if(failed){setAutoCleanAll(!v);toast(t('couldNotLoad'),'err')}await refreshProperty()};
 const applyEnhance=async(v:boolean)=>{setEnhancePhotos(v);setEnhanceNote('');
   let confirmed=false;const next=[...images];
   for(let i=0;i<next.length;i++){try{const d=await api('/images/'+next[i].id,{method:'PATCH',body:JSON.stringify({enhanced:v})});
     const merged=d?.image||d;if(merged&&'enhanced' in merged){confirmed=true;next[i]={...next[i],...merged}}}catch{}}
   if(confirmed){setImages(next);setEnhanceNote(v?t('enhanceSavedNote'):'')}else{setEnhancePhotos(!v);toast(t('couldNotLoad'),'err')}};
 const arrangePhotos=()=>run('save',async()=>{
   const d=await api(`/properties/${property.id}/photos/arrange`,{method:'POST',body:JSON.stringify({force_order:true})});
   if(Array.isArray(d?.images))setImages(d.images);
   setProperty((p:any)=>({...p,manual_photo_order:false}));
   toast(t('photosArranged'),'ok',
     d?.duplicates_removed?t('photosDuplicatesRemoved',{count:fmtNum(d.duplicates_removed,uiLang)}):undefined)});
 const openCrop=(img:any)=>{setCrop({x:0,y:0});setZoom(1);setCropArea(null);setCropImg(img)};
 const reorderImages=async(next:any[])=>{const prev=images;setImages(next);
   try{await api('/images/reorder',{method:'POST',body:JSON.stringify({property_id:property.id,ordered_ids:next.map((x:any)=>x.id)})})}catch(err){setImages(prev);errToast(err)}};
 const onDragEnd=async(e:any)=>{if(busyRef.current)return;const{active,over}=e;if(!over||active.id===over.id)return;
   const oldI=images.findIndex((x:any)=>String(x.id)===active.id),newI=images.findIndex((x:any)=>String(x.id)===over.id);
   if(oldI<0||newI<0)return;
   await reorderImages(arrayMove(images,oldI,newI).map((x:any,i:number)=>({...x,sort_order:i})))};
 const movePhoto=(img:any,dir:-1|1)=>{const i=images.findIndex((x:any)=>x.id===img.id);const j=i+dir;
   if(i<0||j<0||j>=images.length)return;
   reorderImages(arrayMove(images,i,j).map((x:any,k:number)=>({...x,sort_order:k})))};
 const propose=()=>run('brand',async()=>{const d=await api('/branding/propose',{method:'POST',body:JSON.stringify({property_id:property.id,profile_id:profileId})});
   setChanges(d.changes||[]);setSelChanges((d.changes||[]).map((c:any)=>String(c.id)));(d.warnings||[]).forEach((w:string)=>toast(w,'info'))});
 const applyBranding=()=>run('apply',async()=>{const d=await api('/branding/apply',{method:'POST',body:JSON.stringify({property_id:property.id,profile_id:profileId,change_ids:selChanges,attestation:attested,add_source_credit:sourceCredit})});
   if(d.property)setProperty(d.property);(d.summary||[]).forEach((s:string)=>toast(s,'ok'))});
 const settings=(e:any=edit)=>({blocks,block_order:blocks,title_override:e.title_override,description_override:e.description_override,footer:e.footer_override,footer_override:e.footer_override,tagline_override:e.tagline_override,contact_visibility:normalizeContactVisibility(e.contact_visibility),qr_target:normalizeQrTarget(e.qr_target),...(e.colors?.primary?{colors:e.colors}:{}),...(e.font?{font:e.font}:{}),bleed:e.bleed,auto_clean:autoCleanAll,clean_choices:cleanState.choices,enhance_photos:enhancePhotos});
 const ensureBrochure=async(tplId:string=templateId,editOverride?:any)=>{if(!attested)throw new Error(t('attestFirst'));const body={property_id:property.id,profile_id:profileId||undefined,template_id:tplId,layout,language:lang,settings:settings(editOverride)};
   const patchBody={template_id:tplId,profile_id:profileId||'',layout,language:lang,settings:settings(editOverride)};
   const b=brochure?.id?await api('/brochures/'+brochure.id,{method:'PATCH',body:JSON.stringify(patchBody)}):await api('/brochures',{method:'POST',body:JSON.stringify(body)});
   setBrochure(b);lastSavedRef.current=JSON.stringify(settings(editOverride));return b};
 useEffect(()=>{if(!brochure?.id||busy)return;const cur=JSON.stringify(settings());if(cur===lastSavedRef.current)return;
  const id=brochure.id;const timer=setTimeout(async()=>{if(busyRef.current)return;setSaveState('saving');
   try{const b=await api('/brochures/'+id,{method:'PATCH',body:JSON.stringify({settings:JSON.parse(cur)})});
    lastSavedRef.current=cur;if(b?.id)setBrochure(b);setSaveState('saved')}
   catch(e){setSaveState('');errToast(e)}},800);
  return ()=>clearTimeout(timer)},[edit,blocks,brochure?.id,busy,autoCleanAll,cleanState.choices,enhancePhotos]); // eslint-disable-line
 // Full-payload stale key (every field/photo/setting, not just JSON
 // length + photo ids): any change after the preview marks it stale.
 const currentRenderKey=(tplId:string=templateId,editOverride?:any)=>brochureRenderKey({settings:settings(editOverride),templateId:tplId,layout,lang,profileId,profile:profileList.find((x:any)=>String(x.id)===String(profileId))||null,property});
 const previewJob=async(brochureId:string)=>jobResult(await api(`/brochures/${brochureId}/preview`,{method:'POST',body:JSON.stringify({background:true})}));
 const renderPreview=(tplId:string=templateId,editOverride?:any)=>run('preview',async()=>{const seq=++previewSeqRef.current;const gen=genRef.current;const b=await ensureBrochure(tplId,editOverride);const d=await previewJob(b.id);
   // A newer preview (or a discard) superseded this one: never let a
   // stale render land on screen or race a download.
   if(seq!==previewSeqRef.current||gen!==genRef.current)return;
   setPages(d.pages||[]);setPhotoWarnings(d.photo_warnings||[]);setPreviewVersion(v=>v+1);previewHashRef.current=d.render_hash||'';renderedKeyRef.current=currentRenderKey(tplId,editOverride)});
 // Tapping a style in the gallery applies it in the browser at once:
 // old slides are cleared (no stale design can stay on screen), the new
 // style's own colours/font are used unless the user customised them,
 // and a fresh server preview is rendered immediately. Photos, fields
 // and every other setting are kept. If something else is busy, the
 // render is queued and runs as soon as it finishes.
 const chooseStyle=(id:string)=>{if(id===templateId&&pages.length)return;
  const tplNext=templateList.find(x=>x.id===id);const prof=profileList.find((x:any)=>String(x.id)===String(profileId))||profileList[0];
  const cf=initialEditColorsFont(tplNext,prof);
  const nextEdit={...edit,colors:editCustom.colors?edit.colors:cf.colors,font:editCustom.font?edit.font:cf.font};
  setTemplateId(id);localStorage.setItem('app_template',id);setEdit(nextEdit);
  setPages([]);renderedKeyRef.current='';autoPreviewRef.current='';
  if(property&&attested&&online){if(busyRef.current)pendingStyleRef.current={id,nextEdit};else renderPreview(id,nextEdit)}};
 useEffect(()=>{if(busy||!pendingStyleRef.current)return;const p=pendingStyleRef.current;pendingStyleRef.current=null;
  if(property&&attested&&online)renderPreview(p.id,p.nextEdit)},[busy]); // eslint-disable-line
 // Entering Choose design with a ready property renders the slides once
 // automatically, so the chosen style is visible without another tap.
 useEffect(()=>{if(step!==2||!property||!attested||!online||busy||pages.length||!templateId)return;
  const key=templateId+':'+(brochure?.id||property.id);if(autoPreviewRef.current===key)return;
  autoPreviewRef.current=key;renderPreview()},[step,property,attested,online,busy,pages.length,templateId]); // eslint-disable-line
 const regenerateProfile=()=>run('regen',async()=>{const b=await ensureBrochure();
  try{const d=await api(`/brochures/${b.id}/regenerate-profile`,{method:'POST'});
   const nb=d?.brochure||(d?.id?d:null);if(nb)setBrochure(nb);const s=nb?.settings||d?.settings;
   if(s)setEdit((e:any)=>({...e,contact_visibility:normalizeContactVisibility(s.contact_visibility??e.contact_visibility),qr_target:normalizeQrTarget(s.qr_target??e.qr_target),footer_override:s.footer_override??e.footer_override,tagline_override:s.tagline_override??e.tagline_override}));
   profiles.refetch();const p=await previewJob(b.id);setPages(p.pages||[]);setPhotoWarnings(p.photo_warnings||[]);setPreviewVersion(v=>v+1);previewHashRef.current=p.render_hash||'';renderedKeyRef.current=currentRenderKey();toast(t('regenerateProfile'),'ok')}
  catch(e:any){if(e?.status===404||e?.status===405)toast(t('regenerateProfile'),'err',t('regenerateUnavailable'));else errToast(e)}});
 // Render first, then download: a fresh brochure has no rendered file yet,
 // so downloading straight away 404s. Download and Share share this path.
 const renderAndFetch=async(format:string)=>{const b=await ensureBrochure();
   // Download always renders/reuses the LATEST brochure; if anything
   // changed since the preview on screen, say so instead of silently
   // handing over a file that differs from what was previewed.
   let warned=false;
   if(pages.length&&renderedKeyRef.current&&renderedKeyRef.current!==currentRenderKey()){toast(t('downloadChangedSincePreview'),'info');warned=true}
   try{const j=await api(`/brochures/${b.id}/render`,{method:'POST',body:JSON.stringify({format})});
     if(j.changed_since_preview&&!warned)toast(t('downloadChangedSincePreview'),'info');
     if(j.job_id){const done=await pollJob(j.job_id,setJob);if(done?.result?.changed_since_preview&&!warned&&!j.changed_since_preview)toast(t('downloadChangedSincePreview'),'info')}
   }catch(e:any){if(e.status!==404&&e.status!==405)throw e}
   const blob=await api(`/brochures/${b.id}/download?format=${format}`);
   return blob instanceof Blob?blob:new Blob([JSON.stringify(blob)])};
 const download=async(format:string)=>run('dl',async()=>{const blob=await renderAndFetch(format);
   downloadBlob(blob,`brochure.${format==='jpg'?'jpg':format}`);toast(t('download'),'ok')});
 const share=async()=>run('dl',async()=>{const title=fieldVal(property,'title')||t('shareBrochureText');
   const blob=await renderAndFetch('pdf');
   const file=new File([blob],'brochure.pdf',{type:'application/pdf'});
   if(navigator.canShare&&navigator.canShare({files:[file]})){
     try{await navigator.share({title,files:[file]})}catch(e:any){if(e?.name!=='AbortError')throw e}
     return}
   downloadBlob(file,'brochure.pdf');toast(t('download'),'ok')});
 const selectedProfile=profileList.find((p:any)=>String(p.id)===String(profileId));
 const tpl=templateList.find(x=>x.id===templateId)||templateList[0];
 const cropSrc=useAuthImageUrl(cropImg?.url||cropImg?.thumb_url);
 const previewStale=pages.length>0&&renderedKeyRef.current!==''&&renderedKeyRef.current!==currentRenderKey();
 const counts=useMemo(()=>fieldStateCounts(property),[property]);
 const flagged=flaggedCount(images);
 // Print-time warnings: freshest preview response wins; before any
 // preview, the property payload's warnings show. Shown in the slide
 // viewer on Choose design and Download, before download/print.
 const slideWarnings=photoWarnings??property?.photo_warnings??[];
 const photoWarningBanner=slideWarnings.length?(<div role="alert" data-testid="brochure-photo-warnings" className="rounded-xl bg-amber-50 dark:bg-amber-900/30 ring-1 ring-amber-300 dark:ring-amber-700 p-3 mb-3 text-start">{slideWarnings.map((w:any,i:number)=>(<p key={i} className="text-sm font-semibold text-amber-800 dark:text-amber-200">{w.message}</p>))}</div>):null;
 const mainImg=images.find((x:any)=>x.is_main&&x.included!==false)||images.find((x:any)=>x.included!==false);
 useEffect(()=>{if(editCustom.colors&&editCustom.font)return;if(!tpl&&!selectedProfile)return;
  const cf=initialEditColorsFont(tpl,selectedProfile);
  setEdit((e:any)=>({...e,colors:editCustom.colors?e.colors:cf.colors,font:editCustom.font?e.font:cf.font}))},[templateId,profileId,templatesQ.data,profiles.data]); // eslint-disable-line
 useEffect(()=>{if(selectedProfile?.language)setLang(selectedProfile.language);else if(uiLang)setLang(uiLang)},[profileId]); // eslint-disable-line
 const goStep=(i:number)=>{if(canGoToStep(i,!!property,attested))setStep(i);else if(i>1)toast(t('attestFirst'),'err')};
 const onAlternative=(k:AlternativeKind)=>{if(property)setMergeMode(true);setStep(0);
   if(k==='paste'){setTab('');
     // Listing text goes in the smart box above (no duplicate paste
     // box): focus it with any blocked link selected, ready to paste over.
     requestAnimationFrame(()=>{const box=document.getElementById('smart-add-box') as HTMLTextAreaElement|null;
       box?.focus();box?.select()});return}
   setTab(k)};
 const canNext=step===0?!!property:step===1?attested:true;
 const busyLabel=busy==='dl'?t('makingFile',{format:'PDF'}):t(BUSY_LABEL[busy]||'workingNow');
 return(<div className="max-w-5xl mx-auto"><div className="flex flex-wrap items-center justify-between gap-3 mb-4"><h1 ref={headingRef} tabIndex={-1} className="text-2xl sm:text-3xl font-extrabold">{t('create')}</h1>{property&&<button className="btn2" disabled={!!busy} onClick={discardDraft}>{t('discardDraft')}</button>}</div>
 <p className="text-sm font-bold text-brand-700 dark:text-brand-100 mb-2" aria-live="polite">{t('stepOfTotal',{current:fmtNum(step+1,uiLang),total:fmtNum(CREATE_STEPS.length,uiLang)})} — {t(CREATE_STEPS[step])}</p>
 <ol className="grid grid-cols-4 gap-1.5" aria-label={t('stepsLabel')}>{CREATE_STEPS.map((s,i)=>(<li key={s}><button aria-current={step===i?'step':undefined} disabled={!!busy||!canGoToStep(i,!!property,attested)} title={i>1&&property&&!attested?t('attestFirst'):''} onClick={()=>goStep(i)} className={`w-full rounded-xl px-2 py-2 text-[13px] sm:text-sm font-bold min-h-[44px] leading-snug ${step===i?'bg-brand-600 text-white':i<step?'bg-emerald-100 text-emerald-800 dark:bg-emerald-900 dark:text-emerald-100':'bg-white dark:bg-slate-800 ring-1 ring-slate-200 dark:ring-slate-700'}`}>{fmtNum(i+1,uiLang)}. {t(s)}</button></li>))}</ol>
 {busy&&<BusyBanner label={busyLabel} job={job} uploadPct={uploadPct} onCancel={job?.id?async()=>{try{await api('/jobs/'+job.id+'/cancel',{method:'POST',body:'{}'});toast(t('cancelJob'),'info')}catch(e){errToast(e)}}:undefined}/>}
 <motion.section key={step} initial={reduce?false:{opacity:0,y:8}} animate={{opacity:1,y:0}} transition={{duration:reduce?0:.25}} className="mt-4">
 {step===0&&<div className="space-y-4">{mergeMode&&property&&<div className="card" role="status" data-testid="merge-active"><p className="font-bold">{t('addMoreDetails')}</p><p className="text-sm text-slate-500 dark:text-slate-400 mt-1">{t('addMoreActive')}</p><button className="btn2 mt-2" disabled={!!busy} onClick={()=>setMergeMode(false)}>{t('addMoreCancel')}</button></div>}
  {failure&&<ExtractionResultPanel meta={failure} onAlternative={onAlternative}/>}
  <SmartAddBox busy={!!busy} initialValue={url} onRoute={smartRoute} onFiles={smartFiles}
   mergeIntoPropertyId={mergeMode?property?.id:undefined}
   onAlternative={onAlternative} onBlockedLink={link=>setUrl(link)}/>
  {!online&&<p className="text-sm text-amber-700 dark:text-amber-300" role="status">{t('onlineOnly')} — {t('altManual')}</p>}
  <div className="card"><h2 className="font-extrabold text-lg mb-3">{t('otherWaysTitle')}</h2><div className="flex flex-wrap gap-2 mb-4" role="group" aria-label={t('otherWaysTitle')}>
   {[['screenshot',ScanText,t('screenshotTab')],['upload',Upload,t('uploadHtml')],['manual',PencilLine,t('manual')],['bookmarklet',Bookmark,t('bookmarklet')]].map(([k,Icon,label]:any)=>(
   <button key={k} aria-pressed={tab===k} disabled={!!busy} className={tab===k?'btn':'btn2'} onClick={()=>setTab(k)}><Icon size={16}/>{label}</button>))}</div>
  {tab==='screenshot'&&<ScreenshotOcrPanel busy={busy==='paste'} onUseTexts={doScreenshots} onUseScreenshots={doScreenshotsUpload} initialFiles={pendingScreenshots} onInitialFilesConsumed={()=>setPendingScreenshots([])}/>}
  {tab==='upload'&&<div data-testid="upload-dropzone" className={`rounded-2xl border-2 border-dashed p-4 transition-colors ${uploadDrag?'border-brand-600 bg-brand-50 dark:bg-slate-800':'border-slate-300 dark:border-slate-600'}`}
   onDragEnter={e=>{e.preventDefault();setUploadDrag(true)}}
   onDragOver={e=>{e.preventDefault();setUploadDrag(true)}}
   onDragLeave={e=>{if(!e.currentTarget.contains(e.relatedTarget as Node))setUploadDrag(false)}}
   onDrop={e=>{e.preventDefault();setUploadDrag(false);if(!busyRef.current)uploadHtmlFiles([...(e.dataTransfer.files||[])])}}>
   <h2 className="font-extrabold text-lg mb-1">{t('altUpload')}</h2><p className="text-sm text-slate-500 mb-1">{t('uploadGuide')}</p>
   <p className={`text-sm font-semibold mb-3 ${uploadDrag?'text-brand-700 dark:text-brand-100':'text-slate-500'}`} role="status">{t('uploadDropHere')}</p>
   <input type="url" inputMode="url" aria-label={t('sourceUrlOptional')} dir="ltr" className="input mb-3" placeholder={t('sourceUrlOptional')} value={url} onChange={e=>setUrl(e.target.value)}/>
   <button className="btn" disabled={!!busy} onClick={()=>htmlRef.current?.click()}><Upload size={16}/>{busy==='html'?t('readingText'):t('uploadHtml')}</button>
   {uploadName&&<p className="text-sm mt-2" role="status">{t('uploadChosen')}: {uploadName}</p>}
   <input ref={htmlRef} type="file" multiple accept=".html,.htm,.mhtml,.mht,.json,image/*" className="sr-only" aria-label={t('uploadHtml')} onChange={e=>{const fs=[...(e.target.files||[])];e.target.value='';uploadHtmlFiles(fs)}}/></div>}
  {tab==='manual'&&<form onSubmit={manual.handleSubmit(doManual)} className="grid sm:grid-cols-2 gap-3">
   {[['title',t('title')+' *','text'],['city',t('city'),'text'],['area_name',t('areaName'),'text'],['address',t('address'),'text'],['price_amount',t('priceAmount'),'text'],['area_value',t('areaValue'),'decimal'],['covered_area',t('coveredArea'),'decimal'],['bedrooms',t('bedrooms'),'numeric'],['bathrooms',t('bathrooms'),'numeric'],['kitchens',t('kitchens'),'numeric'],['lounges',t('lounges'),'numeric'],['drawing_rooms',t('drawingRooms'),'numeric'],['servant_rooms',t('servantRooms'),'numeric'],['floors',t('floors'),'numeric'],['parking',t('parking'),'numeric']].map(([k,l,mode])=>(
   <div key={k}><label className="label" htmlFor={'m-'+k}>{l}</label><input id={'m-'+k} className="input" inputMode={mode as any} aria-invalid={!!(manual.formState.errors as any)[k]} aria-describedby={(manual.formState.errors as any)[k]?'m-'+k+'-err':undefined} {...manual.register(k as any)}/>{(manual.formState.errors as any)[k]&&<p id={'m-'+k+'-err'} className="text-red-600 text-sm mt-1" role="alert">{t((manual.formState.errors as any)[k].message||'titleRequired')}</p>}</div>))}
   {[['category',t('category'),[['house',t('house')],['apartment',t('apartment')],['plot',t('plot')],['commercial',t('commercial')],['farmhouse',t('farmhouse')]]],['purpose',t('purpose'),[['sale',t('forSale')],['rent',t('forRent')]]],['price_currency',t('currency'),[['PKR','PKR'],['USD','USD'],['AED','AED'],['GBP','GBP']]],['price_period',t('pricePeriod'),[['month',t('pricePerMonth')],['year',t('pricePerYear')]]],['area_unit',t('areaUnit'),[['marla','Marla'],['kanal','Kanal'],['sqft','Sq ft'],['sqyd','Sq yd'],['sqm','Sq m'],['acre','Acre']]],['covered_area_unit',t('coveredAreaUnit'),[['marla','Marla'],['kanal','Kanal'],['sqft','Sq ft'],['sqyd','Sq yd'],['sqm','Sq m'],['acre','Acre']]]].map(([k,l,opts]:any)=>(
   <div key={k}><label className="label" htmlFor={'m-'+k}>{l}</label><select id={'m-'+k} className="input" defaultValue="" {...manual.register(k)}><option value="">{t('choose')}</option>{opts.map(([v,ol]:any)=><option key={v} value={v}>{ol}</option>)}</select></div>))}
   {[['features',t('features')],['amenities',t('amenities')],['nearby',t('nearby')]].map(([k,l])=>(
   <div key={k}><label className="label" htmlFor={'m-'+k}>{l}</label><textarea id={'m-'+k} rows={3} className="input" aria-describedby={'m-'+k+'-help'} {...manual.register(k as any)}/><p id={'m-'+k+'-help'} className="text-xs text-slate-500 mt-1">{t('manualListHelp')}</p></div>))}
   <div className="sm:col-span-2"><label className="label" htmlFor="m-desc">{t('description')}</label><textarea id="m-desc" rows={4} className="input" {...manual.register('description_clean')}/></div>
   <button className="btn sm:col-span-2" disabled={!!busy||!online} title={!online?t('onlineOnly'):''}>{busy==='manual'?t('workingNow'):t('continue')}</button>{!online&&<p className="text-sm text-amber-700 dark:text-amber-300 sm:col-span-2">{t('onlineOnly')}</p>}</form>}
  {tab==='bookmarklet'&&<BookmarkletPanel onImport={importCapture} busy={busy==='capture'}/>}
 </div></div>}
 {step===1&&(!property?<Empty title={t('empty')} action={<button className="btn" onClick={()=>setStep(0)}>{t('stepAddProperty')}</button>}/>:
  <div className="space-y-6">
  <section aria-label={t('stepCheckDetails')} className="space-y-4">
   <ImportSummary meta={meta} property={property} photoFailures={capturePhotoFailures} onFix={fixImportProblem}/>
   {mergeReport&&<div className="card" role="status" data-testid="merge-report"><p className="font-bold">{t('mergeDone')}</p>
    <ul className="text-sm mt-1 space-y-0.5">
     {(mergeReport.added_fields||[]).length>0&&<li>{t('mergeAdded',{count:fmtNum(mergeReport.added_fields.length,uiLang)})}: {mergeReport.added_fields.join(', ')}</li>}
     {(mergeReport.kept_fields||[]).length>0&&<li>{t('mergeKept',{count:fmtNum(mergeReport.kept_fields.length,uiLang)})}</li>}
     {(mergeReport.conflict_fields||[]).length>0&&<li className="font-semibold text-amber-700 dark:text-amber-300">{t('mergeConflicts',{count:fmtNum(mergeReport.conflict_fields.length,uiLang)})}: {mergeReport.conflict_fields.join(', ')}</li>}
     {mergeReport.added_images>0&&<li>{t('mergePhotos',{count:fmtNum(mergeReport.added_images,uiLang)})}</li>}
     {mergeReport.duplicate_images>0&&<li>{t('mergeDupPhotos',{count:fmtNum(mergeReport.duplicate_images,uiLang)})}</li>}
     {(mergeReport.missing||[]).length>0?<li>{t('mergeMissing',{fields:mergeReport.missing.join(', ')})}</li>:<li>{t('mergeNothingMissing')}</li>}
    </ul></div>}
   <div className="card"><p className="font-bold">{t('addMoreDetails')}</p><p className="text-sm text-slate-500 dark:text-slate-400 mt-1">{t('addMoreHelp')}</p>
    <button className="btn mt-2" disabled={!!busy} onClick={()=>{setMergeMode(true);setMergeReport(null);setFailure(null);const title=fieldVal(property,'title');if(title)manual.setValue('title',String(title));setStep(0)}}>{t('addMoreDetails')}</button></div>
   {meta&&<ExtractionResultPanel meta={meta} onAlternative={onAlternative}/>}
   <div className="card"><p className="font-bold" role="status">{t('detailsFound',{count:fmtNum(counts.ok+counts.check,uiLang)})}</p>
   <p className="text-sm text-slate-500 dark:text-slate-400 mb-2">{t('detailsHelp')}</p>
   <p className="text-sm"><strong>{t('source')}:</strong> {property.source_url?<a className="text-brand-600 break-all" href={property.source_url} target="_blank" rel="noreferrer">{property.source_url}</a>:'—'}</p>
   {property.completeness!=null&&<p className="text-sm mt-1">{t('completeness')}: <strong>{fmtNum(Math.round(property.completeness<=1?property.completeness*100:property.completeness),uiLang)}%</strong></p>}
   {(property.warnings||[]).map((w:string,i:number)=><p key={i} className="rounded-xl bg-amber-50 dark:bg-amber-900/30 p-3 text-sm mt-2" role="alert">{w}</p>)}
   {counts.missing>0&&<p className="rounded-xl bg-amber-50 dark:bg-amber-900/30 p-3 text-sm mt-3 font-semibold" role="status">{t('missingCount',{count:fmtNum(counts.missing,uiLang)})}</p>}
   {counts.check>0&&<p className="rounded-xl bg-amber-50 dark:bg-amber-900/30 p-3 text-sm mt-2 font-semibold" role="status">{t('checkCount',{count:fmtNum(counts.check,uiLang)})}</p>}
   {counts.missing===0&&counts.check===0&&<p className="rounded-xl bg-emerald-50 dark:bg-emerald-900/30 p-3 text-sm mt-3 font-semibold" role="status">{t('allDetailsOk')}</p>}
   {aiPolishEnabled&&<button className="btn2 mt-3" disabled={!online||!!busy} title={!online?t('onlineOnly'):''} onClick={()=>run('ai',async()=>{const d=await api('/ai/polish',{method:'POST',body:JSON.stringify({property_id:property.id})});if(d.property)setProperty(d.property);toast(t('polish'),'ok')})}><Sparkles size={16}/>{busy==='ai'?t('workingNow'):t('polish')}</button>}</div>
   <FieldCards property={property} lang={uiLang} onPatch={patchField} conflicts={meta?.conflicts||property.conflicts||[]}/>
   {[['features',t('features')],['amenities',t('amenities')],['nearby',t('nearby')]].map(([k,l])=>asArray(property[k]).length>0&&(
    <div key={k} className="card"><h2 className="font-bold mb-2">{l}</h2><div className="flex flex-wrap gap-1.5">{asArray(property[k]).map((x:any,i:number)=><span key={i} className="badge bg-slate-100 dark:bg-slate-800 !py-1.5 !px-2.5">{typeof x==='string'?x:x.value}</span>)}</div></div>))}
   <label className="card flex gap-3 items-start cursor-pointer"><input type="checkbox" className="h-6 w-6 mt-0.5 shrink-0" checked={attested} onChange={e=>attest(e.target.checked)}/><span className="font-semibold">{t('attest')}</span></label>
  </section>
  <section id="photos-section" aria-label={t('stepPhotos')} className="space-y-4">
   <div><h2 className="font-extrabold text-xl">{t('stepPhotos')}</h2><p className="text-sm text-slate-500 dark:text-slate-400 mt-0.5">{t('photosHelp')}</p>
   {images.length>1&&<div className="mt-2"><button className="btn2" disabled={!!busy} onClick={arrangePhotos}>{t('arrangePhotos')}</button>
   <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">{t('arrangePhotosHelp')}</p>
   {property.manual_photo_order&&<p className="text-xs font-semibold text-amber-700 dark:text-amber-300 mt-1" role="status">{t('manualPhotoOrderNote')}</p>}</div>}</div>
   {!cleanState.unavailable&&<BrochureCleanToggle enabled={autoCleanAll} onChange={applyAutoCleanAll} flagged={flagged} lang={uiLang}/>}
   <div><h2 className="font-extrabold text-xl">{t('stepPhotos')}</h2><p className="text-sm text-slate-500 dark:text-slate-400 mt-0.5">{t('photosHelp')}</p></div>
   {!cleanState.unavailable&&<BrochureCleanToggle enabled={autoCleanAll} onChange={applyAutoCleanAll} flagged={flagged} lang={uiLang} onRightsAckChange={setCleanRightsAck}/>}
   <AiCleanCard/>
   <div className="card border-2 border-dashed !border-slate-300 dark:!border-slate-600 text-center"
    onDragOver={e=>e.preventDefault()} onDrop={e=>{e.preventDefault();if(!busyRef.current&&e.dataTransfer.files.length)uploadImages([...e.dataTransfer.files])}}>
    <p className="font-bold mb-2">{t('addPhotos')}</p><p className="text-sm text-slate-500 mb-3">{t('dragDropPhotos')}</p>
    {images.length>0&&<p className="text-sm font-semibold mb-2" role="status">{t('photosSummary',{included:fmtNum(images.filter((x:any)=>x.included!==false).length,uiLang),total:fmtNum(images.length,uiLang)})}</p>}
    {images.length>0&&!images.some((x:any)=>x.is_main)&&<p className="text-sm text-amber-700 dark:text-amber-300 mb-2" role="alert">{t('noMainPhoto')}</p>}
    {images.some((x:any)=>x.is_main&&x.included===false)&&<p className="text-sm text-amber-700 dark:text-amber-300 mb-2" role="alert">{t('mainPhotoExcluded')}</p>}
    {imageErrors.length>0&&<div className="text-start rounded-xl bg-red-50 dark:bg-red-900/30 p-3 mb-3" role="alert"><p className="font-bold text-sm">{t('imageUploadErrors')}</p>{imageErrors.map((e,i)=><p key={i} className="text-sm break-words">{e}</p>)}</div>}
    <div className="flex flex-wrap justify-center gap-2"><button id="add-photos-btn" className="btn" disabled={!!busy} onClick={()=>fileRef.current?.click()}><Upload size={16}/>{busy==='img'?t('uploadingPhotos'):t('addPhotos')}</button>
    <label className={`btn2 ${busy?'opacity-50 pointer-events-none':'cursor-pointer'}`}><Camera size={16}/>{t('camera')}<input type="file" accept="image/*" capture="environment" className="sr-only" disabled={!!busy} onChange={e=>{const fs=[...(e.target.files||[])];e.target.value='';if(fs.length)uploadImages(fs)}}/></label></div>
    <input ref={fileRef} type="file" accept="image/*" multiple className="sr-only" aria-label={t('addPhotos')} onChange={e=>{const fs=[...(e.target.files||[])];e.target.value='';if(fs.length)uploadImages(fs)}}/></div>
   {images.length>0&&<CheckerSection images={images} lang={uiLang} filter={checkerFilter} onFilter={setCheckerFilter} enhance={enhancePhotos} onEnhance={applyEnhance} enhanceNote={enhanceNote}/>}
   {!images.length?<Empty title={t('noPhotosYet')} body={t('addPhotos')}/>:
   <DndContext collisionDetection={closestCenter} onDragEnd={onDragEnd}><SortableContext items={filterImages(images,checkerFilter).map((x:any)=>String(x.id))} strategy={rectSortingStrategy}>
    {filterImages(images,checkerFilter).length===0&&<p className="text-sm text-slate-500 dark:text-slate-400" role="status">{t('filterEmpty')}</p>}
    <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-3">{filterImages(images,checkerFilter).map((img:any)=>{const warns=[...(img.warnings||[]),...(img.width&&img.width<800?[t('lowResolution',{w:img.width,h:img.height})]:[])];
     const displayUrl=cleanDisplayUrl(img,cleanState.choices[String(img.id)]);
     return(<SortableImg key={img.id} img={img}>
     <AuthImg src={displayUrl||img.thumb_url||img.url} alt={img.caption||''} className="w-full h-44 object-cover rounded-xl bg-slate-100"/>
     <div className="mt-2"><CheckerStatusChip img={img} lang={uiLang}/></div>
     {warns.map((w:string,i:number)=><p key={i} className="text-xs text-amber-700 dark:text-amber-300 mt-1.5" role="alert">⚠ {w}</p>)}
     {img.source==='screenshot'&&<p className="mt-2"><span className="badge bg-brand-100 text-brand-800 dark:bg-slate-800 dark:text-brand-100">{t('photoFromScreenshot')}{img.detection_confidence?` · ${fmtNum(Math.round(img.detection_confidence*100),uiLang)}%`:''}</span></p>}
     <RoomLabelSelect value={img.room_label||'other'} onChange={label=>patchImage(img,{room_label:label})}/>
     <input aria-label={t('caption')} disabled={!!busy} className="input mt-2" placeholder={t('caption')} defaultValue={img.caption||''} onKeyDown={e=>{if(e.key==='Enter')e.currentTarget.blur()}} onBlur={e=>{if(e.target.value!==(img.caption||''))patchImage(img,{caption:e.target.value})}}/>
     <div className="flex flex-wrap gap-1.5 mt-2">
      <button aria-pressed={!!img.is_main} disabled={!!busy} className={img.is_main?'btn !px-3':'btn2 !px-3'} onClick={()=>patchImage(img,{is_main:true})}><Star size={15}/>{t('main')}</button>
      <label className="btn2 !px-3 cursor-pointer"><input type="checkbox" className="h-5 w-5" disabled={!!busy} checked={img.included!==false} onChange={e=>patchImage(img,{included:e.target.checked})}/>{t('include')}</label>
      <button className="btn2 !px-3" disabled={!!busy} aria-label={t('crop')} title={t('crop')} onClick={()=>openCrop(img)}><Crop size={15}/></button>
      <button className="btn2 !px-3" disabled={!!busy} aria-label={t('rotate')} title={t('rotate')} onClick={()=>run('rot',async()=>{await api(`/images/${img.id}/transform`,{method:'POST',body:JSON.stringify({rotate:90})});await refreshProperty()})}><RotateCw size={15}/></button>
      <button className="btn2 !px-3" aria-label={t('movePhotoEarlier')} title={t('movePhotoEarlier')} disabled={!!busy||images.findIndex((x:any)=>x.id===img.id)<=0} onClick={()=>movePhoto(img,-1)}><ChevronUp size={15}/></button>
      <button className="btn2 !px-3" aria-label={t('movePhotoLater')} title={t('movePhotoLater')} disabled={!!busy||images.findIndex((x:any)=>x.id===img.id)>=images.length-1} onClick={()=>movePhoto(img,1)}><ChevronDown size={15}/></button>
      <button className="btn2 !px-3 !text-red-600" disabled={!!busy} aria-label={t('delete')} title={t('delete')} onClick={async()=>{if(!confirm(t('confirmDeletePhoto')))return;setImages(images.filter((x:any)=>x.id!==img.id));try{await api('/images/'+img.id,{method:'DELETE'})}catch(e){errToast(e);refreshProperty()}}}><Trash2 size={15}/></button>
     </div>
     <ImageCleanPanel img={img} lang={uiLang} autoCleanAll={autoCleanAll} state={cleanState} onState={setCleanState}
      onImageChange={next=>setImages(images.map((x:any)=>x.id===next.id?next:x))}/>
     <ReplaceOriginalPanel img={img} lang={uiLang} onImageChange={next=>setImages(images.map((x:any)=>x.id===next.id?next:x))}/>
     <TeachLogoPanel img={img} onImageChange={next=>setImages(images.map((x:any)=>x.id===next.id?next:x))}/>
     </SortableImg>)})}</div></SortableContext></DndContext>}
  </section>
  <section aria-label={t('stepCompanyDetails')} className="card space-y-4">
   <div><h2 className="font-extrabold text-xl">{t('stepCompanyDetails')}</h2><p className="rounded-xl bg-amber-50 dark:bg-amber-900/30 p-3 text-sm mt-2" role="alert">{t('mandate')}</p></div>
   <div><label className="label" htmlFor="create-profile">{t('profile')}</label><select id="create-profile" className="input" value={profileId} onChange={e=>setProfileId(e.target.value)}>
    <option value="">—</option>{profileList.map((p:any)=><option key={p.id} value={p.id}>{p.name||'#'+p.id}</option>)}</select>
    {!profileList.length&&<p className="text-sm text-slate-500 mt-1"><a className="text-brand-600 font-bold" href="/profile">{t('profile')}</a></p>}</div>
   <button className="btn" disabled={!profileId||!!busy} onClick={propose}>{busy==='brand'?t('workingNow'):t('proposed')}</button>
   {changes.length>0&&<div className="space-y-2"><h3 className="font-bold">{t('proposed')}</h3>{changes.map((c:any)=>(
    <label key={c.id} className="flex gap-3 items-start rounded-xl ring-1 ring-slate-200 dark:ring-slate-700 p-3 cursor-pointer">
     <input type="checkbox" className="h-6 w-6 shrink-0" checked={selChanges.includes(String(c.id))} onChange={e=>setSelChanges(s=>e.target.checked?[...s,String(c.id)]:s.filter(x=>x!==String(c.id)))}/>
     <span className="min-w-0"><strong className="capitalize">{(c.field||c.kind||'').replace(/_/g,' ')}</strong>
     <span className="block text-sm"><s className="text-red-600 break-words">{String(c.original??'—')}</s> → <span className="text-emerald-700 dark:text-emerald-300 break-words">{String(c.replacement??'')}</span></span>
     {c.reason&&<span className="block text-xs text-slate-500">{c.reason}</span>}</span></label>))}
    <label className="flex gap-3 items-center min-h-[44px]"><input type="checkbox" className="h-6 w-6" checked={sourceCredit} onChange={e=>setSourceCredit(e.target.checked)}/>{t('sourceCredit')}{property?.source_url?`: ${property.source_url}`:''}</label>
    <button className="btn" disabled={!attested||!!busy} title={!attested?t('attest'):''} onClick={applyBranding}>{busy==='apply'?t('workingNow'):t('apply')}</button>
    {!attested&&<p className="text-sm text-amber-700">{t('stepCheckDetails')}: {t('attest')}</p>}</div>}
  </section>
  </div>)}
 {step===2&&<div className="space-y-4">{!profiles.isLoading&&<ProfileHint profile={selectedProfile}/>}
  <div><h2 className="font-extrabold text-xl">{t('chooseStyle')}</h2>
  <p className="text-sm text-slate-500 dark:text-slate-400 mt-0.5">{t('chooseStyleHelp')}</p>
  <p className="text-sm text-slate-500 dark:text-slate-400">{t('designHelp')}</p></div>
  {(templatesQ.isError||(templatesQ.isSuccess&&!templateList.length))&&<div className="card" role="alert"><p className="font-bold">{t('templatesLoadError')}</p><button className="btn2 mt-3" onClick={()=>templatesQ.refetch()}>{t('retry')}</button></div>}
  <div className="grid xl:grid-cols-[1fr_340px] gap-4 items-start">
   <TemplatePicker templates={templateList} value={templateId} defaultId={selectedProfile?.default_template}
    onChange={chooseStyle}/>
   <aside className="xl:sticky xl:top-4"><h2 className="font-bold mb-2">{t('livePreview')}</h2>
    <PropertyStylePreview property={property} tpl={tpl} companyName={selectedProfile?.name}/></aside>
  </div>
  <div className="card grid sm:grid-cols-3 gap-4">
   <div><span className="label">{t('layout')}</span><div className="flex gap-2">{[['a4','A4'],['digital','Digital']].map(([v,l])=><button key={v} aria-pressed={layout===v} className={layout===v?'btn':'btn2'} onClick={()=>setLayout(v)}>{l}</button>)}</div></div>
   <div><span className="label">{t('language')}</span><div className="flex gap-2"><button aria-pressed={lang==='en'} className={lang==='en'?'btn':'btn2'} onClick={()=>setLang('en')}>{t('english')}</button><button aria-pressed={lang==='ur'} className={lang==='ur'?'btn':'btn2'} onClick={()=>setLang('ur')}>{t('urdu')}</button></div></div>
   <label className="flex gap-3 items-center min-h-[44px]"><input type="checkbox" className="h-6 w-6" checked={edit.bleed} onChange={e=>setEdit({...edit,bleed:e.target.checked})}/>{t('bleed')}</label>
  </div>
  <div className="grid lg:grid-cols-[1fr_340px] gap-4 items-start">
  <div className="card"><h2 className="font-bold mb-3">{t('stepPreviewEdit')}</h2>{!pages.length&&photoWarningBanner}{busy==='preview'?<div><Skeleton h={520}/><p className="text-sm font-semibold mt-3" role="status">{t('styleApplying')}</p></div>:pages.length?<SlideViewer pages={pages} cacheKey={previewVersion} warnings={slideWarnings}/>:
   <div><PropertyStylePreview property={property} tpl={tpl} companyName={selectedProfile?.name}/>
   <p className="text-sm text-slate-500 mt-3">{t('previewFirst')}</p></div>}
   {previewStale&&<p className="rounded-xl bg-amber-50 dark:bg-amber-900/30 p-3 text-sm mt-3" role="alert">{t('previewStale')}</p>}
   <button className="btn mt-4" disabled={!online||!!busy||!attested} title={!attested?t('attestFirst'):!online?t('onlineOnly'):''} onClick={()=>renderPreview()}>{busy==='preview'?t('makingPreview'):t('rerender')}</button>
   {!online&&<p className="text-sm text-amber-700 mt-2">{t('onlineOnly')}</p>}</div>
  <div className="card space-y-3"><h2 className="font-bold">{t('edit')}</h2>
   <div><span className="label">{t('currentStyle')}</span>
   <p className="font-bold">{tpl?((uiLang==='ur'&&tpl.name_ur)||tpl.name):'—'}</p>
   <p className="text-xs text-slate-500 mt-1">{t('chooseStyleHelp')}</p></div>
   <div><label className="label" htmlFor="edit-title">{t('title')}</label><input id="edit-title" className="input" value={edit.title_override} placeholder={String(fieldVal(property,'title')||'')} onChange={e=>setEdit({...edit,title_override:e.target.value})}/></div>
   <div><label className="label" htmlFor="edit-description">{t('description')}</label><textarea id="edit-description" rows={4} className="input" value={edit.description_override} onChange={e=>setEdit({...edit,description_override:e.target.value})}/></div>
   <ContactControls value={edit} profile={selectedProfile} idPrefix="create" onChange={v=>setEdit({...edit,...v})}/>
   <div><label className="label" htmlFor="edit-font">{t('font')}</label><select id="edit-font" className="input" value={edit.font} onChange={e=>{setEditCustom(c=>({...c,font:true}));setEdit({...edit,font:e.target.value})}}>{FONTS.map(x=><option key={x}>{x}</option>)}</select></div>
   <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">{(['primary','secondary','accent'] as const).map(k=>(<label key={k} className="text-xs font-bold">{t(k)}<input type="color" aria-label={t(k)} className="input !p-1 h-11 mt-1" value={edit.colors[k]||'#000000'} onChange={e=>{setEditCustom(c=>({...c,colors:true}));setEdit({...edit,colors:{...edit.colors,[k]:e.target.value}})}}/></label>))}</div>
   <h3 className="font-bold pt-1">{t('blocks')}</h3><ul className="space-y-1">{[...blocks,...BLOCKS.filter(b=>!blocks.includes(b))].map(b=>{const idx=blocks.indexOf(b);return(
    <li key={b} className="flex items-center gap-2 min-h-[44px]"><label className="flex items-center gap-2 flex-1"><input type="checkbox" className="h-5 w-5" checked={idx>=0} onChange={e=>setBlocks(e.target.checked?[...blocks,b]:blocks.filter(x=>x!==b))}/>{t(BLOCK_LABEL[b])}</label>
    <button aria-label={t('moveUp',{name:t(BLOCK_LABEL[b])})} className="btn2 !px-2" disabled={idx<=0} onClick={()=>setBlocks(arrayMove(blocks,idx,idx-1))}><ChevronUp size={15}/></button>
    <button aria-label={t('moveDown',{name:t(BLOCK_LABEL[b])})} className="btn2 !px-2" disabled={idx<0||idx>=blocks.length-1} onClick={()=>setBlocks(arrayMove(blocks,idx,idx+1))}><ChevronDown size={15}/></button></li>)})}</ul>
   <button className="btn2 w-full" disabled={!!busy} onClick={()=>run('save',async()=>{await ensureBrochure();toast(t('saved'),'ok')})}>{busy==='save'?t('workingNow'):t('save')}</button>
   <button className="btn2 w-full" disabled={!online||!!busy} title={!online?t('onlineOnly'):''} onClick={regenerateProfile}><RefreshCw size={16}/>{busy==='regen'?t('makingPreview'):t('regenerateProfile')}</button>
   <p className="text-xs text-slate-500" aria-live="polite">{saveState==='saving'?t('workingNow'):saveState==='saved'?t('saved'):''}</p>
  </div></div></div>}
 {step===3&&<div className="card max-w-xl mx-auto text-center">
  {pages.length?<div className="text-start"><SlideViewer pages={pages} cacheKey={previewVersion} warnings={slideWarnings}/></div>:
   <div className="text-start">{photoWarningBanner}<PropertyStylePreview property={property} tpl={tpl} companyName={selectedProfile?.name}/></div>}
  <h2 className="font-extrabold text-xl mt-4">{edit.title_override||fieldVal(property,'title')||t('download')}</h2>
  <p className="text-sm text-slate-500 mt-1">{t('downloadHelp')}</p>
  {!attested&&<p className="text-sm text-amber-700 dark:text-amber-300 mt-3" role="alert">{t('attestFirst')}</p>}
  {flagged>0&&<p className="text-sm font-semibold text-amber-700 dark:text-amber-300 mt-3 flex items-center justify-center gap-1.5" role="alert"><AlertTriangle size={15} aria-hidden/>{t('flaggedCount',{count:fmtNum(flagged,uiLang)})}</p>}
  <div className="grid grid-cols-3 gap-2 mt-5">{['pdf','png','jpg'].map(f=>(<button key={f} className="btn" disabled={!online||!!busy||!attested} title={!attested?t('attestFirst'):!online?t('onlineOnly'):''} onClick={()=>download(f)}>{busy==='dl'?<Loader2 size={16} className="animate-spin" aria-hidden/>:<Download size={16}/>}{f.toUpperCase()}</button>))}</div>
  {busy==='dl'&&<p className="text-sm font-semibold mt-3" role="status">{t('makingFile',{format:'PDF/PNG/JPG'})}</p>}
  {!online&&<p className="text-sm text-amber-700 mt-3">{t('onlineOnly')}</p>}
  <div className="flex flex-wrap justify-center gap-2 mt-3">
   <button className="btn2" disabled={!online||!!busy||!attested} onClick={share}><Share2 size={16}/>{t('share')}</button>
   <a className={`btn2 ${(!attested||busy)?'opacity-50 pointer-events-none':''}`} aria-disabled={!attested||!!busy} title={!attested?t('attestFirst'):''} target="_blank" rel="noreferrer" href={`https://wa.me/?text=${encodeURIComponent(t('shareBrochureText')+': '+(fieldVal(property,'title')||''))}`}><MessageCircle size={16}/>{t('whatsappText')}</a>
   <button className="btn2" disabled={!attested||!!busy} title={!attested?t('attestFirst'):''} onClick={()=>run('final',async()=>{const b=await ensureBrochure();await api(`/brochures/${b.id}/finalize`,{method:'POST'});toast(t('markFinal'),'ok')})}>{busy==='final'?t('workingNow'):t('markFinal')}</button>
  </div></div>}
 </motion.section>
 {step===1&&!attested&&<p className="text-sm font-semibold text-amber-800 dark:text-amber-300 mt-6" role="alert">{t('attestFirst')}</p>}<div className="sticky bottom-[76px] lg:bottom-4 z-20 flex justify-between gap-3 mt-4 pb-2 bg-[#faf6ef]/95 dark:bg-[#14100c]/95 backdrop-blur rounded-2xl px-2 py-2 ring-1 ring-[#e3d3b8] dark:ring-[#3a2e22]">
  <button className="btn2" disabled={step===0||!!busy} onClick={()=>setStep(step-1)}>{t('back')}</button>
  {step<3&&<button className="btn" disabled={!canNext||!!busy} title={step===1&&!attested?t('attest'):''} onClick={()=>goStep(step+1)}>{t('next')}</button>}
 </div>
 {cropImg&&<Modal title={t('crop')} onClose={()=>setCropImg(null)}>
  <div className="relative h-72 rounded-xl overflow-hidden bg-black"><Cropper image={cropSrc} crop={crop} zoom={zoom}  onCropChange={setCrop} onZoomChange={setZoom} onCropComplete={(_a:any,b:any)=>setCropArea(b)}/></div>
  <label className="label mt-3">{t('zoom')}<input type="range" min={1} max={3} step={0.1} value={zoom} onChange={e=>setZoom(Number(e.target.value))} className="w-full"/></label>
  <button className="btn w-full mt-2" disabled={!!busy||!cropSrc||!cropArea} onClick={()=>run('crop',async()=>{await api(`/images/${cropImg.id}/transform`,{method:'POST',body:JSON.stringify({crop:{x:cropArea.x,y:cropArea.y,w:cropArea.width,h:cropArea.height}})});setCropImg(null);await refreshProperty();toast(t('saved'),'ok')})}>{busy==='crop'?t('workingNow'):t('apply')}</button>
 </Modal>}
 </div>)}
