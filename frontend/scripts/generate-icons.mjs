// Dependency-free PNG generator for the logo mark (gold roofline over open
// brochure pages on deep navy). No text, no wordmark. Renders PWA icons,
// maskable icon, Apple touch icon and iOS splash images from the same
// geometry as src/components/Logo.tsx / public/favicon.svg.
import {deflateSync} from 'node:zlib';
import {writeFileSync,mkdirSync} from 'node:fs';

const crcTable=Array.from({length:256},(_,n)=>{let c=n;for(let k=0;k<8;k++)c=c&1?0xedb88320^(c>>>1):c>>>1;return c>>>0});
const crc=b=>{let c=0xffffffff;for(const x of b)c=crcTable[(c^x)&255]^(c>>>8);return (c^0xffffffff)>>>0};
const chunk=(t,d)=>{const l=Buffer.alloc(4);l.writeUInt32BE(d.length);const body=Buffer.concat([Buffer.from(t),d]);const c=Buffer.alloc(4);c.writeUInt32BE(crc(body));return Buffer.concat([l,body,c])};
function encodePng(w,h,raw){
  const ihdr=Buffer.alloc(13);ihdr.writeUInt32BE(w,0);ihdr.writeUInt32BE(h,4);ihdr[8]=8;ihdr[9]=6;
  return Buffer.concat([Buffer.from([137,80,78,71,13,10,26,10]),chunk('IHDR',ihdr),chunk('IDAT',deflateSync(raw,{level:9})),chunk('IEND',Buffer.alloc(0))]);
}
const lerp=(a,b,t)=>a+(b-a)*t;
const mix=(c1,c2,t)=>[lerp(c1[0],c2[0],t),lerp(c1[1],c2[1],t),lerp(c1[2],c2[2],t)];
const NAVY_A=[18,63,125],NAVY_B=[11,42,91],NAVY_C=[7,28,63];
const GOLD_A=[232,199,102],GOLD_B=[201,162,39],GOLD_C=[168,132,26];
const navyAt=t=>t<.55?mix(NAVY_A,NAVY_B,t/.55):mix(NAVY_B,NAVY_C,(t-.55)/.45);
const goldAt=t=>t<.5?mix(GOLD_A,GOLD_B,t/.5):mix(GOLD_B,GOLD_C,(t-.5)/.5);
function segDist(px,py,x1,y1,x2,y2){
  const dx=x2-x1,dy=y2-y1,L=dx*dx+dy*dy;
  let t=L?((px-x1)*dx+(py-y1)*dy)/L:0;t=Math.max(0,Math.min(1,t));
  return Math.hypot(px-(x1+t*dx),py-(y1+t*dy));
}
const pageL=[[48,53],[41,48.6],[33,47.2],[25,48],[25,72.5],[33,71.2],[41,72.6],[48,77.5]];
const pageR=pageL.map(([x,y])=>[96-x,y]);
function inPoly(px,py,poly){
  let inside=false;
  for(let i=0,j=poly.length-1;i<poly.length;j=i++){
    const[xi,yi]=poly[i],[xj,yj]=poly[j];
    if((yi>py)!==(yj>py)&&px<(xj-xi)*(py-yi)/(yj-yi)+xi)inside=!inside;
  }
  return inside;
}
const inRoundRect=(x,y,r)=>{
  if(x<4||x>92||y<4||y>92)return false;
  const cx=Math.max(4+r,Math.min(92-r,x)),cy=Math.max(4+r,Math.min(92-r,y));
  return Math.hypot(x-cx,y-cy)<=r||(x>=4+r&&x<=92-r)||(y>=4+r&&y<=92-r);
};
function markAt(x,y,fullBleed){
  if(!fullBleed&&!inRoundRect(x,y,22))return[0,0,0,0];
  let c=navyAt(Math.max(0,Math.min(1,(x+y)/192)));
  const glow=Math.max(0,1-Math.hypot(x-48,y-33)/72)*0.20;
  c=mix(c,[255,255,255],glow);
  if(inPoly(x,y,pageL))c=[255,255,255];
  if(inPoly(x,y,pageR))c=[207,228,255];
  const line=(x1,y1,x2,y2)=>segDist(x,y,x1,y1,x2,y2)<1.05;
  if(line(30,56.8,44,58.8)||line(30,63.3,44,65.3)||line(66,56.8,52,58.8)||line(66,63.3,52,65.3))
    c=mix(c,[15,85,189],.30);
  if(Math.abs(x-48)<0.85&&y>53&&y<77.5)c=mix(c,[15,85,189],.45);
  if(x>43.6&&x<52.4&&y<77.2&&y>59.1&&(y>63.5||Math.hypot(x-48,y-63.5)<4.4))c=goldAt((x-43.6)/8.8);
  if(segDist(x,y,31.5,47.5,48,34)<1.6||segDist(x,y,48,34,64.5,47.5)<1.6)c=mix(c,[255,255,255],.38);
  if(segDist(x,y,23,43,48,22)<3.25||segDist(x,y,48,22,73,43)<3.25)c=goldAt(x/96);
  return[c[0],c[1],c[2],255];
}
function render(w,h,sampler){
  const raw=Buffer.alloc(h*(w*4+1)),SS=3;
  for(let y=0;y<h;y++){
    raw[y*(w*4+1)]=0;
    for(let x=0;x<w;x++){
      let r=0,g=0,b=0,a=0;
      for(let sy=0;sy<SS;sy++)for(let sx=0;sx<SS;sx++){
        const c=sampler((x+(sx+.5)/SS)/w,(y+(sy+.5)/SS)/h);
        r+=c[0]*c[3]/255;g+=c[1]*c[3]/255;b+=c[2]*c[3]/255;a+=c[3];
      }
      const n=SS*SS,alpha=a/n,o=y*(w*4+1)+1+x*4;
      raw[o]=alpha?Math.round(r/n*255/alpha):0;
      raw[o+1]=alpha?Math.round(g/n*255/alpha):0;
      raw[o+2]=alpha?Math.round(b/n*255/alpha):0;
      raw[o+3]=Math.round(alpha);
    }
  }
  return encodePng(w,h,raw);
}
const icon=(size,maskable)=>{
  const s=maskable?0.72:0.96,off=(1-s)/2;
  return render(size,size,(u,v)=>{
    const x=((u-off)/s)*96,y=((v-off)/s)*96;
    if(x<0||x>96||y<0||y>96)return[0,0,0,0];
    return markAt(x,y,maskable);
  });
};
// iOS splash: deep-navy field, centred mark, thin gold rule beneath. No text.
const splash=(w,h)=>render(w,h,(u,v)=>{
  let c=navyAt(Math.max(0,Math.min(1,(u+v)/2)));
  const glow=Math.max(0,1-Math.hypot(u-.5,(v-.42)*h/w)/.55)*0.16;
  c=mix(c,[255,255,255],glow);
  const markPx=Math.min(w,h)*0.34,cx=w/2,cy=h*0.42;
  const x=((u*w-(cx-markPx/2))/markPx)*96,y=((v*h-(cy-markPx/2))/markPx)*96;
  if(x>=0&&x<=96&&y>=0&&y<=96){
    const m=markAt(x,y,false);
    if(m[3])return m;
  }
  const ruleY=cy+markPx*0.72,ruleHalf=Math.min(w,h)*0.09;
  if(Math.abs(v*h-ruleY)<Math.max(2,h*0.0016)&&Math.abs(u*w-cx)<ruleHalf)
    return[...goldAt((u*w-(cx-ruleHalf))/(2*ruleHalf)),255];
  return[c[0],c[1],c[2],255];
});
const iconsDir=new URL('../public/icons/',import.meta.url);
const splashDir=new URL('../public/splash/',import.meta.url);
mkdirSync(iconsDir,{recursive:true});mkdirSync(splashDir,{recursive:true});
for(const[n,s,m]of[['icon-192.png',192,0],['icon-512.png',512,0],['maskable-512.png',512,1],['apple-touch-icon.png',180,0]])
  writeFileSync(new URL(n,iconsDir),icon(s,!!m));
for(const[n,w,h]of[['splash-1170x2532.png',1170,2532],['splash-1290x2796.png',1290,2796],['splash-2048x2732.png',2048,2732]])
  writeFileSync(new URL(n,splashDir),splash(w,h));
console.log('icons + splash written');
