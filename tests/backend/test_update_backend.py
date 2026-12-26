"""Update tests: 10 templates, PDF quality, demo data, branding leftovers,
empty profile, paste parser. Sample/demo data lives only in fixtures here."""
import hashlib, re, shutil, subprocess
from pathlib import Path
from types import SimpleNamespace
import pytest
from app import brochure as B
from app.parser import parse_text, title_from_paste, description_from_paste
from conftest import register

ROOT = Path(__file__).resolve().parents[2]
ALL_TEMPLATES = [t["id"] for t in B.BUILTIN_TEMPLATES]
NEW_TEMPLATES = ["sidebar-navigator", "organic-handmade",
                 "bold-poster", "soft-rounded"]

def _prop(**over):
    fields = {
        "title": {"value": "House available"}, "category": {"value": "house"},
        "purpose": {"value": "sale"}, "price_amount": {"value": 25000000},
        "city": {"value": "Lahore"}, "area_name": {"value": "DHA Phase 6"},
        "address": {"value": "Street 12, DHA Phase 6, Lahore"},
        "area_value": {"value": 5}, "area_unit": {"value": "marla"},
        "bedrooms": {"value": 4}, "bathrooms": {"value": 4}, "kitchens": {"value": 1},
        "floors": {"value": 2}, "parking": {"value": 2},
        "description_clean": {"value": "A bright family home near the park. " * 8}}
    fields.update(over)
    return SimpleNamespace(fields=fields, features=[{"value": "Terrace"}],
                           amenities=[{"value": "Near Park"}],
                           source_url="https://example.com/l/1")

def _profile(**kw):
    base = dict(name="Sample Company", tagline="Homes with trust",
                phones=["+92 300 1234567"], whatsapp="+92 300 1234567",
                email="hello@example.com", address="Main Boulevard, Lahore",
                website="https://example.com", social={"facebook": "fb.com/sample"},
                colors={}, font="", footer="Call us today")
    base.update(kw); return base

def _brochure(template="corporate-grid", layout="a4", language="en", settings=None):
    return SimpleNamespace(template_id=template, layout=layout, language=language,
                           settings=settings or {})

def _imgs(tmp_path, n):
    from PIL import Image
    out = []
    for i in range(n):
        p = tmp_path / f"img{i}.jpg"
        Image.new("RGB", (900, 650), (90 + i * 9 % 120, 120, 90)).save(p)
        out.append(p)
    return out

# ---------- A) no demo data by default; explicit demo endpoint ----------
def test_no_demo_company_in_production_code():
    for base in (ROOT / "backend/app", ROOT / "templates"):
        for f in base.rglob("*"):
            if f.is_file() and f.suffix in (".py", ".css", ".json", ".md", ".html"):
                assert "Sunrise" not in f.read_text(errors="replace"), f

def test_fresh_registration_has_no_demo_data(client):
    headers, _ = register(client, "Fresh")
    profiles = client.get("/api/profiles", headers=headers).json()
    assert len(profiles) == 1 and "Demo" not in profiles[0]["name"]
    assert not profiles[0]["phones"] and not profiles[0]["email"]
    assert client.get("/api/properties", headers=headers).json() == []

def test_demo_load_is_explicit_and_idempotent(client):
    headers, _ = register(client, "DemoUser")
    r = client.post("/api/demo/load", headers=headers)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["demo"] is True and "Sample" in data["profile"]["name"]
    assert data["property"]["fields"]["title"]["value"].startswith("Sample:")
    r2 = client.post("/api/demo/load", headers=headers).json()
    assert r2["profile"]["id"] == data["profile"]["id"]
    assert r2["property"]["id"] == data["property"]["id"]

# ---------- B) fifteen templates (10 original + 5 new layouts, v2.2) ----------
def test_fifteen_templates_with_best_for_and_real_thumbs(client):
    headers, _ = register(client, "Templates")
    templates = client.get("/api/templates", headers=headers).json()
    assert len(templates) == 15
    assert {t["id"] for t in templates} >= {
        "magazine-asymmetric", "cinematic-fullbleed", "split-screen",
        "corporate-grid", "infographic-flow"}
    assert {t["id"] for t in templates} >= set(NEW_TEMPLATES)
    for t in templates:
        assert t["description"].startswith("Best for"), t
        assert t["best_for"].startswith("Best for"), t
        assert t["layouts"] == ["a4", "digital"]
        thumb = ROOT / "templates/thumbs" / f"{t['id']}.png"
        assert thumb.exists() and thumb.stat().st_size > 5000, t["id"]
        served = client.get(t["thumb_url"], headers=headers)
        assert served.status_code == 200
        assert served.content == thumb.read_bytes()  # real asset, not placeholder

