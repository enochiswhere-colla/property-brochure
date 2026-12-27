"""Track A fix-list (2026-12-27): per-floor bed/bath parts, blocking
conflicts, capture photo warnings, link policy.

1. Details table / structured data say 5 beds / 6 baths; the per-floor
   breakdown (Ground 2/2 + First 3/4) is parts of that total, never the
   total itself and never a conflict. All HTML entry paths that share
   extraction (paste HTML, saved-page upload, browser capture) must
   save 5/6.
2. A real blocking conflict (two strong same-property sources disagree)
   stops brochure creation and PDF render/download server-side until
   the user picks a value in Check details.
3. Embedded capture photos that were saved must not produce a
   "could not download / could not collect" warning; only really
   missing photos warn.
4. Zameen/Graana/OLX/PropertyOnline direct links stay refused;
   one-click capture lands on Check details (property in review);
   a permitted link really fetches (live test, opt-in by env).
"""
import base64
import io
import os
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PIL import Image, ImageDraw

from app import extraction

ZAMEEN_URL = ("https://www.zameen.com/Property/"
              "lahore_house_for_sale-55038956-4382-1.html")

# Structured data + details table both state the totals (5 beds / 6
# baths). The per-floor breakdown is written as the quoted lines AND
# as chip lists (the shape listing pages use), before the details
# table. 2+3=5 beds, 2+4=6 baths: parts, not totals, not conflicts.
PER_FLOOR_HTML = """<html><head><title>House for Sale in Lahore</title>
<script type="application/ld+json">{"@type":"House",
"numberOfBedrooms":5,"numberOfBathrooms":6,
"offers":{"price":20000000,"priceCurrency":"PKR"}}</script></head><body>
<h1>House for Sale in Lahore</h1>
<section><h3>Ground Floor</h3>
<ul><li>2 Bedrooms</li><li>2 Bathrooms</li></ul>
<h3>First Floor</h3>
<ul><li>3 Bedrooms</li><li>4 Bathrooms</li></ul></section>
<p>Ground Floor: 2 Bedrooms, 2 Bathrooms</p>
<p>First Floor: 3 Bedrooms, 4 Bathrooms</p>
<h2>Details</h2>
<table>
<tr><td>Bedrooms</td><td>5</td></tr>
<tr><td>Bathrooms</td><td>6</td></tr>
<tr><td>Price</td><td>PKR 2 Crore</td></tr>
<tr><td>Area</td><td>5 Marla</td></tr>
<tr><td>Location</td><td>DHA Phase 6, Lahore</td></tr>
</table>
</body></html>"""


def _vals(prop):
    return {k: v["value"] for k, v in prop["fields"].items()}


def _assert_5_6_no_conflict(prop, path):
    f = _vals(prop)
    assert f.get("bedrooms") == 5, (path, f, prop["conflicts"])
    assert f.get("bathrooms") == 6, (path, f, prop["conflicts"])
    bad = [c for c in prop["conflicts"]
           if c["field"] in ("bedrooms", "bathrooms")]
    assert bad == [], (path, prop["conflicts"])


def test_per_floor_parts_paste_html(client, org_a):
    headers, _ = org_a
    r = client.post("/api/extract/paste", headers=headers, json={
        "kind": "html", "content": PER_FLOOR_HTML,
        "source_url": ZAMEEN_URL})
    assert r.status_code == 200, r.text
    _assert_5_6_no_conflict(r.json()["property"], "paste_html")


def test_per_floor_parts_saved_page_upload(client, org_a):
    headers, _ = org_a
    r = client.post(
        "/api/extract/upload-html", headers=headers,
        files={"file": ("listing.html", PER_FLOOR_HTML.encode(),
                        "text/html")},
        data={"source_url": ZAMEEN_URL})
    assert r.status_code == 200, r.text
    _assert_5_6_no_conflict(r.json()["property"], "upload_html")


