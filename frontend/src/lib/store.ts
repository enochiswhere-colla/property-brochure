import {create} from 'zustand';
export type Toast={id:number;msg:string;fix?:string;kind:'ok'|'err'|'info';action?:{label:string;fn:()=>void}};
type S={user:any;org:any;theme:string;lang:string;online:boolean;toasts:Toast[];installEvent:any;set:(p:Partial<S>)=>void;toast:(msg:string,kind?:Toast['kind'],fix?:string,action?:Toast['action'])=>void;dismiss:(id:number)=>void};
export const useStore=create<S>((set,get)=>({
 user:null,org:null,theme:localStorage.getItem('app_theme')||'light',lang:localStorage.getItem('app_lang')||'en',online:navigator.onLine,toasts:[],installEvent:null,
 set:p=>set(p),
 toast:(msg,kind='info',fix,action)=>{const id=Date.now()+Math.random();set({toasts:[...get().toasts,{id,msg,kind,fix,action}]});setTimeout(()=>get().dismiss(id),action?15000:kind==='err'?12000:7000)},
 dismiss:id=>set({toasts:get().toasts.filter(t=>t.id!==id)})}));
// IndexedDB-lite draft cache with localStorage fallback (offline view/edit)
export const draftDb={
 async save(key:string,val:any){try{localStorage.setItem('app_'+key,JSON.stringify(val))}catch{}
  try{const db=await openDb();await tx(db,'put',key,val)}catch{}},
 async load(key:string){try{const db=await openDb();const v=await tx(db,'get',key);if(v)return v}catch{}
  try{return JSON.parse(localStorage.getItem('app_'+key)||'null')}catch{return null}},
 async clear(key:string){localStorage.removeItem('app_'+key);try{const db=await openDb();await tx(db,'delete',key)}catch{}}};
function openDb():Promise<IDBDatabase>{return new Promise((res,rej)=>{const r=indexedDB.open('app_db',1);r.onupgradeneeded=()=>r.result.createObjectStore('drafts');r.onsuccess=()=>res(r.result);r.onerror=()=>rej(r.error)})}
function tx(db:IDBDatabase,op:string,key:string,val?:any):Promise<any>{return new Promise((res,rej)=>{const t=db.transaction('drafts',op==='get'?'readonly':'readwrite');const s=t.objectStore('drafts');const r=op==='get'?s.get(key):op==='put'?s.put(val,key):s.delete(key);r.onsuccess=()=>res(r.result);r.onerror=()=>rej(r.error)})}