def test_new_template_css_is_distinct_layout_not_just_colour():
    hashes = {}
    for tid in ALL_TEMPLATES:
        css = (ROOT / "templates" / f"{tid}.css").read_text()
        # strip colour/font variable line, compare the layout rules
        body = re.sub(r"--[a-z-]+:#[0-9a-fA-F]+;?", "", css)
        body = re.sub(r"--font-(display|body):[^;]+;", "", body)
        hashes[tid] = hashlib.sha256(body.encode()).hexdigest()
    assert len(set(hashes.values())) == len(ALL_TEMPLATES) == 15

def test_profile_placement_new_templates_en_urdu(tmp_path):
    imgs = _imgs(tmp_path, 5)
    for tid in NEW_TEMPLATES:
        for layout in ("a4", "digital"):
            for lang in ("en", "ur"):
                html = B.build_html(_brochure(tid, layout, lang), _prop(), _profile(), imgs)
                assert "brand-bar" in html and "Sample Company" in html, (tid, layout, lang)
                assert "page-footer" in html and "contact-page" in html, (tid, layout, lang)
                assert "+92 300 1234567" in html and "data:image/png;base64" in html
                if lang == "ur":
                    assert 'dir="rtl"' in html and "رابطہ کریں" in html

def test_brand_colours_contrast_corrected_all_templates():
    for t in B.BUILTIN_TEMPLATES:
        paper = t["paper"]
        accent = B.ensure_contrast(t["colors"]["accent"], paper)
        assert B.contrast_ratio(accent, paper) >= 4.5, t["id"]
        stat_ink = B.best_ink(t["colors"]["secondary"], t["ink"])
        assert B.contrast_ratio(stat_ink, t["colors"]["secondary"]) >= 4.5, t["id"]
    # a pale gold brand accent on white paper must be darkened, not invisible
    fixed = B.ensure_contrast("#e8c766", "#ffffff")
    assert B.contrast_ratio(fixed, "#ffffff") >= 4.5 and fixed != "#e8c766"
    html = B.build_html(_brochure(), _prop(),
                        _profile(colors={"accent": "#e8c766", "secondary": "#f7e8b0"}), [])
    assert "#e8c766" not in html.split(".brochure .price")[1].split("}")[0]

# ---------- C) PDF quality ----------
def test_stat_boxes_large_number_small_label():
    html = B.build_html(_brochure("luxury-classic"), _prop(), _profile(), [])
    assert "font-size:19pt" in html and "font-size:8.5pt" in html
    assert '<b class="stat-value">4</b>' in html
    assert '<span class="stat-label">Bedrooms</span>' in html

def test_generated_title_and_full_location():
    html = B.build_html(_brochure(), _prop(), _profile(), [])
    assert "5 Marla House for Sale in DHA Phase 6, Lahore" in html
    assert "Street 12, DHA Phase 6, Lahore" in html  # full location subtitle
    # graceful fallback: no verified components -> extracted title kept
    sparse = _prop(category={"value": ""}, purpose={"value": ""},
                   area_value={"value": None}, area_name={"value": ""}, city={"value": ""})
    html2 = B.build_html(_brochure(), sparse, _profile(), [])
    assert "House available" in html2
    # user-verified title is respected; explicit override wins over all
    verified = _prop(title={"value": "My Own Title", "verified_by_user": True})
    assert "My Own Title" in B.build_html(_brochure(), verified, _profile(), [])
    html3 = B.build_html(_brochure(settings={"title_override": "Override Title"}),
                         _prop(), _profile(), [])
    assert "Override Title" in html3

def test_area_conversions_clean_table():
    html = B.build_html(_brochure(), _prop(), _profile(), [])
    assert 'class="area-table"' in html and "Area Conversions" in html
    assert 'class="area-original"' in html
    assert "1,361" in html or "1361" in html  # 5 marla in sq ft

def test_specs_page_photo_accent_and_gallery_balance(tmp_path):
    imgs = _imgs(tmp_path, 15)
    html = B.build_html(_brochure(), _prop(), _profile(), imgs)
    assert 'class="specs-photo"' in html
    pages = html.count('class="page ')
    # cover + specifications + features/description (details paginate so
    # nothing is clipped) + balanced gallery (13 left after hero+accent:
    # 4+3+3+3) + contact = 8; no photo silently dropped
    assert pages == 8, pages
    assert html.count('<figure class="gallery-item">') == 13
    assert "gallery-3" in html and "gallery-4plus" in html

