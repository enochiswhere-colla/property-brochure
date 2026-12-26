"""Audit v3.1 Track B regressions: H7/H8 deep-render safety, M7 price
anchoring, M6 geo validation, M23 MHTML junk embeds, M21 fetch cache /
robots per hop, description contact scrub."""
import base64
import io
import json

import httpx
import pytest
from PIL import Image

from app import extraction, parser


# ---------- H7: no deep render after a static block ----------

@pytest.mark.parametrize("block_type", ["bot_wall", "login_wall", "http_block",
                                        "site_terms", "robots"])
def test_no_deep_render_after_static_block(monkeypatch, block_type):
    def blocked_fetch(u, use_cache=True):
        raise extraction._blocked(block_type)

    render_calls = []

    def forbidden_render(u, progress=None):
        render_calls.append(u)
        return {"html": "<html></html>", "final_url": u, "network_json": [],
                "extra_images": [], "map_urls": [], "coords": [], "expanded": 0}

    monkeypatch.setattr(extraction, "validate_url", lambda u: u)
    monkeypatch.setattr(extraction, "_robots", lambda u: (True, None))
    monkeypatch.setattr(extraction, "fetch_url", blocked_fetch)
    monkeypatch.setattr(extraction, "render_deep", forbidden_render)
    with pytest.raises(extraction.BlockedError) as e:
        extraction.extract_from_url("https://example.com/listing/4")
    assert e.value.block_type == block_type
    assert render_calls == []  # deep render must not retry a blocked page


def test_deep_render_still_runs_for_incomplete_static(monkeypatch):
    """JS-shell / incomplete static success is the legitimate deep route."""
    static_html = ("<html><head><title>House</title></head><body>"
                   "<h1>5 Marla House in DHA, Lahore</h1></body></html>")
    rendered_html = ("<html><body><h1>5 Marla House in DHA, Lahore</h1>"
                     "<p>PKR 2.5 Crore</p><ul><li>Bedrooms: 4</li></ul>"
                     "</body></html>")
    monkeypatch.setattr(extraction, "validate_url", lambda u: u)
    monkeypatch.setattr(extraction, "_robots", lambda u: (True, None))
    monkeypatch.setattr(extraction, "fetch_url",
                        lambda u, use_cache=True: (static_html, u))
    monkeypatch.setattr(extraction, "render_deep", lambda u, progress=None: {
        "html": rendered_html, "final_url": u, "network_json": [],
        "extra_images": [], "map_urls": [], "coords": [], "expanded": 0})
    r = extraction.extract_from_url("https://example.com/listing/5")
    assert r["fields"]["bedrooms"]["value"] == 4


def test_expand_js_only_safe_disclosure_controls():
    """The expand script must never click generic div/span/a or submit
    controls; only details/summary, aria-expanded toggles and non-submit
    buttons outside forms."""
    js = extraction._EXPAND_JS
    assert "querySelectorAll('button, a," not in js
    assert "span, div" not in js
    assert "aria-expanded" in js
    assert "summary" in js
    assert "submit" in js  # explicitly excluded
    assert "closest('form')" in js or 'closest("form")' in js


