"""Template fixes carried into v2.5: real fonts, theme cascade, pagination, block order."""
import re
from pathlib import Path
from types import SimpleNamespace
import pytest
from app import brochure as B

ROOT = Path(__file__).resolve().parents[2]
ALL = [t["id"] for t in B.BUILTIN_TEMPLATES]

def _prop(**over):
    F = lambda v: {"value": v}
    fields = {
        "title": F("5 Marla House in DHA Phase 6"), "category": F("house"),
        "purpose": F("sale"), "price_amount": F(25000000), "price_currency": F("PKR"),
        "city": F("Lahore"), "area_name": F("DHA Phase 6"),
        "address": F("Street 12, DHA Phase 6, Lahore"),
        "area_value": F(5), "area_unit": F("marla"),
        "covered_area": F(2450), "covered_area_unit": F("sqft"),
        "bedrooms": F(4), "bathrooms": F(4), "kitchens": F(1), "floors": F(2),
        "lounges": F(1), "drawing_rooms": F(1), "servant_rooms": F(1), "parking": F(2),
        "construction_year": F(2022), "construction_status": F("complete"),
        "finish": F("A grade"),
        "description_clean": F("A bright family home near the park. " * 30),
    }
    fields.update(over)
    return SimpleNamespace(fields=fields,
        features=[F(f"Feature {i}") for i in range(8)],
        amenities=[F("Near Park"), F("Near School")],
        nearby=[F("Near Park")], extra_specs=[],
        source_url="https://example.com/l/1")

def _profile():
    return dict(name="Sample Company", tagline="Homes with trust",
                phones=["+92 300 1234567"], whatsapp="+92 300 1234567",
                email="hello@example.com", address="Main Boulevard, Lahore",
                website="https://example.com", social={}, colors={}, font="",
                footer="Call us today")

def _bro(tid="corporate-grid", settings=None, lang="en"):
    return SimpleNamespace(template_id=tid, layout="a4", language=lang,
                           settings=settings or {})

def _imgs(tmp_path, n):
    from PIL import Image
    out = []
    for i in range(n):
        p = tmp_path / f"img{i}.jpg"
        Image.new("RGB", (900, 650), (90 + i * 9 % 120, 120, 90)).save(p)
        out.append(p)
    return out

def test_font_face_uses_real_family_names():
    css = B.font_face_css()
    assert "'Playfair Display'" in css and "'Cormorant Garamond'" in css
    assert "'Noto Nastaliq Urdu'" in css and "font-weight:100 900" in css
    assert "'PlayfairDisplay'" not in css

def test_theme_css_has_no_dead_relative_font_faces():
    for tid in ALL:
        css = (ROOT / "templates" / f"{tid}.css").read_text()
        assert '@font-face' not in css, tid

def test_cascade_puts_defaults_before_theme_and_safety_after():
    html = B.build_html(_bro("corporate-grid"), _prop(), _profile(), [])
    d = html.index("stats-strip{display:flex")
    theme = html.index("border-bottom:2.2mm solid #d9a441")
    safety = html.index(".brochure .price{color:#ffffff!important}")
    assert d < theme < safety

def test_theme_stat_design_survives_defaults():
    html = B.build_html(_bro("corporate-grid"), _prop(), _profile(), [])
    # corporate navy stat cards come from the theme, after the defaults
    assert html.index(".brochure .page .stat{background:rgba(243,234,217,.07)") > html.index("stats-strip{display:flex")

def test_font_choice_maps_to_real_family():
    html = B.build_html(_bro(settings={"font": "Playfair Display"}), _prop(), _profile(), [])
    assert "--font-display:'Playfair Display','Noto Serif',serif" in html
    html = B.build_html(_bro(settings={"font": "Montserrat"}), _prop(), _profile(), [])
    assert "--font-display:'Montserrat','Noto Sans',sans-serif" in html

def test_covered_area_rendered():
    html = B.build_html(_bro(), _prop(), _profile(), [])
    assert "Covered Area" in html and "2,450" in html or "2450" in html

