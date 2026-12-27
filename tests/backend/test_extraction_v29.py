"""v2.9 paste-URL completeness: deep render merge, block classification,
map/floor-plan extraction, one-click capture bytes, fixture completeness."""
import json
from pathlib import Path

import pytest

from backend.app import extraction
from backend.app.extraction import (BlockedError, classify_block, merge_results,
                                    extract_from_html, _coords_from_map_url,
                                    _valid_coords, _inject_network_json)

FIX29 = Path(__file__).parent / "fixtures" / "v29"


def test_classify_block_types():
    assert classify_block("", 429) == "rate_limit"
    assert classify_block("", 401) == "login_wall"
    # A bare 403 is an access refusal, not proof of a bot check.
    assert classify_block("", 403) == "http_block"
    assert classify_block("<html><title>Just a moment...</title><body>checking</body></html>", 200) in ("bot_wall", None)
    assert classify_block("<html><body><h1>5 Marla House</h1><p>PKR 2.5 Crore</p></body></html>", 200) is None


def test_policy_block_is_classified_with_one_click_fix():
    with pytest.raises(BlockedError) as e:
        extraction.extract_from_url("https://www.zameen.com/Property/lahore-1-1.html")
    assert e.value.block_type == "site_terms"
    assert "one-click" in e.value.fix


def test_map_coords_from_urls_and_validation():
    assert _coords_from_map_url("https://www.google.com/maps?q=31.4697,74.2728") == (31.4697, 74.2728)
    assert _coords_from_map_url("https://www.google.com/maps/@31.5,74.3,15z") == (31.5, 74.3)
    assert _coords_from_map_url("https://www.openstreetmap.org/?mlat=31.5&mlon=74.3") == (31.5, 74.3)
    assert _valid_coords(0, 0) is None
    assert _valid_coords(999, 74) is None
    assert _valid_coords("31.5", "74.3") == (31.5, 74.3)


def test_map_and_floorplan_from_html():
    html = """<html><head><title>House for sale</title></head><body>
    <h1>5 Marla House in DHA Phase 6, Lahore</h1><p>PKR 2.5 Crore</p>
    <iframe src="https://www.google.com/maps?q=31.4697,74.2728&output=embed"></iframe>
    <img src="https://example.com/photos/front.jpg" alt="Front">
    <img src="https://example.com/plans/floor-plan-ground.jpg" alt="Floor plan ground">
    </body></html>"""
    r = extract_from_html(html, "https://example.com/listing/9")
    assert r["fields"]["latitude"]["value"] == 31.4697
    assert r["fields"]["longitude"]["value"] == 74.2728
    assert "google.com/maps" in r["fields"]["map_url"]["value"]
    assert r["floor_plan_images"] == ["https://example.com/plans/floor-plan-ground.jpg"]


def test_merge_results_longer_description_and_union():
    a = extract_from_html(
        "<html><body><h1>House in Lahore</h1><p>PKR 1 Crore</p>"
        "<p>Short desc here for the house.</p>"
        "<img src='https://example.com/a.jpg'></body></html>",
        "https://example.com/l/1")
    b = extract_from_html(
        "<html><body><h1>House in Lahore</h1><p>PKR 1 Crore</p>"
        "<h2>Description</h2><div>" + ("A much longer full description of this lovely house. " * 6) + "</div>"
        "<img src='https://example.com/b.jpg'></body></html>",
        "https://example.com/l/1")
    m = merge_results(a, b)
    assert len(m["fields"]["description_clean"]["value"]) > 200
    assert set(m["images"]) == {"https://example.com/a.jpg", "https://example.com/b.jpg"}


def test_network_json_injected_and_parsed():
    html = "<html><body><h1>Listing</h1></body></html>"
    payload = [{"price": 25000000, "bedrooms": 4, "bathrooms": 4,
                "title": "5 Marla House in DHA", "city": "Lahore"}]
    r = extract_from_html(_inject_network_json(html, payload),
                          "https://example.com/l/2")
    assert r["fields"]["price_amount"]["value"] == 25000000
    assert r["fields"]["bedrooms"]["value"] == 4


def test_extract_from_url_merges_static_and_rendered(monkeypatch):
    static_html = ("<html><head><title>House</title></head><body>"
                   "<h1>5 Marla House in DHA Phase 6, Lahore</h1>"
                   "<p>PKR 2.5 Crore</p></body></html>")
    rendered_html = ("<html><body><h1>5 Marla House in DHA Phase 6, Lahore</h1>"
                     "<p>PKR 2.5 Crore</p><ul><li>Bedrooms: 4</li>"
                     "<li>Bathrooms: 5</li><li>Area: 5 Marla</li></ul>"
                     "<h2>Description</h2><div>" + ("Full read-more description text. " * 8) + "</div>"
                     "<img src='https://example.com/x1.jpg'>"
                     "<img src='https://example.com/x2.jpg'></body></html>")
    monkeypatch.setattr(extraction, "validate_url", lambda u: u)
    monkeypatch.setattr(extraction, "_robots", lambda u: (True, None))
    monkeypatch.setattr(extraction, "fetch_url", lambda u, use_cache=True: (static_html, u))
    monkeypatch.setattr(extraction, "render_deep", lambda u, progress=None: {
        "html": rendered_html, "final_url": u, "network_json": [],
        "extra_images": ["https://example.com/x3.jpg"], "map_urls": [],
        "coords": [], "expanded": 2})
    stages = []
    r = extraction.extract_from_url("https://example.com/listing/3",
                                    progress=lambda p, m: stages.append(m))
    assert r["fields"]["bedrooms"]["value"] == 4
    assert len(r["fields"]["description_clean"]["value"]) > 150
    assert len(r["images"]) == 3
    assert any("Read more" in w for w in r["warnings"])
    assert stages  # honest progress reported


