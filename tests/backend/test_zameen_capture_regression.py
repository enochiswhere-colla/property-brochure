"""Regression: Waleed's PC test 2026-12-26, Zameen listing 55038956.

The visible header said PKR 2.75 Crore / 6 Beds / 5 Baths / 5 Marla,
but similar listings (4.7 Crore / 5 Beds, different area) polluted the
fields and created false conflicts; junk photos (map, 96x96 icons,
duplicates) were imported and 25 policy-blocked photo downloads
failed even though the capture already carried the photo bytes.
"""
import base64
import io
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image, ImageDraw

from app import config, extraction, parser

ZAMEEN_URL = ("https://www.zameen.com/Property/"
              "lahore_education_town_5_marla_house_for_sale-55038956-4382-1.html")

HEADER = """
<div class="listing-header">
  <h1>5 Marla House for Sale in Education Town, Lahore</h1>
  <div class="price">PKR 2.75 Crore</div>
  <ul class="spec-chips"><li>6 Beds</li><li>5 Baths</li><li>5 Marla</li></ul>
</div>
"""

DETAILS = """
<h2>Details</h2>
<table>
<tr><td>Type</td><td>House</td></tr>
<tr><td>Price</td><td>PKR 2.75 Crore</td></tr>
<tr><td>Beds</td><td>6</td></tr>
<tr><td>Baths</td><td>5</td></tr>
<tr><td>Area</td><td>1,361.25 Sq Ft</td></tr>
<tr><td>Covered Area</td><td>1,800 Sq Ft</td></tr>
<tr><td>Purpose</td><td>For Sale</td></tr>
<tr><td>Location</td><td>Education Town, Lahore</td></tr>
</table>
<h2>Description</h2>
<p>A family house in Education Town, Lahore with a spacious lounge,
terrace and car porch, close to the park and the main boulevard.</p>
"""

# JSON-LD describing a similar listing (4.7 Crore / 5 Beds / 10 Marla)
# plus embedded similarProperties — neither may pollute the header.
STRUCTURED_SIMILAR = """
<script type="application/ld+json">{"@type":"House","name":"Similar house",
"offers":{"price":47000000,"priceCurrency":"PKR"},
"numberOfBedrooms":5,"numberOfBathroomsTotal":4,
"floorSize":{"value":10,"unitText":"Marla"},
"image":["https://images.zameen.com/similar/1-1600x1200.jpg"]}</script>
<script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{
"similarProperties":[{"price":47000000,"bedrooms":5,"bathrooms":4,
"areaSize":10,"areaUnit":"Marla",
"images":["https://images.zameen.com/similar/2-1600x1200.jpg"]}]}}}</script>
"""

SIMILAR_SECTION = """
<section class="similar-properties"><h2>Similar Properties</h2>
<div class="card"><div>Price: PKR 4.7 Crore</div><div>Beds: 5</div>
<div>Baths: 4</div><div>Area: 10 Marla</div>
<img src="https://images.zameen.com/other-listing/1-1200x900.jpg"></div>
<div class="card"><div>Price: PKR 3.9 Crore</div><div>Beds: 4</div>
<img src="https://images.zameen.com/other-listing/2-1200x900.jpg"></div>
</section>
"""

GALLERY = """
<div class="gallery">
<img src="https://images.zameen.com/55038956/main-1600x1200.jpg" width="1600" height="1200">
<img src="https://images.zameen.com/55038956/main-96x96.jpg" width="96" height="96">
<img src="https://images.zameen.com/55038956/bed-icon-96x96.png" width="96" height="96">
<img class="location-map" src="https://images.zameen.com/55038956/map.jpg">
<img src="https://images.zameen.com/55038956/agent-avatar.jpg">
<img src="https://images.zameen.com/55038956/2-1200x900.jpg">
</div>
"""


def vals(result):
    return {k: v["value"] for k, v in result["fields"].items()}


def test_zameen_header_wins_over_similar_and_structured():
    html = ("<html><head><title>5 Marla House for Sale in Education Town, "
            "Lahore</title>" + STRUCTURED_SIMILAR + "</head><body>"
            + HEADER + GALLERY + DETAILS + SIMILAR_SECTION + "</body></html>")
    r = extraction.extract_from_html(html, ZAMEEN_URL,
                                     method="bookmarklet_capture")
    f = vals(r)
    # Visible header wins everywhere.
    assert f["price_amount"] == 27500000 and f["price_currency"] == "PKR"
    assert f["bedrooms"] == 6 and f["bathrooms"] == 5
    # 5 Marla (header) vs 1,361.25 sq ft (details) is the same area.
    assert f["area_value"] == 5 and f["area_unit"] == "marla"
    # Covered area stays its own field, never the plot area.
    assert f["covered_area"] == 1800 and f["covered_area_unit"] == "sqft"
    assert f["city"] == "Lahore" and f["category"] == "house"
    # No false conflicts from similar/structured/text sources.
    assert r["conflicts"] == [], r["conflicts"]
    # Only this listing's real photos, largest variant of the main one.
    assert r["images"] == [
        "https://images.zameen.com/55038956/main-1600x1200.jpg",
        "https://images.zameen.com/55038956/2-1200x900.jpg",
    ], r["images"]
    # Description is the description, not the details table / similar cards.
    assert "family house in Education Town" in f["description_clean"]
    assert "4.7" not in f["description_clean"]


