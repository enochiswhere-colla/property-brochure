"""Repair tests: policy gate, host matching, structured data, images,
mocked-HTTP fetch (401/403/429/redirects/oversize), blocked detection."""
import httpx
import pytest
from app import extraction


RICH = """<html><head><title>5 Marla House for Sale in DHA Lahore</title></head><body>
<h1>5 Marla House for Sale in DHA, Lahore</h1>
<div>Price: PKR 1.5 Crore</div><div>Area: 5 Marla</div><div>Beds: 3</div><div>Baths: 2</div>
<p>A lovely house with garden and solar system near school in Lahore for sale now.</p>
<img src="https://example.com/p/1.jpg"></body></html>"""


def mock_http(monkeypatch, handler):
    monkeypatch.setattr(extraction, "validate_url",
                        lambda u: extraction.normalize_url_syntax(u))
    monkeypatch.setattr(extraction, "_robots", lambda u: (True, None))
    monkeypatch.setattr(extraction, "_rate_limit", lambda *a, **k: None)
    monkeypatch.setattr(extraction, "http_client",
                        lambda **kw: httpx.Client(transport=httpx.MockTransport(handler), **kw))
    extraction._cache.clear()


def test_host_matching_exact_or_subdomain():
    assert extraction.adapter_for("https://notzameen.com/x").name == "generic"
    assert extraction.adapter_for("https://zameen.com.evil.example/x").name == "generic"
    assert extraction.adapter_for("https://m.zameen.com/x").name == "zameen"
    assert extraction.adapter_for("https://www.olx.com.pk/i").name == "olx"
    assert extraction.adapter_for("https://www.ilaan.com/p/1").name == "ilaan"


@pytest.mark.parametrize("url", [
    "https://www.olx.com.pk/item/1", "https://www.propertyonline.pk/p/1",
    "https://www.zameen.com/Property/1.html", "https://www.graana.com/property/1"])
def test_policy_gate_never_fetches(monkeypatch, url):
    def handler(request):  # pragma: no cover - must not be called
        raise AssertionError("policy-blocked site was fetched")
    mock_http(monkeypatch, handler)
    with pytest.raises(extraction.BlockedError) as e:
        extraction.extract_from_url(url)
    assert e.value.code == "access_restricted" and e.value.status == "access_restricted"
    assert "one-click" in e.value.fix  # v2.9: capture first, no manual copying


def test_adapters_still_parse_user_supplied_html():
    for url in ("https://www.olx.com.pk/item/1", "https://www.zameen.com/Property/1.html"):
        r = extraction.extract_from_html(RICH, url)
        assert r["fields"]["price_amount"]["value"] == 15000000
        assert r["extraction"]["method"] == "paste_html"


@pytest.mark.parametrize("status", [401, 403, 429])
def test_fetch_blocked_statuses(monkeypatch, status):
    mock_http(monkeypatch, lambda req: httpx.Response(status, text="no"))
    with pytest.raises(extraction.BlockedError) as e:
        extraction.fetch_url("https://example.com/listing", use_cache=False)
    assert e.value.status == "access_restricted"


def test_fetch_ok_and_metadata(monkeypatch):
    mock_http(monkeypatch, lambda req: httpx.Response(
        200, text=RICH, headers={"content-type": "text/html; charset=utf-8"}))
    r = extraction.extract_from_url("example.com/listing")
    assert r["fields"]["bedrooms"]["value"] == 3
    meta = r["extraction"]
    assert meta["method"] == "url" and meta["site"] == "example.com"
    assert meta["fields_count"] >= 5 and meta["photos_count"] == 1
    assert meta["status"] in ("successful", "partial", "manual_review")
    assert "title" not in meta["missing"]


def test_fetch_redirect_to_policy_site_blocked(monkeypatch):
    mock_http(monkeypatch, lambda req: httpx.Response(
        302, headers={"location": "https://www.olx.com.pk/item/1"}))
    with pytest.raises(extraction.BlockedError):
        extraction.fetch_url("https://example.com/listing", use_cache=False)


def test_fetch_oversized_body_aborted(monkeypatch):
    monkeypatch.setattr(extraction, "MAX_HTML_BYTES", 1000)
    mock_http(monkeypatch, lambda req: httpx.Response(
        200, text="x" * 5000, headers={"content-type": "text/html"}))
    with pytest.raises(extraction.FetchError) as e:
        extraction.fetch_url("https://example.com/big", use_cache=False)
    assert e.value.code == "too_large"


def test_fetch_wrong_content_type_unsupported(monkeypatch):
    mock_http(monkeypatch, lambda req: httpx.Response(
        200, content=b"%PDF-1.4", headers={"content-type": "application/pdf"}))
    with pytest.raises(extraction.FetchError) as e:
        extraction.fetch_url("https://example.com/file.pdf", use_cache=False)
    assert e.value.status == "unsupported"


def test_validate_url_rejects_credentials_bad_port():
    for bad in ("https://user:pass@example.com/x", "https://example.com:99999/x",
                "https://example.com:8080/x", "javascript:alert(1)"):
        with pytest.raises(extraction.SSRFError):
            extraction.normalize_url_syntax(bad)
    assert extraction.normalize_url_syntax(" example.com/x ") == "https://example.com/x"
    with pytest.raises(extraction.SSRFError):
        extraction.validate_source_url("javascript:alert(1)")


