import {useStore} from './store';import i18n from './i18n';
// Server address: blank = same origin (normal web/PWA use). The Android app
// bundles this frontend, so the user enters their PC/server address once
// (e.g. http://192.168.1.10:8000) and it is remembered on the device.
export const getServerUrl=()=>localStorage.getItem('app_server_url')||'';
export function setServerUrl(v:string){const t=v.trim().replace(/\/+$/,'');
  const norm=t&&!/^https?:\/\//i.test(t)?'http://'+t:t;
  norm?localStorage.setItem('app_server_url',norm):localStorage.removeItem('app_server_url');return norm}
export const apiBase=()=>{const s=getServerUrl();return s?s+'/api':((import.meta as any).env?.VITE_API_BASE||'/api')};
export const API_BASE=apiBase();
let accessToken=localStorage.getItem('app_token')||'';
export const setToken=(t:string)=>{accessToken=t;t?localStorage.setItem('app_token',t):localStorage.removeItem('app_token')};
export const getToken=()=>accessToken;
export class ApiError extends Error{fix?:string;code?:string;status:number;extraction?:any;constructor(m:string,s:number,fix?:string,code?:string,extraction?:any){super(m);this.status=s;this.fix=fix;this.code=code;this.extraction=extraction}}
let refreshInFlight:Promise<string>|null=null;
function refresh(){if(!refreshInFlight){refreshInFlight=(async()=>{const r=await fetch(apiBase()+'/auth/refresh',{method:'POST',credentials:'include'});if(!r.ok)throw new ApiError(i18n.t('errSession'),401,i18n.t('errFixSignIn'));const d=await r.json();setToken(d.access_token);return d.access_token})().finally(()=>{refreshInFlight=null})}return refreshInFlight}
export async function api(path:string,opts:RequestInit={},retry=true):Promise<any>{
 const headers=new Headers(opts.headers);if(accessToken)headers.set('Authorization','Bearer '+accessToken);
 if(opts.body&&!(opts.body instanceof FormData)&&!headers.has('Content-Type'))headers.set('Content-Type','application/json');
 let r:Response;const ctrl=new AbortController();const timer=setTimeout(()=>ctrl.abort(),120000);try{r=await fetch(apiBase()+path,{...opts,headers,credentials:'include',signal:opts.signal||ctrl.signal})}
 catch(e:any){clearTimeout(timer);if(e?.name==='AbortError'&&!opts.signal)throw new ApiError(i18n.t('errTimeout'),0,i18n.t('errFixConnection'),'timeout');throw new ApiError(i18n.t('errNoServer'),0,getServerUrl()?i18n.t('errFixServerAddress'):i18n.t('errFixConnection'))}
 clearTimeout(timer);
 if(r.status===401&&retry&&!path.startsWith('/auth/')){try{await refresh();return api(path,opts,false)}catch{setToken('');useStore.getState().set({user:null})}}
 if(!r.ok){let d:any={};try{d=await r.json()}catch{};const detail=Array.isArray(d.detail)?d.detail.map((x:any)=>x?.msg||x?.message||JSON.stringify(x)).join(' '):d.detail;throw new ApiError(detail||`Request failed (${r.status})`,r.status,d.fix,d.code,d.extraction)}
 if(r.status===204)return null;const ct=r.headers.get('content-type')||'';
 return ct.includes('application/json')?r.json():r.blob()}
const CODE_FIX:Record<string,string>={timeout:'errFixConnection',access_restricted:'errFixPaste',not_found:'errFixRefresh',validation:'errFixFields',rate_limited:'errFixWait'};
export const errToast=(e:any)=>useStore.getState().toast(e?.message||i18n.t('errGeneric'),'err',e?.fix||(e?.code&&CODE_FIX[e.code]?i18n.t(CODE_FIX[e.code]):undefined));
export async function pollJob(id:string,onProgress?:(j:any)=>void){for(let i=0;i<640;i++){const j=await api('/jobs/'+id);onProgress?.(j);
 if(['done','failed','blocked','cancelled'].includes(j.status)){if(j.status!=='done')throw new ApiError(j.error_message||j.error||j.message||'Job '+j.status,0,j.fix,j.status==='cancelled'?'cancelled':(j.error_code||j.code||j.extraction?.error_code||(j.status==='blocked'?'access_restricted':'failed')),j.extraction||j.result?.extraction);return j}
 // Fast first checks (most jobs finish in seconds), then ease off.
 await new Promise(r=>setTimeout(r,i<12?700:1500))}throw new ApiError(i18n.t('errTimeout'),0,i18n.t('errFixPaste'),'timeout')}

/** Upload with REAL byte progress (fetch cannot report upload progress;
 * XHR can). Same auth/error contract as api(). */
export function uploadWithProgress(path:string,body:FormData,
  onProgress?:(pct:number)=>void):Promise<any>{
 return new Promise((resolve,reject)=>{
  const xhr=new XMLHttpRequest();
  xhr.open('POST',apiBase()+path);
  xhr.withCredentials=true;
  if(accessToken)xhr.setRequestHeader('Authorization','Bearer '+accessToken);
  if(xhr.upload) xhr.upload.onprogress=(e:any)=>{
    if(e.lengthComputable&&e.total>0)
      onProgress?.(Math.min(100,Math.round(e.loaded/e.total*100)))};
  xhr.onload=()=>{
   let d:any=null;try{d=JSON.parse(xhr.responseText)}catch{}
   if(xhr.status>=200&&xhr.status<300){resolve(d);return}
   const detail=Array.isArray(d?.detail)
     ?d.detail.map((x:any)=>x?.msg||x?.message||JSON.stringify(x)).join(' ')
     :d?.detail;
   reject(new ApiError(detail||`Request failed (${xhr.status})`,
     xhr.status,d?.fix,d?.code,d?.extraction))};
  xhr.onerror=()=>reject(new ApiError(i18n.t('errNoServer'),0,
    getServerUrl()?i18n.t('errFixServerAddress'):i18n.t('errFixConnection')));
  xhr.ontimeout=()=>reject(new ApiError(i18n.t('errTimeout'),0,
    i18n.t('errFixConnection'),'timeout'));
  xhr.timeout=300000;
  xhr.send(body)})}