def test_expand_js_clicks_safe_controls_only():
    from playwright.sync_api import sync_playwright
    from app.browser import launch_chromium
    html = """<html><body>
    <div id="desc">Intro <span id="more" style="display:none">FULL TEXT</span></div>
    <button id="safe" onclick="document.getElementById('more').style.display='inline'">Read more</button>
    <a id="link" href="https://example.com/elsewhere" onclick="window.__bad=(window.__bad||0)+1;return false">Read more</a>
    <div id="generic" onclick="window.__bad=(window.__bad||0)+1">Show more</div>
    <span id="generic2" onclick="window.__bad=(window.__bad||0)+1">See more</span>
    <form onsubmit="window.__bad=(window.__bad||0)+1;return false">
      <button id="inform" type="button" onclick="window.__bad=(window.__bad||0)+1">Show more</button>
      <button id="submitbtn" type="submit">Read more</button>
    </form>
    <button id="submit2" type="submit" onclick="window.__bad=(window.__bad||0)+1">Read more</button>
    <div id="aria" role="button" aria-expanded="false" tabindex="0"
         onclick="this.setAttribute('aria-expanded','true');document.getElementById('more').style.display='inline'">Show more</div>
    <details id="det"><summary>More details</summary><p>Hidden detail text</p></details>
    </body></html>"""
    with sync_playwright() as pw:
        browser = launch_chromium(pw)
        try:
            page = browser.new_page()
            page.set_content(html)
            clicked = page.evaluate(extraction._EXPAND_JS)
            assert clicked >= 2
            assert page.evaluate("window.__bad || 0") == 0
            assert "FULL TEXT" in page.evaluate("document.body.innerText")
            assert page.evaluate("document.getElementById('det').open") is True
            assert page.evaluate(
                "document.getElementById('aria').getAttribute('aria-expanded')") == "true"
        finally:
            browser.close()


# ---------- H8: deep-render network JSON gating ----------

LISTING = {"price": 25000000, "bedrooms": 4, "bathrooms": 4,
           "title": "5 Marla House", "city": "Lahore"}


def _accept(page, resp, body, headers=None, status=200):
    return extraction._accept_network_json(
        page, resp, status, headers or {"content-type": "application/json"},
        lambda: body)


def test_network_json_same_site_and_signals():
    body = json.dumps(LISTING).encode()
    assert _accept("https://www.example.com/l/1",
                   "https://api.example.com/v1/listing", body) == LISTING
    assert _accept("https://www.example.co.uk/l/1",
                   "https://api.example.co.uk/v1", body) == LISTING
    # Cross-site / lookalike hosts are rejected even with listing signals.
    assert _accept("https://www.example.com/l/1",
                   "https://tracker.other.com/v1", body) is None
    assert _accept("https://www.example.com/l/1",
                   "https://example.com.evil.com/v1", body) is None
    assert _accept("https://www.example.com/l/1",
                   "https://notexample.com/v1", body) is None


def test_network_json_requires_three_signals():
    weak = json.dumps({"price": 5, "unrelated": True}).encode()
    assert _accept("https://example.com/l/1",
                   "https://example.com/api", weak) is None
    empty = json.dumps({"a": 1}).encode()
    assert _accept("https://example.com/l/1",
                   "https://example.com/api", empty) is None
    # Wrapped payloads count signals at the listing node, not just top level.
    wrapped = json.dumps({"data": {"listing": LISTING}}).encode()
    assert _accept("https://example.com/l/1",
                   "https://example.com/api", wrapped) is not None
    listed = json.dumps([LISTING]).encode()
    assert _accept("https://example.com/l/1",
                   "https://example.com/api", listed) is not None


def test_network_json_body_cap_before_parse():
    body = json.dumps(LISTING).encode()
    called = []

    def loader():
        called.append(True)
        return body

    out = extraction._accept_network_json(
        "https://example.com/l/1", "https://example.com/api", 200,
        {"content-type": "application/json",
         "content-length": str(3 * 1024 * 1024)}, loader)
    assert out is None and not called  # oversized: body never even read
    big = b'{"price":1,"bedrooms":2,"bathrooms":3,"pad":"' + b"x" * (2 * 1024 * 1024) + b'"}'
    assert _accept("https://example.com/l/1",
                   "https://example.com/api", big) is None
    assert _accept("https://example.com/l/1", "https://example.com/api",
                   body, headers={"content-type": "text/html"}) is None
    assert _accept("https://example.com/l/1", "https://example.com/api",
                   body, status=500) is None


# ---------- M7: labelled price anchors to the first amount ----------

