// Repair helpers: extraction metadata (defensive against absent backend
// fields), browser-assisted capture, attestation gating, draft scoping and
// edit-state initialisation. Pure functions so they are unit-testable.

export type ExtractionStatus =
  | 'successful' | 'partial' | 'manual_review' | 'access_restricted'
  | 'unsupported' | 'invalid_url' | 'failed';

export type ExtractionMeta = {
  site: string; adapter: string; method: string; status: ExtractionStatus;
  fields_count: number; photos_count: number; missing: string[];
  conflicts: any[]; error_code: string; error_message: string;
  warnings: string[];
  // Plain-words restriction reason from the server (site_terms |
  // robots | bot_wall | login_wall | rate_limit | http_block).
  block_type?: string;
  // Photos the import could not bring in, with plain reason codes
  // (from capture photo_failures / server extraction metadata).
  photo_failures?: PhotoFailure[];
};

export const EXPECTED_FIELDS = [
  'title', 'category', 'purpose', 'price_amount', 'price_currency', 'city',
  'area_name', 'address', 'area_value', 'area_unit', 'bedrooms', 'bathrooms',
  'kitchens', 'lounges', 'drawing_rooms', 'servant_rooms', 'floors',
  'parking', 'description_clean',
] as const;

const CORE_FIELDS = ['title', 'price_amount', 'city', 'area_value'];
const STATUSES: ExtractionStatus[] = [
  'successful', 'partial', 'manual_review', 'access_restricted',
  'unsupported', 'invalid_url', 'failed',
];
export const FAILURE_STATUSES: ExtractionStatus[] = [
  'access_restricted', 'unsupported', 'invalid_url', 'failed',
];

const filled = (f: any) => f != null && String(f?.value ?? f ?? '').trim() !== '';

export function hostnameOf(url?: string | null): string {
  if (!url) return '';
  try { return new URL(url).hostname.replace(/^www\./, ''); } catch { return ''; }
}

const ROOM_FIELDS = ['bedrooms', 'bathrooms', 'kitchens', 'lounges',
  'drawing_rooms', 'servant_rooms', 'floors'];

/** Fields expected for this property type. Plots/commercial units have no
 * bedrooms to find — counting them missing makes complete reads look
 * partial and pushes users into needless manual entry. */
export function expectedFieldsFor(property: any): string[] {
  const cat = String(property?.fields?.category?.value ?? '').toLowerCase();
  if (cat === 'plot' || cat === 'commercial') {
    return EXPECTED_FIELDS.filter((k) => !ROOM_FIELDS.includes(k));
  }
  return [...EXPECTED_FIELDS];
}

export function missingFields(property: any): string[] {
  const fields = property?.fields || {};
  return expectedFieldsFor(property).filter((k) => !filled(fields[k]));
}

export function deriveStatus(property: any, meta: any = {}): ExtractionStatus {
  if (STATUSES.includes(meta?.status)) return meta.status;
  const code = String(meta?.error_code || meta?.code || '').toLowerCase();
  if (code) return classifyErrorCode(code, meta?.error_message || meta?.error || '');
  const fields = property?.fields || {};
  const count = Object.values(fields).filter(filled).length;
  if (!property || count === 0) return 'failed';
  const missing = Array.isArray(meta?.missing) ? meta.missing : missingFields(property);
  const conflicts = meta?.conflicts || property?.conflicts || [];
  const lowConf = Object.values(fields).some(
    (f: any) => f?.confidence != null && (f.confidence <= 1 ? f.confidence : f.confidence / 100) < 0.5);
  const completeness = property?.completeness;
  if (CORE_FIELDS.some((k) => missing.includes(k))
      || (completeness != null && (completeness <= 1 ? completeness : completeness / 100) < 0.6)) {
    return 'partial';
  }
  if (conflicts.length || lowConf) return 'manual_review';
  return 'successful';
}

/** Normalize extraction metadata from any payload shape; derive what's absent. */
export function normalizeExtraction(payload: any, fallbackMethod = ''): ExtractionMeta {
  const property = payload?.property || payload || {};
  const meta = payload?.extraction || payload?.metadata || property?.extraction
    || property?.metadata || {};
  const fields = property?.fields || {};
  const images = property?.images || [];
  const missing = Array.isArray(meta.missing) ? meta.missing.map(String)
    : missingFields(property);
  const conflicts = meta.conflicts || property?.conflicts || [];
  return {
    site: meta.site || hostnameOf(property?.source_url || payload?.source_url) || '',
    adapter: meta.adapter || '',
    method: meta.method || property?.method || fallbackMethod || '',
    status: deriveStatus(property, {...meta, missing, conflicts}),
    fields_count: meta.fields_count ?? Object.values(fields).filter(filled).length,
    photos_count: meta.photos_count ?? (Array.isArray(images) ? images.length : 0),
    missing,
    conflicts: Array.isArray(conflicts) ? conflicts : [],
    error_code: meta.error_code || meta.code || '',
    error_message: meta.error_message || meta.error || '',
    block_type: meta.block_type || '',
    warnings: meta.warnings || property?.warnings || [],
    photo_failures: normalizePhotoFailures(
      meta.photo_failures ?? meta.photoFailures
      ?? property?.photo_failures ?? property?.photoFailures),
  };
}

export function classifyErrorCode(code: string, message = ''): ExtractionStatus {
  const c = String(code || '').toLowerCase();
  const s = `${code} ${message}`.toLowerCase();
  if (/invalid|bad_url|not_http|ssrf|private|malformed/.test(s)) return 'invalid_url';
  // Fetch/render/server problems are reading problems, never claimed
  // as the site blocking us (even when the message says so in words).
  if (['fetch_timeout', 'fetch_failed', 'render_failed', 'timeout',
    'network_error', 'too_many_redirects', 'too_large'].includes(c)
    || /^http_(404|410|5\d\d)$/.test(c)
    || /did not answer|connection (failed|problem|refused)|rendering failed|could not be rendered/.test(s)) {
    return 'failed';
  }
  if (c === 'access_restricted'
    || /blocked|access|403|401|429|robots|captcha|login|paywall|policy|forbidden|restricted|terms/.test(s)) {
    return 'access_restricted';
  }
  if (/unsupported|not_supported|unknown_site/.test(s)) return 'unsupported';
  return 'failed';
}

/** Localized progress stage for a permitted-URL extract job, from the
 * backend progress message (progress % as fallback). */
export function jobStageKey(message = '', progress = 0): string {
  const m = String(message || '').toLowerCase();
  if (/searching|checking the site|checking the link/.test(m)) return 'stageSearching';
  if (/fetching|downloading/.test(m)) return 'stageFetching';
  if (/rendering|opening the listing page in a browser|read more/.test(m)) return 'stageRendering';
  if (/scrolling|collecting/.test(m)) return 'stageCollecting';
  if (/checking values|conflicts/.test(m)) return 'stageChecking';
  if (/saving|details ready/.test(m)) return 'stageSaving';
  if (/reading/.test(m)) return 'stageReading';
  if (/slow down|rate limit/.test(m)) return 'stageFetching';
  if (progress >= 90) return 'stageSaving';
  if (progress >= 85) return 'stageChecking';
  if (progress >= 55) return 'stageCollecting';
  if (progress >= 28) return 'stageRendering';
  if (progress >= 20) return 'stageReading';
  if (progress >= 10) return 'stageFetching';
  return 'stageSearching';
}

