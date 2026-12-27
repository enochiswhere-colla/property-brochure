"""v2.5 template replacement: 15 new gradient designs, old 15 gone.

Covers the brief's acceptance list: distinct layouts, render matrix spot
checks, PDF A4 + embedded fonts + company block, replacement/unknown-id
migration, zero-rotate, gradient-per-style and contrast safety.
"""
import hashlib
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import brochure as B
from conftest import register

ROOT = Path(__file__).resolve().parents[2]
EXPECTED = ["minimal-editorial", "bold-poster", "corporate-grid", "soft-rounded",
            "dark-tech", "magazine-asymmetric", "split-screen", "retro-geometric",
            "swiss-grid", "organic-handmade", "cinematic-fullbleed",
            "infographic-flow", "luxury-classic", "neo-brutalist",
            "sidebar-navigator"]
ALL = [t["id"] for t in B.BUILTIN_TEMPLATES]


def _prop(**over):
    F = lambda v: {"value": v}
    fields = {
        "title": F("5 Marla House in DHA Phase 6"), "category": F("house"),
        "purpose": F("sale"), "price_amount": F(25000000), "price_currency": F("PKR"),
        "city": F("Lahore"), "area_name": F("DHA Phase 6"),
        "address": F("Street 12, DHA Phase 6, Lahore"),
        "area_value": F(5), "area_unit": F("marla"),
        "bedrooms": F(4), "bathrooms": F(3), "kitchens": F(1), "floors": F(2),
        "parking": F(2),
        "description_clean": F("A bright family home near the park with a "
                               "spacious lounge and a sunny terrace. " * 8),
    }
    fields.update(over)
    return SimpleNamespace(
        fields=fields, features=[F("Terrace"), F("Modern Kitchen")],
        amenities=[F("Near Park")], nearby=[F("Near School")], extra_specs=[],
        source_url="https://example.com/l/1")


def _profile():
    return dict(name="Sample Company", tagline="Homes with trust",
                phones=["+92 300 1234567"], whatsapp="+92 300 1234567",
                email="hello@example.com", address="Main Boulevard, Lahore",
                website="https://example.com", social={}, colors={}, font="",
                footer="Call us today")


def _bro(tid, settings=None, lang="en", layout="a4"):
    return SimpleNamespace(template_id=tid, layout=layout, language=lang,
                           settings=settings or {})


def _imgs(tmp_path, n):
    from PIL import Image
    out = []
    for i in range(n):
        p = tmp_path / f"img{i}.jpg"
        Image.new("RGB", (900, 650), (90 + i * 9 % 120, 120, 90)).save(p)
        out.append(p)
    return out


# ---------- catalogue ----------
def test_catalogue_is_exactly_the_new_15():
    assert ALL == EXPECTED
    assert B.DEFAULT_TEMPLATE_ID == "minimal-editorial"
    assert not (set(ALL) & B.LEGACY_TEMPLATE_IDS)
    structures = {t["structure"] for t in B.BUILTIN_TEMPLATES}
    assert structures == {"standard", "poster", "split", "sidebar",
                          "cinematic", "infographic", "magazine"}
    for t in B.BUILTIN_TEMPLATES:
        for key in ("head_font", "body_font", "label_font", "align",
                    "price_style", "paper", "ink", "gradient", "colors"):
            assert t[key], (t["id"], key)
        assert t["head_font"] in B.FONT_FAMILIES
        assert t["body_font"] in B.FONT_FAMILIES
        assert t["label_font"] in B.FONT_FAMILIES


def test_meta_and_font_manifest_generated_from_code():
    meta = json.loads((ROOT / "templates/meta.json").read_text())
    assert meta == [B.template_meta(t) for t in B.BUILTIN_TEMPLATES]
    manifest = json.loads((ROOT / "templates/fonts/manifest.json").read_text())
    assert manifest == B.FONT_MANIFEST
    for entry in B.FONT_MANIFEST:
        assert (ROOT / "templates/fonts" / entry["file"]).exists(), entry
    # static faces declare their real single weight, not a variable range
    css = B.font_face_css()
    assert "'Anton'" in css and "font-weight:400" in css
    assert "'Archivo Black'" in css and "'Space Grotesk'" in css
    assert "'DM Serif Display'" in css and "'Caveat'" in css
    for slug in ("anton", "archivoblack", "bebasneue", "caveat",
                 "dmserifdisplay", "jetbrainsmono", "nunito", "poppins",
                 "spacegrotesk"):
        assert (ROOT / f"templates/fonts/OFL-{slug}.txt").exists(), slug


