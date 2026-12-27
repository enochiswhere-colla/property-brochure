import io, time
from pathlib import Path
import pytest
from PIL import Image
from conftest import register
from app import extraction
from app.ai import facts_lock_validate

FIX = Path(__file__).parent / "fixtures"

def make_property(client, headers, **fields):
    base = {"title": "5 Marla House DHA Lahore", "category": "house", "purpose": "sale",
            "price_amount": 15000000, "price_currency": "PKR", "city": "Lahore",
            "area_name": "DHA", "area_value": 5, "area_unit": "marla", "bedrooms": 3, "bathrooms": 2}
    base.update(fields)
    r = client.post("/api/extract/manual", headers=headers,
                    json={"fields": base, "features": ["Garden", "Car Porch"]})
    assert r.status_code == 200, r.text
    return r.json()["property"]

def png_bytes(color=(200, 50, 50), size=(1200, 900)):
    buf = io.BytesIO(); Image.new("RGB", size, color).save(buf, "PNG"); return buf.getvalue()

# ---------- auth ----------
def test_auth_flow(client):
    headers, data = register(client, "AuthOrg")
    assert client.get("/api/auth/me", headers=headers).json()["role"] == "owner"
    assert client.get("/api/auth/me").status_code == 401
    # refresh cookie was set on register response via client jar; login again
    r = client.post("/api/auth/login", json={"email": data["user"]["email"], "password": "password123"})
    assert r.status_code == 200 and "app_refresh" in r.headers.get("set-cookie", "")
    r2 = client.post("/api/auth/refresh")
    assert r2.status_code == 200 and r2.json()["access_token"]
    assert client.post("/api/auth/login", json={"email": data["user"]["email"],
                                                "password": "wrong-password"}).status_code == 401

def test_login_lockout(client):
    headers, data = register(client, "LockOrg")
    for _ in range(5):
        client.post("/api/auth/login", json={"email": data["user"]["email"], "password": "nope-nope"})
    r = client.post("/api/auth/login", json={"email": data["user"]["email"], "password": "password123"})
    assert r.status_code == 423

def test_password_reset_local_log(client):
    headers, data = register(client, "ResetOrg")
    r = client.post("/api/auth/password-reset/request", json={"email": data["user"]["email"]})
    assert r.status_code == 200 and "token" not in r.text.lower().split("reset token")[0][-20:]
    from app import config
    log = (config.DATA_DIR / "password-reset.log").read_text()
    token = [ln for ln in log.splitlines() if data["user"]["email"] in ln][-1].split("valid 1 hour): ")[1].strip()
    r = client.post("/api/auth/password-reset/confirm",
                    json={"token": token, "new_password": "newpassword456"})
    assert r.status_code == 200
    assert client.post("/api/auth/login", json={"email": data["user"]["email"],
                                                "password": "newpassword456"}).status_code == 200

def test_security_headers_and_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["db"] == "ok"
    assert r.headers.get("x-content-type-options") == "nosniff"
    assert "content-security-policy" in r.headers

# ---------- tenant isolation ----------
def test_tenant_isolation(client, org_a, org_b):
    ha, _ = org_a; hb, _ = org_b
    prop = make_property(client, ha)
    # upload image as A
    r = client.post(f"/api/properties/{prop['id']}/images", headers=ha,
                    files=[("files", ("a.png", png_bytes(), "image/png"))])
    assert r.status_code == 200, r.text
    img = r.json()["images"][0]
    # profile + brochure as A
    profiles = client.get("/api/profiles", headers=ha).json()
    profile_id = profiles[0]["id"]
    r = client.post("/api/brochures", headers=ha, json={
        "property_id": prop["id"], "profile_id": profile_id, "template_id": "corporate-grid"})
    brochure = r.json()
    # B must not see any of it
    assert client.get(f"/api/properties/{prop['id']}", headers=hb).status_code == 404
    assert client.get(f"/api/profiles/{profile_id}", headers=hb).status_code == 404
    assert client.get(f"/api/brochures/{brochure['id']}", headers=hb).status_code == 404
    assert client.get(f"/api/images/{img['id']}/file", headers=hb).status_code == 404
    assert client.patch(f"/api/images/{img['id']}", headers=hb, json={"caption": "x"}).status_code == 404
    assert client.delete(f"/api/properties/{prop['id']}", headers=hb).status_code == 404
    assert client.get("/api/properties", headers=hb).json() == []
    # A can access file + signed url works without auth header
    assert client.get(f"/api/images/{img['id']}/file", headers=ha).status_code == 200
    signed = client.post(f"/api/images/{img['id']}/signed-url", headers=ha).json()
    assert client.get(signed["url"]).status_code == 200
    assert client.get(f"/api/images/{img['id']}/file?token=bad").status_code in (401, 404)

