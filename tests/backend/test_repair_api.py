"""Repair tests: extraction contract metadata, capture import, empty/invalid
input, manual fields, bookmarklet safety, blocked job result."""
import io
import json
import time

META_KEYS = {"site", "adapter", "method", "status", "fields_count", "photos_count",
             "missing", "conflicts", "error_code", "error_message"}


def assert_meta(meta, method=None):
    assert META_KEYS <= set(meta), meta
    assert meta["status"] in ("successful", "partial", "manual_review",
                              "access_restricted", "unsupported", "invalid_url", "failed")
    if method:
        assert meta["method"] == method


def test_paste_contract_and_split(client, org_a):
    ha, _ = org_a
    r = client.post("/api/extract/paste", headers=ha, json={
        "kind": "text",
        "content": "5 Marla House for Sale in DHA Lahore\n3 bedrooms 2 bathrooms "
                   "1 kitchen 2 TV lounges 1 drawing room 1 servant room\n"
                   "Price PKR 1.5 Crore. Garden, swimming pool, gym, near school."})
    assert r.status_code == 200, r.text
    body = r.json()
    assert_meta(body["extraction"], "paste_text")
    prop = body["property"]
    assert_meta(prop["extraction"], "paste_text")
    f = prop["fields"]
    assert f["lounges"]["value"] == 2 and f["drawing_rooms"]["value"] == 1
    assert f["servant_rooms"]["value"] == 1 and f["kitchens"]["value"] == 1
    amen = [x["value"] for x in prop["amenities"]]
    near = [x["value"] for x in prop["nearby"]]
    assert "Swimming Pool" in amen and "Near School" in near


def test_empty_and_garbage_paste_rejected(client, org_a):
    ha, _ = org_a
    for content in ("", "   ", "asdf qwer zxcv"):
        r = client.post("/api/extract/paste", headers=ha,
                        json={"kind": "text", "content": content})
        assert r.status_code == 422, (content, r.text)
        assert_meta(r.json()["extraction"])
    r = client.post("/api/extract/paste", headers=ha,
                    json={"kind": "yaml", "content": "house"})
    assert r.status_code == 400


def test_invalid_source_url_rejected(client, org_a):
    ha, _ = org_a
    r = client.post("/api/extract/paste", headers=ha, json={
        "kind": "text", "content": "House for sale in Lahore 3 bedrooms PKR 2 Crore",
        "source_url": "javascript:alert(1)"})
    assert r.status_code == 400
    assert r.json()["extraction"]["status"] == "invalid_url"


def test_paste_html_contract(client, org_a):
    ha, _ = org_a
    html = ("<html><head><title>House</title></head><body>"
            "<h1>5 Marla House for Sale in DHA, Lahore</h1>"
            "<div>Type: House</div><div>Purpose: For Sale</div><div>Beds: 3</div>"
            "<p>Garden and parking near school in Lahore.</p>"
            "<img src='https://example.com/p/1.jpg'></body></html>")
    r = client.post("/api/extract/paste", headers=ha, json={
        "kind": "html", "content": html,
        "source_url": "https://www.zameen.com/Property/1.html"})
    assert r.status_code == 200, r.text
    meta = r.json()["extraction"]
    assert_meta(meta, "paste_html")
    assert meta["site"] == "zameen" and meta["adapter"] == "zameen"
    # photos_count = photos actually saved (download disabled in tests)
    assert meta["photos_count"] == len(r.json()["property"]["images"])