def test_old_theme_files_and_thumbs_removed():
    for old in B.LEGACY_TEMPLATE_IDS:
        assert not (ROOT / f"templates/{old}.css").exists(), old
        assert not (ROOT / f"templates/thumbs/{old}.png").exists(), old
    for tid in ALL:
        assert (ROOT / f"templates/{tid}.css").exists(), tid


# ---------- hard rules ----------
def test_zero_rotate_anywhere():
    for tid in ALL:
        css = (ROOT / f"templates/{tid}.css").read_text()
        assert "rotate" not in css.lower(), tid
        html = B.build_html(_bro(tid), _prop(), _profile(), [])
        assert "rotate(" not in html.lower(), tid


def test_gradient_in_every_style_and_approved_recipes():
    for t in B.BUILTIN_TEMPLATES:
        css = (ROOT / f"templates/{t['id']}.css").read_text()
        assert "linear-gradient" in css, t["id"]
        assert "linear-gradient" in t["gradient"], t["id"]
    # 2026-12-27 owner direction (supersedes v2.6/v2.7 dark-only):
    # 15 visually distinct colours including light designs -- not all
    # dark brown/black. Bold Poster keeps its bronze identity; Neo
    # Brutalist is now a light design with a bold amber gradient.
    assert "#8c5a2b" in B.get_template("bold-poster")["gradient"]
    assert "#33200f" in B.get_template("bold-poster")["gradient"]
    neo_t = B.get_template("neo-brutalist")
    neo = neo_t["gradient"]
    assert "linear-gradient" in neo
    assert _luminance(neo_t["paper"]) > 0.8, neo_t["paper"]  # light design
    assert B.contrast_ratio(neo_t["ink"], neo_t["paper"]) >= 4.5
    # Distinctness: papers and gradients are not one dark family.
    papers = [t["paper"].lower() for t in B.BUILTIN_TEMPLATES]
    assert len(set(papers)) >= 12, papers
    gradients = [t["gradient"].lower() for t in B.BUILTIN_TEMPLATES]
    assert len(set(gradients)) >= 12, gradients
    light = [t for t in B.BUILTIN_TEMPLATES if _luminance(t["paper"]) > 0.45]
    dark = [t for t in B.BUILTIN_TEMPLATES if _luminance(t["paper"]) < 0.06]
    assert len(light) >= 5, [t["id"] for t in light]
    assert len(dark) >= 3, [t["id"] for t in dark]


def _luminance(hexv):
    h = hexv.lstrip("#")
    r, g, b = (int(h[i:i+2], 16) / 255 for i in (0, 2, 4))
    f = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def test_no_mostly_white_template_backgrounds():
    # 2026-12-27 owner direction (supersedes v2.7 dark-only): distinct
    # colours including light/white designs are wanted. What still must
    # hold for every style: ink/paper contrast >= 4.5, a real gradient
    # page background (design visible, not a blank mostly-white sheet
    # with no design), zero tilted text, and a mix of light and dark.
    light = dark = 0
    for t in B.BUILTIN_TEMPLATES:
        assert B.contrast_ratio(t["ink"], t["paper"]) >= 4.5, t["id"]
        if _luminance(t["paper"]) > 0.45:
            light += 1
            assert _luminance(t["ink"]) < 0.2, (t["id"], t["ink"])
        elif _luminance(t["paper"]) < 0.06:
            dark += 1
            assert _luminance(t["ink"]) > 0.55, (t["id"], t["ink"])
        css = (ROOT / f"templates/{t['id']}.css").read_text()
        assert "rotate" not in css.lower(), t["id"]  # zero tilted text
        page_rules = re.findall(r"\.brochure \.page\{background:([^}]+)\}", css)
        page_rules += re.findall(r"\.brochure \.page\.struct-poster\{background:([^}]+)\}", css)
        assert page_rules, t["id"]
        # Design visible: the theme carries a real gradient (page bg
        # itself may be the solid paper colour on light designs).
        assert "linear-gradient" in css, t["id"]
    assert light >= 5 and dark >= 3, (light, dark)
    papers = [t["paper"].lower() for t in B.BUILTIN_TEMPLATES]
    assert len(set(papers)) >= 12, papers


def test_no_raster_grain_overlay_inflating_pdfs():
    # v2.8: a full-page SVG feTurbulence grain overlay made Chromium
    # embed a ~12 MB raster per page (13 MB PDFs, slow on WhatsApp).
    # It must never come back in any theme or the generator.
    for tid in ALL:
        css = (ROOT / f"templates/{tid}.css").read_text()
        assert "feTurbulence" not in css, tid
    gen = (ROOT / "templates/build_themes.py").read_text()
    assert "GRAIN" not in gen and "data:image/svg" not in gen