# ---------- SSRF ----------
@pytest.mark.parametrize("url", [
    "http://localhost/admin", "http://127.0.0.1/", "http://10.0.0.5/", "http://192.168.1.1/router",
    "http://169.254.169.254/latest/meta-data/", "file:///etc/passwd", "ftp://example.com/x",
    "http://[::1]/", "gopher://example.com/",
])
def test_ssrf_blocked(url):
    with pytest.raises(extraction.SSRFError):
        extraction.validate_url(url)

def test_ssrf_via_api(client, org_a):
    ha, _ = org_a
    r = client.post("/api/extract/url", headers=ha, json={"url": "http://127.0.0.1:8000/api/health"})
    assert r.status_code == 400 and r.json()["fix"]

# ---------- extraction fixtures ----------
@pytest.mark.parametrize("fixture,url,checks", [
    ("generic.html", "https://example.com/listing", {"price_amount": 15000000, "bedrooms": 3}),
    ("zameen.html", "https://www.zameen.com/Property/123.html", {"price_amount": 27500000, "bedrooms": 4, "bathrooms": 5}),
    ("graana.html", "https://www.graana.com/property/1", {"price_amount": 85000, "bedrooms": 2}),
    ("olx.html", "https://www.olx.com.pk/item/1", {"price_amount": 8500000, "area_value": 1}),
])
def test_extraction_fixtures(fixture, url, checks):
    html = (FIX / fixture).read_text()
    result = extraction.extract_from_html(html, url)
    for k, v in checks.items():
        assert result["fields"][k]["value"] == v, (fixture, k, result["fields"].get(k))
    assert result["images"], fixture
    assert result["fields"]["title"]["value"]

def test_blocked_fixture():
    with pytest.raises(extraction.BlockedError):
        extraction.extract_from_html((FIX / "blocked.html").read_text(), "https://example.com/x")

def test_paste_and_upload_api(client, org_a):
    ha, _ = org_a
    r = client.post("/api/extract/paste", headers=ha, json={
        "kind": "text",
        "content": "10 Marla house for sale in Lahore\n4 bedrooms 3 bathrooms price PKR 2.5 Crore garden solar"})
    prop = r.json()["property"]
    assert prop["fields"]["price_amount"]["value"] == 25000000
    assert prop["fields"]["bedrooms"]["value"] == 4
    r = client.post("/api/extract/upload-html", headers=ha,
                    files={"file": ("listing.html", (FIX / "zameen.html").read_bytes(), "text/html")},
                    data={"source_url": "https://www.zameen.com/Property/123.html"})
    assert r.status_code == 200, r.text
    assert r.json()["property"]["fields"]["price_amount"]["value"] == 27500000

# ---------- branding safety ----------
def test_branding_diff_never_touches_price(client, org_a):
    ha, _ = org_a
    prop = make_property(client, ha,
        description_clean="Nice house. Price PKR 1.5 Crore, 5 marla, 3 bedrooms in DHA Lahore. "
                          "Call Old Agency Real Estate 0300-1234567 or old@example.com www.oldagency.com")
    profile = client.get("/api/profiles", headers=ha).json()[0]
    client.put(f"/api/profiles/{profile['id']}", headers=ha, json={
        "name": "My Estates", "phones": ["03219876543"], "email": "me@myestates.pk",
        "website": "https://myestates.pk"})
    r = client.post("/api/branding/propose", headers=ha,
                    json={"property_id": prop["id"], "profile_id": profile["id"]})
    changes = r.json()["changes"]; assert changes
    # attestation required
    r = client.post("/api/branding/apply", headers=ha, json={
        "property_id": prop["id"], "profile_id": profile["id"],
        "change_ids": [c["id"] for c in changes], "attestation": False})
    assert r.status_code == 400
    r = client.post("/api/branding/apply", headers=ha, json={
        "property_id": prop["id"], "profile_id": profile["id"],
        "change_ids": [c["id"] for c in changes], "attestation": True, "add_source_credit": False})
    assert r.status_code == 200, r.text
    updated = r.json()["property"]
    assert updated["fields"]["price_amount"]["value"] == 15000000
    assert updated["fields"]["area_value"]["value"] == 5
    assert updated["fields"]["bedrooms"]["value"] == 3
    desc = updated["fields"]["description_clean"]["value"]
    assert "0300" not in desc and "03219876543" in desc and "old@example.com" not in desc
    assert "1.5 Crore" in desc and "5 marla" in desc
    assert r.json()["summary"]