def test_jsonld_isolated_fields():
    html = """<html><head><script type="application/ld+json">
    {"@type":"House","name":"Big House Somewhere","numberOfBedrooms":7,
     "numberOfBathrooms":6,"kitchens":3,"numberOfFloors":4,"parking":5,
     "offers":{"price":500000,"priceCurrency":"USD"},
     "address":{"streetAddress":"1 Main St","addressLocality":"Dubai","addressCountry":"AE"},
     "floorSize":{"value":450,"unitText":"square meters"},
     "image":["https://example.com/a.jpg"]}</script></head>
    <body><p>hello</p></body></html>"""
    r = extraction.extract_from_html(html, "https://example.com/x")
    f = {k: v["value"] for k, v in r["fields"].items()}
    assert f["bedrooms"] == 7 and f["bathrooms"] == 6 and f["kitchens"] == 3
    assert f["floors"] == 4 and f["parking"] == 5
    assert f["price_currency"] == "USD" and f["city"] == "Dubai"
    assert f["area_value"] == 450 and f["area_unit"] == "sqm"
    assert r["images"] == ["https://example.com/a.jpg"]


def test_no_invented_currency_country():
    r = extraction.extract_from_html(
        "<html><body><h1>House for sale somewhere nice</h1>"
        "<p>3 bedrooms, price 2 crore, garden and more text here to read.</p></body></html>",
        "https://example.com/x")
    assert "country" not in r["fields"]
    assert "price_currency" not in r["fields"]
    assert any("currency" in w for w in r["warnings"])


def test_labelled_type_purpose_and_extra_specs():
    html = """<html><body><h1>Nice Apartment in Islamabad City</h1>
    <div>Type: Apartment</div><div>Purpose: For Rent</div><div>Facing: Park</div>
    <div>Beds: 2</div><p>Furnished apartment near market with elevator and balcony.</p>
    </body></html>"""
    r = extraction.extract_from_html(html, "https://example.com/x")
    assert r["fields"]["category"]["value"] == "apartment"
    assert r["fields"]["purpose"]["value"] == "rent"
    assert {"label": "Facing", "value": "Park"} in r["extra_specs"]


def test_conflict_surfaced_and_manual_review():
    html = """<html><head><script type="application/ld+json">
    {"@type":"House","name":"Conflict House Here","offers":{"price":10000000,"priceCurrency":"PKR"}}
    </script></head><body><h1>Conflict House for Sale in Lahore</h1>
    <div>Price: PKR 2 Crore</div><div>Beds: 3</div>
    <p>House in Lahore with garden, solar and parking for sale.</p></body></html>"""
    r = extraction.extract_from_html(html, "https://example.com/x")
    assert any(c["field"] == "price_amount" for c in r["conflicts"])
    assert r["extraction"]["status"] == "manual_review"
    assert r["extraction"]["conflicts"] == r["conflicts"]


def test_captcha_script_false_positive():
    html = ('<html><head><script src="https://www.google.com/recaptcha/api.js"></script></head>'
            '<body><h1>5 Marla House for Sale in Lahore</h1><div>Beds: 3</div><p>'
            + "A real listing description with garden and parking. " * 40 + "</p></body></html>")
    r = extraction.extract_from_html(html, "https://example.com/x")
    assert r["fields"]["bedrooms"]["value"] == 3


def test_real_challenge_still_blocked():
    with pytest.raises(extraction.BlockedError):
        extraction.extract_from_html(
            "<html><head><title>Attention Required</title></head><body>"
            "<h1>Please verify you are human</h1><p>Complete the CAPTCHA.</p></body></html>",
            "https://example.com/x")


def test_image_discovery_shapes():
    html = """<html><body><h1>House with many photos here</h1>
    <picture><source srcset="https://example.com/p/small.jpg 400w, https://example.com/p/big.jpg 1200w"></picture>
    <img data-original="https://example.com/p/lazy.jpg">
    <img src="https://example.com/p/logo.png">
    <div style="background-image:url('https://example.com/p/bg.jpg')"></div>
    <img src="/relative.jpg">
    </body></html>"""
    r = extraction.extract_from_html(html, "https://example.com/listing")
    assert "https://example.com/p/big.jpg" in r["images"]
    assert "https://example.com/p/lazy.jpg" in r["images"]
    assert "https://example.com/p/bg.jpg" in r["images"]
    assert "https://example.com/relative.jpg" in r["images"]
    assert not any("logo" in u for u in r["images"])


def test_mhtml_embedded_images():
    import base64
    img = base64.b64encode(b"\xff\xd8\xff\xe0fakejpeg").decode()
    mhtml = (
        "MIME-Version: 1.0\nContent-Type: multipart/related; boundary=\"B\"\n\n"
        "--B\nContent-Type: text/html; charset=utf-8\n"
        "Content-Location: https://example.com/listing\n\n"
        "<html><body><h1>Saved House for Sale in Lahore</h1><div>Beds: 3</div></body></html>\n"
        f"--B\nContent-Type: image/jpeg\nContent-Transfer-Encoding: base64\n\n{img}\n--B--\n"
    ).encode()
    parts = extraction.extract_from_mhtml_parts(mhtml)
    assert "Saved House" in parts["html"]
    assert len(parts["embedded_images"]) == 1
    assert parts["source_url"] == "https://example.com/listing"
