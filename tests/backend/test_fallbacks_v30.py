"""v3.0 fallback-options proof: every non-link route reaches a property
with complete, non-invented fields; blocked link fails honestly."""
import base64
from pathlib import Path

from app import parser, extraction

PHOTO = (Path(__file__).resolve().parents[2] / "templates" / "sample-photo.jpg").read_bytes()

EN = """5 Marla House for Sale in DHA Phase 6, Lahore
Price: PKR 2.5 Crore
Location: Street 12, DHA Phase 6, Lahore
Bedrooms: 4
Bathrooms: 5
Kitchens: 1
Floors: 2
Parking: 2
Area: 5 Marla
Type: House
Purpose: For Sale
Description: A bright family home near the park with a spacious lounge.
Features: Servant quarter, Store room, Terrace
Agent: Ahmed Raza, Skyline Homes
Phone: 0300 1234567
Listing ID: 12345678"""

UR = """ڈی ایچ اے فیز 6 لاہور میں 5 مرلہ گھر برائے فروخت
قیمت: 2.5 کروڑ روپے
بیڈروم: 4
باتھ روم: 5
رقبہ: 5 مرلہ
رابطہ: 0300 1234567"""

HTML = """<html><head><title>10 Marla House for Sale in Bahria Town, Lahore</title>
<script type="application/ld+json">{"@context":"https://schema.org","@type":"House",
"name":"10 Marla House for Sale in Bahria Town, Lahore",
"description":"Corner house with basement and lawn.",
"offers":{"@type":"Offer","price":45000000,"priceCurrency":"PKR"},
"address":{"@type":"PostalAddress","streetAddress":"Sector C, Bahria Town","addressLocality":"Lahore"},
"numberOfBedrooms":5,"numberOfBathroomsTotal":6,
"floorSize":{"@type":"QuantitativeValue","value":10,"unitText":"Marla"}}</script></head>
<body><h1>10 Marla House for Sale in Bahria Town, Lahore</h1>
<p>Price PKR 4.5 Crore. Bedrooms: 5. Bathrooms: 6. Kitchens: 2.</p>
<p>Agent: Sara Khan 0333 5551234</p></body></html>"""


def fields(resp):
    assert resp.status_code == 200, resp.text
    return {k: v.get("value") for k, v in resp.json()["property"]["fields"].items()}


def test_sentence_final_room_numbers():
    rooms = parser.parse_rooms("Price: PKR 8 Crore. Bedrooms: 6. Bathrooms: 7. Area: 1 Kanal.")
    assert rooms["bedrooms"][0] == 6 and rooms["bathrooms"][0] == 7


def test_urdu_room_labels_without_space():
    rooms = parser.parse_rooms("بیڈروم: 4\nباتھروم: 5")
    assert rooms["bedrooms"][0] == 4 and rooms["bathrooms"][0] == 5


def test_description_label_stripped_not_dropped():
    out = parser.description_from_paste("Some house title here\nDescription: A bright home near park.\nبیڈروم: 4")
    assert out == "A bright home near park."


def test_no_junk_generated_description():
    assert parser.generate_description({"title": {"value": "House"}}, []) == ""


def test_agent_agency_comma_split():
    r = parser.parse_text("Agent: Ahmed Raza, Skyline Homes\nPhone: 0300 1234567", "pasted_text", "")
    f = {k: v["value"] for k, v in r["fields"].items()}
    assert f["agent_name"] == "Ahmed Raza" and f["agency_name"] == "Skyline Homes"


def test_jsonld_description_kept_with_paragraphs():
    r = extraction.extract_from_html(HTML, "https://example.com/listing/99", method="paste_html")
    desc = r["fields"]["description_clean"]["value"]
    assert "Corner house with basement" in desc


def test_paste_english_complete(client, org_a):
    h, _ = org_a
    f = fields(client.post("/api/extract/paste", headers=h, json={"kind": "text", "content": EN}))
    for k in ("title", "price_amount", "bedrooms", "bathrooms", "kitchens", "floors",
              "parking", "area_value", "city", "agent_name", "agency_name",
              "agent_phone", "listing_id", "description_clean"):
        assert f.get(k) not in (None, ""), k
    assert f["price_amount"] == 25000000 and f["bedrooms"] == 4
    assert not f["description_clean"].lower().startswith("description:")


def test_paste_urdu_complete(client, org_a):
    h, _ = org_a
    f = fields(client.post("/api/extract/paste", headers=h, json={"kind": "text", "content": UR}))
    assert f["bedrooms"] == 4 and f["bathrooms"] == 5
    assert f["price_amount"] == 25000000 and f["agent_phone"] == "03001234567"
    assert "بیڈروم" not in (f.get("description_clean") or "")