def test_similar_heading_section_and_itemlist_pruned():
    html = """<html><head><title>5 Marla House for Sale in Education Town, Lahore</title>
    <script type="application/ld+json">{"@type":"ItemList","itemListElement":[
    {"@type":"House","url":"https://www.zameen.com/Property/other-99999999.html",
     "offers":{"price":47000000,"priceCurrency":"PKR"},"numberOfBedrooms":5,
     "image":["https://images.zameen.com/similar/9-1600x1200.jpg"]}]}</script>
    </head><body>""" + HEADER + GALLERY + DETAILS + """
    <h2>Similar Properties</h2>
    <div class="card"><div>Price: PKR 4.7 Crore</div><div>Beds: 5</div>
    <div>Area: 10 Marla</div>
    <img src="https://images.zameen.com/other-listing/3-1200x900.jpg"></div>
    <h2>Features</h2><ul class="features"><li>Terrace</li><li>Car Porch</li></ul>
    </body></html>"""
    r = extraction.extract_from_html(html, ZAMEEN_URL,
                                     method="bookmarklet_capture")
    f = vals(r)
    assert f["price_amount"] == 27500000 and f["bedrooms"] == 6
    assert f["area_value"] == 5 and f["area_unit"] == "marla"
    assert r["conflicts"] == [], r["conflicts"]
    assert not any("similar" in u or "other-listing" in u
                   for u in r["images"]), r["images"]
    # Content after the similar section is still read.
    assert "Terrace" in r["features"]


def test_header_vs_labelled_details_disagreement_still_conflicts():
    # Truly ambiguous: the visible header and the labelled details row
    # disagree. Header wins the field, but the conflict is surfaced.
    html = ("<html><body>" + HEADER
            + DETAILS.replace("<tr><td>Beds</td><td>6</td></tr>",
                              "<tr><td>Beds</td><td>5</td></tr>")
            + "</body></html>")
    r = extraction.extract_from_html(html, ZAMEEN_URL,
                                     method="bookmarklet_capture")
    assert vals(r)["bedrooms"] == 6
    assert any(c["field"] == "bedrooms" for c in r["conflicts"]), r["conflicts"]


def test_image_variant_dedupe_drops_junk_and_tiny():
    out = extraction._dedupe_image_variants([
        ("https://images.zameen.com/55038956/main-96x96.jpg", 0),
        ("https://images.zameen.com/55038956/main-1600x1200.jpg", 0),
        ("https://images.zameen.com/55038956/map.jpg", 0),
        ("https://images.zameen.com/55038956/bed-icon.png", 0),
        ("https://images.zameen.com/55038956/agent-avatar.jpg", 0),
        ("https://images.zameen.com/55038956/ad-banner.jpg", 0),
        ("https://images.zameen.com/55038956/2.jpg?w=96", 0),
        ("https://images.zameen.com/55038956/2-1200x900.jpg", 0),
    ])
    assert out == ["https://images.zameen.com/55038956/main-1600x1200.jpg",
                   "https://images.zameen.com/55038956/2-1200x900.jpg"]