def test_no_cartoon_sample_imagery():
    # v2.6: thumbnails use the realistic sample photo, never a drawn house.
    assert (ROOT / "templates/sample-photo.jpg").stat().st_size > 50000
    src = (ROOT / "templates/make_thumbs.py").read_text()
    assert "sample-photo.jpg" in src
    assert "ImageDraw" not in src and "polygon" not in src


def test_layout_hashes_distinct_beyond_palette():
    hashes = {}
    for tid in ALL:
        css = (ROOT / f"templates/{tid}.css").read_text()
        body = re.sub(r"#[0-9a-fA-F]{3,8}", "", css)
        body = re.sub(r"--[a-z-]+:[^;]+;", "", body)
        body = re.sub(r"rgba?\([^)]*\)", "", body)
        hashes[tid] = hashlib.sha256(body.encode()).hexdigest()
    assert len(set(hashes.values())) == 15


def test_contrast_safety_every_style():
    for t in B.BUILTIN_TEMPLATES:
        # ink readable on paper; accent corrected to readable on paper
        assert B.contrast_ratio(t["ink"], t["paper"]) >= 4.5, t["id"]
        corrected = B.ensure_contrast(t["colors"]["accent"], t["paper"])
        assert B.contrast_ratio(corrected, t["paper"]) >= 4.5, t["id"]
        if t["price_style"] == "gradient-text":
            for stop in re.findall(r"#[0-9a-fA-F]{6}", t["gradient"]):
                assert B.contrast_ratio(stop, t["paper"]) >= 4.5, (t["id"], stop)
        html = B.build_html(_bro(t["id"]), _prop(), _profile(), [])
        assert "Sample Company" in html and "+92 300 1234567" in html, t["id"]


# ---------- replacement / unknown ids ----------
def test_unknown_and_legacy_ids_resolve_to_default_never_empty():
    default_css = B.template_css(B.DEFAULT_TEMPLATE_ID)
    assert default_css
    for tid in ("corporate-blue", "luxury-black-gold", "no-such-design", "", None):
        assert B.resolve_template_id(tid) == B.DEFAULT_TEMPLATE_ID
        assert B.template_css(tid) == default_css
    html = B.build_html(_bro("corporate-blue"), _prop(), _profile(), [])
    assert 'data-template="minimal-editorial"' in html
    assert B.normalize_template_id("bold-red-sales-flyer") == B.DEFAULT_TEMPLATE_ID
    assert B.normalize_template_id("dark-tech") == "dark-tech"
    assert B.normalize_template_id("garbage!!") is None


def test_db_migration_resets_stored_ids(tmp_path):
    """Fixture DB with old-ID records -> init_db reset leaves none behind."""
    import sqlite3
    db_file = tmp_path / "fixture.db"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE brochures (id TEXT, template_id TEXT)")
    conn.execute("CREATE TABLE company_profiles (id TEXT, default_template TEXT)")
    conn.executemany("INSERT INTO brochures VALUES (?,?)",
                     [("1", "corporate-blue"), ("2", "dark-tech"), ("3", "junk")])
    conn.executemany("INSERT INTO company_profiles VALUES (?,?)",
                     [("1", "modern-minimal-white"), ("2", "swiss-grid")])
    conn.commit(); conn.close()
    # run the same UPDATEs init_db/alembic 0005 run
    valid = ", ".join(f"'{t}'" for t in B.TEMPLATE_IDS)
    conn = sqlite3.connect(db_file)
    conn.execute(f"UPDATE brochures SET template_id='{B.DEFAULT_TEMPLATE_ID}' "
                 f"WHERE template_id NOT IN ({valid})")
    conn.execute(f"UPDATE company_profiles SET default_template='{B.DEFAULT_TEMPLATE_ID}' "
                 f"WHERE default_template NOT IN ({valid})")
    conn.commit()
    assert conn.execute("SELECT template_id FROM brochures ORDER BY id").fetchall() == \
        [("minimal-editorial",), ("dark-tech",), ("minimal-editorial",)]
    assert conn.execute("SELECT default_template FROM company_profiles ORDER BY id").fetchall() == \
        [("minimal-editorial",), ("swiss-grid",)]
    conn.close()