export function failureMeta(error: any, method: string, url = ''): ExtractionMeta {
  const code = String(error?.code || (error?.status ? `http_${error.status}` : ''));
  const message = String(error?.message || error || '');
  // Backend failures carry extraction metadata (site/adapter/status/missing/
  // warnings) on the error body and on failed jobs — keep it, so the failure
  // panel shows what the server actually found instead of a generic guess.
  const meta = (error?.extraction && typeof error.extraction === 'object')
    ? error.extraction : null;
  if (meta) {
    const normalized = normalizeExtraction({extraction: meta}, method);
    const status = FAILURE_STATUSES.includes(normalized.status)
      ? normalized.status
      : classifyErrorCode(String(meta.error_code || code),
          String(meta.error_message || message));
    const detail = String(meta.error_message || message);
    return {
      ...normalized,
      site: normalized.site || hostnameOf(url),
      method: normalized.method || method,
      status,
      missing: Array.isArray(meta.missing) ? normalized.missing
        : [...EXPECTED_FIELDS],
      error_code: String(meta.error_code || code),
      error_message: [detail, error?.fix && !detail.includes(error.fix)
        ? error.fix : ''].filter(Boolean).join(' '),
      block_type: String(meta.block_type || normalized.block_type || ''),
    };
  }
  return {
    site: hostnameOf(url), adapter: '', method,
    status: classifyErrorCode(code, message),
    fields_count: 0, photos_count: 0, missing: [...EXPECTED_FIELDS],
    conflicts: [], error_code: code,
    error_message: [message, error?.fix].filter(Boolean).join(' '), warnings: [],
    block_type: String(error?.block_type || ''),
  };
}

// --- Manual entry -----------------------------------------------------------
// Price accepts plain numbers and the way people here actually write them:
// "2.5 crore", "85 lakh" (also crores/lacs and the Urdu words). Anything
// else is rejected with a clear inline message, never silently sent.
const PRICE_MULTIPLIERS: Record<string, number> = {
  crore: 1e7, crores: 1e7, 'کروڑ': 1e7,
  lakh: 1e5, lakhs: 1e5, lac: 1e5, lacs: 1e5, 'لاکھ': 1e5,
};
export const MANUAL_PRICE_MAX = 1e15;
export const MANUAL_AREA_MAX = 1e9;
export const MANUAL_COUNT_MAX = 1000;

export function parseManualPrice(input: unknown): number | null {
  const text = String(input ?? '').trim().replace(/,/g, '');
  if (!text) return null;
  const m = text.match(/^(\d+(?:\.\d+)?)\s*([a-zA-Z\u0600-\u06FF]+)?$/);
  if (!m) return null;
  const mult = m[2] ? PRICE_MULTIPLIERS[m[2].toLowerCase()] : 1;
  if (!mult) return null;
  const value = Number(m[1]) * mult;
  return Number.isFinite(value) && value > 0 && value <= MANUAL_PRICE_MAX
    ? value : null;
}

/** Positive decimal (area / covered area), commas allowed. Null if invalid. */
export function parseManualPositive(input: unknown): number | null {
  const text = String(input ?? '').trim().replace(/,/g, '');
  if (!/^\d+(?:\.\d+)?$/.test(text)) return null;
  const value = Number(text);
  return Number.isFinite(value) && value > 0 && value <= MANUAL_AREA_MAX
    ? value : null;
}

/** Non-negative whole number (rooms, floors, parking). Null if invalid. */
export function parseManualCount(input: unknown): number | null {
  const text = String(input ?? '').trim();
  if (!/^\d+$/.test(text)) return null;
  const value = Number(text);
  return value <= MANUAL_COUNT_MAX ? value : null;
}

/** Features/amenities/nearby typed by hand: one per line or comma separated. */
export function splitManualList(input: unknown): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const part of String(input ?? '').split(/[\n,]+/)) {
    const v = part.trim();
    if (v && !seen.has(v.toLowerCase())) { seen.add(v.toLowerCase()); out.push(v); }
  }
  return out.slice(0, 50);
}

// --- Browser-assisted capture ---------------------------------------------

export type PhotoFailure = {url: string; reason: string};

export type Capture = {
  source_url: string; title: string; html?: string; text?: string;
  image_urls: string[]; image_data?: string[];
  photo_failures?: PhotoFailure[]; captured_at: string;
};

/** Honest per-photo failures from the bookmarklet: which photo could not
 * be copied in the browser, and why (plain reason code). Never invented:
 * absent/malformed entries are dropped, not guessed. */
