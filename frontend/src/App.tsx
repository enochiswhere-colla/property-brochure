import {useEffect,useState,lazy,Suspense} from 'react';import {Routes,Route,Navigate,NavLink,useNavigate,useLocation,useSearchParams,Link} from 'react-router-dom';
import {useTranslation} from 'react-i18next';import {motion,useReducedMotion} from 'framer-motion';
import {LayoutDashboard,PlusSquare,FolderOpen,Building2,LayoutTemplate,Settings as SettingsIcon,PanelLeft,Download,WifiOff,X} from 'lucide-react';
import {api,getToken,setToken} from './lib/api';import {useStore} from './lib/store';import {applyLang} from './lib/i18n';import {Mark,Modal,Toasts} from './components/ui';import {LogoMark} from './components/Logo';
import {AuthPage} from './pages/Auth';import {needsSetup} from './lib/setup';import {handleCaptureMessage,rememberReturnPath,peekReturnPath,takeReturnPath,safeReturnPath} from './lib/repair';import {useQuery} from '@tanstack/react-query';
// Pages load lazily so first paint stays light on low-end PCs/phones; the
// create flow (with its editor libraries) only downloads when opened.
const Dashboard=lazy(()=>import('./pages/Pages').then(m=>({default:m.Dashboard})));
const TemplatesPage=lazy(()=>import('./pages/Pages').then(m=>({default:m.TemplatesPage})));
const BrochuresPage=lazy(()=>import('./pages/Pages').then(m=>({default:m.BrochuresPage})));
const PropertiesPage=lazy(()=>import('./pages/Pages').then(m=>({default:m.PropertiesPage})));
const ProfilePage=lazy(()=>import('./pages/Pages').then(m=>({default:m.ProfilePage})));
const SettingsPage=lazy(()=>import('./pages/Pages').then(m=>({default:m.SettingsPage})));
const CreatePage=lazy(()=>import('./pages/Create').then(m=>({default:m.CreatePage})));
const SetupPage=lazy(()=>import('./pages/Setup').then(m=>({default:m.SetupPage})));

const NAV=[['/',LayoutDashboard,'dashboard','navHome'],['/create',PlusSquare,'create','navCreate'],['/brochures',FolderOpen,'brochures','navBrochures'],['/profile',Building2,'profile','navProfile'],['/templates',LayoutTemplate,'templates','navTemplates'],['/settings',SettingsIcon,'settings','navSettings']] as const;
function Splash({done}:{done:()=>void}){const reduce=useReducedMotion();
 useEffect(()=>{const id=setTimeout(done,reduce?300:1500);return()=>clearTimeout(id)},[done,reduce]);
 const{t}=useTranslation();return(<button onClick={done} aria-label={t('skip')} data-testid="splash" className="fixed inset-0 z-[70] grid place-items-center w-full overflow-hidden bg-[radial-gradient(60rem_40rem_at_50%_32%,#f3e3c2_0%,#faf6ef_55%,#f1e7d3_100%)] dark:bg-[radial-gradient(60rem_40rem_at_50%_32%,#3a2a16_0%,#1a130c_55%,#100b07_100%)]">
 <span aria-hidden className="pointer-events-none absolute left-1/2 top-[38%] -translate-x-1/2 -translate-y-1/2 h-72 w-72 rounded-full bg-brand-500/10 dark:bg-brand-500/20 blur-3xl"/>
 <motion.span initial={reduce?false:{opacity:0,scale:.92,y:10}} animate={{opacity:1,scale:1,y:0}} transition={{duration:reduce?0:.6,ease:[0.22,1,0.36,1]}} className="relative flex flex-col items-center gap-7">
 <span className="drop-shadow-[0_24px_45px_rgba(101,64,23,.4)]"><LogoMark size={136} animated/></span>
 <span aria-hidden className="h-[3px] w-32 rounded-full bg-slate-900/10 dark:bg-white/15 overflow-hidden"><motion.span className="block h-full rounded-full bg-gradient-to-r from-[#e8c766] via-gold to-[#a8841a]" initial={{width:reduce?'100%':'0%'}} animate={{width:'100%'}} transition={{duration:reduce?0:1.35,ease:'easeInOut'}}/></span>
 </motion.span></button>)}
function ShareTarget(){const{t}=useTranslation();const[sp]=useSearchParams();const nav=useNavigate();
 const url=sp.get('url')||(sp.get('text')||'').match(/https?:\/\/\S+/)?.[0]||'';
 return(<main className="min-h-dvh grid place-items-center p-4"><div className="card max-w-md w-full text-center"><div className="flex justify-center mb-3"><Mark size={56}/></div>
 <h1 className="font-extrabold text-xl">{t('sharedLink')}</h1><p className="text-sm text-slate-500 break-all mt-2">{url||sp.get('text')||sp.get('title')||t('sharedNoLink')}</p>
 <button className="btn w-full mt-4" disabled={!url} onClick={()=>{localStorage.setItem('app_shared_url',url);if(getToken())nav('/create');else{rememberReturnPath('/create');nav('/login')}}}>{t('useShared')}</button><Link className="btn2 w-full mt-2" to="/">{t('goHome')}</Link></div></main>)}
