"""Fix-list 2026-12-27 integrator hooks.

1. use-cleaned refuses a damaged (not-usable) cleaned copy with 409.
2. Print/photo warnings exposed by the API (property, brochure, preview).
4. AI capped POST never trusts proxy env.
5. 13 screenshots -> plain 413 (not a pydantic 422).
6. PDF render uses the warm browser, load + fonts.ready; startup warms.
9. OSM single-tile map picture: mocked fetch embeds + pin + credit,
   failure / unknown coords omit the picture (link + credit remain).
"""
import io
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from app import ai as ai_mod
from app import brochure as B
from app import main, models
from app.db import SessionLocal


def _png_bytes(color=(120, 140, 160)):
    buf = io.BytesIO()
    Image.new("RGB", (800, 600), color).save(buf, "PNG")
    return buf.getvalue()


def _property_with_photo(client, headers):
    client.put("/api/settings", headers=headers,
               json={"watermark": {"auto_clean": False}})
    r = client.post("/api/extract/manual", headers=headers, json={"fields": {
        "title": "Integrator House", "price_amount": 25000000,
        "city": "Lahore", "area_name": "DHA Phase 6", "category": "house",
        "purpose": "sale", "area_value": 5, "area_unit": "marla",
        "bedrooms": 4, "bathrooms": 3}})
    assert r.status_code == 200, r.text
    pid = r.json()["property"]["id"]
    r = client.post(f"/api/properties/{pid}/images", headers=headers,
                    files=[("files", ("photo.png", _png_bytes(),
                                      "image/png"))],
                    data={"rights_status": "own"})
    assert r.status_code == 200, r.text
    return pid, r.json()["images"][0]


def _set_image(image_id, **kw):
    with SessionLocal() as db:
        im = db.get(models.PropertyImage, image_id)
        for k, v in kw.items():
            setattr(im, k, v)
        db.commit()
        return im.file_path


# --- 1. use-cleaned damaged gate -------------------------------------------