def test_per_floor_parts_browser_capture_opens_check_details(client, org_a):
    headers, _ = org_a
    r = client.post("/api/extract/capture", headers=headers, json={
        "source_url": ZAMEEN_URL,
        "title": "House for Sale in Lahore",
        "html": PER_FLOOR_HTML,
        "image_urls": [], "image_data": [], "photo_failures": []})
    assert r.status_code == 200, r.text
    prop = r.json()["property"]
    _assert_5_6_no_conflict(prop, "capture")
    # Backend part of "capture opens Check details": a saved property
    # in review status, with capture provenance, for the UI to open.
    assert prop["id"] and prop["status"] == "review", prop
    assert prop["extraction"]["method"] == "bookmarklet_capture", prop


# --- 2. Real blocking conflict stops brochure / PDF ------------------

CONFLICT_HTML = """<html><body>
<div class="listing-header">
<h1>5 Marla House for Sale in Education Town, Lahore</h1>
<div class="price">PKR 2.75 Crore</div>
<ul class="spec-chips"><li>6 Beds</li><li>5 Baths</li><li>5 Marla</li></ul>
</div>
<h2>Details</h2>
<table>
<tr><td>Price</td><td>PKR 2.75 Crore</td></tr>
<tr><td>Beds</td><td>5</td></tr>
<tr><td>Baths</td><td>5</td></tr>
<tr><td>Area</td><td>5 Marla</td></tr>
<tr><td>Location</td><td>Education Town, Lahore</td></tr>
</table>
</body></html>"""


def test_blocking_conflict_stops_brochure_and_pdf_until_user_picks(
        client, org_a):
    headers, _ = org_a
    r = client.post("/api/extract/paste", headers=headers, json={
        "kind": "html", "content": CONFLICT_HTML,
        "source_url": ZAMEEN_URL})
    assert r.status_code == 200, r.text
    prop = r.json()["property"]
    blocking = [c for c in prop["conflicts"] if c.get("blocking")]
    assert any(c["field"] == "bedrooms" for c in blocking), prop["conflicts"]

    # Brochure creation is refused server-side, with a clear reason.
    r = client.post("/api/brochures", headers=headers,
                    json={"property_id": prop["id"]})
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "unresolved_conflicts", r.text
    assert "bedrooms" in r.json()["detail"], r.text

    # User picks the correct value in Check details: conflict clears.
    r = client.patch(f"/api/properties/{prop['id']}", headers=headers,
                     json={"fields": {"bedrooms": 6}})
    assert r.status_code == 200, r.text
    assert r.json()["conflicts"] == [], r.json()["conflicts"]
    assert _vals(r.json())["bedrooms"] == 6

    r = client.post("/api/brochures", headers=headers,
                    json={"property_id": prop["id"]})
    assert r.status_code == 200, r.text
    brochure_id = r.json()["id"]

    # A blocking conflict that appears after the brochure exists
    # (e.g. re-extraction) still stops PDF render + download.
    from app import models
    from app.db import SessionLocal
    with SessionLocal() as db:
        row = db.get(models.Property, prop["id"])
        row.conflicts = [{
            "field": "bedrooms", "values": ["5", "6"], "blocking": True,
            "message": "Conflicting bedrooms values found: 5, 6."}]
        db.commit()
    r = client.post(f"/api/brochures/{brochure_id}/render",
                    headers=headers, json={"format": "pdf"})
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "unresolved_conflicts", r.text
    r = client.get(f"/api/brochures/{brochure_id}/download?format=pdf",
                   headers=headers)
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "unresolved_conflicts", r.text
    # Every other brochure-producing route is gated the same way.
    for method, path in (
            ("post", f"/api/brochures/{brochure_id}/duplicate"),
            ("post", f"/api/brochures/{brochure_id}/finalize"),
            ("post", f"/api/brochures/{brochure_id}/preview")):
        r = getattr(client, method)(path, headers=headers)
        assert r.status_code == 409, (path, r.text)
        assert r.json()["code"] == "unresolved_conflicts", (path, r.text)

    # Pick again -> PDF render is allowed and produces a real PDF.
    r = client.patch(f"/api/properties/{prop['id']}", headers=headers,
                     json={"fields": {"bedrooms": 6}})
    assert r.status_code == 200 and r.json()["conflicts"] == [], r.text
    r = client.post(f"/api/brochures/{brochure_id}/render",
                    headers=headers, json={"format": "pdf"})
    assert r.status_code == 200, r.text
    job_id = r.json()["job_id"]
    job = {}
    for _ in range(120):
        job = client.get(f"/api/jobs/{job_id}", headers=headers).json()
        if job["status"] in ("done", "failed", "blocked"):
            break
        time.sleep(0.5)
    assert job["status"] == "done", job
    r = client.get(f"/api/brochures/{brochure_id}/download?format=pdf",
                   headers=headers)
    assert r.status_code == 200 and r.content[:4] == b"%PDF", r.text[:200]