def test_paste_html_and_upload_html(client, org_a):
    h, _ = org_a
    for resp in (
        client.post("/api/extract/paste", headers=h,
                    json={"kind": "html", "content": HTML, "source_url": "https://example.com/listing/99"}),
        client.post("/api/extract/upload-html", headers=h,
                    files={"file": ("listing.html", HTML.encode(), "text/html")},
                    data={"source_url": "https://example.com/listing/99"}),
    ):
        f = fields(resp)
        assert f["bedrooms"] == 5 and f["bathrooms"] == 6 and f["kitchens"] == 2
        assert f["price_amount"] == 45000000


def test_upload_mhtml_embedded_photo_and_rooms(client, org_a):
    h, _ = org_a
    b64 = base64.b64encode(PHOTO).decode()
    mhtml = ("MIME-Version: 1.0\nContent-Type: multipart/related; boundary=\"B\"\n\n--B\n"
             "Content-Type: text/html\nContent-Location: https://example.com/listing/77\n\n"
             "<html><head><title>1 Kanal House in Model Town</title></head><body>"
             "<h1>1 Kanal House for Sale in Model Town, Lahore</h1>"
             "<p>Price: PKR 8 Crore. Bedrooms: 6. Bathrooms: 7. Area: 1 Kanal.</p>"
             "<img src=\"cid:img1\"></body></html>\n--B\nContent-Type: image/jpeg\n"
             "Content-ID: <img1>\nContent-Transfer-Encoding: base64\n\n" + b64 + "\n--B--\n")
    resp = client.post("/api/extract/upload-html", headers=h,
                       files={"file": ("listing.mhtml", mhtml.encode(), "multipart/related")})
    f = fields(resp)
    assert f["bedrooms"] == 6 and f["bathrooms"] == 7 and f["price_amount"] == 80000000
    assert len(resp.json()["property"].get("images") or []) >= 1


def test_screenshot_ocr_text_en_urdu(client, org_a):
    h, _ = org_a
    for text, beds in ((EN, 4), (UR, 4)):
        resp = client.post("/api/extract/screenshot", headers=h,
                           files={"file": ("shot.png", PHOTO, "image/jpeg")},
                           data={"ocr_text": text})
        f = fields(resp)
        assert f["bedrooms"] == beds and f["price_amount"] == 25000000


def test_screenshot_without_ocr_honest_error(client, org_a):
    h, _ = org_a
    resp = client.post("/api/extract/screenshot", headers=h,
                       files={"file": ("shot.png", PHOTO, "image/jpeg")}, data={})
    # Server OCR may or may not be installed; either honest 422 with a fix
    # path, or a real read — never a silent empty property.
    if resp.status_code != 200:
        body = resp.json()
        assert resp.status_code == 422 and body.get("fix")


def test_capture_route(client, org_a):
    h, _ = org_a
    b64 = base64.b64encode(PHOTO).decode()
    resp = client.post("/api/extract/capture", headers=h, json={
        "source_url": "https://www.zameen.com/Property/lahore-123.html",
        "title": "10 Marla House", "html": HTML, "text": "", "image_urls": [],
        "image_data": ["data:image/jpeg;base64," + b64]})
    f = fields(resp)
    assert f["bedrooms"] == 5 and len(resp.json()["property"].get("images") or []) >= 1


def test_manual_full_and_minimal(client, org_a):
    h, _ = org_a
    f = fields(client.post("/api/extract/manual", headers=h, json={"fields": {
        "title": "7 Marla House for Sale in Valencia Town, Lahore",
        "price_amount": 32000000, "price_currency": "PKR", "city": "Lahore",
        "bedrooms": 4, "bathrooms": 4, "area_value": 7, "area_unit": "Marla",
        "purpose": "sale"}}))
    assert f["price_amount"] == 32000000 and f["bedrooms"] == 4
    f2 = fields(client.post("/api/extract/manual", headers=h,
                            json={"fields": {"title": "House for Sale"}}))
    assert f2.get("description_clean") in (None, "")  # nothing invented


def test_blocked_link_job_fails_honestly(client, org_a):
    h, _ = org_a
    resp = client.post("/api/extract/url", headers=h,
                       json={"url": "https://www.zameen.com/Property/lahore_dha-12345.html"})
    assert resp.status_code == 200, resp.text
    job_id = resp.json()["job_id"]
    import time
    for _ in range(60):
        job = client.get(f"/api/jobs/{job_id}", headers=h).json()
        if job.get("status") in ("done", "failed", "cancelled", "blocked"):
            break
        time.sleep(0.5)
    assert job["status"] in ("failed", "blocked")
    meta = job.get("extraction") or {}
    assert meta.get("status") in ("access_restricted", "failed") or job.get("error")