def test_capture_endpoint_html_and_text(client, org_a):
    ha, _ = org_a
    r = client.post("/api/extract/capture", headers=ha, json={
        "source_url": "https://www.olx.com.pk/item/9",
        "title": "1 Kanal Plot for Sale in DHA Karachi",
        "html": "<html><body><h1>1 Kanal Plot for Sale in DHA, Karachi</h1>"
                "<div>Price: Rs 85 Lakh</div><div>Area: 1 Kanal</div>"
                "<p>Corner plot near school in Karachi.</p></body></html>",
        "image_urls": ["https://example.com/o/1.jpg", "not a url"],
        "captured_at": "2026-12-18T10:00:00Z"})
    assert r.status_code == 200, r.text
    meta = r.json()["extraction"]
    assert_meta(meta, "bookmarklet_capture")
    assert meta["site"] == "olx"
    assert meta["photos_count"] == len(r.json()["property"]["images"])
    assert r.json()["property"]["fields"]["price_amount"]["value"] == 8500000

    r = client.post("/api/extract/capture", headers=ha, json={
        "source_url": "https://example.com/listing", "title": "House in Lahore",
        "text": "House for sale in Lahore\n3 bedrooms 2 bathrooms Price PKR 2 Crore garden",
        "image_urls": []})
    assert r.status_code == 200, r.text
    assert_meta(r.json()["extraction"], "bookmarklet_capture")

    r = client.post("/api/extract/capture", headers=ha, json={"title": "", "image_urls": []})
    assert r.status_code == 422
    assert_meta(r.json()["extraction"], "bookmarklet_capture")


def test_capture_json_file_upload(client, org_a):
    ha, _ = org_a
    capture = {"source_url": "https://example.com/listing", "title": "House in Lahore",
               "text": "House for sale in Lahore\n4 bedrooms Price PKR 3 Crore garden",
               "image_urls": [], "captured_at": "2026-12-18T10:00:00Z"}
    r = client.post("/api/extract/upload-html", headers=ha, files={
        "file": ("listing-capture.json", json.dumps(capture).encode(), "application/json")})
    assert r.status_code == 200, r.text
    assert_meta(r.json()["extraction"], "bookmarklet_capture")
    assert r.json()["property"]["fields"]["bedrooms"]["value"] == 4


def test_manual_new_fields_and_unknown_rejected(client, org_a):
    ha, _ = org_a
    r = client.post("/api/extract/manual", headers=ha, json={"fields": {
        "title": "Manual House", "category": "house", "purpose": "sale",
        "price_amount": "25000000", "price_currency": "PKR", "city": "Lahore",
        "kitchens": 2, "lounges": 1, "drawing_rooms": 1, "servant_rooms": 1,
        "construction_status": "ready", "construction_year": 2022, "finish": "A grade"},
        "features": ["Garden"], "amenities": ["Gym"], "nearby": ["Near School"]})
    assert r.status_code == 200, r.text
    prop = r.json()["property"]
    assert_meta(r.json()["extraction"], "manual")
    assert prop["fields"]["kitchens"]["value"] == 2
    assert prop["fields"]["price_amount"]["value"] == 25000000
    assert [x["value"] for x in prop["nearby"]] == ["Near School"]

    r = client.post("/api/extract/manual", headers=ha,
                    json={"fields": {"title": "X House", "bedroms": 3}})
    assert r.status_code == 400 and r.json()["code"] == "unknown_field"


def test_bookmarklet_never_stores_token(client, org_a):
    ha, _ = org_a
    body = client.get("/api/bookmarklet", headers=ha).json()
    code = body["code"]
    assert code.startswith("javascript:")
    assert "localStorage" not in code
    assert "token" not in code.lower()
    assert "Authorization" not in code
    assert "listing-capture.json" in code
    assert body["method"] == "bookmarklet_capture"


def test_policy_url_job_blocked_with_metadata(client, org_a):
    ha, _ = org_a
    r = client.post("/api/extract/url", headers=ha,
                    json={"url": "https://www.olx.com.pk/item/123"})
    assert r.status_code == 200, r.text
    job_id = r.json()["job_id"]
    job = None
    for _ in range(50):
        job = client.get(f"/api/jobs/{job_id}", headers=ha).json()
        if job["status"] in ("blocked", "failed", "done"):
            break
        time.sleep(0.2)
    assert job["status"] == "blocked", job
    meta = job["result"]["extraction"]
    assert_meta(meta, "url")
    assert meta["status"] == "access_restricted" and meta["site"] == "olx"
    assert job["extraction"] == meta
    assert "one-click" in job["fix"]
    assert meta["block_type"] == "site_terms"