# --- 3. Photo warning only for really missing photos -----------------

def _photo(seed):
    rng = random.Random(seed)
    img = Image.new("RGB", (1200, 900), (235, 235, 235))
    draw = ImageDraw.Draw(img)
    for _ in range(40):
        x, y = rng.randrange(0, 1000), rng.randrange(0, 700)
        draw.rectangle([x, y, x + rng.randrange(60, 300),
                        y + rng.randrange(60, 300)],
                       fill=(rng.randrange(256), rng.randrange(256),
                             rng.randrange(256)))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def _data_url(blob):
    return "data:image/jpeg;base64," + base64.b64encode(blob).decode()


def test_embedded_six_saved_no_download_warning(client, org_a, monkeypatch):
    """All 6 capture photos arrived as bytes and are saved; the same
    6 links must not be re-downloaded and reported as failures."""
    monkeypatch.setenv("BROCHURE_DOWNLOAD_IMAGES", "1")
    monkeypatch.setattr(extraction, "validate_url", lambda u: u)
    monkeypatch.setattr(extraction, "robots_allowed", lambda u: True)
    monkeypatch.setattr(extraction, "_rate_limit", lambda host: None)
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # every re-download attempt fails
            hits.append(self.path)
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        urls = [f"{base}/photo-{i}-1200x900.jpg" for i in range(6)]
        html = ("<html><body><h1>House for Sale in Lahore</h1>"
                "<p>Price: PKR 2 Crore. Bedrooms: 5. Bathrooms: 6.</p>"
                + "".join(f'<img src="{u}">' for u in urls)
                + "</body></html>")
        headers, _ = org_a
        r = client.post("/api/extract/capture", headers=headers, json={
            "source_url": "https://example.com/listing/12345",
            "title": "House for Sale in Lahore",
            "html": html,
            "image_urls": urls,
            "image_data": [_data_url(_photo(i)) for i in range(6)],
            # A stale failure report for photos whose bytes did arrive
            # must not warn either: they are saved, not missing.
            "photo_failures": [{"url": u, "reason": "canvas_blocked"}
                               for u in urls],
        })
        assert r.status_code == 200, r.text
        prop = r.json()["property"]
        assert len(prop["images"]) == 6, prop["images"]
        warnings = " ".join(prop["warnings"])
        assert "could not be downloaded" not in warnings, warnings
        assert "could not collect" not in warnings, warnings
        assert hits == [], hits  # saved photos are never re-downloaded
    finally:
        server.shutdown()
        thread.join(timeout=5)


def test_mhtml_embedded_saved_no_download_warning(client, org_a, monkeypatch):
    """Saved-page (.mhtml) embeds: photos already saved from the file
    must not warn when their original links cannot be re-downloaded."""
    monkeypatch.setenv("BROCHURE_DOWNLOAD_IMAGES", "1")
    monkeypatch.setattr(extraction, "validate_url", lambda u: u)
    monkeypatch.setattr(extraction, "robots_allowed", lambda u: True)
    monkeypatch.setattr(extraction, "_rate_limit", lambda host: None)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        urls = [f"{base}/photo-{i}-1200x900.jpg" for i in range(2)]
        html = ("<html><body><h1>House for Sale in Lahore</h1>"
                "<p>Price: PKR 2 Crore. Bedrooms: 5. Bathrooms: 6.</p>"
                + "".join(f'<img src="{u}">' for u in urls)
                + "</body></html>")
        parts = ["MIME-Version: 1.0",
                 'Content-Type: multipart/related; boundary="B"', "",
                 "--B", "Content-Type: text/html; charset=utf-8",
                 "Content-Location: https://example.com/listing", "",
                 html]
        for i in range(2):
            parts += ["--B", "Content-Type: image/jpeg",
                      "Content-Transfer-Encoding: base64", "",
                      base64.b64encode(_photo(50 + i)).decode()]
        parts.append("--B--")
        headers, _ = org_a
        r = client.post(
            "/api/extract/upload-html", headers=headers,
            files={"file": ("listing.mhtml", "\n".join(parts).encode(),
                            "multipart/related")})
        assert r.status_code == 200, r.text
        prop = r.json()["property"]
        assert len(prop["images"]) == 2, prop["images"]
        assert "could not be downloaded" not in \
            " ".join(prop["warnings"]), prop["warnings"]
    finally:
        server.shutdown()
        thread.join(timeout=5)


