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
    warnings: meta.warnings || property?.warnings || [],
  };
}

export function classifyErrorCode(code: string, message = ''): ExtractionStatus {
  const s = `${code} ${message}`.toLowerCase();
  if (/invalid|bad_url|not_http|ssrf|private|malformed/.test(s)) return 'invalid_url';
  if (/blocked|access|403|401|429|robots|captcha|login|paywall|policy|forbidden|restricted|terms/.test(s)) {
    return 'access_restricted';
  }
  if (/unsupported|not_supported|unknown_site/.test(s)) return 'unsupported';
  return 'failed';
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
    };
  }
  return {
    site: hostnameOf(url), adapter: '', method,
    status: classifyErrorCode(code, message),
    fields_count: 0, photos_count: 0, missing: [...EXPECTED_FIELDS],
    conflicts: [], error_code: code,
    error_message: [message, error?.fix].filter(Boolean).join(' '), warnings: [],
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

export type Capture = {
  source_url: string; title: string; html?: string; text?: string;
  image_urls: string[]; image_data?: string[]; captured_at: string;
};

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
  return {
    source_url: String(raw.source_url || raw.url || ''),
    title: String(raw.title || ''),
    ...(html ? {html} : {}),
    ...(text ? {text} : {}),
    image_urls,
    image_data: Array.isArray(raw.image_data)
      ? raw.image_data.filter((u: any) => typeof u === 'string' && u.startsWith('data:image/')).slice(0, 60)
      : [],
    captured_at: String(raw.captured_at || raw.capturedAt || new Date().toISOString()),
  };
}

export const captureRequest = (c: Capture) => ({
  source_url: c.source_url, title: c.title,
  ...(c.html ? {html: c.html} : {}),
  ...(c.text ? {text: c.text} : {}),
  image_urls: c.image_urls, image_data: c.image_data || [], captured_at: c.captured_at,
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
  close: string; already: string;
};

const BOOKMARKLET_LABELS_EN: BookmarkletLabels = {
  working: 'Brochures: working — do not close this tab…',
  openingApp: 'Brochures: app tab opened. Collecting this listing — keep this tab open…',
  popupBlocked: 'Brochures: Edge blocked the app tab (pop-up blocker). Still collecting — a capture file will download at the end; upload it in the app. To fix: allow pop-ups for this site in Edge settings.',
  collecting: 'Brochures: collecting details and photos…',
  sending: 'Brochures: sending to the app tab…',
  sent: 'Listing sent to the app. Switch to the app tab and check the details — everything was collected automatically.',
  downloadReady: 'The app tab did not confirm receipt (pop-up blocked, or the app needs sign-in). Capture file downloaded: listing-capture.json — if no download started, click the download link here. Then open the app, go to Create Brochure, choose the capture tab, and upload that file.',
  downloadBtn: 'Download listing-capture.json',
  failed: 'Could not send this page to the app.',
  close: 'Close',
  already: 'Brochures: already working — please wait…',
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
var imgs=[],seen={};
var add=function(u){if(u&&/^https?:/.test(u)&&!seen[u]){seen[u]=1;imgs.push(u)}};
document.querySelectorAll('img,source').forEach(function(i){
add(i.currentSrc);add(i.src);
['data-src','data-large','data-full','data-zoom','data-original','data-lazy-src'].forEach(function(a){add(i.getAttribute&&i.getAttribute(a))});
var ss=i.getAttribute&&i.getAttribute('srcset');
if(ss)ss.split(',').forEach(function(p){add(p.trim().split(/\\s+/)[0])});});
var og=document.querySelector('meta[property="og:image"]');
if(og&&og.content)add(og.content);
var imageData=[],total=0,deadline=Date.now()+30000;
for(var k=0;k<imgs.length&&imageData.length<30&&Date.now()<deadline;k+=6){
await Promise.all(imgs.slice(k,k+6).map(async function(u){
try{var ctl=('AbortController' in window)?new AbortController():null;
var timer=ctl?setTimeout(function(){ctl.abort();},4000):0;
var r=await fetch(u,{credentials:'omit',signal:ctl?ctl.signal:undefined});
if(!r.ok){if(timer)clearTimeout(timer);return;}
var b=await r.blob();if(timer)clearTimeout(timer);
if(!b.type||b.type.indexOf('image/')!==0||b.size>3000000||total+b.size>25000000)return;
total+=b.size;
var dataUrl=await new Promise(function(res){var fr=new FileReader();fr.onload=function(){res(fr.result)};fr.onerror=function(){res('')};fr.readAsDataURL(b)});
if(dataUrl&&imageData.length<30)imageData.push(dataUrl);}catch(e){}}));}
payload={source_url:location.href,title:document.title||'',
text:((document.body&&document.body.innerText)||'').slice(0,300000),
html:document.documentElement.outerHTML.slice(0,1800000),
image_urls:imgs.slice(0,60),image_data:imageData,captured_at:new Date().toISOString()};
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
if(sent){say(L.sent,'#14532d');try{appWin.focus();}catch(e){}return;}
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
