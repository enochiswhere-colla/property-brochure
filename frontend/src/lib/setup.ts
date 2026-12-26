// Helpers for first-run setup, the paste-a-link box and the templates
// screen. No sample/demo company data lives here: a new profile starts
// completely blank and demo data only ever comes from the server via
// POST /api/demo/load when the user explicitly asks for it.
import {asArray, TEMPLATES, DEFAULT_TEMPLATE_ID} from './utils';
export {DEFAULT_TEMPLATE_ID};

export type LinkCheck =
  | {ok: true; url: string}
  | {ok: false; error: 'empty' | 'invalid' | 'notHttp'};

/**
 * Friendly validation for a pasted property link. Accepts a bare
 * "www.example.com/..." or "example.com/..." (https:// is added) and a
 * link pasted inside surrounding text (e.g. from a chat message).
 */
export function validatePropertyLink(input: string): LinkCheck {
  const raw = (input || '').trim();
  if (!raw) return {ok: false, error: 'empty'};
  // A link inside copied text: take the first http(s) URL.
  const embedded = raw.match(/https?:\/\/[^\s<>"']+/i);
  let candidate = embedded ? embedded[0] : raw.split(/\s+/)[0];
  candidate = candidate.replace(/[)\].,;!?]+$/, '');
  if (/^[a-z][a-z0-9+.-]*:/i.test(candidate) && !/^https?:\/\//i.test(candidate)) {
    return {ok: false, error: 'notHttp'};
  }
  if (!/^https?:\/\//i.test(candidate)) candidate = 'https://' + candidate;
  let parsed: URL;
  try {
    parsed = new URL(candidate);
  } catch {
    return {ok: false, error: 'invalid'};
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return {ok: false, error: 'notHttp'};
  }
  const host = parsed.hostname;
  if (!host || (host !== 'localhost' && !host.includes('.')) || /\s/.test(candidate)) {
    return {ok: false, error: 'invalid'};
  }
  return {ok: true, url: parsed.toString()};
}

export type FoundDetail = {key: string; value: string};

/**
 * A quick, honest summary of listing text the user pasted: only details
 * actually present in the text are reported, verbatim. The server does
 * the real extraction afterwards; this is just "what we can see so far".
 */
export function summarizePastedText(text: string): {
  chars: number; words: number; looksHtml: boolean; found: FoundDetail[];
} {
  const t = text || '';
  const found: FoundDetail[] = [];
  const add = (key: string, value?: string | null) => {
    const v = (value || '').replace(/\s+/g, ' ').trim();
    if (v && !found.some((f) => f.key === key)) found.push({key, value: v.slice(0, 120)});
  };
  const looksHtml = /<\s*(html|body|div|p|h1|title)[\s>]/i.test(t);
  const plain = looksHtml
    ? t.replace(/<script[\s\S]*?<\/script>/gi, ' ').replace(/<style[\s\S]*?<\/style>/gi, ' ')
        .replace(/<[^>]+>/g, '\n')
    : t;
  const lines = plain.split('\n').map((l) => l.trim()).filter(Boolean);
  add('title', lines.find((l) => l.length >= 8 && l.length <= 120
    && /house|home|apartment|flat|plot|villa|marla|kanal|bed|for sale|for rent|property|residential|commercial/i.test(l)));
  add('price', plain.match(/(?:PKR|Rs\.?|₨)\s*[\d,]+(?:\.\d+)?\s*(?:lakh|crore|million|billion)?/i)?.[0]
    || plain.match(/[\d,]+(?:\.\d+)?\s*(?:lakh|crore)\b/i)?.[0]);
  add('bedrooms', plain.match(/\b\d+\s*(?:bed(?:room)?s?)\b/i)?.[0]);
  add('bathrooms', plain.match(/\b\d+\s*(?:bath(?:room)?s?)\b/i)?.[0]);
  add('area', plain.match(/\b\d+(?:\.\d+)?\s*(?:marla|kanal|sq\.?\s*(?:ft|feet|yd|yards?)|square\s*(?:feet|yards?))\b/i)?.[0]);
  add('phone', plain.match(/(?:\+92|0)3\d{2}[-\s]?\d{7}\b/)?.[0]);
  add('link', plain.match(/https?:\/\/[^\s<>"']+/i)?.[0]);
  return {
    chars: t.length,
    words: plain.split(/\s+/).filter(Boolean).length,
    looksHtml,
    found,
  };
}

// --- Company profile completeness ---------------------------------------

export const PROFILE_FIELDS = [
  'name', 'logo', 'phone', 'whatsapp', 'email', 'website', 'address', 'tagline',
] as const;

const blank = (v: any) => v == null || String(v).trim() === '';

export function profileCompleteness(profile: any): {
  percent: number; done: string[]; missing: string[];
} {
  const phones = Array.isArray(profile?.phones)
    ? profile.phones.filter((p: any) => !blank(p))
    : blank(profile?.phone) ? [] : [profile.phone];
  const has: Record<string, boolean> = {
    name: !blank(profile?.name),
    logo: !blank(profile?.logo_url) || !blank(profile?.logo),
    phone: phones.length > 0,
    whatsapp: !blank(profile?.whatsapp),
    email: !blank(profile?.email),
    website: !blank(profile?.website),
    address: !blank(profile?.address),
    tagline: !blank(profile?.tagline),
  };
  const done = PROFILE_FIELDS.filter((k) => has[k]);
  const missing = PROFILE_FIELDS.filter((k) => !has[k]);
  return {percent: Math.round((done.length / PROFILE_FIELDS.length) * 100), done, missing};
}

/** The setup wizard shows when no saved profile has a company name yet. */
export function needsSetup(profiles: any): boolean {
  return !asArray(profiles).some((p: any) => !blank(p?.name));
}

/** A brand-new, empty company profile. No sample values, ever. */
export function emptyProfile(): any {
  return {
    name: '', tagline: '', phones: [''], whatsapp: '', email: '', address: '',
    website: '', social: {}, colors: {primary: '#4a3520', secondary: '#c9a227', accent: '#f7f2e7'},
    font: 'Inter', footer: '', language: 'en', default_template: '', logo_url: '',
  };
}

// --- Templates ------------------------------------------------------------

export type TemplateInfo = {
  id: string; name: string; name_ur?: string;
  description: string; description_ur?: string;
  thumb_url: string; gallery_thumb_url?: string;
  layouts: string[]; colors: {primary: string; secondary: string; accent: string};
  font?: string; paper?: string; ink?: string;
};

const FALLBACK_COLORS = [
  {primary: '#4a3520', secondary: '#c9a227', accent: '#f7f2e7'},
  {primary: '#8c5a2b', secondary: '#b07d42', accent: '#f7f2e7'},
  {primary: '#5b2333', secondary: '#c9a227', accent: '#faf7f2'},
  {primary: '#111111', secondary: '#c9a227', accent: '#f5ead2'},
];

/**
 * Display enrichment for every shipped theme. The server is the source of
 * truth for which themes exist; this table only fills presentation details
 * (colours, paper/ink for previews, plain description) when a server entry
 * omits them — e.g. themes the backend discovers from disk without a
 * built-in catalogue row.
 */
export const TEMPLATE_ENRICHMENT: Record<string, {
  name: string; name_ur: string; description: string; description_ur: string;
  colors: {primary: string; secondary: string; accent: string};
  paper: string; ink: string; font: string;
}> = {
  "minimal-editorial": {name: "Minimal Editorial", name_ur: "سادہ ادارتی", description: "Best for apartments and calm, premium listings: wide margins, framed photo and quiet serif headings.", description_ur: "اپارٹمنٹس اور پرسکون، عمدہ لسٹنگز کے لیے بہترین: چوڑے حاشیے، فریم شدہ تصویر اور سادہ سرخیاں۔", colors: {primary: "#17130f", secondary: "#241c14", accent: "#d9a441"}, paper: "#1b1510", ink: "#f3ead9", font: "Playfair Display"},
  "bold-poster": {name: "Bold Poster", name_ur: "نمایاں پوسٹر", description: "Best for fast sales and open houses: giant headline, strong colour blocks and a huge price.", description_ur: "تیز فروخت اور اوپن ہاؤس کے لیے بہترین: بڑی سرخی، مضبوط رنگ اور نمایاں قیمت۔", colors: {primary: "#8c5a2b", secondary: "#2e2015", accent: "#e8c87e"}, paper: "#33200f", ink: "#f3ead9", font: "Anton"},
  "corporate-grid": {name: "Corporate Grid", name_ur: "کارپوریٹ گرڈ", description: "Best for agencies, plots and commercial property: neat header, stat cards and a clear grid.", description_ur: "ایجنسیوں، پلاٹس اور کمرشل پراپرٹی کے لیے بہترین: صاف ہیڈر، اعداد کے کارڈ اور واضح گرڈ۔", colors: {primary: "#16100b", secondary: "#2a1d12", accent: "#d9a441"}, paper: "#1a120b", ink: "#f3ead9", font: "Montserrat"},
  "soft-rounded": {name: "Soft & Rounded", name_ur: "نرم اور گول", description: "Best for family homes and styled apartments: rounded cards, pill labels and soft shadows.", description_ur: "خاندانی گھروں اور سجے اپارٹمنٹس کے لیے بہترین: گول کارڈ، نرم سائے اور دوستانہ انداز۔", colors: {primary: "#3a2417", secondary: "#2e1c11", accent: "#e8c87e"}, paper: "#2a1a10", ink: "#f7f0df", font: "Poppins"},
  "dark-tech": {name: "Dark Tech", name_ur: "گہرا ٹیک", description: "Best for modern and luxury listings: deep charcoal-brown gradient pages, bronze accent and mono captions.", description_ur: "جدید اور عالیشان لسٹنگز کے لیے بہترین: گہرا تدریجی رنگ، روشن نمایاں رنگ اور صاف عنوانات۔", colors: {primary: "#120c07", secondary: "#241a12", accent: "#e8c87e"}, paper: "#150e08", ink: "#f3ead9", font: "Space Grotesk"},
  "magazine-asymmetric": {name: "Magazine Asymmetric", name_ur: "میگزین انداز", description: "Best for signature listings: overlapping photo and text, drop cap and pull quote.", description_ur: "خاص لسٹنگز کے لیے بہترین: تصویر اور متن کا میگزین انداز، بڑا ابتدائی حرف اور نمایاں اقتباس۔", colors: {primary: "#1d130c", secondary: "#2e2015", accent: "#e8c87e"}, paper: "#20150d", ink: "#f3ead9", font: "Playfair Display"},
  "split-screen": {name: "Split Screen", name_ur: "تقسیم اسکرین", description: "Best for homes with strong photos: half photo, half text, sides alternate each slide.", description_ur: "اچھی تصاویر والے گھروں کے لیے بہترین: آدھی تصویر، آدھا متن، ہر سلائیڈ پر رخ بدلتا ہے۔", colors: {primary: "#241708", secondary: "#33200f", accent: "#e8c87e"}, paper: "#1f150e", ink: "#f3ead9", font: "Montserrat"},
  "retro-geometric": {name: "Retro Geometric", name_ur: "ریٹرو جیومیٹرک", description: "Best for warm, memorable listings: geometric shapes, chunky type and arch photo crops.", description_ur: "دلچسپ اور یادگار لسٹنگز کے لیے بہترین: کھیلتی شکلیں، موٹی سرخیاں اور محراب نما تصاویر۔", colors: {primary: "#2a1a0e", secondary: "#3a2410", accent: "#e8c87e"}, paper: "#2a1a0e", ink: "#f7f0df", font: "Anton"},
  "swiss-grid": {name: "Swiss Grid", name_ur: "سوئس گرڈ", description: "Best for clean, factual listings: strict grid, oversized numbers and one accent colour.", description_ur: "صاف اور حقائق پر مبنی لسٹنگز کے لیے بہترین: سخت گرڈ، بڑے اعداد اور ایک نمایاں رنگ۔", colors: {primary: "#0e0d0c", secondary: "#1c1917", accent: "#e8c87e"}, paper: "#12100e", ink: "#f5f0e6", font: "Inter"},
  "organic-handmade": {name: "Organic Handmade", name_ur: "قدرتی دست ساز", description: "Best for farmhouses and garden homes: paper texture, hand-drawn lines and taped photos.", description_ur: "فارم ہاؤس اور باغ والے گھروں کے لیے بہترین: کاغذ جیسی سطح، ہاتھ سے بنی لکیریں اور چسپاں تصاویر۔", colors: {primary: "#2e2013", secondary: "#3d2c1a", accent: "#e8c87e"}, paper: "#33240f", ink: "#f3ead9", font: "Caveat"},
  "cinematic-fullbleed": {name: "Cinematic Full-Bleed", name_ur: "سینما فل بلیڈ", description: "Best for homes with one great photo: the photo fills the slide with a soft dark gradient.", description_ur: "ایک شاندار تصویر والے گھروں کے لیے بہترین: تصویر پوری سلائیڈ پر، نرم گہرے تدریجی رنگ کے ساتھ۔", colors: {primary: "#0d0a07", secondary: "#1f150e", accent: "#e8c87e"}, paper: "#120d08", ink: "#f5efe4", font: "Inter"},
  "infographic-flow": {name: "Infographic Flow", name_ur: "انفوگرافک فلو", description: "Best for detail-rich listings: big numbers and a clear step-by-step flow of facts.", description_ur: "تفصیل سے بھرپور لسٹنگز کے لیے بہترین: بڑے اعداد اور مرحلہ وار واضح معلومات۔", colors: {primary: "#191008", secondary: "#2e2015", accent: "#e8c87e"}, paper: "#1f150e", ink: "#f3ead9", font: "Montserrat"},
  "luxury-classic": {name: "Luxury Classic", name_ur: "کلاسک عالیشان", description: "Best for villas and premium homes: thin gold double border, small caps and centred layout.", description_ur: "ولا اور عمدہ گھروں کے لیے بہترین: سنہری دوہرا فریم، کلاسک حروف اور درمیانی ترتیب۔", colors: {primary: "#0f0d0a", secondary: "#241a0f", accent: "#e8c87e"}, paper: "#14100b", ink: "#f5eeda", font: "Cormorant Garamond"},
  "neo-brutalist": {name: "Neo-Brutalist Collage", name_ur: "نیو بروٹلسٹ", description: "Best for bold, modern listings: thick outlines, hard shadows and sticker badges — all text straight.", description_ur: "نمایاں اور جدید لسٹنگز کے لیے بہترین: موٹی لکیریں، سخت سائے اور اسٹیکر بیج — تمام متن سیدھا۔", colors: {primary: "#17130f", secondary: "#2b2118", accent: "#e8c87e"}, paper: "#1c1610", ink: "#f7f0df", font: "Archivo Black"},
  "sidebar-navigator": {name: "Sidebar Navigator", name_ur: "سائیڈ بار رہنما", description: "Best for long, detailed brochures: a fixed side bar shows the section number and title.", description_ur: "طویل اور تفصیلی بروشرز کے لیے بہترین: مستقل سائیڈ بار میں حصے کا نمبر اور عنوان۔", colors: {primary: "#1f150e", secondary: "#2a1d12", accent: "#e8c87e"}, paper: "#1a120b", ink: "#f3ead9", font: "Inter"},
};

/**
 * Normalizes whatever GET /templates returns (15 styles, or a wrapped
 * {templates:[...]} object) into a clean list with a thumbnail URL and
 * colours for every entry. There is deliberately NO silent bundled fallback:
 * an empty/failed response returns [] so callers show an error with retry
 * instead of quietly offering fewer styles.
 */
export function normalizeTemplates(data: any): TemplateInfo[] {
  const rows = asArray(data);
  const source = rows;
  const seen = new Set<string>();
  const out: TemplateInfo[] = [];
  for (const [i, x] of source.entries()) {
    const id = String(x?.id || '').trim();
    if (!id || seen.has(id)) continue;
    seen.add(id);
    const known = TEMPLATES.find((y) => y.id === id);
    const enrich = TEMPLATE_ENRICHMENT[id];
    const colors = x.colors && (x.colors.primary || x.colors.accent)
      ? {
          primary: x.colors.primary || FALLBACK_COLORS[i % FALLBACK_COLORS.length].primary,
          secondary: x.colors.secondary || x.accent || FALLBACK_COLORS[i % FALLBACK_COLORS.length].secondary,
          accent: x.colors.accent || FALLBACK_COLORS[i % FALLBACK_COLORS.length].accent,
        }
      : enrich?.colors || known?.colors || FALLBACK_COLORS[i % FALLBACK_COLORS.length];
    out.push({
      id,
      name: enrich?.name || x.name || known?.name || id.replace(/[-_]+/g, ' ').replace(/\b\w/g, (c: string) => c.toUpperCase()),
      name_ur: x.name_ur || enrich?.name_ur || (known as any)?.name_ur || undefined,
      description: x.description || x.best_for || enrich?.description || known?.description || '',
      description_ur: x.description_ur || x.best_for_ur || enrich?.description_ur || (known as any)?.description_ur || undefined,
      thumb_url: x.thumb_url || x.thumbnail_url || x.thumb || `/api/templates/${id}/thumb`,
      gallery_thumb_url: x.gallery_thumb_url || x.gallery_thumb || x.thumb_gallery_url || undefined,
      layouts: Array.isArray(x.layouts) && x.layouts.length ? x.layouts : ['a4', 'digital'],
      colors,
      font: x.font && x.font !== 'sans' && x.font !== 'serif' ? x.font : enrich?.font || x.font,
      paper: x.paper || enrich?.paper || undefined,
      ink: x.ink || enrich?.ink || undefined,
    });
  }
  return out;
}
