"""Fix-list 2026-12-27 Track B: distinct templates/page-2, OSM map,
watermark damaged-fast gate, bundled-model state, print warning flag."""
import re, sys
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app import brochure as B
from app import watermark_service as wm

ROOT = Path(__file__).resolve().parents[2]
F = lambda v: {"value": v}

def _prop(**over):
    fields = {
        "title": F("5 Marla House in DHA Phase 6"), "category": F("house"),
        "purpose": F("sale"), "price_amount": F(27500000),
        "price_currency": F("PKR"), "city": F("Lahore"),
        "area_name": F("DHA Phase 6"), "address": F("Street 12, DHA Phase 6, Lahore"),
        "area_value": F(5), "area_unit": F("marla"),
        "bedrooms": F(6), "bathrooms": F(5), "kitchens": F(2), "floors": F(2),
        "lounges": F(2), "parking": F(2), "construction_year": F(2022),
        "description_clean": F("Bright family home near the park. " * 8),
    }
    fields.update(over)
    return SimpleNamespace(fields=fields,
        features=[F(x) for x in ("Terrace", "Modern Kitchen", "Car Porch", "Store")],
        amenities=[F(x) for x in ("Near Park", "Near School", "Near Market")],
        nearby=[F("Near Park"), F("Near School")], extra_specs=[],
        source_url="https://example.com/l/1")

def _html(tid="bold-poster", prop=None, photos=()):
    b = SimpleNamespace(template_id=tid, language="en", layout="a4", settings={})
    profile = {"name": "Test Estates", "phones": ["0300 1234567"],
               "whatsapp": "0300 1234567"}
    return B.build_html(b, prop or _prop(), profile, list(photos))

# ---------- templates ----------
def test_templates_distinct_colours_and_light_designs():
    papers = [t["paper"].lower() for t in B.BUILTIN_TEMPLATES]
    assert len(set(papers)) >= 12, papers
    light = [t for t in B.BUILTIN_TEMPLATES
             if B._lum(B._rgb(t["paper"])) > 0.45]
    assert len(light) >= 5, [t["id"] for t in light]
    accents = {t["colors"]["accent"].lower() for t in B.BUILTIN_TEMPLATES}
    assert len(accents) >= 10, accents
    for t in B.BUILTIN_TEMPLATES:
        assert B.contrast_ratio(t["ink"], t["paper"]) >= 4.5, t["id"]
        css = B.template_css(t["id"])
        assert "rotate" not in css.lower(), t["id"]

def test_page2_layout_distinct_per_template():
    variants = [t.get("page2") for t in B.BUILTIN_TEMPLATES]
    assert all(variants) and len(set(variants)) == 15, variants
    for t in B.BUILTIN_TEMPLATES:
        meta = B.template_meta(t)
        assert meta["page2"] == t["page2"]
        html = _html(t["id"])
        assert f'p2-{t["page2"]}' in html, t["id"]
        assert f'.p2-{t["page2"]}' in B.template_css(t["id"]), t["id"]

def test_bold_poster_area_table_not_on_footer_page_overflow():
    # Heavy details: specs + area conversions + features + description.
    # The area table must not share an over-full page: pagination must
    # split details so no detail page carries specs+area+features+desc.
    prop = _prop(description_clean=F("Long description sentence here. " * 60))
    prop.extra_specs = [{"label": f"Extra {i}", "value": f"Value {i}"}
                        for i in range(8)]
    html = _html("bold-poster", prop)
    pages = html.split('<div class="page ')
    detail = [p for p in pages if "detail-page" in p[:80]]
    assert len(detail) >= 2, len(detail)
    for p in detail:
        blocks = p.count('<section class="block')
        assert blocks <= 4, blocks
    # footer cannot be pushed over content: page-body clips, footer static
    assert ".detail-page .page-body" in html and "min-height:0" in html

def test_qr_on_white_for_scanning():
    html = _html("minimal-editorial")
    assert ".brochure .qr{background:#fff" in html.replace(" ", "") or \
        "background:#fff" in B.template_css("minimal-editorial")

# ---------- map ----------
def test_map_link_with_coords_and_credit_no_blank_box():
    # Embed iframe painted blank in render -> omitted, link ships instead.
    prop = _prop(latitude=F(31.4697), longitude=F(74.4084))
    html = _html("corporate-grid", prop)
    assert "openstreetmap.org/?mlat=31.469700" in html
    assert "mlon=74.408400" in html
    assert "© OpenStreetMap contributors" in html
    assert "<iframe" not in html and "map-frame" not in html.split("</style>")[-1]
    assert "tile.openstreetmap.org" not in html