# ---------- facts-lock ----------
def test_facts_lock_zero_invented():
    source = "3 bedroom house in Lahore with garden. Price 15000000."
    fields = {"bedrooms": {"value": 3, "original_text": "3"}, "city": {"value": "Lahore", "original_text": "Lahore"}}
    assert facts_lock_validate(source, fields, "A 3 bedroom house in Lahore with a garden.") == []
    bad = facts_lock_validate(source, fields,
                              "A 5 bedroom house in Karachi with swimming pool and gym for 999.")
    assert len(bad) >= 3  # new number, amenity, location

def test_ai_unconfigured_501(client, org_a):
    ha, _ = org_a
    prop = make_property(client, ha, description_clean="A nice house.")
    r = client.post("/api/ai/polish", headers=ha, json={"property_id": prop["id"]})
    assert r.status_code == 501 and "Ollama" in r.json()["fix"]

# ---------- images ----------
def test_image_validation_and_transform(client, org_a):
    ha, _ = org_a
    prop = make_property(client, ha)
    r = client.post(f"/api/properties/{prop['id']}/images", headers=ha,
                    files=[("files", ("x.txt", b"not an image", "text/plain"))])
    assert r.status_code == 400
    r = client.post(f"/api/properties/{prop['id']}/images", headers=ha,
                    files=[("files", ("a.png", png_bytes(size=(400, 300)), "image/png")),
                           ("files", ("b.png", png_bytes(size=(400, 300)), "image/png"))])
    # Agent B PHOTOS: near-duplicates are deduped (sharpest copy kept),
    # not kept twice with a warning.
    imgs = r.json()["images"]; assert len(imgs) == 1
    assert r.json()["duplicates"] == 1
    assert any("Low resolution" in w for w in imgs[0]["warnings"])
    assert any("duplicate" in w.lower() for w in imgs[0]["warnings"])
    r = client.post(f"/api/images/{imgs[0]['id']}/transform", headers=ha, json={"rotate": 90})
    assert r.json()["width"] == 300 and r.json()["height"] == 400
    r = client.post("/api/images/reorder", headers=ha,
                    json={"property_id": prop["id"], "ordered_ids": [imgs[0]["id"]]})
    assert r.status_code == 200