def test_invalid_url_contract(client, org_a):
    ha, _ = org_a
    r = client.post("/api/extract/url", headers=ha,
                    json={"url": "https://user:pass@example.com/x"})
    assert r.status_code == 400
    assert r.json()["extraction"]["status"] == "invalid_url"


def test_mhtml_upload_embedded_photo(client, org_a):
    ha, _ = org_a
    import base64
    from PIL import Image
    buf = io.BytesIO()
    # Realistic gallery-photo size: <200px embeds are icons/junk and are
    # now filtered out of saved-page imports (2026-12-26 capture fix).
    Image.new("RGB", (800, 600), (200, 180, 160)).save(buf, "JPEG")
    img = base64.b64encode(buf.getvalue()).decode()
    mhtml = (
        "MIME-Version: 1.0\nContent-Type: multipart/related; boundary=\"B\"\n\n"
        "--B\nContent-Type: text/html; charset=utf-8\n"
        "Content-Location: https://example.com/listing\n\n"
        "<html><body><h1>Saved House for Sale in Lahore</h1>"
        "<div>Beds: 3</div><div>Price: PKR 2 Crore</div>"
        "<p>Garden house near school in Lahore for sale.</p></body></html>\n"
        f"--B\nContent-Type: image/jpeg\nContent-Transfer-Encoding: base64\n\n{img}\n--B--\n"
    ).encode()
    r = client.post("/api/extract/upload-html", headers=ha, files={
        "file": ("listing.mhtml", mhtml, "multipart/related")})
    assert r.status_code == 200, r.text
    prop = r.json()["property"]
    assert_meta(r.json()["extraction"], "upload_html")
    assert len(prop["images"]) == 1
    assert prop["extraction"]["photos_count"] == 1


def test_brochure_renders_new_fields_nearby_extra_specs_currency():
    from types import SimpleNamespace
    from app import brochure as B
    prop = SimpleNamespace(
        fields={"title": {"value": "Villa in Dubai"}, "price_amount": {"value": 500000},
                "price_currency": {"value": "USD"}, "bedrooms": {"value": 4},
                "lounges": {"value": 2}, "drawing_rooms": {"value": 1},
                "servant_rooms": {"value": 1}, "city": {"value": "Dubai"},
                "description_clean": {"value": "A bright villa."}},
        features=[{"value": "Garden"}], amenities=[{"value": "Gym"}],
        nearby=[{"value": "Near School"}],
        extra_specs=[{"label": "Facing", "value": "Park"}],
        source_url="https://example.com/l/1")
    brochure = SimpleNamespace(template_id="minimal-editorial", layout="a4",
                               language="en", settings={})
    profile = dict(name="Example Estates", tagline="", phones=[], whatsapp="",
                   email="", address="", website="", social={}, colors={},
                   font="", footer="")
    html = B.build_html(brochure, prop, profile, [])
    assert "$500,000" in html and "PKR" not in html
    assert "Lounges" in html and "Drawing Rooms" in html and "Servant Rooms" in html
    assert "Nearby" in html and "Near School" in html
    assert "Facing" in html and "Park" in html


def test_spa_deep_links_fall_back_to_index_but_api_404s(tmp_path):
    """Backend serving the built frontend: /login and /create (client-side
    routes) must serve index.html on refresh/deep link; /api/* keeps 404."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.main import SpaStaticFiles
    (tmp_path / "index.html").write_text("<html>app-shell</html>")
    spa = FastAPI()
    spa.mount("/", SpaStaticFiles(directory=str(tmp_path), html=True), name="frontend")
    with TestClient(spa, raise_server_exceptions=False) as c:
        assert "app-shell" in c.get("/").text
        assert "app-shell" in c.get("/login").text
        assert "app-shell" in c.get("/create").text
        assert c.get("/api/nope").status_code == 404
