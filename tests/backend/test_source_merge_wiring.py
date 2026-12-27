"""Wiring: Add more details to an existing property from every route.

Combined-input story (Waleed's listing): manual start with a verified
price, then screenshots (OCR text), pasted HTML, pasted text and a
capture with photo bytes all merge into ONE property. Nothing verified
is erased, disagreements become pickable conflicts, missing is shown,
photos dedupe.
"""
import base64
import io

from PIL import Image

ZAMEEN = ("https://www.zameen.com/Property/"
          "lahore_education_town_5_marla_house_for_sale_in_the_heart_of_"
          "lahore-55038956-4382-1.html")

OCR_TEXT = """5 Marla House For Sale In The Heart Of Lahore
PKR 2.75 Crore
6 Beds 5 Baths 5 Marla
Education Town, Lahore
Property ID: 55038956
Parking Spaces: 1
Samee Ullah"""

HTML = """<html><head><title>5 Marla House For Sale In The Heart Of Lahore</title>
<script type="application/ld+json">{"@type":"RealEstateListing",
"name":"5 Marla House For Sale In The Heart Of Lahore",
"offers":{"@type":"Offer","price":"27500000","priceCurrency":"PKR"}}</script>
</head><body><h1>5 Marla House For Sale In The Heart Of Lahore</h1>
<p>PKR 2.75 Crore</p><p>6 Beds</p><p>5 Baths</p><p>5 Marla</p>
<p>Education Town, Lahore</p><p>Property ID: 55038956</p>
<p>Electricity, water and Sui gas available. Gated community with
parking, drawing room, community lawn, barbeque area and mosque.</p>
</body></html>"""