def test_extract_from_url_static_blocked_render_does_not_retry(monkeypatch):
    # Audit v3.1 H7: this test previously codified deep-render recovery
    # after a static bot_wall. That is a second automated attempt (with
    # expand clicks) against a site that just refused automated reading,
    # so the behaviour is intentionally reversed: the block is reported
    # honestly and the one-click capture alternative is offered instead.
    # Deep render remains for JS-shell / incomplete static successes.
    def blocked_fetch(u, use_cache=True):
        raise extraction._blocked("bot_wall")

    render_calls = []
    monkeypatch.setattr(extraction, "validate_url", lambda u: u)
    monkeypatch.setattr(extraction, "_robots", lambda u: (True, None))
    monkeypatch.setattr(extraction, "fetch_url", blocked_fetch)
    monkeypatch.setattr(extraction, "render_deep",
                        lambda u, progress=None: render_calls.append(u))
    with pytest.raises(BlockedError) as e:
        extraction.extract_from_url("https://example.com/listing/4")
    assert e.value.block_type == "bot_wall"
    assert render_calls == []


def test_deep_render_js_expands_read_more_and_collects():
    """The exact JS the deep render + bookmarklet use, on a local page."""
    from playwright.sync_api import sync_playwright
    from backend.app.browser import launch_chromium
    html = """<html><body>
    <div id="desc">Short intro <span id="more" style="display:none">FULL HIDDEN DESCRIPTION TEXT</span></div>
    <button onclick="document.getElementById('more').style.display='inline'">Read more</button>
    <img data-src="https://example.com/lazy1.jpg" src="https://example.com/thumb.jpg">
    <iframe src="https://www.google.com/maps?q=31.4,74.2&output=embed"></iframe>
    <div data-lat="31.4" data-lng="74.2"></div>
    </body></html>"""
    with sync_playwright() as pw:
        browser = launch_chromium(pw)
        try:
            page = browser.new_page()
            page.set_content(html)
            clicked = page.evaluate(extraction._EXPAND_JS)
            assert clicked >= 1
            assert "FULL HIDDEN DESCRIPTION" in page.evaluate(
                "document.body.innerText")
            got = page.evaluate(extraction._COLLECT_JS)
            assert "https://example.com/lazy1.jpg" in got["images"]
            assert got["maps"] and "google.com/maps" in got["maps"][0]
            assert got["coords"] == [["31.4", "74.2"]]
        finally:
            browser.close()


@pytest.mark.skipif(not (FIX29 / "expected.json").exists(),
                    reason="v29 fixtures not built yet")
def test_v29_fixture_completeness():
    expected = json.loads((FIX29 / "expected.json").read_text())
    failures = []
    for name, exp in expected.items():
        html = (FIX29 / name).read_text()
        if exp.get("blocked"):
            with pytest.raises(BlockedError):
                extract_from_html(html, exp.get("source_url", ""))
            continue
        r = extract_from_html(html, exp.get("source_url", ""))
        fields = {k: v.get("value") for k, v in r["fields"].items()}
        for fname, want in (exp.get("fields") or {}).items():
            got = fields.get(fname)
            ok = got == want or (isinstance(want, (int, float))
                                 and isinstance(got, (int, float))
                                 and abs(got - want) < 0.01) \
                or (isinstance(want, str) and isinstance(got, str)
                    and want.lower() in got.lower())
            if not ok:
                failures.append(f"{name}:{fname} want={want!r} got={got!r}")
        if len(r["images"]) < exp.get("min_photos", 0):
            failures.append(f"{name}:photos want>={exp['min_photos']} got={len(r['images'])}")
        nfeat = len(r.get("features") or []) + len(r.get("amenities") or [])
        if nfeat < exp.get("min_features", 0):
            failures.append(f"{name}:features want>={exp['min_features']} got={nfeat}")
        desc = str(fields.get("description_clean") or "")
        if len(desc) < exp.get("description_min_chars", 0):
            failures.append(f"{name}:description want>={exp['description_min_chars']} got={len(desc)}")
        if len(r.get("floor_plan_images") or []) < exp.get("floor_plans", 0):
            failures.append(f"{name}:floor_plans want>={exp['floor_plans']}")
    assert not failures, "\n".join(failures)