def test_map_absent_without_coords_never_guessed():
    html = _html("corporate-grid", _prop())  # address known, no coords
    assert "mlat=" not in html
    assert "Street 12" in html  # address text still shown
    bad = _prop(latitude=F(999), longitude=F(74.4))
    assert "mlat=" not in _html("corporate-grid", bad)
    zero = _prop(latitude=F(0), longitude=F(0))
    assert "mlat=" not in _html("corporate-grid", zero)

def test_osm_helpers():
    assert B.valid_coords(31.4, 74.4) == (31.4, 74.4)
    assert B.valid_coords("x", 74.4) is None
    assert B.valid_coords(0, 0) is None
    url = B.osm_embed_url(31.4697, 74.4084)
    assert url.startswith("https://www.openstreetmap.org/export/embed.html?")
    assert "marker=31.4697%2C74.4084" in url or "marker=31.4697,74.4084" in url

# ---------- watermark ----------
def test_damaged_fast_clean_not_usable():
    gate = wm.clean_gate({"verified_clean": True, "damage_gate_pass": False,
                          "method": "fast"})
    assert gate["pass"] is False
    assert gate["usable"] is False
    assert gate["needs_review"] is True
    img = SimpleNamespace(clean_status="flagged", cleaned_path="x/cleaned.jpg",
                          clean_error_code="damaged_not_usable",
                          wm_evidence={"clean_gate": gate})
    assert wm.cleaned_copy_usable(img) is False
    ok = SimpleNamespace(clean_status="flagged", cleaned_path="x/cleaned.jpg",
                         clean_error_code="",
                         wm_evidence={"clean_gate": {"damage_gate_pass": True}})
    assert wm.cleaned_copy_usable(ok) is True

def test_brochure_photo_warnings_flag_watermarked():
    def img(**kw):
        d = dict(id="1", included=True, wm_status="watermarked",
                 wm_class="platform", clean_status="flagged",
                 replacement_status="", clean_error_code="")
        d.update(kw); return SimpleNamespace(**d)
    warns = wm.brochure_photo_warnings([img()])
    assert len(warns) == 1 and warns[0]["code"] == "watermark_still_present"
    assert wm.brochure_photo_warnings([img(clean_status="cleaned")]) == []
    assert wm.brochure_photo_warnings(
        [img(replacement_status="accepted")]) == []
    assert wm.brochure_photo_warnings(
        [img(wm_status="clean", wm_class="own_branding",
             clean_status="none")]) == []
    assert wm.brochure_photo_warnings([img(included=False)]) == []
    kept = wm.brochure_photo_warnings([img(clean_status="kept_original")])
    assert kept and kept[0]["code"] == "watermark_still_present"

def test_bundled_models_no_download_state(monkeypatch):
    from app.watermark import ai as wm_ai
    monkeypatch.setattr(wm_ai, "ai_status", lambda *a, **k: {
        "ready": True, "bundled": True, "model_present": True,
        "model_valid": True, "runtime_available": True, "model_size": 1,
        "model_expected_size": 208_044_816})
    monkeypatch.setattr(wm_ai, "migan_status", lambda *a, **k: {
        "ready": True, "bundled": True, "model_size": 1,
        "model_expected_size": 28_079_181})
    st = wm.ai_status()
    assert st["bundled"] is True and st["model_ready"] is True
    assert st["download_needed"] is False
    assert st["first_cleaning_state"] == "ready_bundled"
    # bundled but broken: honest reinstall state, still no download prompt
    monkeypatch.setattr(wm_ai, "ai_status", lambda *a, **k: {
        "ready": False, "bundled": True, "model_present": True,
        "model_valid": False, "runtime_available": True, "model_size": 1,
        "model_expected_size": 208_044_816})
    st2 = wm.ai_status()
    assert st2["download_needed"] is False
    assert st2["first_cleaning_state"] == "bundled_not_working"
    assert wm.enqueue_ai_setup(None, SimpleNamespace(org_id="o")) is None

def test_frontend_gates():
    clean = (ROOT / "frontend/src/components/clean.tsx").read_text()
    assert "damage_gate_pass" in clean and "not usable" in clean.lower()
    assert "download_needed" in clean or "bundled" in clean
    slides = (ROOT / "frontend/src/components/slides.tsx").read_text()
    assert "warnings" in slides and 'role="alert"' in slides