def _photo(color=(120, 60, 30), size=(640, 480)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG")
    return buf.getvalue()


def _val(prop, name):
    f = (prop.get("fields") or {}).get(name) or {}
    return f.get("value") if isinstance(f, dict) else f


def _manual(client, h, fields, **kw):
    return client.post("/api/extract/manual", headers=h,
                       json={"fields": fields, **kw})


def test_combined_inputs_merge_into_one_property(client, org_a):
    h, _ = org_a
    # 1. Manual start: verified price + title only.
    r = _manual(client, h, {"title": "5 Marla House Education Town",
                            "price_amount": 27500000,
                            "price_currency": "PKR"})
    assert r.status_code == 200, r.text
    prop = r.json()["property"]
    pid = prop["id"]
    assert prop["extraction"]["missing"], "missing must be shown"

    # 2. Screenshots (device OCR text) add beds/baths/area/city.
    r = client.post("/api/extract/screenshots", headers=h, json={
        "ocr_texts": [OCR_TEXT], "source_url": ZAMEEN,
        "merge_into_property_id": pid})
    assert r.status_code == 200, r.text
    body = r.json()
    prop = body["property"]
    assert prop["id"] == pid, "must merge, not create a second property"
    assert _val(prop, "price_amount") == 27500000
    assert _val(prop, "bedrooms") == 6
    assert _val(prop, "bathrooms") == 5
    assert _val(prop, "area_value") == 5
    assert str(_val(prop, "city")).lower() == "lahore"
    report = body.get("merge_report") or prop.get("merge_report") or {}
    assert "bedrooms" in report.get("added_fields", []), report
    assert report.get("missing") is not None, report

    # 3. Pasted HTML agrees: no conflict, description/features fill in.
    r = client.post("/api/extract/paste", headers=h, json={
        "content": HTML, "kind": "html", "source_url": ZAMEEN,
        "merge_into_property_id": pid})
    assert r.status_code == 200, r.text
    prop = r.json()["property"]
    assert prop["id"] == pid
    assert _val(prop, "price_amount") == 27500000
    assert not [c for c in prop["conflicts"] if c.get("blocking")], \
        prop["conflicts"]

    # 4. Pasted text with a WRONG price: verified price kept, conflict
    #    flagged for the user to pick, brochure gate blocks.
    r = client.post("/api/extract/paste", headers=h, json={
        "content": "5 Marla House Education Town Lahore\n"
                   "PKR 4.7 Crore\n6 Beds 5 Baths 5 Marla",
        "kind": "text", "merge_into_property_id": pid})
    assert r.status_code == 200, r.text
    prop = r.json()["property"]
    assert _val(prop, "price_amount") == 27500000, "never erase verified"
    price_conf = [c for c in prop["conflicts"]
                  if c.get("field") == "price_amount"]
    assert price_conf and price_conf[0].get("blocking"), prop["conflicts"]
    alts = (prop["fields"]["price_amount"] or {}).get("conflicts") or []
    assert any(str(a.get("value")) == "47000000" for a in alts), alts

    # 5. User picks the correct price: conflict clears, method kept.
    r = client.patch(f"/api/properties/{pid}", headers=h, json={
        "fields": {"price_amount": {"value": 27500000,
                                    "verified_by_user": True,
                                    "method": "manual"}}})
    assert r.status_code == 200, r.text
    prop = r.json()
    assert not [c for c in prop["conflicts"]
                if c.get("field") == "price_amount"]
    assert prop["fields"]["price_amount"].get("method") == "manual"
    assert not prop["fields"]["price_amount"].get("conflicts")

    # 6. Capture with photo bytes twice: photos added once (dedupe).
    photo = _photo()
    capture = {"source_url": ZAMEEN, "title": "5 Marla House",
               "text": OCR_TEXT,
               "image_urls": ["https://images.zameen.com/photo1.jpg"],
               "image_data": ["data:image/jpeg;base64,"
                              + base64.b64encode(photo).decode()],
               "merge_into_property_id": pid}
    r = client.post("/api/extract/capture", headers=h, json=capture)
    assert r.status_code == 200, r.text
    prop = r.json()["property"]
    assert prop["id"] == pid
    assert len(prop["images"]) == 1, prop["images"]
    r = client.post("/api/extract/capture", headers=h, json=capture)
    assert r.status_code == 200, r.text
    prop = r.json()["property"]
    assert len(prop["images"]) == 1, "same photo must not duplicate"

    # 7. Manual add-more without a title fills a missing field.
    r = _manual(client, h, {"parking": 1},
                merge_into_property_id=pid)
    assert r.status_code == 200, r.text
    prop = r.json()["property"]
    assert prop["id"] == pid and _val(prop, "parking") == 1

    # Still exactly one property in the org.
    r = client.get("/api/properties", headers=h)
    assert len(r.json()) == 1


def test_merge_target_must_belong_to_org(client, org_a, org_b):
    ha, _ = org_a
    hb, _ = org_b
    r = _manual(client, ha, {"title": "House One"})
    pid = r.json()["property"]["id"]
    r = client.post("/api/extract/paste", headers=hb, json={
        "content": "House\nPKR 1 Crore 3 Beds", "kind": "text",
        "merge_into_property_id": pid})
    assert r.status_code == 404, r.text
    r = client.post("/api/extract/paste", headers=ha, json={
        "content": "House\nPKR 1 Crore 3 Beds", "kind": "text",
        "merge_into_property_id": "no-such-id"})
    assert r.status_code == 404, r.text


def test_failed_source_keeps_existing_property(client, org_a):
    h, _ = org_a
    r = _manual(client, h, {"title": "Keep Me House",
                            "price_amount": 10000000})
    pid = r.json()["property"]["id"]
    r = client.post("/api/extract/paste", headers=h, json={
        "content": "   ", "kind": "text",
        "merge_into_property_id": pid})
    assert r.status_code in (400, 422), r.text
    prop = client.get(f"/api/properties/{pid}", headers=h).json()
    assert _val(prop, "price_amount") == 10000000
    assert _val(prop, "title") == "Keep Me House"


def test_upload_html_merges(client, org_a):
    h, _ = org_a
    r = _manual(client, h, {"title": "Upload Merge House"})
    pid = r.json()["property"]["id"]
    r = client.post("/api/extract/upload-html", headers=h,
                    files={"file": ("page.html", HTML.encode(),
                                    "text/html")},
                    data={"source_url": ZAMEEN,
                          "merge_into_property_id": pid})
    assert r.status_code == 200, r.text
    prop = r.json()["property"]
    assert prop["id"] == pid
    assert _val(prop, "price_amount") == 27500000


def test_url_job_carries_merge_target(client, org_a, monkeypatch):
    """Permitted URL route: job payload keeps the merge target and the
    runner merges instead of creating (extraction stubbed, no network)."""
    from app import main as main_mod
    h, _ = org_a
    r = _manual(client, h, {"title": "URL Merge House",
                            "bedrooms": 6})
    pid = r.json()["property"]["id"]
    # VM DNS is synthetic (public names resolve private); the SSRF
    # guard itself is covered elsewhere — stub only resolution here.
    monkeypatch.setattr(main_mod.extraction, "validate_url",
                        lambda u: u)
    r = client.post("/api/extract/url", headers=h, json={
        "url": "https://example.com/listing/1",
        "merge_into_property_id": pid})
    assert r.status_code == 200, r.text
    job_id = r.json()["job_id"]

    def fake_extract(url, progress=lambda pct, msg: None):
        progress(50, "Reading…")
        return {"fields": {
                    "title": {"value": "URL Merge House", "source": "dom",
                              "confidence": 0.9},
                    "bathrooms": {"value": 5, "source": "dom",
                                  "confidence": 0.9}},
                "features": [], "amenities": [], "nearby": [],
                "extra_specs": [], "warnings": [], "conflicts": [],
                "images": [], "previous_branding": {}}
    monkeypatch.setattr(main_mod.extraction, "extract_from_url",
                        fake_extract)
    from app.db import SessionLocal
    from app import models
    db = SessionLocal()
    try:
        job = db.get(models.Job, job_id)
        assert (job.payload or {}).get("merge_into_property_id") == pid
        main_mod._run_job(db, job)
        db.refresh(job)
        assert job.status == "done", job.error
        assert job.property_id == pid
        assert (job.result or {}).get("merge_report") is not None
    finally:
        db.close()
    prop = client.get(f"/api/properties/{pid}", headers=h).json()
    assert _val(prop, "bedrooms") == 6
    assert _val(prop, "bathrooms") == 5
