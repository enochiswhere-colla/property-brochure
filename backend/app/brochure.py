import base64, hashlib, html, io, json, math, os, re
from pathlib import Path
import segno
from . import config
from .utils import format_pkr, format_money, area_conversions

# v2.5 template replacement (Waleed, 2026-12-21): the old 15 themes are gone
# entirely ("just replace everything"); these 15 PowerPoint-style designs are
# the only catalogue. This list is the single source of truth: picker API,
# templates/meta.json (generated), thumbnails and the renderer all read it.
# Per-template metadata drives behaviour that used to be hardcoded by old ID:
# structure variant, head/body/label fonts, alignment, price treatment and
# the paper/ink pair used for server-side contrast correction. Every style
# carries a gradient; no style uses rotated text anywhere. 2026-12-27 owner
# direction: designs are visually distinct (several light/white, not all dark
# brown) and each has its own page-2 layout variant (page2).
DEFAULT_TEMPLATE_ID = "minimal-editorial"

# Removed in v2.5. Kept only so stored/imported records and API writes that
# still carry an old ID migrate to the default instead of crashing; these IDs
# are never offered, rendered or preserved as designs.
LEGACY_TEMPLATE_IDS = frozenset({
    "luxury-black-gold", "modern-minimal-white", "corporate-blue",
    "premium-beige-black", "luxury-editorial", "contemporary",
    "royal-navy-silver", "fresh-green-eco", "bold-red-sales-flyer",
    "elegant-rose-cream", "magazine-split", "fullbleed-cover",
    "gallery-filmstrip", "formal-letterhead", "price-hero",
})

def _t(id, name, description, structure, head, body, label, align, price_style,
       primary, secondary, accent, paper, ink, gradient, price_bg=None,
       page2="hairline"):
    # price_style "dark-on-light": the theme paints the price on a light
    # pill/badge (price_bg = darkest pill gradient stop); the safety layer
    # must put dark text on it, never the white/cream used on dark paper.
    return {"id": id, "name": name, "description": description,
            "structure": structure, "head_font": head, "body_font": body,
            "label_font": label, "align": align, "price_style": price_style,
            "price_bg": price_bg,
            "colors": {"primary": primary, "secondary": secondary, "accent": accent},
            "paper": paper, "ink": ink, "gradient": gradient, "page2": page2,
            "font": "serif" if head in ("Playfair Display", "Cormorant Garamond",
                                        "DM Serif Display") else "sans"}

BUILTIN_TEMPLATES = [
 _t("minimal-editorial", "Minimal Editorial",
    "Best for calm premium listings: ivory-white page, off-centre editorial column, bronze-framed photo and hairline rules.",
    "standard", "Playfair Display", "Inter", "Inter", "left", "gradient-text",
    "#faf7f0", "#efe6d4", "#8a5a12", "#faf7f0", "#262019",
    "linear-gradient(90deg,#8a5a12,#6b4423)", page2="hairline"),
 _t("bold-poster", "Bold Poster",
    "Best for fast-moving sales: giant poster headline and price on a charcoal-to-bronze gradient, photo band below.",
    "poster", "Anton", "Poppins", "Poppins", "left", "white",
    "#8c5a2b", "#2e2015", "#e8c87e", "#33200f", "#f3ead9",
    "linear-gradient(135deg,#8c5a2b 0%,#6b4423 45%,#33200f 100%)",
    page2="poster-bands"),
 _t("corporate-grid", "Corporate Grid",
    "Best for agencies and commercial property: white page, navy header band, blue accents and modular specification cards.",
    "standard", "Montserrat", "Inter", "Inter", "left", "white",
    "#14213d", "#e3ebf7", "#1d4ed8", "#ffffff", "#16233c",
    "linear-gradient(90deg,#14213d,#1d4ed8)", page2="grid-cards"),
 _t("soft-rounded", "Soft and Rounded",
    "Best for family homes: warm cream page, rounded cards, pill labels and a terracotta price.",
    "standard", "Nunito", "Nunito", "Nunito", "left", "accent",
    "#fff8f1", "#f6e0cf", "#b44a26", "#fff8f1", "#472a24",
    "linear-gradient(135deg,#f6e0cf,#eec9ae)", page2="soft-cards"),
 _t("dark-tech", "Dark Tech",
    "Best for modern apartments and smart homes: deep navy page, cyan accents and mono captions.",
    "standard", "Space Grotesk", "Inter", "JetBrains Mono", "left", "accent",
    "#0b1220", "#16233a", "#38bdf8", "#0b1220", "#e6f2ff",
    "linear-gradient(135deg,#0b1220 0%,#12314d 100%)", page2="tech-mono"),
 _t("magazine-asymmetric", "Magazine Asymmetric",
    "Best for signature listings: warm white page, burgundy accents, overlapping photo and text panel, drop cap and pull quote.",
    "magazine", "DM Serif Display", "Inter", "Poppins", "left", "accent",
    "#fdfaf5", "#f1e4da", "#7f1d2d", "#fdfaf5", "#2e211a",
    "linear-gradient(90deg,#7f1d2d,#a63d50)", page2="magazine-cols"),
 _t("split-screen", "Split Screen",
    "Best for homes with one strong photo: half photo, half deep-teal text panel, sides alternating per page.",
    "split", "Montserrat", "Inter", "Montserrat", "left", "white",
    "#0f2e2b", "#17453f", "#2dd4bf", "#102f2b", "#eafff8",
    "linear-gradient(160deg,#0f2e2b,#17685c)", page2="split-rail"),
 _t("retro-geometric", "Retro Geometric",
    "Best for warm, memorable family listings: cream page, chunky type, orange shapes and arch-cropped photos.",
    "standard", "Archivo Black", "Poppins", "Poppins", "center", "dark-on-light",
    "#fff6e5", "#fde8c8", "#c2410c", "#fff6e5", "#3d2b1f",
    "linear-gradient(135deg,#e8930c,#d97706)",
    price_bg="#e8930c", page2="retro-arch"),
 _t("swiss-grid", "Swiss Grid",
    "Best for clean modern listings: white page, strict flush-left grid, black type and one red accent.",
    "standard", "Inter", "Inter", "Bebas Neue", "left", "accent",
    "#ffffff", "#eeeeee", "#b91c1c", "#ffffff", "#141414",
    "linear-gradient(180deg,#ffffff,#eeeeee)", page2="swiss-table"),
 _t("organic-handmade", "Organic Handmade",
    "Best for farmhouses and garden homes: sage-cream page, hand-written labels and taped-photo frames.",
    "standard", "Cormorant Garamond", "Inter", "Caveat", "center", "accent",
    "#f7f3e8", "#e3ead2", "#3f5c26", "#f7f3e8", "#2f3d24",
    "linear-gradient(135deg,#e3ead2,#c9d8ae)", page2="organic-dashed"),
 _t("cinematic-fullbleed", "Cinematic Full-Bleed",
    "Best for homes with one great photo: the photo fills the cover under a dark scrim, thin spaced type below.",
    "cinematic", "Inter", "Inter", "Inter", "left", "white",
    "#101010", "#1e1e1e", "#eab308", "#121212", "#f5f5f4",
    "linear-gradient(to top,rgba(10,10,10,.88),rgba(10,10,10,.35) 42%,rgba(10,10,10,0))",
    page2="cine-dark"),
 _t("infographic-flow", "Infographic Flow",
    "Best for detail-rich listings: pale sky-blue page, big blue numbers in a flow strip, photo and stats in sequence.",
    "infographic", "Montserrat", "Inter", "Montserrat", "left", "accent",
    "#f0f7ff", "#d7e9fb", "#0369a1", "#f0f7ff", "#12304d",
    "linear-gradient(90deg,#0369a1,#0284c7)", page2="info-flow"),
 _t("luxury-classic", "Luxury Classic",
    "Best for premium houses: black-to-bronze gradient, thin gold double border, small caps and centred serif type.",
    "standard", "Cormorant Garamond", "Inter", "Inter", "center", "accent",
    "#0f0d0a", "#241a0f", "#e8c87e", "#14100b", "#f5eeda",
    "linear-gradient(135deg,#0f0d0a,#241a0f 60%,#33240f)",
    page2="luxury-frame"),
 _t("neo-brutalist", "Neo-Brutalist Collage",
    "Best for bold modern listings: cream page, thick black outlines, amber stickers and hard shadows.",
    "standard", "Archivo Black", "Inter", "Inter", "left", "dark-on-light",
    "#fffdf5", "#fde68a", "#b45309", "#fffdf5", "#171410",
    "linear-gradient(135deg,#fde68a,#e8930c)",
    price_bg="#e8930c", page2="brutalist"),
 _t("sidebar-navigator", "Sidebar Navigator",
    "Best for longer brochures: deep plum pages with a violet sidebar numbering every section.",
    "sidebar", "Montserrat", "Inter", "Inter", "left", "gradient-text",
    "#241038", "#381a57", "#c084fc", "#1e0f31", "#f3eaff",
    "linear-gradient(90deg,#d8b4fe,#c084fc)", page2="sidebar-list"),
]

TEMPLATE_IDS = tuple(t["id"] for t in BUILTIN_TEMPLATES)
_TEMPLATES_BY_ID = {t["id"]: t for t in BUILTIN_TEMPLATES}

def resolve_template_id(template_id) -> str:
    """Any unknown/legacy ID renders as the default design, never blank CSS."""
    return template_id if template_id in _TEMPLATES_BY_ID else DEFAULT_TEMPLATE_ID

def get_template(template_id) -> dict:
    return _TEMPLATES_BY_ID[resolve_template_id(template_id)]

def normalize_template_id(template_id):
    """API boundary: new ID passes, legacy ID migrates to the default,
    anything else returns None so the caller can reject it."""
    if template_id in _TEMPLATES_BY_ID:
        return template_id
    if template_id in LEGACY_TEMPLATE_IDS or not template_id:
        return DEFAULT_TEMPLATE_ID
    return None

def _best_for(description: str) -> str:
    desc = description or ""
    return desc.split(":")[0].strip() if desc.lower().startswith("best for") else desc

def template_meta(t: dict) -> dict:
    """Public catalogue entry; templates/meta.json is generated from this."""
    fonts = []
    for f in (t["head_font"], t["body_font"], t["label_font"], "Noto Nastaliq Urdu"):
        if f not in fonts:
            fonts.append(f)
    return {"id": t["id"], "name": t["name"], "description": t["description"],
            "best_for": _best_for(t["description"]), "layouts": ["a4", "digital"],
            "structure": t["structure"], "accent": t["colors"]["accent"],
            "colors": dict(t["colors"]), "paper": t["paper"], "ink": t["ink"],
            "gradient": t["gradient"], "align": t["align"],
            "price_style": t["price_style"], "price_bg": t.get("price_bg"),
            "page2": t.get("page2", "hairline"),
            "head_font": t["head_font"],
            "body_font": t["body_font"], "label_font": t["label_font"],
            "fonts": fonts, "font": t["font"]}

def list_templates():
    out = []
    for t in BUILTIN_TEMPLATES:
        meta = template_meta(t)
        meta["thumb_url"] = f"/api/templates/{t['id']}/thumb"
        out.append(meta)
    return out

def template_css(template_id: str) -> str:
    # Whitelist via the catalogue (path traversal like "../frontend/src/index"
    # must never embed arbitrary files); unknown/legacy IDs get the default
    # theme's CSS so a brochure never renders unstyled.
    tid = resolve_template_id(template_id)
    for cand in (config.TEMPLATES_DIR / f"{tid}.css",
                 config.TEMPLATES_DIR / tid / "style.css"):
        if cand.exists():
            css = cand.read_text(errors="replace")
            return re.sub(r"/\*.*?\*/", "", css, flags=re.S)  # strip comments
    return ""  # built-in fallback CSS below always applies