def test_few_photos_larger_and_sparse_merged(tmp_path):
    one = _imgs(tmp_path, 1)
    html = B.build_html(_brochure(), _prop(), _profile(), one)
    assert "hero-large" in html
    # sparse property, no gallery: single filled page, no near-empty page 2
    sparse = SimpleNamespace(
        fields={"title": {"value": "Plot"}, "category": {"value": "plot"},
                "purpose": {"value": "sale"}, "city": {"value": "Lahore"},
                "area_value": {"value": 5}, "area_unit": {"value": "marla"},
                "price_amount": {"value": 9000000},
                "description_clean": {"value": "A clear plot."}},
        features=[], amenities=[], source_url="")
    html2 = B.build_html(_brochure(), sparse, _profile(), [])
    assert html2.count('class="page ') == 1
    assert "Specifications" in html2 and "Contact Us" in html2

def test_contact_and_footer_dedupe(tmp_path):
    imgs = _imgs(tmp_path, 5)
    html = B.build_html(_brochure(), _prop(), _profile(), imgs)
    contact = html.split("contact-page")[1]
    assert contact.count("Sample Company") == 0  # heading is before split marker class
    heading = html.split('class="page contact-wrap"><div class="page-body"><div class="contact-page">')[1]
    assert heading.count("Sample Company") == 1  # once on closing page, no footer repeat
    assert heading.count("Homes with trust") == 1
    assert heading.count("Call us today") <= 1

# ---------- D) empty optional profile ----------
def test_name_only_profile_rebalances_all_templates(tmp_path):
    imgs = _imgs(tmp_path, 5)
    for tid in ALL_TEMPLATES:
        html = B.build_html(_brochure(tid), _prop(), {"name": "Only Name Co"}, imgs)
        assert "Only Name Co" in html, tid
        assert "contact-page" not in html.split("</style>")[1], tid  # no blank closing page
        assert "logo-chip" not in html.split("</style>")[1], tid  # no empty logo gap
        assert "Contact Us" not in html.split("</style>")[1], tid

# ---------- C(c) branding replacement everywhere + PDF text scan ----------
OLD = ["Old Agency Real Estate", "0300-9876543", "+92 300 9876543", "03009876543",
       "old@oldagency.example", "www.oldagency.example", "https://oldagency.example",
       "@oldagency"]
def test_branding_apply_everywhere_and_pdf_text_clean(client, tmp_path):
    headers, _ = register(client, "Brand")
    prof = client.post("/api/profiles", headers=headers, json={
        "name": "New Company", "phones": ["0321 1112223"], "whatsapp": "0321 1112223",
        "email": "new@example.com", "website": "https://new.example",
        "social": {"instagram": "@newcompany"}}).json()
    blob = ("Listed by Old Agency Real Estate. Call 0300-9876543 or +92 300 9876543, "
            "email old@oldagency.example, see www.oldagency.example and "
            "https://oldagency.example/listings, follow @oldagency.")
    prop = client.post("/api/extract/manual", headers=headers, json={
        "fields": {"title": "House by Old Agency Real Estate 03009876543",
                   "category": "house", "purpose": "sale", "city": "Lahore",
                   "area_name": "DHA Phase 6", "area_value": 5, "area_unit": "marla",
                   "price_amount": 25000000, "bedrooms": 4, "bathrooms": 4,
                   "address": "Street 1 (Old Agency Real Estate, 0300-9876543)",
                   "description_clean": blob, "description_original": blob,
                   "finish": "Marble - Old Agency Real Estate"},
        "features": ["Terrace by Old Agency Real Estate", "Call 0300-9876543"],
        "amenities": ["Near Park @oldagency"]}).json()["property"]
    changes = client.post("/api/branding/propose", headers=headers, json={
        "property_id": prop["id"], "profile_id": prof["id"]}).json()["changes"]
    assert changes, "expected branding changes to be proposed"
    applied = client.post("/api/branding/apply", headers=headers, json={
        "property_id": prop["id"], "profile_id": prof["id"],
        "change_ids": [c["id"] for c in changes], "attestation": True})
    assert applied.status_code == 200, applied.text
    updated = applied.json()["property"]
    # Displayed values must carry no old branding. original_text is kept as
    # source provenance (evidence of where a value came from), not display.
    values = [str(f.get("value", "")) for f in updated["fields"].values() if isinstance(f, dict)]
    def _vals(items):
        return [str(i.get("value", "")) if isinstance(i, dict) else str(i) for i in (items or [])]
    whole = " ".join(values + _vals(updated["features"]) + _vals(updated["amenities"]))
    for token in OLD:
        assert token.lower() not in whole.lower(), token
    assert updated["fields"]["price_amount"]["value"] == 25000000  # facts untouched
    # final PDF text scan
    brochure = client.post("/api/brochures", headers=headers, json={
        "property_id": prop["id"], "profile_id": prof["id"],
        "template_id": "sidebar-navigator", "layout": "a4", "language": "en"}).json()
    html = client.get(f"/api/brochures/{brochure['id']}/html", headers=headers).text
    for token in OLD:
        assert token.lower() not in html.lower(), token
    if shutil.which("pdftotext"):
        files = B.render(html, tmp_path, "scan", "a4", "pdf")
        text = subprocess.run(["pdftotext", str(files[0]), "-"],
                              capture_output=True, text=True, timeout=60).stdout
        assert "New Company" in text
        for token in OLD:
            assert token.lower() not in text.lower(), token