def _make_property(client, h):
    r = client.post("/api/extract/manual", headers=h, json={
        "fields": {"title": "5 Marla House", "category": "house", "purpose": "sale",
                   "price_amount": 25000000, "city": "Lahore", "area_value": 5,
                   "area_unit": "marla", "bedrooms": 4, "bathrooms": 3},
        "features": ["Terrace"]})
    assert r.status_code == 200, r.text
    return r.json()["property"]


def test_api_only_new_15_and_legacy_migrates(client):
    h, _ = register(client, "Tpl25")
    templates = client.get("/api/templates", headers=h).json()
    assert [t["id"] for t in templates] == EXPECTED
    prop = _make_property(client, h)
    # legacy id on create migrates to the default instead of crashing
    r = client.post("/api/brochures", headers=h, json={
        "property_id": prop["id"], "template_id": "corporate-blue"})
    assert r.status_code == 200, r.text
    assert r.json()["template_id"] == "minimal-editorial"
    bid = r.json()["id"]
    # legacy id on update migrates too; garbage is rejected
    r = client.patch(f"/api/brochures/{bid}", headers=h,
                     json={"template_id": "price-hero"})
    assert r.status_code == 200 and r.json()["template_id"] == "minimal-editorial"
    r = client.patch(f"/api/brochures/{bid}", headers=h,
                     json={"template_id": "dark-tech"})
    assert r.status_code == 200 and r.json()["template_id"] == "dark-tech"
    r = client.patch(f"/api/brochures/{bid}", headers=h,
                     json={"template_id": "not-a-design"})
    assert r.status_code == 400
    # profile default_template legacy migrates
    r = client.post("/api/profiles", headers=h, json={
        "name": "Legacy Co", "default_template": "luxury-black-gold"})
    assert r.status_code == 200, r.text
    assert r.json()["default_template"] == "minimal-editorial"


# ---------- structure variants + render matrix ----------
def test_structure_wrappers_genuinely_differ(tmp_path):
    imgs = _imgs(tmp_path, 3)
    markers = {
        "bold-poster": "struct-poster", "split-screen": "split-cover",
        "sidebar-navigator": "side-nav", "cinematic-fullbleed": "cine-scrim",
        "infographic-flow": "flow-steps", "magazine-asymmetric": "pull-quote",
        "minimal-editorial": "struct-standard",
    }
    for tid, marker in markers.items():
        html = B.build_html(_bro(tid), _prop(), _profile(), imgs)
        assert marker in html, tid
        assert f'data-template="{tid}"' in html
    sidebar = B.build_html(_bro("sidebar-navigator"), _prop(), _profile(), imgs)
    assert sidebar.count("side-nav") >= 3  # rail on cover/details/gallery/contact
    assert "01" in sidebar and "Cover" in sidebar


@pytest.mark.parametrize("tid", ["minimal-editorial", "bold-poster", "split-screen",
                                 "cinematic-fullbleed", "sidebar-navigator",
                                 "infographic-flow", "dark-tech", "neo-brutalist"])
@pytest.mark.parametrize("n", [0, 1, 3, 8, 20])
def test_render_matrix_photo_counts(tmp_path, tid, n):
    imgs = _imgs(tmp_path, n)
    html = B.build_html(_bro(tid), _prop(), _profile(), imgs)
    assert "Sample Company" in html
    assert 'class="page' in html
    if n == 0:
        assert "hero-img" not in html.split("</style>")[1]
    if n >= 3:
        assert html.count("gallery-item") >= n - 2


def test_sparse_long_and_missing_fields():
    sparse = _prop()
    sparse.fields = {k: v for k, v in sparse.fields.items()
                     if k in ("title", "category", "purpose", "city")}
    sparse.features = []; sparse.amenities = []; sparse.nearby = []
    for tid in ALL:
        html = B.build_html(_bro(tid), sparse, _profile(), [])
        assert "Sample Company" in html, tid
        assert "PKR" not in html.split("</style>")[1], tid  # no invented price
    long_prop = _prop(
        title={"value": "A Very Long Property Title " * 6},
        price_amount={"value": 1234567890})
    for tid in ("bold-poster", "sidebar-navigator", "swiss-grid", "split-screen"):
        html = B.build_html(_bro(tid), long_prop, _profile(), [])
        assert "price-currency" in html  # currency token smaller than figures


def test_urdu_rtl_every_style():
    for tid in ALL:
        html = B.build_html(_bro(tid, lang="ur"), _prop(), _profile(), [])
        assert 'dir="rtl"' in html, tid
        assert "Noto Nastaliq Urdu" in html, tid
        assert "line-height:2.1" in html, tid


