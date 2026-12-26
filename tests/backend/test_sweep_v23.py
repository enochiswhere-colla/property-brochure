"""v2.3 broader-sweep regression tests (Track 4 findings)."""
from types import SimpleNamespace
from app import brochure as B
from app.parser import parse_features, detect_branding, parse_price, parse_area
from conftest import register

def _make_property(client, h):
    r = client.post("/api/extract/manual", headers=h, json={
        "fields": {"title": "5 Marla House", "category": "house", "purpose": "sale",
                   "price_amount": 25000000, "city": "Lahore", "area_value": 5,
                   "area_unit": "marla", "bedrooms": 4, "bathrooms": 4},
        "features": ["Terrace"]})
    assert r.status_code == 200, r.text
    return r.json()["property"]

def test_feature_matching_never_invents_from_substrings():
    feats = parse_features("Uplift your lifestyle. Carpool available. Cornerstone of quality.")
    assert "Swimming Pool" not in feats and "Elevator" not in feats and "Corner Plot" not in feats
    assert "Swimming Pool" in parse_features("Swimming pool and gym")

def test_branding_merges_structured_extra():
    out = detect_branding("hello", {"company_names": ["ABC Estates"], "phones": ["03001234567"]})
    assert "ABC Estates" in out["company_names"]
    assert "03001234567" in out["phones"]

def test_labelled_price_prefers_price_over_rent():
    p = parse_price("Rent: 85,000\nPrice: 25,000,000")
    assert p["amount"] == 25000000

def test_bare_dimensions_do_not_invent_unit():
    # Room dimensions are never plot area; a dimension with no plot/size
    # context is ignored. Plot dimensions use the PK feet convention.
    assert parse_area("Bedroom size 12x14 with attached bath") is None
    assert parse_area("The hall measures 30x60 in the photo caption") is None
    a = parse_area("Plot size 30x60")
    assert a and a["unit"] == "sqft" and a["value"] == 1800

def test_template_css_whitelist_blocks_traversal():
    # traversal/unknown ids never embed arbitrary files and never render
    # unstyled: they fall back to the default theme's CSS (v2.5 rule)
    assert B.template_css("../frontend/src/index") == B.template_css(B.DEFAULT_TEMPLATE_ID)
    assert B.template_css("corporate-grid")

def test_colour_injection_sanitized():
    assert B._safe_color("red}</style><script>alert(1)</script>") == ""
    assert B._safe_color("#0b63ce") == "#0b63ce"

def test_whatsapp_number_normalized():
    assert B._wa_number("0300 1234567") == "923001234567"
    assert B._wa_number("+92 300 1234567") == "923001234567"

def test_patch_property_rejects_non_numeric(client):
    h, _ = register(client, "NumVal")
    prop = _make_property(client, h)
    r = client.patch(f"/api/properties/{prop['id']}", headers=h,
                     json={"fields": {"area_value": "five"}})
    assert r.status_code == 400, r.text
    assert r.json()["code"] == "validation"
    r = client.patch(f"/api/properties/{prop['id']}", headers=h,
                     json={"fields": {"area_value": "7"}})
    assert r.status_code == 200, r.text
    assert r.json()["fields"]["area_value"]["value"] == 7

def test_patch_brochure_clears_stale_render_and_blocks_cross_org_profile(client):
    ha, _ = register(client, "OrgA")
    hb, _ = register(client, "OrgB")
    prop = _make_property(client, ha)
    prof_b = client.get("/api/profiles", headers=hb).json()[0]
    r = client.post("/api/brochures", headers=ha, json={
        "property_id": prop["id"], "template_id": "corporate-grid"})
    assert r.status_code == 200, r.text
    b = r.json()
    # cross-org profile must be rejected
    r = client.patch(f"/api/brochures/{b['id']}", headers=ha,
                     json={"profile_id": prof_b["id"]})
    assert r.status_code == 404, r.text
    # rendered cleared on change: simulate rendered then patch title
    from app.db import SessionLocal
    from app import models
    db = SessionLocal()
    row = db.get(models.Brochure, b["id"]); row.rendered = {"pdf": ["x.pdf"]}; db.commit(); db.close()
    r = client.patch(f"/api/brochures/{b['id']}", headers=ha, json={"title": "New Title"})
    assert r.status_code == 200, r.text
    assert not r.json()["rendered"]
    # bad template rejected
    r = client.patch(f"/api/brochures/{b['id']}", headers=ha, json={"template_id": "../evil"})
    assert r.status_code == 400, r.text

def test_download_preview_format_and_bad_format(client):
    h, _ = register(client, "DlFmt")
    prop = _make_property(client, h)
    b = client.post("/api/brochures", headers=h, json={
        "property_id": prop["id"], "template_id": "corporate-grid"}).json()
    r = client.get(f"/api/brochures/{b['id']}/download?format=preview", headers=h)
    assert r.status_code == 404, r.text  # coded not_rendered, never 500
    assert r.json()["code"] == "not_rendered"
    r = client.get(f"/api/brochures/{b['id']}/download?format=exe", headers=h)
    assert r.status_code == 400, r.text

def test_settings_retention_validation(client):
    h, _ = register(client, "SettingsVal")
    r = client.put("/api/settings", headers=h, json={"retention_days": "banana"})
    assert r.status_code == 400, r.text
    r = client.put("/api/settings", headers=h, json={"retention_days": 90})
    assert r.status_code == 200 and r.json()["retention_days"] == 90

def test_profile_colour_validation(client):
    h, _ = register(client, "ProfileVal")
    r = client.post("/api/profiles", headers=h, json={
        "name": "X", "colors": {"primary": "red}</style><script>alert(1)</script>"}})
    assert r.status_code == 400, r.text

def test_health_ok(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["db"] == "ok"