# ---------- paste parser: one big text box, EN + Urdu ----------
PASTE_EN = """Beautiful 5 Marla House in DHA Phase 6
Price: PKR 2.5 Crore
Location: DHA Phase 6, Lahore
Type: House
Purpose: For Sale
Bedrooms: 4
Bathrooms: 4
Kitchens: 1
Floors: 2
Parking for 2 cars
Area: 5 Marla
Built: 2022
A bright family home near the park with a terrace and drawing room.
Features:
- Solar System
- Servant Quarter
- Near Mosque
Contact: Old Agency Real Estate, call 0300-1234567, old@example.com"""
PASTE_UR = """لاہور میں گھر برائے فروخت
قیمت: ۱ کروڑ ۲۰ لاکھ
محل وقوع: ڈی ایچ اے فیز ۶، لاہور
۵ مرلہ مکان، ۴ بیڈ روم، ۳ باتھ روم، ۱ کچن، ۲ منزل
باغ اور سولر سسٹم موجود ہے، مسجد کے قریب ہے۔"""

def test_paste_parser_english_field_count():
    r = parse_text(PASTE_EN)
    f = {k: v["value"] for k, v in r["fields"].items()}
    for key, expected in [("price_amount", 25000000), ("bedrooms", 4), ("bathrooms", 4),
                          ("kitchens", 1), ("floors", 2), ("parking", 2),
                          ("area_value", 5), ("area_unit", "marla"), ("category", "house"),
                          ("purpose", "sale"), ("city", "Lahore"),
                          ("area_name", "DHA Phase 6"), ("construction_year", 2022)]:
        assert f.get(key) == expected, (key, f)
    assert len(f) >= 13
    assert {"Solar System", "Servant Quarter"} <= set(r["features"])
    assert "Near Mosque" in r["nearby"]  # nearby separated from features (repair)
    assert title_from_paste(PASTE_EN).startswith("Beautiful 5 Marla")
    desc = description_from_paste(PASTE_EN)
    assert "bright family home" in desc and "0300" not in desc and "Price:" not in desc

def test_paste_parser_urdu_field_count():
    r = parse_text(PASTE_UR)
    f = {k: v["value"] for k, v in r["fields"].items()}
    assert f["price_amount"] == 12000000 and f["area_value"] == 5
    assert f["bedrooms"] == 4 and f["bathrooms"] == 3 and f["kitchens"] == 1
    assert f["floors"] == 2 and f["purpose"] == "sale" and f["category"] == "house"
    assert len(f) >= 9, f
    assert "Garden" in r["features"] and "Solar System" in r["features"]

def test_paste_endpoint_end_to_end(client):
    headers, _ = register(client, "Paste")
    prop = client.post("/api/extract/paste", headers=headers,
                       json={"content": PASTE_EN, "kind": "text"}).json()["property"]
    fields = prop["fields"]
    assert fields["title"]["value"].startswith("Beautiful")
    assert fields["area_name"]["value"] == "DHA Phase 6"
    assert "0300" not in fields["description_clean"]["value"]
    assert prop["completeness"] >= 0.8

def test_http_client_survives_malformed_proxy_env(monkeypatch):
    from app.extraction import http_client
    monkeypatch.setenv("NO_PROXY", "[::1]")
    monkeypatch.setenv("no_proxy", "[::1]")
    with http_client(timeout=5) as c:
        assert c is not None