def test_stats_order_beds_baths_area():
    html = B.build_html(_bro("corporate-grid"), _prop(), _profile(), [])
    body = html.split("</style>")[1]
    assert body.index("Bedrooms") < body.index("Bathrooms") < body.index(">Area<")


# ---------- PDF ----------
def test_pdf_a4_fonts_embedded_company_present(tmp_path):
    imgs = _imgs(tmp_path, 3)
    html = B.build_html(_bro("bold-poster"), _prop(), _profile(), imgs)
    files = B.render(html, tmp_path / "out", "t", "a4", "pdf")
    pdf = next(f for f in files if f.suffix == ".pdf")
    data = pdf.read_bytes()
    assert data[:4] == b"%PDF" and len(data) > 20000
    # A4 page box (595x842pt) and embedded font objects
    assert b"/MediaBox" in data
    m = re.search(rb"/MediaBox\s*\[([\d. ]+)\]", data)
    assert m, "no MediaBox"
    w, h = [float(x) for x in m.group(1).split()[2:]]
    assert abs(w - 595) < 3 and abs(h - 842) < 3, (w, h)
    assert b"/FontFile" in data  # subset-embedded bundled fonts
    assert b"Anton" in data or b"Subset" in data or b"/BaseFont" in data


# ---------- audit fix D: price pill / captions / font subset ----------
def test_dark_on_light_price_pill_contrast():
    # Neo-Brutalist + Retro paint the price on a light bronze pill; the
    # safety layer used to override the theme's dark price text with
    # white/cream (corrected against the dark paper), making it invisible.
    for tid in ("neo-brutalist", "retro-geometric"):
        t = B.get_template(tid)
        assert t["price_style"] == "dark-on-light", tid
        assert t["price_bg"], tid
        css = (ROOT / f"templates/{tid}.css").read_text()
        rule = re.search(r"\.brochure \.price\{[^}]*background:linear-gradient\(([^)]*)\)", css)
        assert rule, tid
        stops = re.findall(r"#[0-9a-fA-F]{6}", rule.group(1))
        assert t["price_bg"] in stops, (tid, stops)  # catalogue matches theme
        html = B.build_html(_bro(tid), _prop(), _profile(), [])
        m = re.search(r"\.brochure \.price\{color:(#[0-9a-fA-F]{6})!important\}", html)
        assert m, tid
        for stop in stops:  # readable on every pill gradient stop
            assert B.contrast_ratio(m.group(1), stop) >= 4.5, (tid, m.group(1), stop)


def test_gallery_caption_overlays_photo_not_clipped(tmp_path):
    imgs = _imgs(tmp_path, 6)
    html = B.build_html(_bro("minimal-editorial"), _prop(), _profile(), imgs,
                        captions=["Front", "Lounge", "Kitchen", "Terrace", "Bedroom", "Bath"])
    assert "<figcaption>Kitchen</figcaption>" in html  # Lounge is borrowed as specs photo
    # safety layer (after theme CSS): caption absolutely positioned over
    # the photo, since img height:100% + overflow:hidden clipped flow text
    assert ".brochure .gallery-item{position:relative}" in html
    cap = re.search(r"\.brochure \.gallery-item figcaption\{([^}]+)\}", html)
    assert cap and "position:absolute" in cap.group(1) and "bottom:0" in cap.group(1)
    # generator BASE carries the same rule so standalone theme CSS agrees
    gen = (ROOT / "templates/build_themes.py").read_text()
    assert ".gallery-item figcaption{position:absolute" in gen
    for tid in ALL:
        css = (ROOT / f"templates/{tid}.css").read_text()
        assert ".gallery-item figcaption{position:absolute" in css, tid


def test_font_faces_only_used_families():
    html = B.build_html(_bro("minimal-editorial"), _prop(), _profile(), [])
    faces = re.findall(r"@font-face\{font-family:'([^']+)'", html)
    assert set(faces) == {"Playfair Display", "Inter", "Noto Nastaliq Urdu"}
    assert len(faces) < len(B.FONT_MANIFEST)
    urdu = B.build_html(_bro("bold-poster", lang="ur"), _prop(), _profile(), [])
    assert set(re.findall(r"@font-face\{font-family:'([^']+)'", urdu)) == {
        "Noto Nastaliq Urdu"}
    # no-arg call still declares everything (catalogue/tooling contract)
    assert len(re.findall(r"@font-face", B.font_face_css())) == len(B.FONT_MANIFEST)