def _photo(width, height, pattern):
    img = Image.new("RGB", (width, height), (240, 240, 240))
    draw = ImageDraw.Draw(img)
    if pattern == "left":
        draw.rectangle([0, 0, width // 2, height], fill=(20, 20, 20))
    elif pattern == "top":
        draw.rectangle([0, 0, width, height // 2], fill=(20, 20, 20))
    elif pattern == "checker":
        for x in range(0, width, 100):
            for y in range(0, height, 100):
                if (x // 100 + y // 100) % 2:
                    draw.rectangle([x, y, x + 100, y + 100], fill=(20, 20, 20))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def _data_url(blob):
    return "data:image/jpeg;base64," + base64.b64encode(blob).decode()


def test_capture_embedded_filtering_main_and_no_blocked_redownload(
        client, org_a, monkeypatch):
    # Downloads enabled: policy-blocked photo links must still not be
    # re-downloaded (or reported as failures) when the capture already
    # brought the photo bytes.
    monkeypatch.setenv("BROCHURE_DOWNLOAD_IMAGES", "1")
    headers, _ = org_a
    main = _photo(1600, 1200, "left")
    second = _photo(1200, 900, "top")
    near_dup = _photo(800, 600, "left")       # same photo, smaller copy
    icon = _photo(96, 96, "checker")          # 96x96 junk
    banner = _photo(1200, 150, "checker")     # <200px on one side
    html = ("<html><body>" + HEADER + DETAILS
            + '<img src="https://images.zameen.com/55038956/main-1600x1200.jpg">'
            + "</body></html>")
    resp = client.post("/api/extract/capture", headers=headers, json={
        "source_url": ZAMEEN_URL,
        "title": "5 Marla House for Sale in Education Town, Lahore",
        "html": html,
        "image_urls": [
            "https://images.zameen.com/55038956/main-1600x1200.jpg",
            "https://images.zameen.com/55038956/2-1200x900.jpg",
            "https://images.zameen.com/55038956/map.jpg",
            "https://images.zameen.com/55038956/bed-icon-96x96.png",
        ],
        # Icon first on purpose: main photo must be the largest real
        # photo, not whatever arrived first. Exact + near duplicates
        # of the two real photos must not import twice.
        "image_data": [_data_url(b) for b in
                       (icon, second, near_dup, main, second, banner)],
        "photo_failures": [{"reason": "timed out"},
                           {"reason": "blocked by site"}],
        "photo_report": {"failed": 2, "collected": 2},
    })
    assert resp.status_code == 200, resp.text
    prop = resp.json()["property"]
    f = {k: v["value"] for k, v in prop["fields"].items()}
    assert f["price_amount"] == 27500000 and f["bedrooms"] == 6
    assert f["bathrooms"] == 5 and f["area_value"] == 5
    assert prop["conflicts"] == [], prop["conflicts"]

    images = prop["images"]
    assert len(images) == 2, images
    main_img = next(i for i in images if i["is_main"])
    assert (main_img["width"], main_img["height"]) == (1600, 1200)
    assert main_img["sort_order"] == 0
    assert sorted((i["width"], i["height"]) for i in images) == [
        (1200, 900), (1600, 1200)]
    # Rights gate untouched: unknown rights, never auto-cleaned.
    assert all(i["rights_status"] == "unknown" for i in images)
    assert all(i["clean_status"] != "cleaned" for i in images)

    warnings = " ".join(prop["warnings"])
    assert "could not be downloaded" not in warnings
    assert "terms do not allow" not in warnings
    # Honest capture failure report, counted once (not failures+report).
    assert "could not collect 2 photo(s)" in warnings
    assert "tiny image(s) under 200px were skipped" in warnings
    assert "duplicate photo(s) were skipped" in warnings


# --- Friend prompt 2026-12-26 additional scope ---------------------------

def test_per_floor_room_totals():
    cases = [
        "Bedrooms: 5\nBathrooms: 5\nGround Floor: 2 Bedrooms, 2 Bathrooms\n"
        "First Floor: 3 Bedrooms, 3 Bathrooms",
        "Ground floor 2 beds 2 baths, first floor 3 beds 3 baths. "
        "Total Bedrooms: 5 Bathrooms: 5",
        "2 bedrooms on ground floor and 3 bedrooms on first floor, "
        "2 bathrooms ground, 3 bathrooms first",
        "Bedrooms: 2+3\nBathrooms: 2+3",
    ]
    for text in cases:
        rooms = parser.parse_rooms(text)
        assert rooms["bedrooms"][0] == 5, (text, rooms)
        assert rooms["bathrooms"][0] == 5, (text, rooms)
    # DOM labelled per-floor sum rows total too.
    html = ("<html><body>" + HEADER
            + "<table><tr><td>Beds</td><td>2+3</td></tr>"
              "<tr><td>Baths</td><td>2+3</td></tr></table></body></html>")
    f = vals(extraction.extract_from_html(html, ZAMEEN_URL))
    assert f["bedrooms"] == 6  # header chip total still wins
    html2 = ("<html><body><h1>House for Sale in Lahore</h1>"
             "<table><tr><td>Beds</td><td>2+3</td></tr>"
             "<tr><td>Baths</td><td>2+3</td></tr></table></body></html>")
    f2 = vals(extraction.extract_from_html(html2, ZAMEEN_URL))
    assert f2["bedrooms"] == 5 and f2["bathrooms"] == 5


def test_relative_images_resolved_via_canonical_and_og_url():
    for head in (
        '<link rel="canonical" href="https://example.com/listing/12345">',
        '<meta property="og:url" content="https://example.com/listing/12345">',
    ):
        html = ("<html><head>" + head + "</head><body>"
                "<h1>5 Marla House for Sale in Lahore</h1>"
                '<img src="/photos/main-1600x1200.jpg">'
                '<img src="photos/second-1200x900.jpg">'
                "</body></html>")
        r = extraction.extract_from_html(html, "")  # no source link given
        assert r["images"] == [
            "https://example.com/photos/main-1600x1200.jpg",
            "https://example.com/listing/photos/second-1200x900.jpg",
        ], r["images"]


def test_pkr_default_marked_check_only_with_pk_context():
    r = parser.parse_text(
        "5 Marla House for Sale in DHA Phase 6, Lahore\n"
        "Price: 3.5 Crore\nBedrooms: 4")
    cur = r["fields"]["price_currency"]
    assert cur["value"] == "PKR" and cur["confidence"] <= 0.6
    assert cur["verified_by_user"] is False
    assert any("PKR has been filled in as a check" in w
               for w in r["warnings"])
    # No Pakistan context: currency stays missing, never invented.
    r2 = extraction.extract_from_html(
        "<html><body><h1>House for sale somewhere nice</h1>"
        "<p>3 bedrooms, price 2 crore, garden and more text here.</p>"
        "</body></html>", "https://example.com/x")
    assert "price_currency" not in r2["fields"]
    assert any("no currency was stated" in w for w in r2["warnings"])


def test_agency_never_similar_properties_heading():
    html = ("<html><body>" + HEADER + DETAILS
            + "<div>Agency: Similar Properties</div>"
            + SIMILAR_SECTION + "</body></html>")
    r = extraction.extract_from_html(html, ZAMEEN_URL)
    assert vals(r).get("agency_name") != "Similar Properties"
    assert "Similar Properties" not in r["previous_branding"]["company_names"]
    brand = parser.detect_branding("Similar Properties\nCall 0300 1234567")
    assert "Similar Properties" not in brand["company_names"]


def test_saved_page_upload_limit_at_least_60mb(client, org_a):
    assert config.MAX_UPLOAD_BYTES >= 60 * 1024 * 1024
    headers, _ = org_a
    # An 11 MB saved-page/capture upload (over the old 10 MB cap)
    # uploads fine. Bulk rides in an ignored capture field, like the
    # embedded-photo bulk of a real saved page.
    import json as _json
    capture = {"source_url": ZAMEEN_URL,
               "html": "<html><body>" + HEADER + DETAILS + "</body></html>",
               "padding": "x" * (11 * 1024 * 1024)}
    resp = client.post(
        "/api/extract/upload-html", headers=headers,
        files={"file": ("listing-capture.json",
                        _json.dumps(capture).encode(), "application/json")},
        data={"source_url": ZAMEEN_URL})
    assert resp.status_code == 200, resp.text[:500]
    f = {k: v["value"] for k, v in resp.json()["property"]["fields"].items()}
    assert f["price_amount"] == 27500000 and f["bedrooms"] == 6


def test_photo_download_path_against_local_server(client, org_a, monkeypatch):
    """F: BROCHURE_DOWNLOAD_IMAGES=1 with a real local HTTP server —
    the download path itself is exercised, not bypassed by conftest.
    Only the SSRF/robots guards are stubbed, because the fixture
    server is on 127.0.0.1 (which those guards rightly block)."""
    monkeypatch.setenv("BROCHURE_DOWNLOAD_IMAGES", "1")
    monkeypatch.setattr(extraction, "validate_url", lambda u: u)
    monkeypatch.setattr(extraction, "robots_allowed", lambda u: True)
    monkeypatch.setattr(extraction, "_rate_limit", lambda host: None)
    photo = _photo(1600, 1200, "checker")
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            body = photo if self.path.startswith("/photo") else b""
            self.send_response(200 if body else 404)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        headers, _ = org_a
        html = ("<html><body>" + HEADER + DETAILS
                + f'<img src="{base}/photo-1600x1200.jpg">'
                + "</body></html>")
        resp = client.post("/api/extract/capture", headers=headers, json={
            "source_url": "https://example.com/listing/12345",
            "title": "5 Marla House for Sale in Education Town, Lahore",
            "html": html,
            "image_urls": [f"{base}/photo-1600x1200.jpg"],
            "image_data": [],
        })
        assert resp.status_code == 200, resp.text
        prop = resp.json()["property"]
        assert len(prop["images"]) == 1, prop["images"]
        assert (prop["images"][0]["width"],
                prop["images"][0]["height"]) == (1600, 1200)
        assert prop["images"][0]["is_main"] is True
        assert hits == ["/photo-1600x1200.jpg"], hits  # downloaded once
        assert "could not be downloaded" not in " ".join(prop["warnings"])
    finally:
        server.shutdown()
        thread.join(timeout=5)