def test_map_alias_and_qr_gate():
    html = B.build_html(_bro(settings={"blocks": ["cover", "hero", "stats", "specs", "map", "contact"],
                                       "block_order": ["cover", "hero", "stats", "specs", "map", "contact"]}),
                        _prop(), _profile(), [])
    assert "Location" in html  # UI block name "map" renders the location section
    html2 = B.build_html(_bro(settings={"blocks": ["cover", "contact"],
                                        "block_order": ["cover", "contact"]}),
                         _prop(), _profile(), [])
    assert 'class="qr"' not in html2  # qr block off -> no QR image

def test_block_order_honored():
    order = ["cover", "hero", "stats", "features", "specs", "description", "gallery", "map-address", "qr", "contact"]
    html = B.build_html(_bro(settings={"blocks": order, "block_order": order}), _prop(), _profile(), [])
    assert html.index("Features &amp; Amenities") < html.index("Specifications")

def test_rich_details_split_so_nothing_is_clipped(tmp_path):
    imgs = _imgs(tmp_path, 8)
    html = B.build_html(_bro(), _prop(), _profile(), imgs)
    pages = html.count('class="page ')  # page + structure/kind classes (v2.5)
    assert pages >= 4  # cover + specs + features/description + gallery/contact
    assert "Features &amp; Amenities" in html and "Description" in html

@pytest.mark.parametrize("n", [1, 3, 8, 20])
def test_photo_counts_render(tmp_path, n):
    imgs = _imgs(tmp_path, n)
    html = B.build_html(_bro("split-screen"), _prop(), _profile(), imgs)
    assert html.count("gallery-item") >= max(0, n - 2)

def test_sparse_and_no_photo_render():
    sparse = _prop()
    sparse.fields = {k: v for k, v in sparse.fields.items()
                     if k in ("title", "category", "purpose", "price_amount", "city")}
    sparse.features = []; sparse.amenities = []; sparse.nearby = []
    for tid in ("magazine-asymmetric", "cinematic-fullbleed", "sidebar-navigator"):
        html = B.build_html(_bro(tid), sparse, _profile(), [])
        assert "Property" in html or "5 Marla" in html or "House" in html

def test_urdu_rtl_render():
    html = B.build_html(_bro("magazine-asymmetric", lang="ur"), _prop(), _profile(), [])
    assert 'dir="rtl"' in html and "Noto Nastaliq Urdu" in html

def test_pdf_contains_features_and_description(tmp_path):
    imgs = _imgs(tmp_path, 8)
    html = B.build_html(_bro(), _prop(), _profile(), imgs)
    files = B.render(html, tmp_path / "out", "t", "a4", "pdf")
    pdf = next(f for f in files if f.suffix == ".pdf")
    data = pdf.read_bytes()
    assert data[:4] == b"%PDF" and len(data) > 20000
    # text is embedded (not clipped away): check via page count + render text
    from playwright.sync_api import sync_playwright
    from app.browser import launch_chromium
    hp = tmp_path / "out" / "t.html"
    with sync_playwright() as pw:
        b = launch_chromium(pw); pg = b.new_page()
        pg.goto(hp.as_uri()); pg.wait_for_timeout(300)
        txt = pg.evaluate("()=>document.body.innerText")
        overflow = pg.evaluate("""()=>[...document.querySelectorAll('.page')].map(p=>{
          const body=p.querySelector('.page-body'); if(!body) return 0;
          let max=0; body.querySelectorAll('*').forEach(el=>{const r=el.getBoundingClientRect(); const pr=p.getBoundingClientRect(); max=Math.max(max, r.bottom-pr.bottom)}); return Math.round(max)})""")
        b.close()
    low = txt.lower()
    assert "features & amenities" in low and "description" in low
    assert all(o <= 2 for o in overflow), overflow

def test_templates_layout_fingerprints_distinct():
    # Structural CSS (colours stripped) must differ pairwise beyond palette.
    import hashlib
    hashes = {}
    for tid in ALL:
        css = (ROOT / "templates" / f"{tid}.css").read_text()
        body = re.sub(r"#[0-9a-fA-F]{3,8}", "", css)
        body = re.sub(r"--[a-z-]+:[^;]+;", "", body)
        hashes[tid] = hashlib.sha256(body.encode()).hexdigest()
    assert len(set(hashes.values())) == len(ALL)