# Bundled offline fonts (all SIL OFL 1.1; see templates/fonts/LICENSES.md).
# Static faces declare their real single weight; variable TTFs declare their
# axis range. Declaring 100-900 for a static face risks Chromium fallback.
FONT_MANIFEST = [
    {"file": "Inter.ttf", "family": "Inter", "weight": "100 900", "format": "truetype-variations"},
    {"file": "Montserrat.ttf", "family": "Montserrat", "weight": "100 900", "format": "truetype-variations"},
    {"file": "PlayfairDisplay.ttf", "family": "Playfair Display", "weight": "400 900", "format": "truetype-variations"},
    {"file": "CormorantGaramond.ttf", "family": "Cormorant Garamond", "weight": "300 700", "format": "truetype-variations"},
    {"file": "NotoNastaliqUrdu.ttf", "family": "Noto Nastaliq Urdu", "weight": "400 700", "format": "truetype-variations"},
    {"file": "Anton-400.woff2", "family": "Anton", "weight": 400, "format": "woff2"},
    {"file": "ArchivoBlack-400.woff2", "family": "Archivo Black", "weight": 400, "format": "woff2"},
    {"file": "BebasNeue-400.woff2", "family": "Bebas Neue", "weight": 400, "format": "woff2"},
    {"file": "Caveat-700.woff2", "family": "Caveat", "weight": 700, "format": "woff2"},
    {"file": "DMSerif-400.woff2", "family": "DM Serif Display", "weight": 400, "format": "woff2"},
    {"file": "JetBrainsMono-500.woff2", "family": "JetBrains Mono", "weight": 500, "format": "woff2"},
    {"file": "JetBrainsMono-700.woff2", "family": "JetBrains Mono", "weight": 700, "format": "woff2"},
    {"file": "Nunito-600.woff2", "family": "Nunito", "weight": 600, "format": "woff2"},
    {"file": "Nunito-800.woff2", "family": "Nunito", "weight": 800, "format": "woff2"},
    {"file": "Poppins-600.woff2", "family": "Poppins", "weight": 600, "format": "woff2"},
    {"file": "Poppins-700.woff2", "family": "Poppins", "weight": 700, "format": "woff2"},
    {"file": "SpaceGrotesk-500.woff2", "family": "Space Grotesk", "weight": 500, "format": "woff2"},
    {"file": "SpaceGrotesk-700.woff2", "family": "Space Grotesk", "weight": 700, "format": "woff2"},
]
FONT_FAMILIES = tuple(dict.fromkeys(e["family"] for e in FONT_MANIFEST))
_SERIF_FAMILIES = {"Playfair Display", "Cormorant Garamond", "DM Serif Display",
                   "Noto Nastaliq Urdu"}

def font_stack(family: str) -> str:
    if family in _SERIF_FAMILIES:
        return f"'{family}','Noto Serif',serif"
    if family == "JetBrains Mono":
        return "'JetBrains Mono','Noto Sans Mono',monospace"
    if family == "Caveat":
        return "'Caveat','Segoe Script',cursive"
    return f"'{family}','Noto Sans',sans-serif"

def font_face_css(families=None) -> str:
    """@font-face rules for bundled fonts, as file:// URLs so headless
    Chromium renders them in PDF/PNG output. Family names and weights come
    from FONT_MANIFEST so themes get the real face, not a system fallback.

    families=None declares every bundled face (catalogue/tooling use);
    build_html passes only the families that brochure actually uses, so a
    rendered page does not declare (and Chromium does not consider) all
    18 faces for a 2-4 family design."""
    wanted = None if families is None else set(families)
    out = []
    fonts_dir = config.TEMPLATES_DIR / "fonts"
    for entry in FONT_MANIFEST:
        if wanted is not None and entry["family"] not in wanted:
            continue
        f = fonts_dir / entry["file"]
        if f.exists():
            out.append(f"@font-face{{font-family:'{entry['family']}';"
                       f"src:url('file://{f.resolve()}') format('{entry['format']}');"
                       f"font-weight:{entry['weight']};font-display:swap}}")
    return "\n".join(out)

def qr_data_uri(text: str) -> str:
    if not text: return ""
    buf = io.BytesIO()
    segno.make(text, error="m").save(buf, kind="png", scale=6, border=1)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()

# ---------- OpenStreetMap location map ----------
# The OSM embed iframe painted BLANK in the PDF/page render (proven in
# evidence map-page render, 2026-12-27), so no iframe ships. Instead a
# SINGLE static tile (zoom 15) is fetched server-side from the fixed
# tile.openstreetmap.org host with an identifying User-Agent, cached on
# disk, and embedded as a data URI with a marker pin at the exact tile
# fraction + printed credit. One tile per brochure location, cached and
# reused -- no bulk scraping/prefetching. Only with valid known
# coordinates; any fetch failure / unknown coords omits the picture
# (address + marker link + credit still ship), never a guessed pin.
OSM_CREDIT = "© OpenStreetMap contributors"
OSM_TILE_ZOOM = 15
OSM_TILE_UA = ("Brochures/" + config.VERSION +
               " (desktop brochure maker; "
               "https://www.openstreetmap.org/copyright)")

