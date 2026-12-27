import {useId} from 'react';
import {motion,useReducedMotion} from 'framer-motion';

/**
 * Original abstract logo mark: a gold roofline over open brochure pages
 * with a doorway arch, on a deep-brown rounded square.
 * No wordmark, no text, no name — by design.
 */
function MarkShapes({uid,animated}:{uid:string;animated:boolean}){
  const roof='M23 43 L48 22 L73 43';
  const roofInner='M31.5 47.5 L48 34 L64.5 47.5';
  const pageL='M48 53 C41 48 33 46.5 25 48 V72.5 C33 71 41 72.5 48 77.5 Z';
  const pageR='M48 53 C55 48 63 46.5 71 48 V72.5 C63 71 55 72.5 48 77.5 Z';
  const door='M43.6 77.2 V63.5 a4.4 4.4 0 0 1 8.8 0 V77.2 Z';
  if(!animated)return(<>
    <path d={pageL} fill="#ffffff"/><path d={pageR} fill="#cfe4ff"/>
    <path d="M48 53 V77.5" stroke="#0f55bd" strokeWidth="1.6" opacity=".45"/>
    <path d="M30 56.5 C35 55.4 40 56 44.5 58.5 M30 63 C35 61.9 40 62.5 44.5 65" stroke="#0f55bd" strokeWidth="2" strokeLinecap="round" fill="none" opacity=".28"/>
    <path d="M66 56.5 C61 55.4 56 56 51.5 58.5 M66 63 C61 61.9 56 62.5 51.5 65" stroke="#0f55bd" strokeWidth="2" strokeLinecap="round" fill="none" opacity=".28"/>
    <path d={door} fill={`url(#gold-${uid})`}/>
    <path d={roofInner} fill="none" stroke="#ffffff" strokeWidth="3.2" strokeLinecap="round" strokeLinejoin="round" opacity=".38"/>
    <path d={roof} fill="none" stroke={`url(#gold-${uid})`} strokeWidth="6.5" strokeLinecap="round" strokeLinejoin="round"/>
  </>);
  const ease=[0.22,1,0.36,1] as const;
  return(<>
    <motion.path d={pageL} fill="#ffffff" initial={{opacity:0,x:5}} animate={{opacity:1,x:0}} transition={{duration:.55,delay:.42,ease}}/>
    <motion.path d={pageR} fill="#cfe4ff" initial={{opacity:0,x:-5}} animate={{opacity:1,x:0}} transition={{duration:.55,delay:.42,ease}}/>
    <motion.path d="M48 53 V77.5" stroke="#0f55bd" strokeWidth="1.6" opacity=".45" initial={{pathLength:0}} animate={{pathLength:1}} transition={{duration:.4,delay:.75,ease}}/>
    <motion.path d={door} fill={`url(#gold-${uid})`} style={{transformOrigin:'48px 77px'}} initial={{opacity:0,scaleY:0}} animate={{opacity:1,scaleY:1}} transition={{duration:.45,delay:.85,ease}}/>
    <motion.path d={roofInner} fill="none" stroke="#ffffff" strokeWidth="3.2" strokeLinecap="round" strokeLinejoin="round" initial={{pathLength:0,opacity:0}} animate={{pathLength:1,opacity:.38}} transition={{duration:.6,delay:.28,ease}}/>
    <motion.path d={roof} fill="none" stroke={`url(#gold-${uid})`} strokeWidth="6.5" strokeLinecap="round" strokeLinejoin="round" initial={{pathLength:0}} animate={{pathLength:1}} transition={{duration:.7,delay:.08,ease}}/>
  </>);
}

export function LogoMark({size=40,animated=false}:{size?:number;animated?:boolean}){
  const reduce=useReducedMotion();
  const uid=useId().replace(/[^a-zA-Z0-9]/g,'');
  const anim=animated&&!reduce;
  return(
    <svg width={size} height={size} viewBox="0 0 96 96" aria-hidden="true" focusable="false" data-testid="logo-mark">
      <defs>
        <linearGradient id={`navy-${uid}`} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#4a3319"/><stop offset=".55" stopColor="#2a1c0e"/><stop offset="1" stopColor="#17100a"/>
        </linearGradient>
        <linearGradient id={`gold-${uid}`} x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stopColor="#e8c766"/><stop offset=".5" stopColor="#c9a227"/><stop offset="1" stopColor="#a8841a"/>
        </linearGradient>
        <radialGradient id={`glow-${uid}`} cx=".5" cy=".34" r=".75">
          <stop offset="0" stopColor="#ffffff" stopOpacity=".20"/><stop offset="1" stopColor="#ffffff" stopOpacity="0"/>
        </radialGradient>
        <clipPath id={`clip-${uid}`}><rect x="4" y="4" width="88" height="88" rx="22"/></clipPath>
        <linearGradient id={`sheen-${uid}`} x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stopColor="#ffffff" stopOpacity="0"/><stop offset=".5" stopColor="#ffffff" stopOpacity=".16"/><stop offset="1" stopColor="#ffffff" stopOpacity="0"/>
        </linearGradient>
      </defs>
      <rect x="4" y="4" width="88" height="88" rx="22" fill={`url(#navy-${uid})`}/>
      <rect x="4" y="4" width="88" height="88" rx="22" fill={`url(#glow-${uid})`}/>
      <MarkShapes uid={uid} animated={anim}/>
      {anim&&<g clipPath={`url(#clip-${uid})`}><motion.rect x="-70" y="0" width="55" height="96" fill={`url(#sheen-${uid})`} transform="skewX(-18)"
        initial={{x:0}} animate={{x:230}} transition={{duration:.85,delay:.75,ease:'easeInOut'}}/></g>}
      <rect x="5" y="5" width="86" height="86" rx="21" fill="none" stroke="#ffffff" strokeOpacity=".14"/>
    </svg>
  );
}

/** Backwards-compatible name used across the app. */
export const Mark=({size=40}:{size?:number})=><LogoMark size={size}/>;