# ---------- brochure PDF smoke ----------
def test_brochure_pdf_and_preview(client, org_a):
    ha, _ = org_a
    prop = make_property(client, ha,
        description_clean="A bright family home near parks and schools in DHA Lahore with a garden.")
    for i, color in enumerate([(180,60,60),(60,180,60),(60,60,180)]):
        client.post(f"/api/properties/{prop['id']}/images", headers=ha,
                    files=[("files", (f"{i}.png", png_bytes(color), "image/png"))])
    profile = client.get("/api/profiles", headers=ha).json()[0]
    client.put(f"/api/profiles/{profile['id']}", headers=ha, json={
        "name": "My Estates", "phones": ["03219876543"], "whatsapp": "923219876543",
        "email": "me@myestates.pk", "colors": {"primary": "#111111", "secondary": "#222222", "accent": "#c9a227"}})
    r = client.post("/api/brochures", headers=ha, json={
        "property_id": prop["id"], "profile_id": profile["id"],
        "template_id": "luxury-classic", "layout": "a4", "language": "en", "settings": {}})
    b = r.json(); assert r.status_code == 200, r.text
    # preview (same engine)
    r = client.post(f"/api/brochures/{b['id']}/preview", headers=ha)
    assert r.status_code == 200, r.text
    pages = r.json()["pages"]; assert 1 <= len(pages) <= 6
    assert client.get(pages[0]["image_url"]).status_code == 200
    # render PDF job
    job_id = client.post(f"/api/brochures/{b['id']}/render", headers=ha,
                         json={"format": "pdf"}).json()["job_id"]
    for _ in range(120):
        job = client.get(f"/api/jobs/{job_id}", headers=ha).json()
        if job["status"] in ("done", "failed", "blocked"): break
        time.sleep(0.5)
    assert job["status"] == "done", job
    r = client.get(f"/api/brochures/{b['id']}/download?format=pdf", headers=ha)
    assert r.status_code == 200 and r.content[:4] == b"%PDF" and len(r.content) > 5000
    # revisions + duplicate + soft delete/undo + finalize
    client.patch(f"/api/brochures/{b['id']}", headers=ha, json={"settings": {"footer": "Call today"}})
    revs = client.get(f"/api/brochures/{b['id']}/revisions", headers=ha).json()
    assert len(revs) >= 2
    dup = client.post(f"/api/brochures/{b['id']}/duplicate", headers=ha).json()
    assert dup["id"] != b["id"]
    client.delete(f"/api/brochures/{dup['id']}", headers=ha)
    assert all(x["id"] != dup["id"] for x in client.get("/api/brochures", headers=ha).json())
    client.post(f"/api/brochures/{dup['id']}/restore-delete", headers=ha)
    assert any(x["id"] == dup["id"] for x in client.get("/api/brochures", headers=ha).json())
    assert client.post(f"/api/brochures/{b['id']}/finalize", headers=ha).json()["status"] == "final"
    # Urdu brochure HTML is RTL with Nastaliq stack
    r = client.post("/api/brochures", headers=ha, json={
        "property_id": prop["id"], "profile_id": profile["id"], "language": "ur", "settings": {}})
    html_text = client.get(f"/api/brochures/{r.json()['id']}/html", headers=ha).text
    assert 'dir="rtl"' in html_text and "Nastaliq" in html_text

def test_templates_list(client, org_a):
    ha, _ = org_a
    templates = client.get("/api/templates", headers=ha).json()
    assert len(templates) >= 6
    assert client.get(templates[0]["thumb_url"], headers=ha).status_code == 200

# ---------- backup / restore roundtrip ----------
def test_backup_restore_roundtrip(client, org_a, org_b):
    ha, _ = org_a; hb, _ = org_b
    prop = make_property(client, ha, title="Roundtrip House")
    client.post(f"/api/properties/{prop['id']}/images", headers=ha,
                files=[("files", ("a.png", png_bytes(), "image/png"))])
    profile = client.get("/api/profiles", headers=ha).json()[0]
    client.post("/api/brochures", headers=ha, json={
        "property_id": prop["id"], "profile_id": profile["id"]})
    r = client.post("/api/backup", headers=ha); assert r.status_code == 200 and r.json()["backup_id"]
    assert len(client.get("/api/backups", headers=ha).json()) >= 1
    export = client.get("/api/export", headers=ha)
    assert export.status_code == 200 and export.content[:2] == b"PK"
    # restore into org B
    r = client.post("/api/restore", headers=hb,
                    files={"file": ("export.zip", export.content, "application/zip")})
    assert r.status_code == 200, r.text
    props_b = client.get("/api/properties", headers=hb).json()
    assert any(p["fields"]["title"]["value"] == "Roundtrip House" for p in props_b)
    restored = next(p for p in props_b if p["fields"]["title"]["value"] == "Roundtrip House")
    assert restored["images"], "image should restore with file"
    assert client.get(restored["images"][0]["url"], headers=hb).status_code == 200
    assert len(client.get("/api/brochures", headers=hb).json()) >= 1
    # dashboard + audit + settings
    dash = client.get("/api/dashboard", headers=ha).json()
    assert dash["counts"]["properties"] >= 1 and dash["usage"]["storage_bytes"] > 0
    assert client.get("/api/audit", headers=ha).json()
    s = client.put("/api/settings", headers=ha, json={"language": "ur"}).json()
    assert s["language"] == "ur" and s["ai"]["provider"] is not None
    assert client.get("/api/bookmarklet", headers=ha).json()["code"].startswith("javascript:")