def _tile_fraction(lat, lng, zoom=OSM_TILE_ZOOM):
    """Slippy-map tile x/y floats for lat/lng at zoom."""
    n = 2 ** zoom
    x = (lng + 180.0) / 360.0 * n
    lat_rad = math.radians(max(-85.05112878, min(85.05112878, lat)))
    y = (1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * n
    return (min(max(x, 0.0), n - 1e-9), min(max(y, 0.0), n - 1e-9))

def osm_tile_url(lat, lng, zoom=OSM_TILE_ZOOM) -> str:
    coords = valid_coords(lat, lng)
    if not coords:
        return ""
    x, y = _tile_fraction(coords[0], coords[1], zoom)
    return (f"https://tile.openstreetmap.org/{zoom}/"
            f"{int(x)}/{int(y)}.png")

def _fetch_osm_tile(url: str) -> bytes:
    """Fetch one tile from the fixed OSM host. Raises on any problem;
    caller omits the picture. Fixed host only, TLS verified, capped
    size, PNG checked. The operator's own proxy env is honoured (this
    is a fixed public host, unlike an org-chosen AI endpoint)."""
    import urllib.request
    if not url.startswith("https://tile.openstreetmap.org/"):
        raise ValueError("tile host not allowed")
    req = urllib.request.Request(url, headers={"User-Agent": OSM_TILE_UA})
    with urllib.request.urlopen(req, timeout=8) as resp:
        data = resp.read(512 * 1024 + 1)
    if len(data) > 512 * 1024 or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("tile is not a PNG within size cap")
    return data

_tile_failures: dict = {}  # url -> monotonic time; avoid 8s offline stall per build

def osm_map_picture(lat, lng, fetcher=None, cache_dir=None):
    """{data_uri, pin_left_pct, pin_top_pct, credit} or None.

    None when coordinates are unknown/invalid or the tile cannot be
    fetched -- the brochure then shows address + link + credit only.
    `fetcher(url)->bytes` is injectable for tests. Tiles are cached on
    disk under DATA_DIR/osm-tiles and reused across brochures."""
    coords = valid_coords(lat, lng)
    if not coords:
        return None
    if os.environ.get("BROCHURE_OSM_TILE", "1") == "0" and fetcher is None:
        return None
    x, y = _tile_fraction(coords[0], coords[1])
    tx, ty = int(x), int(y)
    url = osm_tile_url(coords[0], coords[1])
    cache = (Path(cache_dir) if cache_dir else
             config.DATA_DIR / "osm-tiles") / \
        f"{OSM_TILE_ZOOM}-{tx}-{ty}.png"
    data = None
    try:
        if cache.exists():
            cached = cache.read_bytes()
            if cached.startswith(b"\x89PNG\r\n\x1a\n"):
                data = cached
    except Exception:
        data = None
    if data is None:
        # Tests / offline mode: no external downloads at all (cached
        # tiles above still embed). An injected fetcher always runs.
        if fetcher is None and \
                os.environ.get("BROCHURE_DOWNLOAD_IMAGES", "1") != "1":
            return None
        if fetcher is None:
            import time as _time
            failed_at = _tile_failures.get(url, 0)
            if _time.monotonic() - failed_at < 600:
                return None
        try:
            data = (fetcher or _fetch_osm_tile)(url)
        except Exception:
            if fetcher is None:
                import time as _time
                _tile_failures[url] = _time.monotonic()
            return None
        if not data or not data.startswith(b"\x89PNG\r\n\x1a\n"):
            return None
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(cache)
        except Exception:
            pass  # cache is an optimisation; picture still embeds
    return {"data_uri": "data:image/png;base64," +
            base64.b64encode(data).decode(),
            "pin_left_pct": round((x - tx) * 100, 2),
            "pin_top_pct": round((y - ty) * 100, 2),
            "credit": OSM_CREDIT, "tile_url": url}

def valid_coords(lat, lng):
    """(lat, lng) floats when both are real, in-range and not 0,0 (the
    classic missing-data sentinel); else None."""
    try:
        la, ln = float(lat), float(lng)
    except (TypeError, ValueError):
        return None
    if not (-90 <= la <= 90 and -180 <= ln <= 180):
        return None
    if la == 0 and ln == 0:
        return None
    return (la, ln)

def osm_embed_url(lat, lng, span=0.012) -> str:
    """Official openstreetmap.org embed URL centred on the marker."""
    coords = valid_coords(lat, lng)
    if not coords:
        return ""
    la, ln = coords
    bbox = f"{ln - span:.6f},{la - span / 2:.6f},{ln + span:.6f},{la + span / 2:.6f}"
    return ("https://www.openstreetmap.org/export/embed.html?bbox=" + bbox
            + f"&layer=mapnik&marker={la:g},{ln:g}")

def osm_link_url(lat, lng) -> str:
    coords = valid_coords(lat, lng)
    if not coords:
        return ""
    return (f"https://www.openstreetmap.org/?mlat={coords[0]:.6f}"
            f"&mlon={coords[1]:.6f}#map=15/{coords[0]:.6f}/{coords[1]:.6f}")

def _v(fields, k):
    f = (fields or {}).get(k) or {}
    return f.get("value") if isinstance(f, dict) else f
def esc(x): return html.escape(str(x)) if x not in (None, "") else ""

def render_hash(html_text: str, image_files=(), logo_file=None) -> str:
    """Hash of everything that determines the rendered brochure: the full
    generated HTML (template + theme CSS, every field/setting/profile
    value, captions, photo paths in order) plus the actual bytes of each
    photo and the logo, so a photo replaced at the same path (re-clean,
    crop, enhance) also changes the hash. Preview and download store and
    compare this hash: equal hash = the download is the preview the user
    saw; different hash = something changed since the preview."""
    h = hashlib.sha256()
    h.update(b"html\0"); h.update((html_text or "").encode("utf-8", "replace"))
    for label, files in (("photo", list(image_files or [])),
                         ("logo", [logo_file] if logo_file else [])):
        for f in files:
            h.update(b"\0" + label.encode() + b"\0")
            try:
                with open(f, "rb") as fh:
                    for chunk in iter(lambda: fh.read(1024 * 256), b""):
                        h.update(chunk)
            except OSError:
                h.update(b"<missing:" + str(f).encode("utf-8", "replace") + b">")
    return h.hexdigest()

def _split_text_chunks(text: str, max_chars: int) -> list[str]:
    """Split long text into page-sized chunks without losing content:
    paragraph boundaries first, then sentences, then words; a single
    over-long word is hard-split. Only boundary whitespace is normalised."""
    text = str(text or "")
    if len(text) <= max_chars:
        return [text] if text else []
    chunks, cur = [], ""
    def push(piece, sep):
        nonlocal cur
        piece = piece.strip()
        if not piece:
            return
        while len(piece) > max_chars:  # one huge word/line: hard split
            room = max_chars - len(cur) - (len(sep) if cur else 0)
            if room < 80:
                if cur: chunks.append(cur); cur = ""
                room = max_chars
            cur = (cur + sep + piece[:room]) if cur else piece[:room]
            piece = piece[room:]
            chunks.append(cur); cur = ""
        if cur and len(cur) + len(sep) + len(piece) > max_chars:
            chunks.append(cur); cur = piece
        else:
            cur = (cur + sep + piece) if cur else piece
    for para in re.split(r"\n\s*\n", text):
        if len(para) <= max_chars:
            push(para, "\n\n"); continue
        for line in para.split("\n"):
            if len(line) <= max_chars:
                push(line, "\n"); continue
            for sent in re.split(r"(?<=[.!؟])\s+", line):
                if len(sent) <= max_chars:
                    push(sent, " "); continue
                for word in sent.split(" "):
                    push(word, " ")
    if cur:
        chunks.append(cur)
    return chunks

# ---------- contrast correction (WCAG relative luminance) ----------
def _rgb(hexc):
    try:
        h = str(hexc).strip().lstrip("#")
        if len(h) == 3: h = "".join(c * 2 for c in h)
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    except Exception:
        return None

def _lum(rgb):
    def chan(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (chan(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b

def contrast_ratio(fg, bg):
    a, b = _rgb(fg), _rgb(bg)
    if a is None or b is None: return 21.0
    la, lb = _lum(a), _lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)

def ensure_contrast(fg, bg, minimum=4.5):
    """Darken/lighten fg (keeping hue) until it reads clearly on bg."""
    rgb, bgrgb = _rgb(fg), _rgb(bg)
    if rgb is None or bgrgb is None: return fg
    if contrast_ratio(fg, bg) >= minimum: return fg
    # move toward whichever of black/white contrasts better with bg
    target = (0, 0, 0) if contrast_ratio("#000000", bg) >= contrast_ratio("#ffffff", bg) else (255, 255, 255)
    for step in range(1, 41):
        t = step / 40
        mixed = tuple(round(c + (target[i] - c) * t) for i, c in enumerate(rgb))
        cand = "#%02x%02x%02x" % mixed
        if contrast_ratio(cand, bg) >= minimum: return cand
    return "#000000" if target == (0, 0, 0) else "#ffffff"

def best_ink(bg, preferred=None):
    """Readable ink colour on bg, preferring the theme ink when it passes."""
    if preferred and contrast_ratio(preferred, bg) >= 4.5: return preferred
    return ensure_contrast("#111111" if contrast_ratio("#111111", bg) >= contrast_ratio("#ffffff", bg)
                           else "#ffffff", bg)

# ---------- generated cover title (verified fields only, never invented) ----------
_CAT_EN = {"house": "House", "apartment": "Apartment", "flat": "Apartment", "plot": "Plot",
           "commercial": "Commercial Property", "shop": "Shop", "office": "Office",
           "farmhouse": "Farmhouse", "villa": "Villa", "townhouse": "Townhouse"}
_CAT_UR = {"house": "مکان", "apartment": "اپارٹمنٹ", "flat": "فلیٹ", "plot": "پلاٹ",
           "commercial": "کمرشل پراپرٹی", "shop": "دکان", "office": "دفتر", "farmhouse": "فارم ہاؤس"}
_UNIT_EN = {"marla": "Marla", "kanal": "Kanal", "sqft": "Sq Ft", "sqyd": "Sq Yd",
            "sqm": "Sq M", "acre": "Acre"}
_UNIT_UR = {"marla": "مرلہ", "kanal": "کنال", "sqft": "مربع فٹ", "sqyd": "گز",
            "sqm": "مربع میٹر", "acre": "ایکڑ"}

def _fmt_num(v):
    try:
        f = float(v)
        return f"{f:g}"
    except Exception:
        return str(v)

def full_location(fields):
    """Full verified location, de-duplicated (city inside area_name etc)."""
    parts = []
    for k in ("address", "area_name", "city"):
        val = str(_v(fields, k) or "").strip()
        if not val: continue
        if any(val.lower() in p.lower() for p in parts): continue
        parts = [p for p in parts if p.lower() not in val.lower()]
        parts.append(val)
    return ", ".join(parts)

def generated_title(fields, lang="en"):
    """e.g. '5 Marla House for Sale in DHA Phase 6, Lahore' from present fields
    only. Returns '' when there is not enough verified data to say anything
    more useful than the extracted title."""
    rtl = str(lang).startswith("ur")
    area_v, area_u = _v(fields, "area_value"), _v(fields, "area_unit")
    cat = str(_v(fields, "category") or "").strip().lower()
    purpose = str(_v(fields, "purpose") or "").strip().lower()
    loc_parts = []
    for k in ("area_name", "city"):
        val = str(_v(fields, k) or "").strip()
        if val and not any(val.lower() in p.lower() for p in loc_parts):
            loc_parts.append(val)
    loc = ", ".join(loc_parts)
    head = []
    if area_v not in (None, "") and area_u:
        head.append(f"{_fmt_num(area_v)} {(_UNIT_UR if rtl else _UNIT_EN).get(str(area_u).lower(), str(area_u))}")
    if cat:
        head.append((_CAT_UR if rtl else _CAT_EN).get(cat, cat.replace("_", " ").title()))
    if not head:
        return ""
    # Need at least two verified components beyond a bare category word.
    components = len(head) + (1 if purpose in ("sale", "rent") else 0) + (1 if loc else 0)
    if components < 2:
        return ""
    title = " ".join(head)
    if purpose == "sale":
        title += " برائے فروخت" if rtl else " for Sale"
    elif purpose == "rent":
        title += " کرائے کے لیے" if rtl else " for Rent"
    if loc:
        title += f" — {loc}" if rtl else f" in {loc}"
    return title

BASE_CSS = """
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:var(--font-body);color:#1a1a1a;background:#fff}
.page{position:relative;overflow:hidden;page-break-after:always;background:var(--primary)}
.page:last-child{page-break-after:auto}
.a4 .page{width:210mm;height:297mm}
.digital .page{width:1080px;height:1350px}
.hero{width:100%;height:58%;object-fit:cover;display:block}
.cover-text{padding:10mm 12mm}
h1{font-family:var(--font-head);font-size:34pt;line-height:1.15}
.price{font-size:22pt;color:var(--accent);font-weight:700;margin-top:4mm}
.stats{display:flex;gap:6mm;flex-wrap:wrap;padding:6mm 12mm}
.stat{background:var(--secondary);border-radius:4mm;padding:4mm 6mm;text-align:center;min-width:28mm}
.stat b{display:block;font-size:18pt}.stat span{font-size:10pt;text-transform:uppercase;letter-spacing:.08em}
section{padding:6mm 12mm}h2{font-family:var(--font-head);font-size:18pt;margin-bottom:3mm;color:var(--accent)}
p{font-size:12pt;line-height:1.6;white-space:pre-wrap}
table{width:100%;border-collapse:collapse;font-size:11.5pt}
td{padding:2.2mm 2mm;border-bottom:1px solid #0002}td:first-child{font-weight:600;width:40%}
.features{display:flex;flex-wrap:wrap;gap:2.5mm}.features li{list-style:none;background:var(--secondary);
 border-radius:99px;padding:2mm 4mm;font-size:11pt}
.gallery{display:grid;grid-template-columns:1fr 1fr;gap:4mm;padding:8mm 12mm}
.gallery img{width:100%;height:105mm;object-fit:cover;border-radius:3mm}
.digital .gallery img{height:430px}
figcaption{font-size:10pt;text-align:center;padding-top:1.5mm}
.contact{position:absolute;left:0;right:0;bottom:0;padding:7mm 12mm;background:var(--secondary);
 display:flex;justify-content:space-between;align-items:center;gap:6mm}
.contact img.logo{max-height:18mm;max-width:45mm;object-fit:contain}
.contact .qr{width:26mm;height:26mm}
.footer{font-size:9pt;opacity:.75;margin-top:2mm}

/* Company profile auto-placement (mandatory on every brochure) */
.brand-bar{position:relative;z-index:5;display:flex;align-items:center;gap:4mm;
 padding:0 0 4mm 0;background:transparent;color:inherit}
.brochure .hero-img{height:100mm;flex:none;width:100%}
.brochure[data-layout=digital] .hero-img{height:500px}
.brochure .cover{height:auto}
.brochure .stats-strip{padding:4mm 0}
.brochure .logo-chip img.logo{filter:none!important;height:auto}
.brand-bar .logo-chip{background:#fff;border-radius:2.5mm;padding:1.5mm 2.5mm;display:flex;align-items:center}
.brand-bar img.logo{max-height:13mm;max-width:38mm;object-fit:contain;display:block}
.brand-bar .company-name{font-family:var(--font-head);font-size:16pt;font-weight:700;line-height:1.15;overflow-wrap:anywhere}
.brand-bar .company-name.long{font-size:11.5pt}
.brand-bar .company-tagline{font-size:9.5pt;opacity:.9;overflow-wrap:anywhere}
.page-footer{position:absolute;left:0;right:0;bottom:0;z-index:5;display:flex;align-items:center;gap:4mm;
 padding:2.6mm 8mm;background:var(--secondary);font-size:9pt}
.page-footer .logo-chip{background:#fff;border-radius:1.8mm;padding:1mm 2mm;display:flex}
.page-footer img.logo{max-height:8mm;max-width:24mm;object-fit:contain;display:block}
.page-footer .foot-name{font-weight:700;overflow-wrap:anywhere;max-width:38%}
.page-footer .foot-items{margin-inline-start:auto;text-align:end;overflow-wrap:anywhere}
.contact-page{padding:16mm 14mm;display:flex;flex-direction:column;gap:5mm;align-items:flex-start}
.contact-page .logo-chip{background:#fff;border-radius:3mm;padding:3mm 4mm;display:flex}
.contact-page img.logo{max-height:26mm;max-width:70mm;object-fit:contain}
.contact-page h2{font-size:26pt}
.contact-page .company-name{font-family:var(--font-head);font-size:24pt;font-weight:700;overflow-wrap:anywhere}
.contact-page .company-name.long{font-size:16pt}
.contact-lines{font-size:13pt;line-height:1.9;overflow-wrap:anywhere}
.contact-page .qr{width:38mm;height:38mm}
[dir=rtl] body{font-family:'Noto Nastaliq Urdu','Noto Sans Arabic',sans-serif;line-height:2}
"""

# Layout defaults applied BEFORE the theme CSS so each theme can genuinely
# restyle stats, badge, features grid and gallery (previously one override
# layer after the theme flattened every design to the same look).
def _defaults_css(paper, ink, secondary, accent, template_id=""):
    stat_bg = secondary
    stat_ink = best_ink(stat_bg, ink)
    badge_ink = best_ink(accent)
    centred = get_template(template_id)["align"] == "center"
    return f"""
.brochure .page{{display:flex;flex-direction:column}}
.brochure .page-body{{flex:1 1 auto;display:flex;flex-direction:column;min-height:0}}
.brochure .cover-text{{padding:6mm 0 0}}
.brochure .subtitle{{margin-top:2.5mm;font-size:13pt;line-height:1.45}}
.brochure .badge{{font-family:var(--font-label);background:{accent};color:{badge_ink};width:fit-content;align-self:{'center' if centred else 'flex-start'}}}
.brochure .stats-strip{{display:flex;flex-wrap:wrap;gap:3mm;width:100%;justify-content:center}}
.brochure .stat{{flex:1 1 22mm;max-width:56mm;min-width:22mm;background:{stat_bg};color:{stat_ink};
 border:1px solid {accent};border-radius:3mm;padding:4mm 2mm;text-align:center}}
.brochure .stat .stat-value{{display:block;font-size:19pt;font-weight:800;line-height:1.1;color:{stat_ink}}}
.brochure .stat .stat-label{{font-family:var(--font-label);display:block;font-size:8.5pt;font-weight:600;letter-spacing:.07em;
 text-transform:uppercase;margin-top:1.5mm;color:{stat_ink};opacity:.88}}
.brochure[dir=rtl] .stat .stat-label{{letter-spacing:0;text-transform:none;font-size:10pt}}
.brochure .hero-img{{object-fit:cover;flex:none}}
.brochure .hero-large{{height:148mm}}
.brochure .hero-medium{{height:130mm}}
.brochure .hero-small{{height:110mm}}
.brochure .hero-xsmall{{height:76mm}}
.brochure[data-layout=digital] .hero-large{{height:640px}}
.brochure[data-layout=digital] .hero-medium{{height:540px}}
.brochure[data-layout=digital] .hero-small{{height:460px}}
.brochure[data-layout=digital] .hero-xsmall{{height:330px}}
.brochure .cover-no-photo .title{{font-size:40pt;margin-top:14mm}}
.brochure .cover-no-photo .subtitle{{font-size:15pt}}
.brochure .block{{margin-top:7mm}}
.brochure .specs-photo{{width:100%;height:50mm;object-fit:cover;border-radius:3mm;margin-bottom:5mm}}
.brochure[data-layout=digital] .specs-photo{{height:300px}}
.brochure .area-table{{width:100%;border-collapse:collapse;margin-top:2mm}}
.brochure .area-table th,.brochure .area-table td{{padding:1.9mm 3mm;text-align:start;
 border-bottom:1px solid rgba(128,128,128,.35);font-size:11pt}}
.brochure .area-table th{{background:{stat_bg};color:{stat_ink}}}
.brochure .area-table tr.area-original td{{font-weight:800;background:{stat_bg};color:{stat_ink}}}
.brochure .gallery{{display:grid;gap:4mm;padding:0;width:100%;flex:1 1 auto;align-content:stretch}}
.brochure .gallery-item{{overflow:hidden;min-height:0}}
.brochure .gallery-item img{{width:100%;height:100%;object-fit:cover;display:block}}
.brochure .gallery-1{{grid-template-columns:1fr}}
.brochure .gallery-1 .gallery-item{{min-height:175mm}}
.brochure .gallery-2{{grid-template-columns:1fr 1fr}}
.brochure .gallery-2 .gallery-item{{min-height:165mm}}
.brochure .gallery-3{{grid-template-columns:1fr 1fr}}
.brochure .gallery-3 .gallery-item:first-child{{grid-column:1/-1}}
.brochure .gallery-3 .gallery-item:first-child{{min-height:105mm}}
.brochure .gallery-3 .gallery-item{{min-height:82mm}}
.brochure .gallery-4plus{{grid-template-columns:1fr 1fr}}
.brochure .gallery-4plus .gallery-item{{min-height:98mm}}
.brochure .gallery-inline{{flex:none;margin-top:5mm}}
.brochure .gallery-inline .gallery-item{{min-height:72mm}}
.brochure .gallery-inline.gallery-1 .gallery-item{{min-height:88mm}}
.brochure[data-layout=digital] .gallery-1 .gallery-item{{min-height:800px}}
.brochure[data-layout=digital] .gallery-2 .gallery-item{{min-height:760px}}
.brochure[data-layout=digital] .gallery-3 .gallery-item:first-child{{min-height:480px}}
.brochure[data-layout=digital] .gallery-3 .gallery-item{{min-height:380px}}
.brochure[data-layout=digital] .gallery-4plus .gallery-item{{min-height:450px}}
.brochure[data-layout=digital] .gallery-inline .gallery-item{{min-height:340px}}
.brochure .features-grid{{display:grid;grid-template-columns:repeat(3,1fr);gap:2.5mm}}
.brochure[data-layout=digital] .page{{height:1350px;overflow:hidden}}
.brochure .feature{{list-style:none}}
.brochure .detail-page .page-body,.brochure .gallery-page .page-body{{min-height:0;overflow:hidden}}
.brochure .map-wrap{{margin-top:3mm}}
.brochure .map-frame{{width:100%;height:62mm;border:1px solid rgba(128,128,128,.45);border-radius:2.5mm;display:block;background:#e8eef2}}
.brochure[data-layout=digital] .map-frame{{height:420px}}
/* Square tile shown square (no cover-crop) so the pin % is exact. */
.brochure .map-picture-wrap{{position:relative;width:fit-content;max-width:100%;margin:2mm auto 0;border:1px solid rgba(128,128,128,.45);border-radius:2.5mm;overflow:hidden}}
.brochure .map-picture{{width:62mm;height:62mm;display:block}}
.brochure[data-layout=digital] .map-picture{{width:420px;height:420px}}
.brochure .map-pin{{position:absolute;width:22px;height:30px;margin-left:-11px;margin-top:-30px;pointer-events:none}}
.brochure .map-credit{{font-size:8.5pt;margin-top:1.5mm;opacity:.85}}
.brochure .map-credit a{{color:inherit;text-decoration:underline}}
.brochure .qr{{background:#fff;padding:2.2mm;object-fit:contain}}
"""

# Safety layer applied AFTER the theme CSS: only contrast/legibility
# guarantees that must hold in every theme. It must not restyle design
# elements (stats, badge, grids) or themes collapse to one look again.
def _safety_css(paper, ink, secondary, accent, template_id=""):
    tmpl = get_template(template_id)
    style = tmpl["price_style"]
    if style == "dark-on-light":
        # Light pill/sticker behind the price (Neo-Brutalist, Retro): dark
        # text contrast-corrected against the pill, NOT white/cream text
        # corrected against the dark paper (that made the price invisible).
        pill = tmpl.get("price_bg") or accent
        price_rule = f"color:{ensure_contrast('#17130f', pill)}!important"
    elif style == "white":
        price_rule = "color:#ffffff!important"
    elif style == "gradient-text":
        price_rule = (f"background:{tmpl['gradient']};-webkit-background-clip:text;"
                      "background-clip:text;color:transparent!important;width:fit-content")
    elif style == "ink":
        price_rule = f"color:{ensure_contrast(ink, paper)}!important"
    else:  # accent
        price_rule = f"color:{ensure_contrast(accent, paper)}!important"
    foot_ink = best_ink(secondary, ink)
    return f"""
.brochure .price{{{price_rule}}}
.brochure .price,.brochure .stat-value{{font-variant-numeric:tabular-nums lining-nums}}
.brochure .price-currency{{font-size:.52em;font-weight:600;letter-spacing:.04em}}
.brochure .hero-img,.brochure .gallery-item img{{object-position:center 35%}}
.brochure .gallery-item{{position:relative}}
.brochure .gallery-item figcaption{{position:absolute;left:0;right:0;bottom:0;z-index:2;
 padding:6mm 3mm 2mm;color:#ffffff;text-align:center;
 background:linear-gradient(to top,rgba(10,6,3,.78),rgba(10,6,3,0))}}
.brochure[dir=rtl] .title{{font-size:27pt;line-height:1.9}}
.brochure[dir=rtl] .subtitle{{line-height:2}}
.brochure[dir=rtl] .block-title{{line-height:1.9}}
.brochure[dir=rtl] .page-body{{line-height:2.1}}
.brochure[dir=rtl] *{{letter-spacing:0!important;text-transform:none!important}}
.brochure[dir=rtl] .price,.brochure[dir=rtl] .stat-value{{direction:ltr;unicode-bidi:isolate}}
.brochure .page-footer{{position:static;flex:none;margin:6mm -14mm -14mm;padding:3mm 14mm;
 background:{secondary}!important;color:{foot_ink}!important}}
.brochure.bleed .page-footer{{margin:6mm -17mm -17mm;padding:3mm 17mm}}
.brochure[data-layout=digital] .page-footer{{margin:36px -56px -56px;padding:16px 56px}}
.brochure .contact{{position:static;flex:none;margin:7mm -14mm -14mm;padding:6mm 14mm;
 background:{secondary}!important;color:{foot_ink}!important}}
.brochure[data-layout=digital] .contact{{margin:36px -56px -56px;padding:28px 56px}}
.brochure .contact-page{{flex:1 1 auto;justify-content:center}}
/* Structure pages have zero page padding (their inner panel/body carries
   it), so the digital negative-margin bleed above would push the footer
   56px past the page edge and clip it. Keep it inside those pages. */
.brochure[data-layout=digital][data-structure=poster] .page-footer,
.brochure[data-layout=digital][data-structure=split] .page-footer,
.brochure[data-layout=digital][data-structure=cinematic] .page-footer,
.brochure[data-layout=digital][data-structure=sidebar] .page-footer{{margin:0;padding:16px 56px}}
.brochure[data-layout=digital][data-structure=poster] .contact,
.brochure[data-layout=digital][data-structure=split] .contact,
.brochure[data-layout=digital][data-structure=cinematic] .contact,
.brochure[data-layout=digital][data-structure=sidebar] .contact{{margin:36px 0 0;padding:28px 56px}}
/* Long text must wrap and shrink, never clip off the fixed-size page.
   Pagination splits sections across pages; these rules cover the cover
   and single-line elements that cannot paginate. */
.brochure .title,.brochure .subtitle,.brochure .price,.brochure .stat-value,
.brochure .block p,.brochure .specs-table th,.brochure .specs-table td,
.brochure .feature,.brochure .gallery-item figcaption,
.brochure .contact-lines,.brochure .page-footer{{overflow-wrap:anywhere}}
.brochure .title.title-long{{font-size:23pt;line-height:1.25}}
.brochure .title.title-xlong{{font-size:17pt;line-height:1.3}}
.brochure[dir=rtl] .title.title-long{{font-size:20pt;line-height:1.8}}
.brochure[dir=rtl] .title.title-xlong{{font-size:16pt;line-height:1.8}}
.brochure .subtitle.subtitle-long{{font-size:11pt;line-height:1.5}}
.brochure .subtitle.subtitle-xlong{{font-size:9.5pt;line-height:1.5}}
.brochure .price.price-long{{font-size:16pt}}
.brochure .gallery-item figcaption.caption-long{{font-size:8pt;line-height:1.35}}
/* Hero size classes must beat theme `.page .hero-img` heights, or the
   long-title hero shrink above silently does nothing and stats clip. */
.brochure .page .hero-img.hero-large{{height:148mm}}
.brochure .page .hero-img.hero-medium{{height:130mm}}
.brochure .page .hero-img.hero-small{{height:110mm}}
.brochure .page .hero-img.hero-xsmall{{height:76mm}}
.brochure[data-layout=digital] .page .hero-img.hero-large{{height:640px}}
.brochure[data-layout=digital] .page .hero-img.hero-medium{{height:540px}}
.brochure[data-layout=digital] .page .hero-img.hero-small{{height:460px}}
.brochure[data-layout=digital] .page .hero-img.hero-xsmall{{height:330px}}
"""

def _override_css(paper, ink, secondary, accent, template_id=""):
    """Back-compat: defaults + safety combined (tests/tools may call this)."""
    return _defaults_css(paper, ink, secondary, accent, template_id) + _safety_css(paper, ink, secondary, accent, template_id)

_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3,8}$")
def _safe_color(v, fallback=""):
    v = str(v or "").strip()
    return v if _COLOR_RE.match(v) else fallback

def _wa_number(raw) -> str:
    digits = "".join(c for c in str(raw or "") if c.isdigit())
    if digits.startswith("0") and len(digits) == 11:
        digits = "92" + digits[1:]  # Pakistani local 03xx -> international
    return digits

def build_html(brochure, prop, profile, image_files: list[Path], logo_file: Path | None = None,
               captions: list[str] | None = None) -> str:
    # Stored JSON can carry wrong types (restored backups, older
    # clients, hand-edited settings): rendering must degrade to the
    # defaults, never 500 and leave the brochure permanently broken.
    fields = prop.fields if isinstance(getattr(prop, "fields", None), dict) else {}
    settings = brochure.settings if isinstance(
        getattr(brochure, "settings", None), dict) else {}
    lang = str(brochure.language or "en"); rtl = lang.startswith("ur")
    tmpl = get_template(brochure.template_id)  # unknown/legacy -> default design
    _pc = (profile.get("colors") if isinstance(profile, dict) else getattr(profile, "colors", None)) or {}
    if not isinstance(_pc, dict):
        _pc = {}
    _sc = settings.get("colors")
    colors = {**tmpl["colors"], **_pc, **(_sc if isinstance(_sc, dict) else {})}
    colors = {k: _safe_color(v, tmpl["colors"].get(k, "#111111")) for k, v in colors.items()}
    paper = tmpl.get("paper", "#ffffff"); ink = tmpl.get("ink", "#1a1a1a")
    # If the company supplied brand colours, the accent is contrast-corrected
    # against the paper it will actually be printed on.
    colors["accent"] = ensure_contrast(colors.get("accent", ink), paper)
    dark = _lum(_rgb(paper) or (255, 255, 255)) < 0.18
    _pf = profile.get("font") if isinstance(profile, dict) else getattr(profile, "font", "")
    # Data-driven fonts from template metadata; an explicit user/profile font
    # choice (a bundled family name, or serif/sans) overrides the headline.
    _choice = str(settings.get("font") or _pf or "").strip()
    _by_lower = {f.lower(): f for f in FONT_FAMILIES}
    if _choice.lower() in _by_lower:
        head_family = _by_lower[_choice.lower()]
    elif _choice.lower() == "serif":
        head_family = "Playfair Display"
    elif _choice.lower() == "sans":
        head_family = "Montserrat"
    else:
        head_family = tmpl["head_font"]
    head = font_stack(head_family)
    body_font = font_stack(tmpl["body_font"])
    label_font = font_stack(tmpl["label_font"])
    if rtl:  # Nastaliq override for every role in Urdu brochures
        head = body_font = label_font = "'Noto Nastaliq Urdu','Noto Sans Arabic',serif"
    _default_blocks = ["cover","hero","stats","overview","specs","features","description","gallery","map-address","qr","contact"]
    blocks = settings.get("blocks")
    if not isinstance(blocks, list) or not all(isinstance(b, str) for b in blocks):
        blocks = list(_default_blocks)
    order = settings.get("block_order")
    if not isinstance(order, list) or not all(isinstance(b, str) for b in order):
        order = blocks
    # The app UI names the location block "map"; the renderer historically
    # used "map-address". Accept both so the Location section can render.
    _alias = {"map": "map-address"}
    blocks = [_alias.get(b, b) for b in blocks]
    order = [_alias.get(b, b) for b in order]
    enabled = [b for b in order if b in blocks]
    def _ord(name):
        return enabled.index(name) if name in enabled else 99
    # Cover title: explicit override > user-verified title > generated from
    # verified fields > extracted title > graceful fallback.
    existing_title = str(_v(fields, "title") or "").strip()
    title_verified = bool((fields.get("title") or {}).get("verified_by_user")) \
        if isinstance(fields.get("title"), dict) else False
    gen_title = generated_title(fields, lang)
    _title_override = settings.get("title_override")
    title = (_title_override if isinstance(_title_override, str) else "") or \
        (existing_title if title_verified and existing_title else "") or \
        gen_title or existing_title or ("پراپرٹی" if rtl else "Property")
    # Never print description_original: it is the source listing text and
    # routinely carries the previous agency's phone/name. Use the cleaned
    # description, else a description derived from the verified fields.
    _desc_override = settings.get("description_override")
    desc = (_desc_override if isinstance(_desc_override, str) else "") \
        or _v(fields, "description_clean") or ""
    if not isinstance(desc, str):
        desc = str(desc)
    if not desc:
        try:
            from .parser import generate_description
            _feats = [f.get("value") if isinstance(f, dict) else f
                      for f in (getattr(prop, "features", None) or [])]
            desc = generate_description(fields, [str(f) for f in _feats if f]) or ""
        except Exception:
            desc = ""
    price = format_money(_v(fields, "price_amount"), _v(fields, "price_currency"),
                         _v(fields, "price_period"))
    _pm = re.match(r"^([A-Za-z]{2,4})\s+(.+)$", price or "")
    price_html = (f'<span class="price-currency">{esc(_pm.group(1))}</span> {esc(_pm.group(2))}'
                  if _pm else esc(price))
    loc = full_location(fields)
    hero = image_files[0] if image_files else None
    gallery_imgs = list(image_files[1:]) if len(image_files) > 1 else []
    H = {"overview": "جائزہ" if rtl else "Overview",
         "specs": "تفصیلات" if rtl else "Specifications",
         "features": "خصوصیات اور سہولتیں" if rtl else "Features & Amenities",
         "nearby": "قریب میں" if rtl else "Nearby",
         "description": "تفصیل" if rtl else "Description",
         "gallery": "تصاویر" if rtl else "Gallery",
         "location": "مقام" if rtl else "Location",
         "area_conv": "رقبے کی تبدیلی" if rtl else "Area Conversions",
         "unit": "اکائی" if rtl else "Unit", "area": "رقبہ" if rtl else "Area"}
    stat_labels = [("bedrooms", "بیڈ روم" if rtl else "Bedrooms"),
                   ("bathrooms", "باتھ روم" if rtl else "Bathrooms"),
                   ("kitchens", "کچن" if rtl else "Kitchens"),
                   ("floors", "منزلیں" if rtl else "Floors"),
                   ("lounges", "لاؤنج" if rtl else "Lounges"),
                   ("drawing_rooms", "ڈرائنگ روم" if rtl else "Drawing Rooms"),
                   ("servant_rooms", "ملازم کے کمرے" if rtl else "Servant Rooms"),
                   ("parking", "پارکنگ" if rtl else "Parking")]
    _stat_by_key = {k: (_fmt_num(_v(fields, k)), label)
                    for k, label in stat_labels if _v(fields, k) not in (None, "")}
    stats = [_stat_by_key[k] for k in ("bedrooms", "bathrooms") if k in _stat_by_key]
    if _v(fields, "area_value"):
        unit = _v(fields, "area_unit") or ""
        unit_label = (_UNIT_UR if rtl else _UNIT_EN).get(str(unit).lower(), str(unit))
        stats.append((f"{_fmt_num(_v(fields, 'area_value'))} {unit_label}".strip(),
                      "رقبہ" if rtl else "Area"))
    stats += [_stat_by_key[k] for k, _ in stat_labels
              if k not in ("bedrooms", "bathrooms") and k in _stat_by_key]
    specs = []
    for k, label in [("category", "قسم" if rtl else "Category"),
                     ("purpose", "مقصد" if rtl else "Purpose"),
                     ("city", "شہر" if rtl else "City"),
                     ("area_name", "علاقہ" if rtl else "Area / Locality"),
                     ("address", "پتہ" if rtl else "Address"),
                     ("bedrooms", "بیڈ روم" if rtl else "Bedrooms"),
                     ("bathrooms", "باتھ روم" if rtl else "Bathrooms"),
                     ("kitchens", "کچن" if rtl else "Kitchens"),
                     ("floors", "منزلیں" if rtl else "Floors"),
                     ("lounges", "لاؤنج" if rtl else "Lounges"),
                     ("drawing_rooms", "ڈرائنگ روم" if rtl else "Drawing Rooms"),
                     ("servant_rooms", "ملازم کے کمرے" if rtl else "Servant Rooms"),
                     ("parking", "پارکنگ" if rtl else "Parking"),
                     ("construction_year", "تعمیر کا سال" if rtl else "Built"),
                     ("construction_status", "حالت" if rtl else "Status"),
                     ("finish", "فنش" if rtl else "Finish")]:
        if _v(fields, k) not in (None, ""):
            val = str(_v(fields, k))
            if k in ("category", "purpose", "construction_status") and not rtl:
                val = val.replace("_", " ").title()
            specs.append((label, val))
    area_rows = []
    if _v(fields, "area_value") and _v(fields, "area_unit"):
        try:
            _av = float(_v(fields, "area_value"))
        except (TypeError, ValueError):
            _av = None
        conv = area_conversions(_av, _v(fields, "area_unit")) if _av else {}
        unit_names = {"marla": "Marla", "kanal": "Kanal", "sqft": "Sq Ft",
                      "sqyd": "Sq Yd", "sqm": "Sq M", "acre": "Acre"}
        for u in ("marla", "kanal", "sqft", "sqyd", "sqm", "acre"):
            v = conv.get(u)
            if v:
                label = (_UNIT_UR.get(u) if rtl else unit_names[u])
                area_rows.append((label, f"{v:,.4g}", u == str(_v(fields, "area_unit")).lower()))
    if _v(fields, "covered_area"):
        _cu = _v(fields, "covered_area_unit") or ""
        _cul = (_UNIT_UR if rtl else _UNIT_EN).get(str(_cu).lower(), str(_cu))
        specs.append(("تعمیر شدہ رقبہ" if rtl else "Covered Area",
                      f"{_fmt_num(_v(fields, 'covered_area'))} {_cul}".strip()))
    for item in (getattr(prop, "extra_specs", None) or []):
        if isinstance(item, dict) and item.get("label") and item.get("value"):
            specs.append((str(item["label"]), str(item["value"])))
    def _feat_list(items):
        if not isinstance(items, list):
            return []
        return [str(f.get("value")) if isinstance(f, dict) and f.get("value") is not None
                else str(f) for f in items if f]
    features = _feat_list(getattr(prop, "features", None))
    amenities = _feat_list(getattr(prop, "amenities", None))
    nearby = _feat_list(getattr(prop, "nearby", None))
    nearby = [f for f in nearby if f]
    all_feats = [f for f in features + amenities if f]
    # --- Company profile: mandatory auto-placement on every brochure ---
    P = {}
    if profile:
        if isinstance(profile, dict): P = dict(profile)
        else:
            P = {k: getattr(profile, k, None) for k in
                 ("name","tagline","phones","whatsapp","email","address","website","social","colors","font","footer")}
    vis = {"logo":True,"name":True,"tagline":True,"phone":True,"whatsapp":True,"email":True,
           "address":True,"website":True,"socials":True,"qr":True}
    _vis = settings.get("contact_visibility")
    if isinstance(_vis, dict):
        vis.update({k: bool(v) for k, v in _vis.items() if k in vis})
    tagline = settings.get("tagline_override") or P.get("tagline") or ""
    if not isinstance(tagline, str):
        tagline = str(tagline)
    if tagline and P.get("name") and str(tagline).strip().lower() == str(P["name"]).strip().lower():
        tagline = ""  # never print the company name twice as its own tagline
    _phones = P.get("phones")
    phones = [str(x) for x in _phones if x] if isinstance(_phones, list) \
        else ([str(_phones)] if _phones else [])
    socials = P.get("social") or {}
    if isinstance(socials, dict):
        social_items = [f"{k}: {v}" for k, v in socials.items() if v]
    else:
        social_items = [str(x) for x in socials if x]
    L = {"contact": "رابطہ کریں" if rtl else "Contact Us",
         "whatsapp": "واٹس ایپ" if rtl else "WhatsApp",
         "phone": "فون" if rtl else "Phone", "email": "ای میل" if rtl else "Email",
         "website": "ویب سائٹ" if rtl else "Website", "address": "پتہ" if rtl else "Address"}
    # Contact lines exclude name/tagline: they are printed once as the heading.
    contact_lines = []
    if vis["phone"] and phones: contact_lines.append(L["phone"] + ": " + " · ".join(esc(x) for x in phones))
    if vis["whatsapp"] and P.get("whatsapp"): contact_lines.append(L["whatsapp"] + ": " + esc(P["whatsapp"]))
    if vis["email"] and P.get("email"): contact_lines.append(L["email"] + ": " + esc(P["email"]))
    if vis["website"] and P.get("website"): contact_lines.append(L["website"] + ": " + esc(P["website"]))
    if vis["address"] and P.get("address"): contact_lines.append(L["address"] + ": " + esc(P["address"]))
    if vis["socials"] and social_items: contact_lines += [esc(x) for x in social_items]
    qr_choice = settings.get("qr_target") or "whatsapp"
    qr_target = ""
    if qr_choice == "whatsapp" and P.get("whatsapp"):
        qr_target = "https://wa.me/" + _wa_number(P["whatsapp"])
    elif qr_choice == "phone" and phones:
        qr_target = "tel:" + "".join(c for c in phones[0] if c.isdigit() or c == "+")
    elif qr_choice == "website" and P.get("website"): qr_target = str(P["website"])
    elif qr_choice == "source" and prop.source_url: qr_target = prop.source_url
    if not qr_target:  # sensible fallback chain
        if P.get("whatsapp"): qr_target = "https://wa.me/" + _wa_number(P["whatsapp"])
        elif P.get("website"): qr_target = str(P["website"])
        elif prop.source_url: qr_target = prop.source_url
    footer = settings.get("footer_override") or settings.get("footer") or P.get("footer") or ""
    if not isinstance(footer, str):
        footer = str(footer)
    # Footer text that merely repeats the company name/tagline is dropped.
    if footer and str(footer).strip().lower() in {
            str(P.get("name") or "").strip().lower(), str(tagline).strip().lower()}:
        footer = ""
    if settings.get("source_credit") and prop.source_url:
        footer = (footer + f"  Source: {prop.source_url}").strip()
    has_logo = bool(vis["logo"] and logo_file and Path(logo_file).exists())
    # A QR that only points at the source listing is not company contact info
    # and must not create a near-blank Contact Us page on its own.
    qr_is_company = bool(qr_target and prop.source_url != qr_target and "qr" in enabled)
    has_contact_info = bool(contact_lines or (qr_is_company and vis["qr"]))
    def img_tag(p, cls=""):
        return f'<img class="{cls}" src="file://{Path(p).resolve()}" alt="">'
    def logo_chip():
        return f'<span class="logo-chip">{img_tag(logo_file, "logo")}</span>' if has_logo else ""
    def name_html(cls="company-name brand-name"):
        if not (vis["name"] and P.get("name")): return ""
        long_cls = " long" if len(str(P["name"])) > 28 else ""
        return f'<div class="{cls}{long_cls}">{esc(P["name"])}</div>'
    def brand_bar(has_hero):
        if not (has_logo or (vis["name"] and P.get("name"))): return ""
        tag = f'<div class="company-tagline brand-tagline">{esc(tagline)}</div>' if vis["tagline"] and tagline else ""
        return (f'<div class="brand-bar{"" if has_hero else " no-hero"}">{logo_chip()}'
                f'<div>{name_html()}{tag}</div></div>')
    def page_footer(contact=False):
        if contact:
            # Closing page already shows name/tagline/contact lines in full;
            # the strip keeps only logo + footer text (no name repetition).
            if not (has_logo or footer): return ""
            items = [esc(footer)] if footer else []
            return (f'<div class="page-footer">{logo_chip()}'
                    f'<span class="foot-items">{" · ".join(items)}</span></div>')
        items = []
        if vis["phone"] and phones: items.append(esc(phones[0]))
        if vis["website"] and P.get("website"): items.append(esc(P["website"]))
        if footer: items.append(esc(footer))
        if not (has_logo or (vis["name"] and P.get("name")) or items): return ""
        name = f'<span class="foot-name">{esc(P["name"])}</span>' if vis["name"] and P.get("name") else ""
        return (f'<div class="page-footer">{logo_chip()}{name}'
                f'<span class="foot-items">{" · ".join(items)}</span></div>')
    def contact_heading():
        parts = [logo_chip(), f'<h2>{esc(L["contact"])}</h2>', name_html()]
        if vis["tagline"] and tagline:
            parts.append(f'<div class="company-tagline brand-tagline">{esc(tagline)}</div>')
        return "".join(p for p in parts if p)
    def contact_block():
        if not has_contact_info and not has_logo: return ""
        qr = f'<img class="qr" src="{qr_data_uri(qr_target)}" alt="QR code">' if qr_target and vis["qr"] and "qr" in enabled else ""
        lines = "<br>".join(contact_lines)
        foot = f'<div class="footer">{esc(footer)}</div>' if footer else ""
        return (f'<div class="contact"><div>{contact_heading()}'
                f'<div class="contact-lines">{lines}</div>{foot}</div>{qr}</div>')
    def contact_pages():
        # Many contact lines (socials etc.) split across closing pages
        # instead of clipping off one fixed-height page.
        qr = f'<img class="qr" src="{qr_data_uri(qr_target)}" alt="QR code">' if qr_target and vis["qr"] and "qr" in enabled else ""
        chunks = [contact_lines[i:i + 12]
                  for i in range(0, max(len(contact_lines), 1), 12)] or [[]]
        out = []
        for i, chunk in enumerate(chunks):
            lines = "<br>".join(chunk)
            head = contact_heading() if i == 0 else f'<h2>{esc(L["contact"])}</h2>'
            out.append(('<div class="page contact-wrap"><div class="page-body"><div class="contact-page">' +
                        head +
                        f'<div class="contact-lines">{lines}</div>{qr if i == 0 else ""}</div></div>' +
                        page_footer(contact=True) + "</div>"))
        return out

    # ---------- content blocks ----------
    # Long content paginates WITHIN sections: every section is built as
    # page-sized units (html, estimated height mm) and the detail-page
    # partition packs units onto pages. A unit alone always fits one
    # page, so a 4,500-char description or 60 features flow onto extra
    # pages instead of clipping off a fixed-height page (proven clip
    # 630-1080px before this, audit 2026-12-27 section 4).
    _p2 = tmpl.get("page2", "hairline")
    # Card/frame/narrow-column page-2 variants run taller than the base
    # estimate; magazine/sidebar content columns are ~142mm not 182mm.
    _p2f = {"grid-cards": 1.12, "info-flow": 1.12, "soft-cards": 1.1,
            "organic-dashed": 1.12, "brutalist": 1.12,
            "luxury-frame": 1.3, "sidebar-list": 1.28,
            "magazine-cols": 1.28, "retro-arch": 1.32}.get(_p2, 1.0)
    _UNIT_CAP_MM = 175.0  # one unit + heading always fits a detail page
    def _text_est_mm(n_chars):
        # Measured in Chromium: 1,500 chars = ~177mm section in the
        # widest body font (Poppins), i.e. ~8.5 chars/mm including the
        # heading/margin allowance; Nastaliq line-height 2.1 is taller.
        return (20 + n_chars / (5.0 if rtl else 8.5)) * _p2f
    def _chunk_by_est(items, est_of, cap=_UNIT_CAP_MM):
        """Pack items into chunks whose estimated height stays under cap
        (a single oversized item still gets its own chunk)."""
        chunks, cur, acc = [], [], 0.0
        for it in items:
            e = est_of(it)
            if cur and acc + e > cap:
                chunks.append(cur); cur, acc = [], 0.0
            cur.append(it); acc += e
        if cur: chunks.append(cur)
        return chunks
    def specs_units():
        if not (specs and "specs" in enabled): return []
        # Card-grid variants lay rows out 2-3 across with narrow cells;
        # estimate per card row (max cell height) with cell-width-aware
        # chars-per-line, measured against Chromium section heights.
        cols = 2 if _p2 == "grid-cards" else 3 if _p2 == "info-flow" else 1
        narrow = 0.78 if _p2 in ("sidebar-list", "magazine-cols") else 1.0
        def cell_est(kv):
            k, v = str(kv[0]), str(kv[1])
            if cols == 1:
                lines = max(math.ceil(len(v) / (34 * narrow)),
                            math.ceil(len(k) / (20 * narrow)), 1)
                h = lines * 6.0 + 5.5
            elif cols == 2:
                h = (math.ceil(len(k) / 30) * 6.0 +
                     math.ceil(len(v) / 26) * 7.0 + 6.0)
            else:
                h = (math.ceil(len(k) / 20) * 6.0 +
                     math.ceil(len(v) / 16) * 7.0 + 6.0)
            return h * _p2f * (1.55 if rtl else 1.0)
        rows = [specs[i:i + cols] for i in range(0, len(specs), cols)]
        units = []
        for chunk_rows in _chunk_by_est(
                rows, lambda r: max(cell_est(kv) for kv in r) + 2.5,
                cap=_UNIT_CAP_MM - 26):
            chunk = [kv for r in chunk_rows for kv in r]
            rows_html = "".join(f"<tr><th>{esc(k)}</th><td>{esc(v)}</td></tr>"
                                for k, v in chunk)
            est = 26 + sum(max(cell_est(kv) for kv in r) + 2.5
                           for r in chunk_rows)
            units.append((f'<section class="block"><h2 class="block-title">{esc(H["specs"])}</h2>'
                          f'<table class="specs-table">{rows_html}</table></section>', est))
        return units
    def area_units():
        if not area_rows: return []
        rows = "".join(
            f'<tr class="{"area-original" if orig else ""}"><td>{esc(u)}</td><td>{esc(v)}</td></tr>'
            for u, v, orig in area_rows)
        return [(f'<section class="block"><h2 class="block-title">{esc(H["area_conv"])}</h2>'
                 f'<table class="area-table"><tr><th>{esc(H["unit"])}</th><th>{esc(H["area"])}</th></tr>'
                 f'{rows}</table></section>', 95 * _p2f)]  # measured ~88mm + margin
    def _feature_units(items, heading):
        if not items: return []
        cols = 2 if _p2 in ("poster-bands", "magazine-cols") else 3
        # Chars per line inside one grid cell (narrower in sidebar/magazine).
        cpl = (30 if cols == 2 else 14 if _p2 in ("sidebar-list", "magazine-cols")
               else 19)
        if rtl: cpl = max(8, int(cpl * 0.6))
        def item_est(f):
            lines = max(1, math.ceil(len(str(f)) / cpl))
            return (lines * (9.5 if rtl else 5.6) + 5.5) * _p2f
        units = []
        # Pack by whole grid rows so the estimate matches the layout.
        rows = [items[i:i + cols] for i in range(0, len(items), cols)]
        for chunk_rows in _chunk_by_est(
                rows, lambda r: max(item_est(f) for f in r) + 2.5,
                cap=_UNIT_CAP_MM - 26):
            chunk = [f for r in chunk_rows for f in r]
            est = 26 + sum(max(item_est(f) for f in r) + 2.5
                           for r in chunk_rows)
            units.append((f'<section class="block"><h2 class="block-title">{esc(heading)}</h2>'
                          '<ul class="features features-grid">' +
                          "".join(f'<li class="feature">{esc(f)}</li>' for f in chunk) +
                          "</ul></section>", est))
        return units
    def features_units():
        if "features" not in enabled: return []
        return (_feature_units(all_feats, H["features"]) +
                _feature_units(nearby, H["nearby"]))
    def desc_units():
        if not desc: return []
        if "overview" not in enabled and "description" not in enabled: return []
        # No length cap: the full description prints, split across pages.
        max_chars = int((600 if rtl else 1050) / _p2f)
        if len(desc) <= 600 and "overview" in enabled:
            head, cls = H["overview"], "overview"
        else:
            head = H["description"] if "description" in enabled else H["overview"]
            cls = "description" if "description" in enabled else "overview"
        return [(f'<section class="block {cls}"><h2 class="block-title">{esc(head)}</h2>'
                 f'<p>{esc(chunk)}</p></section>', _text_est_mm(len(chunk)))
                for chunk in _split_text_chunks(desc, max_chars)]
    def location_units():
        if "map-address" not in enabled: return []
        coords = valid_coords(_v(fields, "latitude"), _v(fields, "longitude"))
        if not loc and not coords: return []
        units = []
        if loc:
            max_chars = int((500 if rtl else 900) / _p2f)
            for chunk in _split_text_chunks(loc, max_chars):
                units.append((f'<section class="block address-block"><h2 class="block-title">{esc(H["location"])}</h2>'
                              f'<p>{esc(chunk)}</p></section>',
                              _text_est_mm(len(chunk))))
        # Marker link only from known coordinates (never guessed from the
        # address text); no blank map box is ever printed.
        if coords and settings.get("map", True) is not False:
            pic = osm_map_picture(coords[0], coords[1])
            picture = ""
            if pic:
                picture = (
                    f'<div class="map-picture-wrap">'
                    f'<img class="map-picture" src="{pic["data_uri"]}" '
                    f'alt="{"جائیداد کے مقام کا نقشہ" if rtl else "Map of the property location"}">'
                    f'<svg class="map-pin" style="left:{pic["pin_left_pct"]}%;'
                    f'top:{pic["pin_top_pct"]}%" viewBox="0 0 24 32" '
                    f'aria-hidden="true"><path d="M12 0C5.4 0 0 5.4 0 12c0 9 '
                    f'12 20 12 20s12-11 12-20C24 5.4 18.6 0 12 0z" '
                    f'fill="#c0392b" stroke="#ffffff" stroke-width="1.5"/>'
                    f'<circle cx="12" cy="12" r="4.5" fill="#ffffff"/></svg>'
                    f'</div>')
            map_html = (
                picture +
                f'<p class="map-link"><a href="{esc(osm_link_url(*coords))}">'
                f'{"نقشے پر مقام دیکھیں" if rtl else "View location on OpenStreetMap"}'
                f'</a></p>'
                f'<p class="map-credit">{esc(OSM_CREDIT)}</p>')
            units.append((f'<section class="block address-block"><h2 class="block-title">{esc(H["location"])}</h2>'
                          f'{map_html}</section>', 108 if picture else 48))
        return units
    # Single-block wrappers for the sparse one-page merge (guarded small).
    def specs_block(): return "".join(h for h, _ in specs_units())
    def area_block(): return "".join(h for h, _ in area_units())
    def features_block(): return "".join(h for h, _ in features_units())
    def desc_block(): return "".join(h for h, _ in desc_units())
    def location_block(): return "".join(h for h, _ in location_units())
    _cap_by_path = {}
    if captions:
        for _p, _c in zip(image_files, captions):
            if _c: _cap_by_path[str(_p)] = str(_c)
    def gallery_block(chunk, inline=False):
        n = len(chunk)
        cls = "gallery-1" if n == 1 else "gallery-2" if n == 2 else "gallery-3" if n == 3 else "gallery-4plus"
        figs = "".join(
            f'<figure class="gallery-item">{img_tag(p)}'
            + (f'<figcaption{" class=\"caption-long\"" if len(_cap_by_path[str(p)]) > 90 else ""}>{esc(_cap_by_path[str(p)])}</figcaption>' if _cap_by_path.get(str(p)) else "")
            + "</figure>" for p in chunk)
        return (f'<section class="block"><h2 class="block-title">{esc(H["gallery"])}</h2></section>'
                f'<div class="gallery {cls}{" gallery-inline" if inline else ""}">{figs}</div>')

    # Rough content weight of the details page, used to merge sparse sections
    # instead of leaving pages mostly empty.
    details_weight = (len(specs) * 1.0 + (3 if area_rows else 0) + (len(all_feats) + len(nearby)) * 0.6
                      + min(len(desc), 2000) / 160 + (2 if loc else 0))
    # Specifications page gets a photo accent when photos are available:
    # borrow the first gallery photo when there are plenty, otherwise reuse
    # the hero as a cropped strip only if the page needs filling.
    specs_photo = None
    if len(specs) <= 12 and "gallery" in enabled and len(gallery_imgs) >= 3 and details_weight >= 6:
        specs_photo = gallery_imgs.pop(0)
    elif hero and details_weight < 16:
        specs_photo = hero

    pages = []  # (kind, html) — kind drives sidebar labels / split alternation
    # Page 1 components, assembled per structure variant below. Hierarchy
    # (research 2.1): photo -> price -> place -> stats -> phone (footer).
    has_hero = bool(hero and "hero" in enabled)
    total_photos = len(image_files)
    hero_cls = "hero-large" if total_photos <= 2 else "hero-medium" if total_photos <= 5 else "hero-small"
    # Long title/address or many stat boxes need cover room: shrink the
    # hero instead of pushing price/stats off the fixed-height cover.
    _hero_sizes = ["hero-xsmall", "hero-small", "hero-medium", "hero-large"]
    def _cap_hero(cap):
        nonlocal hero_cls
        if _hero_sizes.index(hero_cls) > _hero_sizes.index(cap):
            hero_cls = cap
    if len(title) > 110 or len(loc) > 180 or len(stats) >= 9 or (rtl and len(stats) >= 5):
        _cap_hero("hero-xsmall")
    elif len(title) > 60 or len(loc) > 90 or len(stats) >= 5:
        _cap_hero("hero-small")
    structure = tmpl["structure"]
    cover_overview = ""
    if (desc and len(desc) <= 600 and "overview" in enabled
            and (not stats or total_photos <= 1)
            and structure in ("standard", "sidebar", "magazine", "infographic")):
        cover_overview = desc_block()
    brand_html = brand_bar(has_hero)
    hero_html = img_tag(hero, f"hero hero-img {hero_cls}") if has_hero else ""
    cover_text = ""
    if "cover" in enabled:
        purpose = str(_v(fields, "purpose") or "").lower()
        badge = ""
        if purpose in ("sale", "rent"):
            badge_text = ("برائے فروخت" if purpose == "sale" else "کرائے کے لیے") if rtl \
                else ("For Sale" if purpose == "sale" else "For Rent")
            badge = f'<span class="badge">{esc(badge_text)}</span>'
        _title_cls = (" title-xlong" if len(title) > 110 else
                      " title-long" if len(title) > 60 else "")
        cover_text = (f'<div class="cover cover-text{"" if has_hero else " cover-no-photo"}">{badge}'
                      f'<h1 class="title{_title_cls}">{esc(title)}</h1>')
        if price:
            _price_cls = " price-long" if len(price) > 18 else ""
            cover_text += f'<div class="price{_price_cls}">{price_html}</div>'
        if loc:
            _loc_cls = (" subtitle-xlong" if len(loc) > 180 else
                        " subtitle-long" if len(loc) > 90 else "")
            cover_text += f'<p class="subtitle{_loc_cls}">{esc(loc)}</p>'
        cover_text += "</div>"
    stats_html = ""
    if stats and "stats" in enabled:
        if structure == "infographic":
            stats_html = ('<ol class="flow-steps">' + "".join(
                f'<li class="flow-step"><b class="stat-value">{esc(v)}</b>'
                f'<span class="stat-label">{esc(l)}</span></li>' for v, l in stats)
                + '</ol><div class="flow-bar"></div>')
        else:
            stats_html = ('<div class="stats stats-strip">' + "".join(
                f'<div class="stat"><b class="stat-value">{esc(v)}</b>'
                f'<span class="stat-label">{esc(l)}</span></div>' for v, l in stats) + "</div>")
    pull_quote = ""
    if structure == "magazine" and desc and len(desc) >= 40:
        _first = re.split(r"(?<=[.!؟])\s+", desc.strip())[0].strip()
        if len(_first) >= 40:
            pull_quote = f'<blockquote class="pull-quote">{esc(_first[:180])}</blockquote>'
    # Sparse brochure (no gallery, little detail): keep everything on one
    # filled page instead of a near-empty second page. Split/cinematic covers
    # cannot absorb the extra blocks, so they fall back to standard assembly.
    merge_all_on_cover = (not gallery_imgs and details_weight < 9
                          and len(desc) <= 600 and len(all_feats) + len(nearby) <= 12
                          and len(specs) <= 10 and len(loc) <= 160
                          and len(contact_lines) <= 8)
    eff_structure = "standard" if (merge_all_on_cover and structure in ("split", "cinematic")) else structure
    if eff_structure == "poster":
        cover_inner = brand_html + cover_text + hero_html + stats_html
    elif eff_structure == "split":
        cover_inner = ('<div class="split-cover' + ("" if has_hero else " split-no-photo") + '">'
                       + (f'<div class="split-photo">{hero_html}</div>' if has_hero else "")
                       + f'<div class="split-panel">{brand_html}{cover_text}{stats_html}</div></div>')
    elif eff_structure == "cinematic":
        cover_inner = (hero_html + '<div class="cine-scrim"></div>'
                       f'<div class="cine-content">{brand_html}<div class="cine-spacer"></div>'
                       f'{cover_text}{stats_html}</div>')
    elif eff_structure == "magazine":
        cover_inner = brand_html + hero_html + cover_text + pull_quote + stats_html + cover_overview
    elif eff_structure == "infographic":
        cover_inner = brand_html + hero_html + cover_text + stats_html + cover_overview
    else:  # standard / sidebar
        cover_inner = brand_html + hero_html + cover_text + stats_html + cover_overview
    p1 = [f'<div class="page cover-page struct-{eff_structure}'
          f'{"" if has_hero else " no-hero"}"><div class="page-body">', cover_inner]
    if merge_all_on_cover:
        for blk in (specs_block(), area_block(), features_block(),
                    "" if cover_overview else desc_block(), location_block()):
            if blk: p1.append(blk)
    p1.append("</div>")  # page-body; footer/contact appended below
    pages.append(("cover", "".join(p1)))

    if not merge_all_on_cover:
        # Detail units in the user's chosen block order, packed onto
        # pages by estimated height. Units are page-sized chunks WITHIN
        # each section (see specs_units/features_units/desc_units), so
        # long text flows onto extra pages instead of clipping.
        # Measured detail page-body height is ~258mm (A4); pack to
        # 235mm estimated (estimates are calibrated at/above measured
        # section heights) to leave margin for estimate error.
        units = []  # (order, html, est_mm)
        if specs_photo and "specs" in enabled and specs:
            units.append((_ord("specs"), img_tag(specs_photo, "specs-photo"), 58.0))
        for h, e in specs_units(): units.append((_ord("specs"), h, e))
        for h, e in area_units(): units.append((_ord("specs") + 0.5, h, e))
        for h, e in features_units(): units.append((_ord("features"), h, e))
        if not cover_overview:
            for h, e in desc_units(): units.append((_ord("description"), h, e))
        for h, e in location_units(): units.append((_ord("map-address"), h, e))
        units.sort(key=lambda u: u[0])  # stable: chunk order preserved
        detail_pages, page_ests = [], []
        cur, acc = [], 0.0
        for _, h, e in units:
            if cur and acc + e > 235:
                detail_pages.append(cur); page_ests.append(acc)
                cur, acc = [], 0.0
            cur.append(h); acc += e
        if cur:
            detail_pages.append(cur); page_ests.append(acc)
        # Few gallery photos + light details: gallery joins the last
        # details page only when it fits by estimate, else its own page.
        inline_gallery = bool(gallery_imgs and len(gallery_imgs) <= 2
                              and "gallery" in enabled and details_weight < 15
                              and detail_pages and page_ests[-1] + 100 <= 235)
        if inline_gallery:
            detail_pages[-1].append(gallery_block(gallery_imgs, inline=True))
            gallery_imgs = []
        for dp in detail_pages:
            if dp:
                pages.append(("details", f'<div class="page detail-page p2-{tmpl.get("page2", "hairline")}"><div class="page-body">'
                              + "".join(dp) + "</div>"))
        # Gallery pages: balanced chunks of at most 4 so the last page is
        # never a single small photo (5 -> 3+2, 14 -> 4+4+3+3, ...).
        if gallery_imgs and "gallery" in enabled:
            n_pages = math.ceil(len(gallery_imgs) / 4)
            base, extra = divmod(len(gallery_imgs), n_pages)
            idx = 0
            for i in range(n_pages):
                size = base + (1 if i < extra else 0)
                chunk = gallery_imgs[idx:idx + size]; idx += size
                pages.append(("gallery", f'<div class="page gallery-page p2-{tmpl.get("page2", "hairline")}"><div class="page-body">'
                              + gallery_block(chunk) + "</div>"))

    # Closing: dedicated Contact Us page only when there is real contact
    # information; a name-only profile rebalances onto the last content page
    # (brand bar + footer already carry the name, no blank page, no gaps).
    if len(pages) == 1:
        pages = [(pages[0][0], pages[0][1] + contact_block() + "</div>")]
    else:
        pages = [(kind, pg + page_footer() + "</div>") for kind, pg in pages]
        if has_contact_info and "contact" in enabled:
            pages.extend(("contact", cp) for cp in contact_pages())
        elif has_logo and "contact" in enabled and contact_lines:
            pages.extend(("contact", cp) for cp in contact_pages())
    # Structure wrappers that span every page: sidebar navigator rail with
    # section number/title, and split-screen side alternation.
    _section_labels = {"cover": "سرورق" if rtl else "Cover",
                       "details": "تفصیلات" if rtl else "Details",
                       "gallery": "تصاویر" if rtl else "Gallery",
                       "contact": "رابطہ" if rtl else "Contact"}
    final_pages = []
    for i, (kind, pg) in enumerate(pages):
        if structure == "sidebar":
            aside = (f'<aside class="side-nav"><div class="side-num">{i + 1:02d}</div>'
                     f'<div class="side-title">{esc(_section_labels.get(kind, kind.title()))}</div>')
            if vis["name"] and P.get("name"):
                aside += f'<div class="side-company">{esc(P["name"])}</div>'
            if vis["phone"] and phones:
                aside += f'<div class="side-phone">{esc(phones[0])}</div>'
            aside += "</aside>"
            pg = pg.replace('<div class="page ', '<div class="page has-sidebar ', 1)
            pg = pg.replace('"><div class="page-body">', '">' + aside + '<div class="page-body">', 1)
        elif structure == "split" and kind != "cover" and i % 2 == 1:
            pg = pg.replace('<div class="page ', '<div class="page split-alt ', 1)
        final_pages.append(pg)
    pages = final_pages
    sec_dark = _lum(_rgb(colors.get("secondary", "#eee")) or (238, 238, 238)) < 0.18
    css_vars = (f":root{{--primary:{colors.get('primary','#fff')};--secondary:{colors.get('secondary','#eee')};"
                f"--accent:{colors.get('accent','#111')};--paper:{paper};--ink:{ink};"
                f"--gradient:{tmpl['gradient']};--font-head:{head};--font-body:{body_font};"
                f"--font-label:{label_font}}}"
                f".brochure{{--font-display:{head}}}"
                f"body{{color:{ink}}}")
    bleed = "@page{margin:0}"
    _brand = {k: _safe_color(v) for k, v in
              {**_pc, **(_sc if isinstance(_sc, dict) else {})}.items()}
    if _brand.get("accent"):
        _brand = {**_brand, "accent": ensure_contrast(_brand["accent"], paper)}
    brand_style = "".join(f"--brand-{k}:{v};" for k, v in _brand.items()
                          if k in ("primary", "secondary", "accent") and v)
    _sec = colors.get("secondary", "#eeeeee"); _acc = colors.get("accent", ink)
    defaults = _defaults_css(paper, ink, _sec, _acc, tmpl["id"])
    safety = _safety_css(paper, ink, _sec, _acc, tmpl["id"])
    # Only the families this brochure uses (Urdu: Nastaliq for every role;
    # otherwise head/body/label + Nastaliq for any Urdu words). Declaring
    # all 18 faces made Chromium resolve fonts the design never uses.
    used_families = (["Noto Nastaliq Urdu"] if rtl else
                     [head_family, tmpl["body_font"], tmpl["label_font"],
                      "Noto Nastaliq Urdu"])
    return (f'<!DOCTYPE html><html lang="{esc(lang)}" dir="{"rtl" if rtl else "ltr"}"><head><meta charset="utf-8">'
            f"<title>{esc(title)}</title><style>{font_face_css(used_families)}\n{css_vars}\n{BASE_CSS}\n{bleed}\n"
            f"{defaults}\n{template_css(tmpl['id'])}\n{safety}\n"
            f".brochure .logo-chip img.logo{{filter:none!important}}</style></head>"
            f'<body class="brochure {esc(brochure.layout)}{" bleed" if settings.get("bleed") else ""}" '
            f'dir="{"rtl" if rtl else "ltr"}" '
            f'data-layout="{esc(brochure.layout)}" data-template="{tmpl["id"]}" '
            f'data-structure="{structure}" style="{brand_style}">{"".join(pages)}</body></html>')

# ---------- preview = export (single rendering path, Agent B) ----------
# Divergence found 2026-12-27: the Designs screen preview was a template
# thumbnail + a separate text card (frontend PropertyStylePreview), NOT
# the brochure the PDF export prints. The fix: preview HTML is built by
# the exact same build_html() call/data as export; the only addition is
# a screen-only shell style (page shadow/spacing for scrolling), marked
# so tests can strip it and prove byte-equality with the export HTML.
PREVIEW_SHELL_MARKER = "<!--preview-shell-->"
_PREVIEW_SHELL_CSS = (
    "@media screen{body{background:#e8e4dc}"
    ".brochure .page{margin:0 auto 18px;box-shadow:0 8px 32px rgba(0,0,0,.22)}"
    ".brochure .page:last-child{margin-bottom:0}}"
    "@media print{body{background:#fff}}")

def export_html(brochure, prop, profile, image_files, logo_file=None,
                captions=None) -> str:
    """The HTML the PDF/PNG export renders. One path, one data set."""
    return build_html(brochure, prop, profile, image_files, logo_file,
                      captions=captions)

def add_preview_shell(html_text: str) -> str:
    """Wrap export HTML for on-screen scrolling without touching content:
    same title/price/photos/order/labels/company, shell style only."""
    shell = (PREVIEW_SHELL_MARKER +
             f'<style data-preview-shell="1">{_PREVIEW_SHELL_CSS}</style>')
    if "</head>" in html_text:
        return html_text.replace("</head>", shell + "</head>", 1)
    return shell + html_text

def strip_preview_shell(html_text: str) -> str:
    return re.sub(re.escape(PREVIEW_SHELL_MARKER) +
                  r'<style data-preview-shell="1">.*?</style>', "",
                  html_text, count=1, flags=re.S)

def build_preview_html(brochure, prop, profile, image_files,
                       logo_file=None, captions=None) -> str:
    """PowerPoint-style live preview: identical rendering path and data
    as export_html(); clicking a style re-runs this with that template."""
    return add_preview_shell(export_html(
        brochure, prop, profile, image_files, logo_file, captions=captions))

# ---------- export progress / cancel state machine ----------
class RenderCancelled(InterruptedError):
    """Raised when a render is cancelled; main.py maps InterruptedError
    to job status 'cancelled'."""

_TERMINAL = ("done", "failed", "cancelled", "blocked")

class ExportState:
    """Progress/cancel state machine shared by export jobs and the UI.

    queued -> running -> done | failed | cancelled | blocked.
    Progress is monotonic and clamped 0..100; terminal states are
    immutable; cancel() on a queued job cancels immediately, on a
    running job sets cancel_requested which the renderer checks
    between stages/pages (so cancel actually stops the work)."""
    def __init__(self, kind="render"):
        self.kind = kind
        self.status = "queued"
        self.progress = 0
        self.message = "Queued"
        self.cancel_requested = False
        self.error = ""

    def start(self):
        if self.status == "queued" and not self.cancel_requested:
            self.status = "running"
            self.progress = max(self.progress, 1)
            self.message = "Working…"
        return self.snapshot()

    def report(self, pct, message=""):
        if self.status in _TERMINAL:
            return self.snapshot()
        if self.cancel_requested:
            raise RenderCancelled("Cancelled by user.")
        if self.status == "queued":
            self.start()
        try:
            pct = int(pct)
        except (TypeError, ValueError):
            pct = self.progress
        self.progress = max(self.progress, min(100, max(0, pct)))
        if message:
            self.message = str(message)
        return self.snapshot()

    def cancel(self):
        if self.status in _TERMINAL:
            return self.snapshot()
        self.cancel_requested = True
        if self.status == "queued":
            self.status = "cancelled"
            self.message = "Cancelled"
        return self.snapshot()

    def check_cancelled(self):
        if self.cancel_requested and self.status not in _TERMINAL:
            raise RenderCancelled("Cancelled by user.")
        return False

    def finish(self, status="done", message="", error=""):
        if self.status in _TERMINAL:
            return self.snapshot()
        if self.cancel_requested and status == "done":
            status = "cancelled"
        self.status = status if status in _TERMINAL else "failed"
        if self.status == "done":
            self.progress = 100
        self.message = message or self.status.title()
        if error:
            self.error = str(error)
        return self.snapshot()

    def snapshot(self):
        return {"kind": self.kind, "status": self.status,
                "progress": self.progress, "message": self.message,
                "cancel_requested": self.cancel_requested,
                "error": self.error,
                "terminal": self.status in _TERMINAL}

_render_executor = None

def render(html_text: str, out_dir: Path, stem: str, layout: str, fmt: str,
           progress=None, cancel_check=None) -> list[Path]:
    """Render via Playwright Chromium: pdf (A4/digital), png/jpg page images.

    Always on one dedicated render thread holding the warm browser
    (driver+Chromium started once, see browser.warm_browser): a warm
    Playwright driver keeps its event loop alive in its thread, so
    rendering in the caller's thread would break any later sync
    Playwright use there (e.g. extraction's fresh-browser fetch in the
    job-runner thread). Renders serialise on that thread -- fine for a
    single-user desktop app, and it bounds Chromium instances to one.
    Waits for load + document.fonts.ready instead of
    networkidle+400ms: all assets are local file/data URIs.
    progress(pct, message) is called between stages and per page;
    cancel_check() -> True (or progress raising InterruptedError, as
    main.py's job progress does) stops the render with RenderCancelled
    and removes partial output files from this run."""
    if cancel_check is not None and cancel_check():
        raise RenderCancelled("Cancelled by user.")
    global _render_executor
    if _render_executor is None:
        from concurrent.futures import ThreadPoolExecutor
        _render_executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="brochure-render")
    return _render_executor.submit(
        _render_impl, html_text, out_dir, stem, layout, fmt,
        progress, cancel_check).result()

def start_render(html_text: str, out_dir: Path, stem: str, layout: str,
                 fmt: str, state: ExportState | None = None):
    """Background export: returns (future, ExportState). The caller
    polls state.snapshot() for progress and calls state.cancel() to
    stop; the renderer checks between stages/pages. Never blocks the
    calling (UI/API) thread."""
    state = state or ExportState()
    def _run():
        state.start()
        try:
            files = render(html_text, out_dir, stem, layout, fmt,
                           progress=state.report,
                           cancel_check=lambda: state.cancel_requested)
        except RenderCancelled:
            state.finish("cancelled", "Cancelled")
            raise
        except Exception as e:
            state.finish("failed", "Failed", str(e))
            raise
        state.finish("done", "Done")
        return files
    from concurrent.futures import ThreadPoolExecutor
    pool = ThreadPoolExecutor(max_workers=1,
                              thread_name_prefix="brochure-export")
    return pool.submit(_run), state

def _render_impl(html_text: str, out_dir: Path, stem: str, layout: str, fmt: str,
                 progress=None, cancel_check=None) -> list[Path]:
    def _report(pct, msg):
        if cancel_check is not None and cancel_check():
            raise RenderCancelled("Cancelled by user.")
        if progress is not None:
            progress(pct, msg)  # may raise InterruptedError to cancel
    from .browser import warm_browser
    _report(5, "Preparing pages…")
    out_dir.mkdir(parents=True, exist_ok=True)
    html_path = out_dir / f"{stem}.html"
    html_path.write_text(html_text)
    files = []
    try:
        return _render_pages(html_text, out_dir, stem, layout, fmt,
                             html_path, files, _report)
    except BaseException:
        # Cancel/failure leaves no half-made export behind.
        for f in files:
            try: f.unlink(missing_ok=True)
            except Exception: pass
        raise

def _render_pages(html_text, out_dir, stem, layout, fmt, html_path, files,
                  _report) -> list[Path]:
    from .browser import warm_browser
    with warm_browser() as browser:
        page = None
        try:
            if layout == "digital":
                page = browser.new_page(viewport={"width": 1080, "height": 1350}, device_scale_factor=2)
            else:
                page = browser.new_page(viewport={"width": 794, "height": 1123}, device_scale_factor=2)
            _report(15, "Opening brochure…")
            page.goto(html_path.as_uri(), wait_until="load", timeout=60000)
            _report(35, "Loading photos and fonts…")
            try:
                page.evaluate(
                    "async () => { await document.fonts.ready; return true; }")
            except Exception:
                pass  # fonts are local; render proceeds regardless
            _report(55, "Making PDF…" if fmt == "pdf" else "Making page images…")
            if fmt == "pdf":
                pdf_path = out_dir / f"{stem}.pdf"
                if layout == "digital":
                    page.pdf(path=str(pdf_path), width="1080px", height="1350px",
                             print_background=True, margin={"top":"0","bottom":"0","left":"0","right":"0"})
                elif ' bleed"' in html_text or 'class="brochure a4 bleed"' in html_text:
                    page.pdf(path=str(pdf_path), width="216mm", height="303mm",
                             print_background=True, margin={"top":"0","bottom":"0","left":"0","right":"0"})
                else:
                    page.pdf(path=str(pdf_path), format="A4", print_background=True,
                             margin={"top":"0","bottom":"0","left":"0","right":"0"})
                _report(92, "Finishing PDF…")
                files.append(pdf_path)
            else:
                count = page.evaluate("document.querySelectorAll('.page').length")
                for i in range(count):
                    # Chunked per page: progress + a real cancel point
                    # between pages, never one long uninterruptible run.
                    _report(55 + int(40 * i / max(1, count)),
                            f"Page {i + 1} of {count}…")
                    el = page.query_selector_all(".page")[i]
                    p = out_dir / f"{stem}-page{i+1}.{fmt}"
                    el.screenshot(path=str(p), type="jpeg" if fmt == "jpg" else "png",
                                  quality=90 if fmt == "jpg" else None)
                    files.append(p)
        finally:
            if page is not None:
                try:
                    page.close()
                except Exception:
                    pass
    _report(100, "Done")
    return files