export function normalizePhotoFailures(raw: any): PhotoFailure[] {
  if (!Array.isArray(raw)) return [];
  const out: PhotoFailure[] = [];
  for (const item of raw) {
    const url = typeof item === 'string' ? item
      : String(item?.url || item?.src || '');
    if (!/^https?:\/\//i.test(url)) continue;
    const reason = String(item?.reason || item?.error || 'fetch_failed')
      .trim().slice(0, 80) || 'fetch_failed';
    out.push({url, reason});
    if (out.length >= 40) break;
  }
  return out;
}

export function parseCapture(input: string | any): Capture {
  let raw: any = input;
  if (typeof input === 'string') {
    try { raw = JSON.parse(input); } catch { throw new Error('captureInvalidJson'); }
  }
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    throw new Error('captureInvalidJson');
  }
  const html = typeof raw.html === 'string' ? raw.html : undefined;
  const text = typeof (raw.text ?? raw.content) === 'string'
    ? (raw.text ?? raw.content) : undefined;
  const imgs = raw.image_urls ?? raw.images ?? raw.imageUrls ?? [];
  const image_urls = (Array.isArray(imgs) ? imgs : [])
    .map((x: any) => (typeof x === 'string' ? x : x?.url || x?.src || ''))
    .filter((x: string) => /^https?:\/\//i.test(x)).slice(0, 60);
  if (!html?.trim() && !text?.trim() && !image_urls.length) {
    throw new Error('captureEmpty');
  }
  // image_data stays aligned with image_urls: entry i is the copied bytes
  // for image_urls[i], or '' when that photo could not be copied (the
  // reason is in photo_failures). Filtering empties out would silently
  // attach one photo's bytes to another photo's link.
  const rawData = Array.isArray(raw.image_data) ? raw.image_data : [];
  const aligned = image_urls.length
    ? image_urls.map((_, i) => (typeof rawData[i] === 'string'
        && rawData[i].startsWith('data:image/') ? rawData[i] : ''))
    : rawData.filter((u: any) => typeof u === 'string'
        && u.startsWith('data:image/')).slice(0, 60);
  return {
    source_url: String(raw.source_url || raw.url || ''),
    title: String(raw.title || ''),
    ...(html ? {html} : {}),
    ...(text ? {text} : {}),
    image_urls,
    image_data: aligned,
    photo_failures: normalizePhotoFailures(
      raw.photo_failures ?? raw.photoFailures),
    captured_at: String(raw.captured_at || raw.capturedAt || new Date().toISOString()),
  };
}

export const captureRequest = (c: Capture) => ({
  source_url: c.source_url, title: c.title,
  ...(c.html ? {html: c.html} : {}),
  ...(c.text ? {text: c.text} : {}),
  image_urls: c.image_urls, image_data: c.image_data || [],
  photo_failures: c.photo_failures || [], captured_at: c.captured_at,
});

/**
 * One-click capture bookmarklet. On the listing page the user already
 * opened (a legitimate visit), one click: expands Read-More sections,
 * scrolls so lazy photos load, collects the rendered page + photo links
 * + photo bytes the browser can read, then hands it to the app tab via
 * postMessage. The app (signed in) imports it with its own session — no
 * credentials are embedded, prompted for, or stored on the listing site.
 * The handoff is acknowledged: the bookmarklet re-posts until the app
 * tab confirms receipt (a slow-loading app tab must not lose the
 * capture behind a false success message); only when no ack arrives
 * does a capture JSON file download as fallback.
 *
 * Real-PC failure this ordering fixes (Edge, Zameen, "nothing is
 * happening"): the old code showed no feedback at all until the very
 * end and called window.open only after expand + scroll + up to 30
 * sequential, untimed image fetches. By then the click's user gesture
 * had expired, so Edge's popup blocker silently returned null; one
 * hanging image fetch also stalled it forever with no message. Now,
 * synchronously in the click, before any await: a visible progress
 * banner appears on the listing page and the app tab is opened while
 * the gesture is still valid. Every later stage updates the banner,
 * image fetches are timed and batched, and any handoff failure ends
 * in a red banner plus an automatic capture-file download and a
 * clickable download link in the banner (in case the automatic
 * download is blocked too). It is never silent.
 */
export type BookmarkletLabels = {
  working: string; openingApp: string; popupBlocked: string;
  collecting: string; sending: string; sent: string;
  downloadReady: string; downloadBtn: string; failed: string;
  close: string; already: string; photos: string; sentPhotosFailed: string;
};

const BOOKMARKLET_LABELS_EN: BookmarkletLabels = {
  working: 'Brochures: working — do not close this tab…',
  openingApp: 'Brochures: app tab opened. Collecting this listing — keep this tab open…',
  popupBlocked: 'Brochures: Edge blocked the app tab (pop-up blocker). Still collecting — a capture file will download at the end; upload it in the app. To fix: allow pop-ups for this site in Edge settings.',
  collecting: 'Brochures: collecting details and photos…',
  sending: 'Brochures: sending to the app tab…',
  sent: 'Listing sent to the app. Switch to the app tab and check the details — everything was collected automatically.',
  downloadReady: 'The app tab did not confirm receipt (the pop-up may have been blocked). Capture file downloaded: listing-capture.json — if no download started, click the download link here. Then open the app, go to Create Brochure, choose the capture tab, and upload that file.',
  downloadBtn: 'Download listing-capture.json',
  failed: 'Could not send this page to the app.',
  close: 'Close',
  already: 'Brochures: already working — please wait…',
  photos: 'Brochures: {{count}} property photos found. Copying them…',
  sentPhotosFailed: '{{count}} photo(s) could not be copied here; their links were sent so the app can try.',
};

export function buildBookmarkletCode(
    appOrigin: string, labels?: Partial<BookmarkletLabels>): string {
  const origin = JSON.stringify(String(appOrigin || '').replace(/\/$/, ''));
  const labelJson = JSON.stringify({...BOOKMARKLET_LABELS_EN, ...(labels || {})});
  const body = `(()=>{var L=${labelJson};
var old=document.getElementById('brochure-capture-banner');
if(old){if(old.firstChild)old.firstChild.textContent=L.already;return;}
var banner=document.createElement('div');banner.id='brochure-capture-banner';
banner.setAttribute('role','status');
banner.style.cssText='position:fixed;top:0;left:0;right:0;z-index:2147483647;background:#1c1917;color:#fff7ed;font:600 16px/1.45 system-ui,Arial,sans-serif;padding:14px 48px 14px 16px;box-shadow:0 4px 24px rgba(0,0,0,.45)';
var msg=document.createElement('span');msg.textContent=L.working;banner.appendChild(msg);
var closeBtn=document.createElement('button');closeBtn.type='button';closeBtn.textContent='\\u00d7';
closeBtn.setAttribute('aria-label',L.close);
closeBtn.style.cssText='position:absolute;top:6px;right:10px;background:transparent;border:0;color:inherit;font-size:24px;cursor:pointer;line-height:1';
closeBtn.onclick=function(){if(banner._url)URL.revokeObjectURL(banner._url);banner.remove();};
banner.appendChild(closeBtn);
(document.body||document.documentElement).appendChild(banner);
var say=function(text,bg){msg.textContent=text;if(bg)banner.style.background=bg;};
var appWin=null;
try{appWin=window.open(${origin}+'/create?mode=bookmarklet','brochureCapture');}catch(e){appWin=null;}
if(appWin){say(L.openingApp);try{window.focus();}catch(e){}}
else{say(L.popupBlocked,'#7f1d1d');}
var payload=null;
var MAX_PHOTOS=20,MAX_PHOTO_BYTES=5000000,MAX_TOTAL_BYTES=40000000,MIN_PHOTO_WIDTH=400;
var run=async function(){try{
var wait=function(ms){return new Promise(function(r){setTimeout(r,ms)})};
var wanted=/^(read more|show more|see more|view more|load more|more details|show all|view all|expand|مزید|مزید دیکھیں|اور دیکھیں)\\b/i;
for(var round=0;round<3;round++){var clicked=0;
document.querySelectorAll('summary,button,[aria-expanded="false"]').forEach(function(el){
if(clicked>=25)return;var txt=(el.innerText||el.textContent||'').trim();
if(!txt||txt.length>40||!wanted.test(txt))return;
if(el.tagName==='BUTTON'&&(el.type==='submit'||el.closest('form')))return;if(el.getAttribute&&el.getAttribute('href'))return;
try{el.click();clicked++}catch(e){}});
document.querySelectorAll('details:not([open])').forEach(function(d){d.open=true;clicked++});
if(!clicked)break;await wait(700);}
var H=document.body?document.body.scrollHeight:0;
for(var y=0;y<H&&y<12000;y+=1000){window.scrollTo(0,y);await wait(250);}
window.scrollTo(0,0);await wait(400);
say(L.collecting);
/* --- Pick only real property photos -----------------------------------
   A photo qualifies when it is shown large (rendered width >= 400, or a
   large box on screen) or its real file is at least 400px wide, and it
   is not an icon/logo/avatar/map/ad or a similar-listing thumbnail.
   Gallery / main-photo context is preferred when ranking. */
var BAD_CONTEXT=/(similar|related|recommend|you-may|other-propert|more-propert|nearby-propert|listing-card|property-card|search-result|header|footer|navbar|site-nav|main-menu|sidebar|advert|sponsor|promo-banner|agent-card|agent-photo|avatar|profile-pic|profile-photo|user-photo|logo|site-icon|sprite|google-map|street-?view|map-container|qr-code|social-share|share-buttons)/i;
var BAD_FILE=/(logo|icon|sprite|avatar|profile|agent|map|marker|map-pin|qr[-_]?code|placeholder|blank|loading|spinner|badge|favicon|whatsapp|facebook|instagram|twitter|youtube|play[-_]?button|arrow|chevron|star[-_]?rating|watermark[-_]?sample)/i;
var GALLERY_CONTEXT=/(gallery|slider|carousel|swiper|slick|lightbox|photo|image|media|hero|main-photo|property-images|listing-images|thumbnails)/i;
var contextOf=function(el){var parts=[],node=el;
for(var d=0;node&&d<6;d++){parts.push(node.className&&node.className.baseVal!==undefined?node.className.baseVal:(node.className||''));
parts.push(node.id||'');if(node.getAttribute){parts.push(node.getAttribute('role')||'');parts.push(node.getAttribute('aria-label')||'');}
node=node.parentElement;}
return parts.join(' ');};
var absUrl=function(u){try{return new URL(u,location.href).href;}catch(e){return '';}};
var widthHint=function(u){var m=String(u).match(/[?&](?:w|width)=(\\d{2,5})\\b/i)||String(u).match(/[-_/](\\d{3,5})x\\d{2,5}\\b/)||String(u).match(/[-_](\\d{3,5})w\\b/i);
return m?parseInt(m[1],10):0;};
var parseSrcset=function(ss){var out=[];if(!ss)return out;
String(ss).split(',').forEach(function(part){var bits=part.trim().split(/\\s+/);
if(!bits[0])return;var w=0;if(bits[1]){var m=bits[1].match(/^(\\d+(?:\\.\\d+)?)(w|x)$/);
if(m)w=m[2]==='w'?parseFloat(m[1]):parseFloat(m[1])*1000;}
out.push({url:bits[0],w:w});});
return out;};
var largestSrcsetUrl=function(ss){var list=parseSrcset(ss);if(!list.length)return '';
list.sort(function(a,b){return (b.w||widthHint(b.url))-(a.w||widthHint(a.url));});
return list[0].url;};
var variantKey=function(u){try{var parsed=new URL(u);
['w','h','width','height','resize','fit','crop','quality','q','format','auto','dpr','blur','sat','cs'].forEach(function(k){parsed.searchParams.delete(k);});
var path=parsed.pathname.toLowerCase()
.replace(/[-_/](thumb|thumbnail|small|medium|large|big|full|original|preview|mini|tiny|square|detail)(?=[-_./]|$)/g,'')
.replace(/[-_/]\\d{2,5}x\\d{2,5}(?=[-_./]|$)/g,'')
.replace(/[-_]\\d{3,5}w(?=[-_./]|$)/g,'');
return parsed.origin+path+'?'+parsed.searchParams.toString();
}catch(e){return String(u).toLowerCase();}};
var candidates=[];
var consider=function(rawUrl,el,extraScore,knownWidth){
var u=absUrl(rawUrl||'');if(!/^https?:/i.test(u))return;
if(/\\.(svg|ico)(\\?|#|$)/i.test(u))return;
var file=u.split(/[?#]/)[0].split('/').pop()||'';
if(BAD_FILE.test(file))return;
var ctx=el?contextOf(el):'';
var alt=el?(el.getAttribute&&el.getAttribute('alt')||''):''; 
if(BAD_CONTEXT.test(ctx)||BAD_FILE.test(alt))return;
var rect=el&&el.getBoundingClientRect?el.getBoundingClientRect():{width:0,height:0};
var clientW=Math.round(rect.width||(el&&el.clientWidth)||0);
var clientH=Math.round(rect.height||(el&&el.clientHeight)||0);
var naturalW=(el&&el.naturalWidth)||0,naturalH=(el&&el.naturalHeight)||0;
var largeClient=clientW>=MIN_PHOTO_WIDTH||(clientW>=320&&clientH>=240);
var largeFile=naturalW>=MIN_PHOTO_WIDTH||(naturalW>=300&&naturalH>=600)||widthHint(u)>=MIN_PHOTO_WIDTH||(knownWidth||0)>=MIN_PHOTO_WIDTH;
var gallery=GALLERY_CONTEXT.test(ctx);
if(el&&!largeClient&&!largeFile&&!(gallery&&naturalW===0&&clientW>=160))return;
if(clientW>=MIN_PHOTO_WIDTH&&clientH>0&&clientH<120&&clientW/clientH>6&&!gallery)return;
var score=(extraScore||0)+(gallery?50:0);
if(/(hero|main-photo|cover-photo|featured)/i.test(ctx))score+=30;
score+=Math.min(clientW,1200)/40+Math.min(naturalW,widthHint(u)||0,1600)/80;
candidates.push({url:u,el:(el&&el.tagName==='IMG')?el:null,score:score,
order:candidates.length,hint:widthHint(u),naturalW:naturalW,clientW:clientW});};
document.querySelectorAll('img').forEach(function(img){
var urls=[],knownW=0;
var noteSrcset=function(ss){var bestW=0;
parseSrcset(ss).forEach(function(v){if(v.w>bestW)bestW=v.w;if(v.w>knownW)knownW=v.w;});
var best=largestSrcsetUrl(ss);if(best)urls.push({url:best,eff:Math.max(bestW,widthHint(best)),prio:3});};
var pic=img.closest?img.closest('picture'):null;
if(pic)pic.querySelectorAll('source').forEach(function(srcEl){noteSrcset(srcEl.getAttribute('srcset'));});
noteSrcset(img.getAttribute('srcset'));
[['data-full',9999],['data-original',9999],['data-zoom',9000],['data-large',5000],
 ['data-src',0],['data-lazy-src',0]].forEach(function(pair){
var v=img.getAttribute(pair[0]);
if(v)urls.push({url:v,eff:Math.max(pair[1],widthHint(v)),prio:pair[1]?4:2});});
if(img.currentSrc)urls.push({url:img.currentSrc,eff:Math.max(widthHint(img.currentSrc),img.naturalWidth||0),prio:1});
if(img.src)urls.push({url:img.src,eff:widthHint(img.src),prio:0});
/* Largest variant only: prefer the widest known variant of this one
   photo (srcset descriptor, size hint, or a data-large/full link)
   instead of sending every size of it — and never let a small src
   thumbnail beat the large variant the page itself offers. */
urls.sort(function(a,b){return b.eff-a.eff||b.prio-a.prio;});
if(urls[0])consider(urls[0].url,img,0,Math.max(knownW,urls[0].eff>=5000?urls[0].eff:0));});
document.querySelectorAll('[class*="gallery"] *,[class*="slider"] *,[class*="carousel"] *,[class*="hero"] *').forEach(function(el){
if(el.tagName==='IMG')return;
try{var bg=window.getComputedStyle(el).backgroundImage||'';
var m=bg.match(/url\\(["']?(https?:[^"')]+)["']?\\)/i);
if(m)consider(m[1],el,5);}catch(e){}});
var og=document.querySelector('meta[property="og:image"]');
if(og&&og.content)consider(og.content,null,20);
/* Dedupe variant-ish URLs (same photo, different size/quality params),
   keeping the best-ranked, widest variant. */
var byVariant={};
candidates.forEach(function(c){var key=variantKey(c.url);var prev=byVariant[key];
if(!prev||c.score>prev.score||(c.score===prev.score&&c.hint>prev.hint))byVariant[key]=c;});
var selected=Object.keys(byVariant).map(function(k){return byVariant[k];});
selected.sort(function(a,b){return b.score-a.score||a.order-b.order;});
selected=selected.slice(0,MAX_PHOTOS);
if(L.photos)say(L.photos.replace('{{count}}',String(selected.length)));
/* --- Copy photo bytes in this page ------------------------------------
   fetch first (CORS), then canvas from the already-loaded photo, then a
   crossOrigin reload. Every failure is recorded honestly with its link
   and reason; image_data[i] always belongs to image_urls[i] ('' when
   that photo could not be copied). */
var photoFailures=[],imageData=selected.map(function(){return '';});
var totalBytes=0,deadline=Date.now()+45000;
var blobToDataUrl=function(b){return new Promise(function(res){
var fr=new FileReader();fr.onload=function(){res(String(fr.result||''))};
fr.onerror=function(){res('')};fr.readAsDataURL(b);});};
var canvasDataUrl=function(source,w,h){return new Promise(function(res){
try{if(!w||!h){res('');return;}
var scale=Math.min(1,2048/Math.max(w,h));
var canvas=document.createElement('canvas');
canvas.width=Math.max(1,Math.round(w*scale));canvas.height=Math.max(1,Math.round(h*scale));
var ctx2=canvas.getContext('2d');if(!ctx2){res('');return;}
ctx2.fillStyle='#ffffff';ctx2.fillRect(0,0,canvas.width,canvas.height);
ctx2.drawImage(source,0,0,canvas.width,canvas.height);
if(canvas.toBlob){canvas.toBlob(function(b){if(!b){res('');return;}
blobToDataUrl(b).then(res);},'image/jpeg',0.88);}
else{res(canvas.toDataURL('image/jpeg',0.88));}
}catch(e){res('');}});};
var reloadCrossOrigin=function(u){return new Promise(function(res){
var done=false;var finish=function(v){if(!done){done=true;res(v);}};
var img=new Image();img.crossOrigin='anonymous';
var timer=setTimeout(function(){finish('');},6000);
img.onload=function(){clearTimeout(timer);
canvasDataUrl(img,img.naturalWidth,img.naturalHeight).then(finish);};
img.onerror=function(){clearTimeout(timer);finish('');};
img.src=u;});};
var acceptDataUrl=function(index,u,dataUrl,byteSize){
if(!dataUrl)return 'fetch_failed';
if(byteSize>MAX_PHOTO_BYTES)return 'too_large';
if(totalBytes+dataUrl.length>MAX_TOTAL_BYTES)return 'total_limit';
totalBytes+=dataUrl.length;imageData[index]=dataUrl;return '';};
var copyPhoto=async function(c,index){
var u=c.url,reason='fetch_failed';
if(Date.now()>deadline)return 'timeout';
try{var ctl=('AbortController' in window)?new AbortController():null;
var timer=ctl?setTimeout(function(){ctl.abort();},6000):0;
var r=await fetch(u,{credentials:'omit',mode:'cors',signal:ctl?ctl.signal:undefined});
if(timer)clearTimeout(timer);
if(!r.ok){reason='http_'+r.status;}
else{var declared=parseInt(r.headers&&r.headers.get?r.headers.get('content-length')||'0':'0',10);
if(declared>MAX_PHOTO_BYTES){reason='too_large';}
else{var b=await r.blob();
if(!b.type||b.type.indexOf('image/')!==0){reason='not_image';}
else if(b.size>MAX_PHOTO_BYTES){reason='too_large';}
else{var dims=null;
if(window.createImageBitmap){try{var bmp=await createImageBitmap(b);
dims={w:bmp.width,h:bmp.height};if(bmp.close)bmp.close();}catch(e){dims=null;}}
if(dims&&dims.w<MIN_PHOTO_WIDTH&&dims.h<MIN_PHOTO_WIDTH){return 'too_small';}
var dataUrl=await blobToDataUrl(b);
reason=acceptDataUrl(index,u,dataUrl,b.size);
if(!reason)return '';}}}}
catch(e){reason=(e&&e.name==='AbortError')?'timeout':'fetch_failed';}
/* Canvas fallback: the photo already on screen, then a fresh
   crossOrigin load. A tainted canvas throws and is reported, not hidden. */
if(c.el&&c.el.complete&&c.el.naturalWidth){
var fromPage=await canvasDataUrl(c.el,c.el.naturalWidth,c.el.naturalHeight);
if(fromPage){var r1=acceptDataUrl(index,u,fromPage,Math.round(fromPage.length*3/4));
if(!r1)return '';reason=r1;}}
if(Date.now()<=deadline){
var reloaded=await reloadCrossOrigin(u);
if(reloaded){var r2=acceptDataUrl(index,u,reloaded,Math.round(reloaded.length*3/4));
if(!r2)return '';reason=r2;}
else if(reason==='fetch_failed'){reason='canvas_blocked';}}
return reason;};
for(var k=0;k<selected.length;k+=4){
await Promise.all(selected.slice(k,k+4).map(async function(c,off){
var index=k+off;var reason=await copyPhoto(c,index);
if(reason)photoFailures.push({url:c.url,reason:reason});}));}
/* Too-small / not-a-photo links are dropped from image_urls (they were
   never property photos); other failures keep their link so the app can
   still try it, with '' bytes aligned and the reason recorded. */
var dropUrls={};photoFailures.forEach(function(f){
if(f.reason==='too_small'||f.reason==='not_image')dropUrls[f.url]=1;});
var finalUrls=[],finalData=[];
selected.forEach(function(c,i){if(dropUrls[c.url])return;
finalUrls.push(c.url);finalData.push(imageData[i]||'');});
payload={source_url:location.href,title:document.title||'',
text:((document.body&&document.body.innerText)||'').slice(0,300000),
html:document.documentElement.outerHTML.slice(0,1800000),
image_urls:finalUrls,image_data:finalData,photo_failures:photoFailures,
captured_at:new Date().toISOString()};
var captureId='cap-'+Date.now()+'-'+Math.random().toString(36).slice(2,10);
payload.capture_id=captureId;
var acked=false;
var onAck=function(e){if(e.origin===${origin}&&e.data&&e.data.type==='brochure-capture-ack'&&e.data.id===captureId)acked=true;};
window.addEventListener('message',onAck);
if(appWin&&!appWin.closed){say(L.sending);
for(var t=0;t<40&&!acked;t++){
try{appWin.postMessage({type:'brochure-capture',id:captureId,payload:payload},${origin})}catch(e){}
await wait(500);}}
window.removeEventListener('message',onAck);
var sent=acked;
if(sent){var sentText=L.sent;
if(photoFailures.length&&L.sentPhotosFailed)sentText+=' '+L.sentPhotosFailed.replace('{{count}}',String(photoFailures.length));
say(sentText,'#14532d');try{appWin.focus();}catch(e){}return;}
downloadCapture(L.downloadReady);
}catch(e){if(payload){downloadCapture(L.failed+' '+e);}
else{say(L.failed+' '+e,'#7f1d1d');banner.setAttribute('role','alert');}}};
function downloadCapture(reason){
try{var blob=new Blob([JSON.stringify(payload)],{type:'application/json'});
var url=URL.createObjectURL(blob);banner._url=url;
var a=document.createElement('a');a.href=url;a.download='listing-capture.json';
a.textContent=L.downloadBtn;
a.style.cssText='display:inline-block;margin-inline-start:12px;color:#fff;background:#b45309;padding:6px 14px;border-radius:8px;text-decoration:underline';
banner.appendChild(a);
say(reason,'#7f1d1d');banner.setAttribute('role','alert');
try{a.click();}catch(e){}
}catch(e2){say(reason+' '+L.failed+' '+e2,'#7f1d1d');banner.setAttribute('role','alert');}}
run();})()`;
  return 'javascript:' + encodeURIComponent(body).replace(/'/g, '%27');
}

/**
 * Validate a capture handoff message in the app tab. The sender is the
 * listing page the user clicked the bookmarklet on, so its origin cannot
 * be allow-listed — but it must be a real http(s) origin and it must
 * match the origin of the capture's own source_url, so a page cannot
 * hand over a capture claiming to come from a different site.
 */
export function validateCaptureMessage(e: {origin?: string; data?: any}):
    {id: string; payload: any} | null {
  const d = e?.data;
  if (!d || d.type !== 'brochure-capture' || !d.payload) return null;
  let origin: URL;
  try { origin = new URL(String(e.origin || '')); } catch { return null; }
  if (origin.protocol !== 'http:' && origin.protocol !== 'https:') return null;
  const source = String(d.payload.source_url || d.payload.url || '');
  if (source) {
    let sourceOrigin = '';
    try { sourceOrigin = new URL(source).origin; } catch { return null; }
    if (sourceOrigin !== origin.origin) return null;
  }
  return {id: String(d.id || d.payload.capture_id || ''), payload: d.payload};
}

// --- Capture receiver queue (App root) ------------------------------------
// Real-PC failure (Edge, 2026-12-26): the bookmarklet opened
// /create?mode=bookmarklet in a browser with no saved login. The only
// message listener lived inside the lazy Create page, but the App auth
// guard redirected to /login before that page ever mounted, and after
// sign-in /login sent the user to the dashboard. No ack ever reached the
// listing tab, so it showed the red banner and downloaded a file.
// Fix: the App root registers the receiver before splash/auth routing,
// acks at once, queues the payload, and navigates to Create. The queue
// survives the login redirect (sessionStorage when it fits, in-memory
// when the photos make it too large for storage quota).
export const CAPTURE_QUEUE_KEY = 'app_capture_queue_v1';
export const CAPTURE_QUEUED_EVENT = 'brochure-capture-queued';
export const RETURN_PATH_KEY = 'app_return_path';
/** sessionStorage quota is ~5MB of text; stay safely under it. */
export const CAPTURE_SESSION_MAX_CHARS = 3500000;

export type QueuedCapture = {
  id: string; payload: any; queued_at: string;
  stored: 'session' | 'memory';
};

let memoryQueue: QueuedCapture | null = null;

type StorageLike = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;
const defaultStorage = (): StorageLike | null => {
  try { return sessionStorage; } catch { return null; }
};

export function queueCapture(
    id: string, payload: any,
    storage: StorageLike | null = defaultStorage()): QueuedCapture {
  const entry: QueuedCapture = {
    id, payload, queued_at: new Date().toISOString(), stored: 'memory',
  };
  let serialized = '';
  try { serialized = JSON.stringify(entry); } catch { serialized = ''; }
  if (storage && serialized && serialized.length <= CAPTURE_SESSION_MAX_CHARS) {
    try {
      storage.setItem(CAPTURE_QUEUE_KEY, serialized);
      entry.stored = 'session';
      memoryQueue = null;
      return entry;
    } catch { /* quota / private mode: keep it in memory below */ }
  }
  // Too large (or storage refused): keep the only copy in memory and
  // clear any stale session entry so an old capture cannot resurface.
  memoryQueue = entry;
  try { storage?.removeItem(CAPTURE_QUEUE_KEY); } catch { /* ignore */ }
  return entry;
}

export function peekQueuedCapture(
    storage: StorageLike | null = defaultStorage()): QueuedCapture | null {
  if (memoryQueue) return memoryQueue;
  try {
    const raw = storage?.getItem(CAPTURE_QUEUE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object' || !parsed.payload) return null;
    return {...parsed, id: String(parsed.id || ''), stored: 'session'};
  } catch { return null; }
}

/** Take the queued capture exactly once (Create imports it, then it is gone). */
export function takeQueuedCapture(
    storage: StorageLike | null = defaultStorage()): QueuedCapture | null {
  const entry = peekQueuedCapture(storage);
  memoryQueue = null;
  try { storage?.removeItem(CAPTURE_QUEUE_KEY); } catch { /* ignore */ }
  return entry;
}

export function clearQueuedCapture(
    storage: StorageLike | null = defaultStorage()): void {
  memoryQueue = null;
  try { storage?.removeItem(CAPTURE_QUEUE_KEY); } catch { /* ignore */ }
}

/** Only same-app paths may be restored after sign-in (no open redirect). */
export function safeReturnPath(path: unknown): string {
  const value = String(path || '');
  if (!value.startsWith('/') || value.startsWith('//')) return '';
  // Never restore to auth/onboarding/dashboard: the guard runs on every
  // render, and remembering those would overwrite the real destination
  // (e.g. /create?mode=bookmarklet) while passing through sign-in.
  if (value === '/') return '';
  if (/^\/(login|register|reset|onboarding|share)(\?|#|$)/.test(value)) return '';
  return value;
}

export function rememberReturnPath(
    path: string,
    storage: StorageLike | null = defaultStorage()): string {
  const safe = safeReturnPath(path);
  if (safe) {
    try { storage?.setItem(RETURN_PATH_KEY, safe); } catch { /* ignore */ }
  }
  return safe;
}

export function peekReturnPath(
    storage: StorageLike | null = defaultStorage()): string {
  try { return safeReturnPath(storage?.getItem(RETURN_PATH_KEY)); }
  catch { return ''; }
}

export function takeReturnPath(
    storage: StorageLike | null = defaultStorage()): string {
  const value = peekReturnPath(storage);
  try { storage?.removeItem(RETURN_PATH_KEY); } catch { /* ignore */ }
  return value;
}

/**
 * App-root receiver: validate, ack immediately (the listing tab stops
 * re-posting and shows success only on this ack), queue the payload so
 * splash / sign-in / onboarding cannot lose it, then go to Create.
 * Returns null for anything that is not a valid capture message, so a
 * bad payload gets no ack and the bookmarklet falls back to its file.
 */
export function handleCaptureMessage(
    e: {origin?: string; data?: any; source?: any},
    opts: {
      navigate?: (path: string) => void;
      storage?: StorageLike | null;
    } = {}): QueuedCapture | null {
  const msg = validateCaptureMessage(e);
  if (!msg) return null;
  try { parseCapture(msg.payload); } catch { return null; }
  const ack = () => {
    try {
      e.source?.postMessage(
        {type: 'brochure-capture-ack', id: msg.id}, e.origin);
    } catch { /* sender tab may already be closed */ }
  };
  const existing = peekQueuedCapture(opts.storage);
  if (msg.id && existing && existing.id === msg.id) {
    ack(); // re-post of the capture already queued: ack, keep one copy
    return existing;
  }
  ack();
  const entry = queueCapture(msg.id, msg.payload, opts.storage);
  rememberReturnPath('/create?mode=bookmarklet', opts.storage);
  try {
    window.dispatchEvent(new CustomEvent(CAPTURE_QUEUED_EVENT,
      {detail: {id: entry.id}}));
  } catch { /* non-browser test environment */ }
  opts.navigate?.('/create?mode=bookmarklet');
  return entry;
}

// --- Flow gating / drafts / edit state -------------------------------------

/**
 * The create flow has 4 plain steps:
 * 0 Add property → 1 Check details → 2 Choose design → 3 Download.
 * Steps beyond Check details require attestation — stepper included.
 */
export const CREATE_STEPS = ['stepAddProperty', 'stepCheckDetails', 'stepChooseDesign', 'downloadStep'] as const;

export function canGoToStep(step: number, hasProperty: boolean, attested: boolean): boolean {
  if (step === 0) return true;
  if (step < 0 || step >= CREATE_STEPS.length || !hasProperty) return false;
  return step === 1 || attested;
}

/** Drafts saved by the old 7-step flow map onto the 4-step flow. */
export function mapLegacyStep(step: number): number {
  const map = [0, 1, 1, 1, 2, 2, 3];
  return map[Math.min(Math.max(Math.trunc(step) || 0, 0), map.length - 1)];
}

// --- Check-details field states -------------------------------------------
// 'missing': the reader found nothing — the user fills it in (never prefilled
// with an invented value). 'check': found, but low confidence — the user
// should confirm it. 'ok': found with good confidence or already verified.
export type FieldCheckState = 'missing' | 'check' | 'ok';

export function fieldCheckState(field: any): FieldCheckState {
  if (!filled(field)) return 'missing';
  if (field?.verified_by_user) return 'ok';
  const c = field?.confidence;
  if (c != null && (c <= 1 ? c : c / 100) < 0.8) return 'check';
  return 'ok';
}

/** Expected fields the reader could not find, in display order. */
export function missingFieldCards(property: any): string[] {
  return missingFields(property);
}

export function fieldStateCounts(property: any): {missing: number; check: number; ok: number} {
  const fields = property?.fields || {};
  let missing = 0, check = 0, ok = 0;
  for (const k of expectedFieldsFor(property)) {
    const st = fieldCheckState(fields[k]);
    if (st === 'missing') missing++; else if (st === 'check') check++; else ok++;
  }
  return {missing, check, ok};
}

// --- Photo cleaning (watermark) state --------------------------------------
// Backend contract (workstream C): image objects may carry clean_status
// (none|pending|cleaned|flagged|kept_original), clean_confidence (0..1),
// cleaned_url, original_url, rights_status
// (own|partner|permission|licensed|unknown). Everything here is defensive:
// absent fields mean "not cleaned yet" and the UI falls back gracefully.
export type CleanStatus = 'none' | 'pending' | 'cleaned' | 'flagged' | 'kept_original' | 'failed';
export type CleanChoice = 'cleaned' | 'original';

export const RIGHTS_OPTIONS = ['own', 'partner', 'permission', 'licensed', 'unknown'] as const;

// The server reports intermediate states while a clean runs (pending,
// cleaning, detecting, ...). Anything that is not a settled state means
// "still working" — the UI keeps polling and shows progress.
const SETTLED_CLEAN: readonly string[] = ['none', 'cleaned', 'flagged', 'kept_original', 'failed'];

export function isCleanBusy(img: any): boolean {
  const s = String(img?.clean_status || 'none');
  return !SETTLED_CLEAN.includes(s);
}

export function cleanStatusOf(img: any): CleanStatus {
  if (isCleanBusy(img)) return 'pending';
  const s = String(img?.clean_status || 'none');
  return (SETTLED_CLEAN as readonly string[]).includes(s) ? (s as CleanStatus) : 'none';
}

export function isFlagged(img: any): boolean {
  return cleanStatusOf(img) === 'flagged';
}

export function cleanConfidencePct(img: any): number | null {
  const c = img?.clean_confidence;
  if (c == null || isNaN(Number(c))) return null;
  const v = Number(c);
  return Math.round(v <= 1 ? v * 100 : v);
}

/** Which file the brochure should show for this image right now. */
export function cleanDisplayUrl(img: any, choice?: CleanChoice): string {
  const status = cleanStatusOf(img);
  const useCleaned = choice ? choice === 'cleaned' : status === 'cleaned';
  if (useCleaned && img?.cleaned_url) return img.cleaned_url;
  return img?.url || img?.thumb_url || '';
}

export function flaggedCount(images: any[]): number {
  return (images || []).filter(isFlagged).length;
}

export function draftKeyFor(user: any): string {
  const id = String(user?.id ?? user?.email ?? 'anon').replace(/[^a-zA-Z0-9_-]/g, '_');
  return `create_draft_${id}`;
}
export const sharedUrlKeyFor = (user: any) =>
  `app_shared_url_${String(user?.id ?? user?.email ?? 'anon').replace(/[^a-zA-Z0-9_-]/g, '_')}`;

export function initialEditColorsFont(template: any, profile: any) {
  const pc = profile?.colors || {};
  const tc = template?.colors || {};
  // A chosen design must look like itself: template colours win; profile
  // colours are only a fallback. (Profile defaults previously recoloured
  // every design toward the same blue/gold palette.)
  const pick = (k: string) => tc[k] || pc[k] || '';
  return {
    colors: {
      primary: pick('primary') || '#0f55bd',
      secondary: pick('secondary') || '#c9a227',
      accent: pick('accent') || '#eef6ff',
    },
    font: template?.font || profile?.font || 'Inter',
  };
}

export function detectPasteKind(text: string): 'text' | 'html' {
  return /<\s*(html|body|div|p|h1|h2|title|table|ul|section|article)[\s>]/i.test(text || '')
    ? 'html' : 'text';
}

export function parseImageUploadResult(data: any): {images: any[]; errors: string[]} {
  const images = Array.isArray(data) ? data
    : (data?.images || data?.items || []);
  const rawErrors = data?.errors || data?.failures || [];
  const errors = (Array.isArray(rawErrors) ? rawErrors : [rawErrors]).map((e: any) =>
    typeof e === 'string' ? e
      : [e?.filename || e?.file || e?.name, e?.error || e?.message || e?.detail]
          .filter(Boolean).join(': ') || 'Upload failed');
  return {images: Array.isArray(images) ? images : [], errors};
}

// --- Blocked-link detection (searching-first) + one smart Add box --------
// Friend prompt 2026-12-26 B: these sites' terms block direct reading
// (backend SITE_TABLE policy gate). The user must be told the moment such
// a link is entered/pasted — before any submit or server wait — and
// offered the one-tap ways that do work. Host matching mirrors the
// backend: exact or dot-suffix only, so notzameen.com and
// zameen.com.evil.example never match.
export const BLOCKED_LINK_SITES: {domain: string; label: string}[] = [
  {domain: 'zameen.com', label: 'Zameen'},
  {domain: 'graana.com', label: 'Graana'},
  {domain: 'olx.com.pk', label: 'OLX'},
  {domain: 'olx.com', label: 'OLX'},
  {domain: 'propertyonline.pk', label: 'PropertyOnline'},
];

function hostOfLinkish(input: string): string {
  const raw = (input || '').trim();
  if (!raw) return '';
  const embedded = raw.match(/https?:\/\/[^\s<>"']+/i)?.[0];
  let candidate = (embedded || raw.split(/\s+/)[0]).replace(/[)\].,;!?]+$/, '');
  if (!/^https?:\/\//i.test(candidate)) candidate = 'https://' + candidate;
  try { return new URL(candidate).hostname.toLowerCase().replace(/\.$/, ''); }
  catch { return ''; }
}

/** The policy-blocked site a link belongs to, or null. Works on a bare
 * domain ("www.zameen.com/...") and a link inside pasted text. */
export function blockedSiteForLink(
  input?: string | null,
): {domain: string; label: string} | null {
  const host = hostOfLinkish(input || '');
  if (!host) return null;
  for (const site of BLOCKED_LINK_SITES) {
    if (host === site.domain || host.endsWith('.' + site.domain)) return site;
  }
  return null;
}

export type SmartInputKind =
  | 'empty' | 'link' | 'blocked-link' | 'html' | 'text' | 'capture-json';

export type SmartInput = {
  kind: SmartInputKind;
  /** Normalized link when kind is link / blocked-link. */
  url?: string;
  /** Blocked site label when kind is blocked-link. */
  site?: string;
  /** Photo links found when kind is html. */
  imageLinks?: string[];
};

/** Photo links inside pasted/copied HTML: img src/data-src/srcset and
 * og:image, de-duplicated. Relative links are resolved against the
 * page's canonical/og:url (or a supplied base) when one is present;
 * unresolvable relative links are kept as-is for the server, never
 * silently dropped. */
export function extractImageLinksFromHtml(html: string, baseUrl?: string): string[] {
  const text = html || '';
  const canonical = text.match(
    /<link[^>]+rel=["']canonical["'][^>]*href=["']([^"']+)["']/i)?.[1]
    || text.match(/<link[^>]+href=["']([^"']+)["'][^>]*rel=["']canonical["']/i)?.[1]
    || text.match(/<meta[^>]+property=["']og:url["'][^>]*content=["']([^"']+)["']/i)?.[1]
    || text.match(/<meta[^>]+content=["']([^"']+)["'][^>]*property=["']og:url["']/i)?.[1]
    || baseUrl || '';
  const raw: string[] = [];
  const push = (v?: string | null) => {
    const s = (v || '').trim().replace(/&amp;/g, '&');
    if (s && !s.startsWith('data:')) raw.push(s);
  };
  for (const m of text.matchAll(
    /<meta[^>]+(?:property|name)=["']og:image(?::secure_url)?["'][^>]*content=["']([^"']+)["']/gi)) push(m[1]);
  for (const m of text.matchAll(
    /<meta[^>]+content=["']([^"']+)["'][^>]*(?:property|name)=["']og:image(?::secure_url)?["']/gi)) push(m[1]);
  for (const m of text.matchAll(/<img\b[^>]*>/gi)) {
    const tag = m[0];
    push(tag.match(/\bsrc=["']([^"']+)["']/i)?.[1]);
    push(tag.match(/\bdata-src=["']([^"']+)["']/i)?.[1]);
    push(tag.match(/\bdata-lazy-src=["']([^"']+)["']/i)?.[1]);
    const srcset = tag.match(/\bsrcset=["']([^"']+)["']/i)?.[1];
    if (srcset) {
      // Largest candidate wins (last width descriptor, else first).
      const parts = srcset.split(',').map((p) => p.trim()).filter(Boolean);
      const best = parts
        .map((p) => ({url: p.split(/\s+/)[0],
          w: parseInt(p.split(/\s+/)[1] || '0', 10) || 0}))
        .sort((a, b) => b.w - a.w)[0];
      push(best?.url);
    }
  }
  const seen = new Set<string>();
  const out: string[] = [];
  for (const link of raw) {
    let resolved = link;
    if (!/^https?:\/\//i.test(link) && canonical) {
      try { resolved = new URL(link, canonical).toString(); } catch { /* keep */ }
    }
    if (!seen.has(resolved)) { seen.add(resolved); out.push(resolved); }
    if (out.length >= 60) break;
  }
  return out;
}

function looksLikeCaptureJson(text: string): boolean {
  const trimmed = text.trim();
  if (!trimmed.startsWith('{')) return false;
  try {
    const raw = JSON.parse(trimmed);
    return !!raw && typeof raw === 'object' && !Array.isArray(raw)
      && (typeof raw.html === 'string' || typeof raw.text === 'string'
        || Array.isArray(raw.image_urls) || Array.isArray(raw.images)
        || typeof raw.source_url === 'string');
  } catch { return false; }
}

/** What did the user put in the one Add-property box? A lone link (or a
 * link with a few words around it), listing text, page HTML, or a
 * capture JSON. A blocked-site link inside real listing text stays
 * text — the text itself can be read; only a link-only entry gets the
 * searching-first blocked-link attempt on Start/Read. */
export function classifySmartInput(input: string): SmartInput {
  const text = (input || '').trim();
  if (!text) return {kind: 'empty'};
  if (looksLikeCaptureJson(text)) return {kind: 'capture-json'};
  if (detectPasteKind(text) === 'html' || /<img\b/i.test(text)) {
    return {kind: 'html', imageLinks: extractImageLinksFromHtml(text)};
  }
  const words = text.split(/\s+/).filter(Boolean);
  const linkToken = words.find((w) =>
    /^(https?:\/\/|www\.)[^\s<>"']+$/i.test(w.replace(/[)\].,;!?]+$/, ''))
    // Bare domain needs a letter TLD, so "2.5 crore" is never a link.
    || /^(?=.*[a-z])[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}(\/\S*)?$/i.test(w.replace(/[)\].,;!?]+$/, '')));
  // Link-only (allow a few surrounding words from a chat share).
  if (linkToken && words.length <= 4 && text.length - linkToken.length < 60) {
    const clean = linkToken.replace(/[)\].,;!?]+$/, '');
    const url = /^https?:\/\//i.test(clean) ? clean : 'https://' + clean;
    const blocked = blockedSiteForLink(url);
    return blocked
      ? {kind: 'blocked-link', url, site: blocked.label}
      : {kind: 'link', url};
  }
  return {kind: 'text'};
}

export type SmartFileKind = 'saved-page' | 'capture-json' | 'image' | 'unknown';

/** Route a dropped/chosen file in the smart box by name + type. */
export function classifySmartFile(file: {name?: string; type?: string}): SmartFileKind {
  const name = (file?.name || '').toLowerCase();
  const type = (file?.type || '').toLowerCase();
  if (/\.(html?|mhtml|mht)$/.test(name)
      || type === 'text/html' || type === 'multipart/related') return 'saved-page';
  if (/\.json$/.test(name) || type === 'application/json') return 'capture-json';
  if (type.startsWith('image/') || /\.(jpe?g|png|webp|gif|bmp|avif)$/.test(name)) {
    return 'image';
  }
  return 'unknown';
}

export type RichClipboard = {
  html?: string; text?: string; imageFile?: File;
};

/** Read the clipboard richly where the browser allows it: text/html
 * (keeps photo links from a copied listing page), else plain text,
 * else a copied image. Falls back to readText. Throws
 * Error('clipboardDenied') / Error('clipboardEmpty') so the UI can say
 * honestly what happened and point at Ctrl+V. */
async function blobText(blob: Blob): Promise<string> {
  if (typeof (blob as any).text === 'function') return (blob as any).text();
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ''));
    reader.onerror = () => reject(reader.error);
    reader.readAsText(blob);
  });
}

export async function readRichClipboard(): Promise<RichClipboard> {
  const clip: any = (navigator as any)?.clipboard;
  if (clip?.read) {
    let items: any[];
    try { items = await clip.read(); }
    catch { throw new Error('clipboardDenied'); }
    let html = '', text = '', imageFile: File | undefined;
    for (const item of items || []) {
      const types: string[] = item.types || [];
      if (!html && types.includes('text/html')) {
        html = await blobText(await item.getType('text/html'));
      }
      if (!text && types.includes('text/plain')) {
        text = await blobText(await item.getType('text/plain'));
      }
      const imgType = types.find((x) => x.startsWith('image/'));
      if (!imageFile && imgType) {
        const blob = await item.getType(imgType);
        const ext = imgType.split('/')[1] || 'png';
        imageFile = new File([blob], `pasted-screenshot.${ext}`, {type: imgType});
      }
    }
    if (html.trim() || text.trim() || imageFile) {
      return {html: html.trim() ? html : undefined,
        text: text.trim() ? text : undefined, imageFile};
    }
    throw new Error('clipboardEmpty');
  }
  if (clip?.readText) {
    let text = '';
    try { text = await clip.readText(); }
    catch { throw new Error('clipboardDenied'); }
    if (!text.trim()) throw new Error('clipboardEmpty');
    return {text};
  }
  throw new Error('clipboardDenied');
}

/** Plain-language bucket for a photo-failure reason code, so the import
 * summary never shows raw codes like "canvas_blocked" to the user. */
export function photoFailureReasonKey(reason: string): string {
  const r = (reason || '').toLowerCase();
  if (/canvas|cors|taint/.test(r)) return 'photoReasonCanvas';
  if (/too_large|too large|size/.test(r)) return 'photoReasonTooLarge';
  if (/timeout|timed_out|slow/.test(r)) return 'photoReasonTimeout';
  if (/http|404|403|status/.test(r)) return 'photoReasonHttp';
  if (/fetch|download|network|blocked|failed/.test(r)) return 'photoReasonFetch';
  return 'photoReasonOther';
}

/** One-tap conflict choices: every distinct value with a source label.
 * The saved field value comes first (labelled with its source); other
 * values keep their own source when the server sent one, else they are
 * honestly labelled "also found on the page". */
export function conflictChoices(
  field: any, conflict: any,
): {value: string; source: string; current: boolean}[] {
  const out: {value: string; source: string; current: boolean}[] = [];
  const seen = new Set<string>();
  const currentValue = String(field?.value ?? '').trim();
  if (currentValue) {
    seen.add(currentValue);
    out.push({value: currentValue,
      source: String(field?.source || ''), current: true});
  }
  const values = Array.isArray(conflict?.values) ? conflict.values
    : conflict?.value != null ? [conflict.value] : [];
  for (const v of values) {
    const value = String(
      v != null && typeof v === 'object' ? (v.value ?? '') : v ?? '').trim();
    if (!value || seen.has(value)) continue;
    seen.add(value);
    const source = v != null && typeof v === 'object'
      ? String(v.source || v.source_label || '') : '';
    out.push({value, source, current: false});
  }
  return out;
}