def test_use_cleaned_damaged_copy_refused_409(client, org_a):
    headers, _ = org_a
    _pid, im = _property_with_photo(client, headers)
    file_path = _set_image(
        im["id"], clean_status="flagged", wm_status="watermarked",
        clean_error_code="damaged_not_usable",
        wm_evidence={"clean_gate": {"damage_gate_pass": False,
                                    "damaged": True, "usable": False}})
    _set_image(im["id"], cleaned_path=file_path)
    r = client.post(f"/api/images/{im['id']}/use-cleaned", headers=headers)
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "damaged_not_usable", r.text
    # Still flagged, never silently accepted.
    st = client.get(f"/api/images/{im['id']}/clean-status",
                    headers=headers).json()
    assert st["status"] == "flagged", st
    # A usable cleaned copy is still accepted.
    _set_image(im["id"], clean_error_code="",
               wm_evidence={"clean_gate": {"damage_gate_pass": True,
                                           "usable": True}})
    r = client.post(f"/api/images/{im['id']}/use-cleaned", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cleaned", r.text


# --- 2. photo warnings API --------------------------------------------------

def test_photo_warnings_on_property_brochure_and_preview(
        client, org_a, monkeypatch):
    headers, _ = org_a
    pid, im = _property_with_photo(client, headers)
    _set_image(im["id"], clean_status="flagged", wm_status="watermarked",
               wm_class="platform")
    prop = client.get(f"/api/properties/{pid}", headers=headers).json()
    warns = prop["photo_warnings"]
    assert len(warns) == 1 and warns[0]["code"] == "watermark_still_present"
    assert warns[0]["image_id"] == im["id"]

    r = client.post("/api/brochures", headers=headers,
                    json={"property_id": pid,
                          "template_id": "minimal-editorial"})
    assert r.status_code == 200, r.text
    brochure = r.json()
    assert brochure["photo_warnings"] == warns
    got = client.get(f"/api/brochures/{brochure['id']}",
                     headers=headers).json()
    assert got["photo_warnings"] == warns

    # Preview (what Create shows before download/print) carries them too.
    def fake_render(html_text, out_dir, stem, layout, fmt):
        out_dir.mkdir(parents=True, exist_ok=True)
        f = out_dir / "preview-page1.png"
        f.write_bytes(b"png")
        return [f]
    monkeypatch.setattr(main.brochure_mod, "render", fake_render)
    r = client.post(f"/api/brochures/{brochure['id']}/preview",
                    headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["photo_warnings"] == warns
    assert r.json()["pages"]

    # Resolved photo -> no warning anywhere.
    _set_image(im["id"], clean_status="cleaned")
    prop = client.get(f"/api/properties/{pid}", headers=headers).json()
    assert prop["photo_warnings"] == []


# --- 4. AI trust_env --------------------------------------------------------

def test_ai_capped_post_trust_env_false(monkeypatch):
    seen = {}

    class Resp:
        def raise_for_status(self):
            pass

        def iter_bytes(self):
            yield b'{"ok": true}'

    @contextmanager
    def fake_stream(method, url, **kw):
        seen.update(method=method, url=url, **kw)
        yield Resp()

    monkeypatch.setattr(ai_mod.httpx, "stream", fake_stream)
    out = ai_mod._post_json_capped("https://ai.example.com/v1", {"x": 1},
                                   {"Authorization": "Bearer k"})
    assert out == {"ok": True}
    assert seen["trust_env"] is False


# --- 5. screenshot limit ----------------------------------------------------

def test_thirteen_screenshots_plain_413(client, org_a):
    headers, _ = org_a
    r = client.post("/api/extract/screenshots", headers=headers,
                    json={"ocr_texts": ["House for sale in Lahore"] * 13})
    assert r.status_code == 413, r.text
    assert r.json()["code"] == "too_large", r.text
    assert "12" in r.json()["detail"], r.text


# --- 6. warm render + startup warm-up ---------------------------------------

def test_render_uses_warm_browser_load_and_fonts(tmp_path, monkeypatch):
    calls = {}

    class FakePage:
        def goto(self, url, wait_until=None, timeout=None):
            calls["goto"] = (url, wait_until, timeout)

        def evaluate(self, script):
            calls["evaluate"] = script
            return True

        def pdf(self, path=None, **kw):
            Path(path).write_bytes(b"%PDF-fake")
            calls["pdf"] = kw

        def close(self):
            calls["page_closed"] = True

    class FakeBrowser:
        def new_page(self, **kw):
            calls["new_page"] = kw
            return FakePage()

        def close(self):
            calls["browser_closed"] = True

    @contextmanager
    def fake_warm():
        calls["warm"] = True
        yield FakeBrowser()

    import app.browser as browser_mod
    monkeypatch.setattr(browser_mod, "warm_browser", fake_warm)
    files = B.render("<html><body>x</body></html>", tmp_path, "t", "a4",
                     "pdf")
    assert files and files[0].read_bytes()[:4] == b"%PDF"
    assert calls["warm"] is True
    assert calls["goto"][1] == "load", calls
    assert "document.fonts.ready" in calls["evaluate"]
    assert calls["page_closed"] is True
    assert "browser_closed" not in calls  # warm browser stays alive


def test_startup_calls_warm_up_best_effort(monkeypatch):
    import app.browser as browser_mod
    called = []
    monkeypatch.setattr(browser_mod, "warm_up_chromium",
                        lambda: called.append(True))
    monkeypatch.delenv("BROCHURE_DISABLE_WARMUP", raising=False)
    main.startup()
    assert called == [True]
    # A warm-up failure must never break startup.
    def boom():
        raise RuntimeError("no chromium")
    monkeypatch.setattr(browser_mod, "warm_up_chromium", boom)
    main.startup()


def test_extraction_keeps_fresh_browser_isolation():
    src = (Path(__file__).resolve().parents[2] /
           "backend/app/extraction.py").read_text()
    assert "warm_browser" not in src
    assert "launch_chromium" in src


# --- 9. OSM single-tile map picture -----------------------------------------

def _tile_png():
    buf = io.BytesIO()
    Image.new("RGB", (256, 256), (200, 220, 200)).save(buf, "PNG")
    return buf.getvalue()


def _prop_html(lat=None, lng=None):
    F = lambda v: {"value": v}
    fields = {"title": F("House"), "price_amount": F(100),
              "city": F("Lahore"), "address": F("Street 12, Lahore")}
    if lat is not None:
        fields["latitude"] = F(lat)
        fields["longitude"] = F(lng)
    prop = SimpleNamespace(fields=fields, features=[], amenities=[],
                           nearby=[], extra_specs=[],
                           source_url="https://example.com/l/1")
    b = SimpleNamespace(template_id="corporate-grid", language="en",
                        layout="a4", settings={})
    return B.build_html(b, prop, {"name": "Test Estates"}, [])


def test_osm_tile_success_embeds_pin_and_credit(tmp_path):
    seen = []

    def fetcher(url):
        seen.append(url)
        return _tile_png()

    pic = B.osm_map_picture(31.4697, 74.4084, fetcher=fetcher,
                            cache_dir=tmp_path)
    assert pic is not None
    assert seen == ["https://tile.openstreetmap.org/15/23156/13363.png"]
    assert pic["data_uri"].startswith("data:image/png;base64,")
    assert 0 <= pic["pin_left_pct"] < 100
    assert 0 <= pic["pin_top_pct"] < 100
    assert pic["credit"] == "© OpenStreetMap contributors"
    # Cached: a second call for the same tile does not refetch.
    def boom(url):
        raise AssertionError("must use cache")
    pic2 = B.osm_map_picture(31.4697, 74.4084, fetcher=boom,
                             cache_dir=tmp_path)
    assert pic2["data_uri"] == pic["data_uri"]


def test_osm_tile_failure_and_no_coords_omit_picture(tmp_path):
    def fail(url):
        raise OSError("offline")
    assert B.osm_map_picture(31.4697, 74.4084, fetcher=fail,
                             cache_dir=tmp_path) is None
    assert B.osm_map_picture(None, None, fetcher=lambda u: _tile_png(),
                             cache_dir=tmp_path) is None
    assert B.osm_map_picture(999, 74.4, fetcher=lambda u: _tile_png(),
                             cache_dir=tmp_path) is None
    assert B.osm_map_picture(31.4, 74.4, fetcher=lambda u: b"not png",
                             cache_dir=tmp_path) is None


def test_map_html_embeds_picture_and_keeps_link_credit(monkeypatch):
    monkeypatch.setenv("BROCHURE_DOWNLOAD_IMAGES", "1")
    monkeypatch.setattr(B, "_fetch_osm_tile", lambda url: _tile_png())
    html = _prop_html(31.5100, 74.3400)  # unique tile: no stale cache
    body = html.split("</style>")[-1]
    assert 'class="map-picture"' in body
    assert "data:image/png;base64," in body
    assert 'class="map-pin"' in body and "left:" in body and "top:" in body
    assert "© OpenStreetMap contributors" in body
    assert "openstreetmap.org/?mlat=31.510000" in body
    assert "<iframe" not in body


def test_map_html_failure_omits_picture_keeps_link_credit(monkeypatch):
    monkeypatch.setenv("BROCHURE_DOWNLOAD_IMAGES", "1")

    def fail(url):
        raise OSError("offline")
    monkeypatch.setattr(B, "_fetch_osm_tile", fail)
    html = _prop_html(31.5200, 74.3500)
    body = html.split("</style>")[-1]
    assert 'class="map-picture"' not in body
    assert "openstreetmap.org/?mlat=31.520000" in body
    assert "© OpenStreetMap contributors" in body


def test_map_html_no_coords_no_picture_no_link():
    html = _prop_html()
    body = html.split("</style>")[-1]
    assert 'class="map-picture"' not in body
    assert "mlat=" not in body
    assert "Street 12" in body


def test_render_does_not_poison_caller_thread_playwright(tmp_path):
    """Warm driver lives on the render thread: the caller can still
    start its own sync Playwright (extraction fresh-browser fetch)."""
    files = B.render("<html><body>hi</body></html>", tmp_path, "t",
                     "a4", "pdf")
    assert files[0].read_bytes()[:4] == b"%PDF"
    from playwright.sync_api import sync_playwright
    from app.browser import launch_chromium
    with sync_playwright() as pw:
        browser = launch_chromium(pw)
        page = browser.new_page()
        page.goto("about:blank")
        browser.close()