def test_labelled_rent_anchors_first_amount_not_maintenance():
    p = parser.parse_price("Rent: 85000, maintenance 5000 monthly")
    assert p["amount"] == 85000
    assert p["period"] is None  # "monthly" belongs to the maintenance
    p = parser.parse_price("Rent: 85,000, maintenance 5,000 monthly")
    assert p["amount"] == 85000
    p = parser.parse_price("Price: 45000000, maintenance 5000 monthly")
    assert p["amount"] == 45000000


def test_labelled_price_still_reads_period_and_per_unit():
    p = parser.parse_price("Rent: PKR 85,000 per month")
    assert p["amount"] == 85000 and p["currency"] == "PKR" and p["period"] == "month"
    p = parser.parse_price("Price: PKR 23,874 per Sq. Ft.")
    assert p["amount"] == 23874 and p["per_unit"] == "sqft"


def test_dom_price_range_warning_propagates():
    html = ("<html><body><h1>House for sale in Lahore</h1>"
            "<div>Price: PKR 1.2 - 1.5 Crore</div><div>Bedrooms: 4</div>"
            "<p>A lovely house with garden in Lahore for sale now.</p>"
            "</body></html>")
    r = extraction.extract_from_html(html, "https://example.com/l/9")
    assert r["fields"]["price_amount"]["value"] == 12000000
    assert any("range" in w.lower() and "15,000,000" in w
               for w in r["warnings"]), r["warnings"]


# ---------- M6: geo validation everywhere ----------

def _geo_html(fragment):
    return ('<html><head><title>House for sale in Lahore</title>'
            '<script type="application/ld+json">{"@type":"House",'
            '"name":"Nice house in Lahore","price":100000,"bedrooms":3,'
            '"bathrooms":2,"area":"10 marla",' + fragment + '}</script></head>'
            '<body><h1>Nice house in Lahore</h1></body></html>')


@pytest.mark.parametrize("fragment", [
    '"geo":{"latitude":0,"longitude":0}',
    '"geo":{"latitude":999,"longitude":-999}',
    '"latitude":0,"longitude":0',
    '"latitude":91,"longitude":200',
    '"location":{"latitude":0,"longitude":0}',
    '"location":{"lat":999,"lng":999}',
    '"geo":{"latitude":31.5}',  # lone coordinate is not a location
])
def test_invalid_structured_geo_not_stored(fragment):
    r = extraction.extract_from_html(_geo_html(fragment),
                                     "https://example.com/listing")
    assert "latitude" not in r["fields"]
    assert "longitude" not in r["fields"]


def test_valid_structured_geo_kept():
    r = extraction.extract_from_html(
        _geo_html('"geo":{"latitude":31.5,"longitude":74.3}'),
        "https://example.com/listing")
    assert r["fields"]["latitude"]["value"] == 31.5
    assert r["fields"]["longitude"]["value"] == 74.3


# ---------- M23: MHTML junk embeds ----------

def _img_bytes(w, h, fmt="JPEG"):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (200, 180, 160)).save(buf, fmt)
    return buf.getvalue()


def _mhtml(parts):
    out = ["MIME-Version: 1.0",
           'Content-Type: multipart/related; boundary="B"', ""]
    out += ["--B", "Content-Type: text/html; charset=utf-8",
            "Content-Location: https://example.com/listing", "",
            "<html><body><h1>Saved House for Sale in Lahore</h1>"
            "<div>Beds: 3</div></body></html>"]
    for ctype, location, payload in parts:
        out += ["--B", f"Content-Type: {ctype}",
                f"Content-Location: {location}",
                "Content-Transfer-Encoding: base64", "",
                base64.b64encode(payload).decode()]
    out.append("--B--")
    return ("\n".join(out) + "\n").encode()