function Layout({children}:{children:React.ReactNode}){const{t}=useTranslation();const{online,installEvent,set,lang}=useStore();const[collapsed,setCollapsed]=useState(false);const[ios,setIos]=useState(false);const loc=useLocation();
 const isIos=/iphone|ipad|ipod/i.test(navigator.userAgent);const standalone=window.matchMedia('(display-mode: standalone)').matches;const desktopApp='__TAURI__' in window||'__TAURI_INTERNALS__' in window;const canInstall=!standalone&&!desktopApp&&(installEvent||isIos);
 const install=async()=>{if(installEvent){installEvent.prompt();await installEvent.userChoice;set({installEvent:null})}else setIos(true)};
 return(<div className="min-h-dvh lg:flex">
  <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:z-[80] focus:bg-white focus:p-3 focus:font-bold">{t('skipToContent')}</a>
  <aside className={`hidden lg:flex flex-col shrink-0 border-e border-[#e3d3b8] dark:border-[#3a2e22] bg-[#fffaf1] dark:bg-[#1a140e] p-3 sticky top-0 h-dvh transition-all ${collapsed?'w-[76px]':'w-60'}`}>
   <div className="flex items-center justify-between px-1 py-2"><Mark size={38}/><button className="btn2 !px-2.5" aria-label={t('collapseSidebar')} aria-expanded={!collapsed} onClick={()=>setCollapsed(!collapsed)}><PanelLeft size={17}/></button></div>
   <nav className="mt-3 space-y-1" aria-label={t('dashboard')}>{NAV.map(([to,Icon,k])=>(
    <NavLink key={to} to={to} end={to==='/'} title={t(k)} aria-label={t(k)} className={({isActive})=>`flex items-center gap-3 rounded-xl px-3 py-2.5 font-semibold min-h-[44px] ${isActive?'bg-brand-600 text-white':'hover:bg-brand-50 dark:hover:bg-[#2a2016]'}`}><Icon size={20} className="shrink-0"/>{!collapsed&&<span className="truncate">{t(k)}</span>}</NavLink>))}</nav>
   {canInstall&&<button className="btn2 mt-auto" aria-label={t(isIos?'installIos':'install')} title={t(isIos?'installIos':'install')} onClick={install}><Download size={17}/>{!collapsed&&t(isIos?'installIos':'install')}</button>}
  </aside>
  <div className="flex-1 min-w-0">
   <header className="lg:hidden sticky top-0 z-40 flex items-center justify-between bg-[#fffaf1]/92 dark:bg-[#1a140e]/92 backdrop-blur px-4 py-2 border-b border-[#e3d3b8] dark:border-[#3a2e22]">
    <Mark size={34}/><span className="flex items-center gap-1"><button type="button" aria-pressed={lang==='en'} className={(lang==='en'?'btn':'btn2')+' !px-2.5 !py-1.5 text-sm'} aria-label="English" onClick={()=>{set({lang:'en'});applyLang('en')}}>EN</button><button type="button" aria-pressed={lang==='ur'} className={(lang==='ur'?'btn':'btn2')+' !px-2.5 !py-1.5 text-sm'} aria-label="اردو" onClick={()=>{set({lang:'ur'});applyLang('ur')}}>اردو</button></span>{canInstall&&<button className="btn2 !py-1.5" onClick={install}><Download size={16}/>{t(isIos?'installIos':'install')}</button>}</header>
   {!online&&<div role="alert" className="flex gap-2 items-center bg-amber-100 dark:bg-amber-900 text-amber-900 dark:text-amber-100 px-4 py-2.5 text-sm font-semibold"><WifiOff size={17} className="shrink-0"/>{t('offline')}</div>}
   <main id="main" tabIndex={-1} className="p-4 sm:p-6 pb-28 lg:pb-8 max-w-[1400px] mx-auto w-full">{children}</main>
  </div>
  <nav aria-label={t('dashboard')} className="lg:hidden fixed bottom-0 inset-x-0 z-40 grid grid-cols-6 bg-[#fffaf1] dark:bg-[#1a140e] border-t border-[#e3d3b8] dark:border-[#3a2e22] pb-[env(safe-area-inset-bottom)]">
   {NAV.map(([to,Icon,k,short])=>(<NavLink key={to} to={to} end={to==='/'} aria-label={t(k)} className={({isActive})=>`flex flex-col items-center justify-center gap-0.5 py-1.5 min-h-[56px] text-xs leading-snug font-bold ${isActive?'text-brand-600 dark:text-brand-300':'text-slate-600 dark:text-slate-300'}`}><Icon size={21}/><span className="max-w-full truncate px-0.5 leading-snug">{t(short)}</span></NavLink>))}
  </nav>
  {ios&&<Modal title={t('installIos')} onClose={()=>setIos(false)}><p className="text-sm">{t('installWhy')}</p><ol className="list-decimal ms-5 mt-3 space-y-1.5 text-sm"><li>{t('iosSteps')}</li></ol>
   <p className="text-xs text-slate-500 mt-3">{t('iosDataNote')}</p></Modal>}
  <span className="hidden">{loc.pathname}</span></div>)}