def test_really_missing_photo_still_warns(client, org_a):
    headers, _ = org_a
    saved_url = "https://example.com/photos/saved-1200x900.jpg"
    missing_url = "https://example.com/photos/missing-1200x900.jpg"
    r = client.post("/api/extract/capture", headers=headers, json={
        "source_url": "https://example.com/listing/12345",
        "title": "House for Sale in Lahore",
        "html": ("<html><body><h1>House for Sale in Lahore</h1>"
                 "<p>Price: PKR 2 Crore. Bedrooms: 5.</p></body></html>"),
        "image_urls": [saved_url, missing_url],
        "image_data": [_data_url(_photo(99)), ""],
        "photo_failures": [{"url": missing_url, "reason": "canvas_blocked"}],
    })
    assert r.status_code == 200, r.text
    prop = r.json()["property"]
    assert len(prop["images"]) == 1, prop["images"]
    assert "could not collect 1 photo(s)" in " ".join(prop["warnings"]), \
        prop["warnings"]


# --- 4. Link policy + permitted fetch --------------------------------

@pytest.mark.parametrize("url", [
    "https://www.zameen.com/Property/house-123456.html",
    "https://www.graana.com/property/123456",
    "https://www.olx.com.pk/item/house-iid-123456",
    "https://www.olx.com/item/house-iid-123456",
    "https://propertyonline.pk/property/123456",
])
def test_blocked_sites_direct_link_refused(url):
    assert extraction.policy_blocked(url)
    with pytest.raises(extraction.BlockedError) as exc:
        extraction.extract_from_url(url)
    assert exc.value.block_type == "site_terms", exc.value


@pytest.mark.skipif(os.environ.get("BROCHURE_LIVE_FETCH_TEST") != "1",
                    reason="live network test; set "
                           "BROCHURE_LIVE_FETCH_TEST=1 to run")
def test_permitted_site_real_link_fetch():
    """Real permitted URL through the existing fetch path (robots +
    fetch_url + parse). example.com is not a listing, so the honest
    expectation is: the page is fetched and read, no block, and only
    what is actually there is reported."""
    assert not extraction.policy_blocked("https://example.com/")
    try:
        html, final = extraction.fetch_url("https://example.com/")
    except extraction.SSRFError as e:
        # Honest environment result, never a bypass: this VM's DNS
        # gateway resolves public hosts to synthetic 198.18.0.0/15
        # addresses, which the SSRF guard rightly refuses. On a
        # normal connection example.com resolves to a public IP.
        import socket
        print("live fetch SSRFError:", e)
        print("example.com resolves here to:",
              [i[4][0] for i in socket.getaddrinfo(
                  "example.com", 443, proto=socket.IPPROTO_TCP)])
        pytest.skip(f"fetch path refused by SSRF guard in this "
                    f"environment: {e}")
    assert final.startswith("https://example.com"), final
    assert "Example Domain" in html
    result = extraction.extract_from_url("https://example.com/")
    print("live fetch fields:", {k: v["value"] for k, v in
                                  result["fields"].items()})
    print("live fetch warnings:", result["warnings"])
    print("live fetch extraction:", result["extraction"])
    assert result["extraction"]["site"] == "example.com"
    assert result["extraction"]["method"] == "url"