def test_mhtml_junk_embeds_filtered():
    photo = _img_bytes(800, 600)
    parts = extraction.extract_from_mhtml_parts(_mhtml([
        ("image/jpeg", "https://example.com/photos/front.jpg", photo),
        ("image/png", "https://example.com/pixel.png", _img_bytes(1, 1, "PNG")),
        ("image/png", "https://example.com/icon-32.png", _img_bytes(32, 32, "PNG")),
        ("image/png", "https://example.com/logo.png", _img_bytes(400, 120, "PNG")),
        ("image/svg+xml", "https://example.com/sprite.svg",
         b'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24"></svg>'),
    ]))
    assert parts["embedded_images"] == [photo]


# ---------- M21: fetch cache policy/robots recheck, robots per hop ----------

def _mock_http(monkeypatch, handler, robots=lambda u: (True, None)):
    monkeypatch.setattr(extraction, "validate_url",
                        lambda u: extraction.normalize_url_syntax(u))
    monkeypatch.setattr(extraction, "_robots", robots)
    monkeypatch.setattr(extraction, "_rate_limit", lambda *a, **k: None)
    monkeypatch.setattr(extraction, "http_client",
                        lambda **kw: httpx.Client(
                            transport=httpx.MockTransport(handler), **kw))
    extraction._cache.clear()


RICH = ("<html><head><title>5 Marla House for Sale in DHA Lahore</title></head>"
        "<body><h1>5 Marla House for Sale in DHA, Lahore</h1>"
        "<p>A lovely house with garden near school in Lahore for sale.</p>"
        "</body></html>")


def test_fetch_cache_hit_rechecks_robots(monkeypatch):
    state = {"allowed": True}
    _mock_http(monkeypatch,
               lambda req: httpx.Response(
                   200, text=RICH, headers={"content-type": "text/html"}),
               robots=lambda u: (state["allowed"], None))
    html, _ = extraction.fetch_url("https://example.com/listing")
    assert "5 Marla" in html
    state["allowed"] = False  # robots.txt now disallows: cache must not serve
    with pytest.raises(extraction.BlockedError) as e:
        extraction.fetch_url("https://example.com/listing")
    assert e.value.block_type == "robots"


def test_fetch_cache_hit_rechecks_policy(monkeypatch):
    _mock_http(monkeypatch,
               lambda req: httpx.Response(
                   200, text=RICH, headers={"content-type": "text/html"}))
    extraction.fetch_url("https://example.com/listing")
    # Simulate a policy change / poisoned entry pointing at a blocked site.
    ts, html, _final = extraction._cache["https://example.com/listing"]
    extraction._cache["https://example.com/listing"] = (
        ts, html, "https://www.zameen.com/Property/1.html")
    with pytest.raises(extraction.BlockedError) as e:
        extraction.fetch_url("https://example.com/listing")
    assert e.value.block_type == "site_terms"


def test_fetch_robots_checked_on_redirect_hop(monkeypatch):
    def handler(req):
        if req.url.host == "example.com":
            return httpx.Response(
                302, headers={"location": "https://other.example.net/listing"})
        return httpx.Response(200, text=RICH,
                              headers={"content-type": "text/html"})

    _mock_http(monkeypatch, handler,
               robots=lambda u: ("other.example.net" not in u, None))
    with pytest.raises(extraction.BlockedError) as e:
        extraction.fetch_url("https://example.com/listing", use_cache=False)
    assert e.value.block_type == "robots"


# ---------- description contact scrub ----------

@pytest.mark.parametrize("sent", [
    "Contact Ahmed for details.",
    "Call now for a visit.",
    "WhatsApp us today.",
    "For more info contact the seller.",
    "Contact us for more details.",
    "Get in touch to arrange a viewing.",
])
def test_description_contact_cta_scrubbed(sent):
    out = parser.strip_contact_lines(f"Nice house with a big lawn. {sent} Solar installed.")
    assert sent.rstrip(".").lower() not in out.lower()
    assert "big lawn" in out and "Solar" in out


def test_description_keeps_non_contact_sentences():
    out = parser.strip_contact_lines(
        "A call bell is installed at the gate. The contact paper finish "
        "looks new. Big lawn with solar.")
    assert "call bell" in out and "Big lawn" in out