export default function App(){const{t}=useTranslation();const[splash,setSplash]=useState(()=>!sessionStorage.getItem('app_splash'));const[ready,setReady]=useState(false);
 const{user,set,theme,lang}=useStore();const nav=useNavigate();const loc=useLocation();
 const profilesQ=useQuery({queryKey:['profiles'],queryFn:()=>api('/profiles'),enabled:!!user});
 // Capture receiver at the App root, registered before the splash and
 // before any auth redirect: a bookmarklet tab opened while signed out
 // must still get its ack, and the queued capture must survive sign-in
 // (the listener used to live only in the lazy Create page, which the
 // /login redirect prevented from ever mounting — no ack, red banner).
 useEffect(()=>{const onMsg=(e:MessageEvent)=>{handleCaptureMessage(e,{navigate:(path)=>nav(path)})};
  window.addEventListener('message',onMsg);return()=>window.removeEventListener('message',onMsg)},[nav]);
 // After sign-in/onboarding lands on the dashboard with a saved return
 // path (e.g. a queued capture waiting in Create), go there instead.
 useEffect(()=>{if(!ready||!user||loc.pathname!=='/')return;
  if(profilesQ.isSuccess&&needsSetup(profilesQ.data)&&!sessionStorage.getItem('app_setup_skipped'))return;
  const back=peekReturnPath();if(back&&back!=='/'){takeReturnPath();nav(back,{replace:true})}},[ready,user,loc.pathname,profilesQ.isSuccess,profilesQ.data,nav]); // eslint-disable-line
 useEffect(()=>{if(user&&peekReturnPath()===loc.pathname+loc.search)takeReturnPath()},[user,loc.pathname,loc.search]);
 useEffect(()=>{document.documentElement.classList.toggle('dark',theme==='dark');applyLang(lang)},[]); // eslint-disable-line
 useEffect(()=>{const on=()=>set({online:true}),off=()=>set({online:false});
  const bip=(e:any)=>{e.preventDefault();set({installEvent:e})};
  addEventListener('online',on);addEventListener('offline',off);addEventListener('beforeinstallprompt',bip);
  (async()=>{if(getToken()){try{const d=await api('/auth/me');set({user:d.user,org:d.organization})}catch{setToken('')}}setReady(true)})();
  return()=>{removeEventListener('online',on);removeEventListener('offline',off);removeEventListener('beforeinstallprompt',bip)}},[set]);
 if(splash)return <><Splash done={()=>{sessionStorage.setItem('app_splash','1');setSplash(false)}}/><Toasts/></>;
 if(!ready)return <div className="min-h-dvh grid place-items-center" role="status" aria-label={t('loading')}><Mark size={64}/></div>;
 const mustSetup=!!user&&profilesQ.isSuccess&&needsSetup(profilesQ.data)&&!sessionStorage.getItem('app_setup_skipped');
 const guard=(el:React.ReactNode)=>{if(!user||mustSetup)rememberReturnPath(loc.pathname+loc.search);
  return !user?<Navigate to="/login" replace state={{from:loc.pathname+loc.search}}/>:mustSetup?<Navigate to="/onboarding" replace/>:<Layout><Suspense fallback={<div className="grid place-items-center py-16" role="status" aria-label={t('loading')}><Mark size={56}/></div>}>{el}</Suspense></Layout>};
 return(<><Routes>
  <Route path="/login" element={user?<Navigate replace to={safeReturnPath((loc.state as any)?.from)||peekReturnPath()||'/'}/>:<AuthPage mode="login"/>}/>
  <Route path="/register" element={<AuthPage mode="register"/>}/>
  <Route path="/reset" element={<AuthPage mode="reset"/>}/>
  <Route path="/onboarding" element={user?<Suspense fallback={<div className="min-h-dvh grid place-items-center"><Mark size={64}/></div>}><SetupPage/></Suspense>:<Navigate to="/login"/>}/>
  <Route path="/share" element={<ShareTarget/>}/>
  <Route path="/" element={guard(<Dashboard/>)}/>
  <Route path="/create" element={guard(<CreatePage/>)}/>
  <Route path="/brochures" element={guard(<BrochuresPage/>)}/>
  <Route path="/properties" element={guard(<PropertiesPage/>)}/>
  <Route path="/profile" element={guard(<ProfilePage/>)}/>
  <Route path="/templates" element={guard(<TemplatesPage/>)}/>
  <Route path="/settings" element={guard(<SettingsPage/>)}/>
  <Route path="*" element={<Navigate to="/" replace/>}/>
 </Routes><Toasts/></>)}
