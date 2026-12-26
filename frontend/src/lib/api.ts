import {useStore} from './store';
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
function refresh(){if(!refreshInFlight){refreshInFlight=(async()=>{const r=await fetch(apiBase()+'/auth/refresh',{method:'POST',credentials:'include'});if(!r.ok)throw new ApiError('Session expired',401,'Sign in again.');const d=await r.json();setToken(d.access_token);return d.access_token})().finally(()=>{refreshInFlight=null})}return refreshInFlight}
export async function api(path:string,opts:RequestInit={},retry=true):Promise<any>{
 const headers=new Headers(opts.headers);if(accessToken)headers.set('Authorization','Bearer '+accessToken);
 if(opts.body&&!(opts.body instanceof FormData)&&!headers.has('Content-Type'))headers.set('Content-Type','application/json');
 let r:Response;const ctrl=new AbortController();const timer=setTimeout(()=>ctrl.abort(),120000);try{r=await fetch(apiBase()+path,{...opts,headers,credentials:'include',signal:opts.signal||ctrl.signal})}
 catch(e:any){if(e?.name==='AbortError')throw new ApiError('The server took too long to reply.',0,'Check your connection, then try again.','timeout');throw new ApiError('Cannot reach the server.',0,getServerUrl()?'Check the server address and that the computer running it is on and on the same Wi-Fi.':'Check your connection, then try again.')}
 clearTimeout(timer);
 if(r.status===401&&retry&&!path.startsWith('/auth/')){try{await refresh();return api(path,opts,false)}catch{setToken('');useStore.getState().set({user:null})}}
 if(!r.ok){let d:any={};try{d=await r.json()}catch{};const detail=Array.isArray(d.detail)?d.detail.map((x:any)=>x?.msg||x?.message||JSON.stringify(x)).join(' '):d.detail;throw new ApiError(detail||`Request failed (${r.status})`,r.status,d.fix,d.code,d.extraction)}
 if(r.status===204)return null;const ct=r.headers.get('content-type')||'';
 return ct.includes('application/json')?r.json():r.blob()}
const CODE_FIX:Record<string,string>={timeout:'Check your connection, then try again.',access_restricted:'Use paste, upload, or capture instead.',not_found:'Refresh the page and try again.',validation:'Check the highlighted fields and try again.',rate_limited:'Wait a minute, then try again.'};
export const errToast=(e:any)=>useStore.getState().toast(e?.message||'Something went wrong','err',e?.fix||(e?.code?CODE_FIX[e.code]:undefined));
export async function pollJob(id:string,onProgress?:(j:any)=>void){for(let i=0;i<320;i++){const j=await api('/jobs/'+id);onProgress?.(j);
 if(['done','failed','blocked','cancelled'].includes(j.status)){if(j.status!=='done')throw new ApiError(j.error_message||j.error||j.message||'Job '+j.status,0,j.fix,j.error_code||j.code||j.extraction?.error_code||(j.status==='blocked'?'access_restricted':'failed'),j.extraction||j.result?.extraction);return j}
 await new Promise(r=>setTimeout(r,1500))}throw new ApiError('This is taking too long.',0,'Check again shortly, or use paste / upload / capture instead.','timeout')}
