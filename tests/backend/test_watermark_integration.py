"""Watermark auto-clean integration tests (workstream C).

Synthetic property photos (corner logo / banner / diagonal text / clean)
go through the real API: upload -> background clean job -> status polling
-> brochure HTML image selection. Fast (OpenCV) path only; the AI path is
exercised only when the LaMa model is already present on disk (no 208 MB
download in CI).
"""
import io
import time
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from app import watermark_service as wm

W, H = 1200, 900


# --------------------------------------------------------------------------
# Synthetic images
# --------------------------------------------------------------------------
def _font(size):
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
              "C:\\Windows\\Fonts\\arialbd.ttf", "C:\\Windows\\Fonts\\arial.ttf"):
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            continue
    return ImageFont.load_default()


def house_scene():
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    for y in range(0, 560):
        t = y / 560
        d.line([(0, y), (W, y)], fill=(int(120 + 80 * t), int(175 + 50 * t), 235))
    d.ellipse([980, 60, 1090, 170], fill=(250, 225, 120))
    d.ellipse([120, 90, 340, 150], fill=(245, 250, 255))
    d.ellipse([200, 70, 420, 140], fill=(245, 250, 255))
    for y in range(560, H):
        t = (y - 560) / (H - 560)
        d.line([(0, y), (W, y)], fill=(int(92 - 18 * t), int(152 - 22 * t), int(74 - 12 * t)))
    d.rectangle([330, 380, 870, 700], fill=(238, 228, 205))
    d.rectangle([330, 380, 870, 700], outline=(150, 130, 100), width=3)
    d.polygon([(300, 385), (600, 240), (900, 385)], fill=(165, 70, 55))
    d.rectangle([555, 540, 645, 700], fill=(110, 70, 45))
    for (x, y) in [(380, 440), (700, 440), (380, 580), (700, 580)]:
        d.rectangle([x, y, x + 110, y + 90], fill=(170, 210, 235),
                    outline=(255, 255, 255), width=5)
    d.polygon([(560, 700), (640, 700), (700, 900), (500, 900)], fill=(200, 190, 170))
    return img


def corner_logo_bytes():
    img = house_scene()
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([880, 760, 1170, 870], radius=14, fill=(20, 55, 120))
    d.rounded_rectangle([880, 760, 1170, 870], radius=14, outline=(255, 255, 255), width=3)
    d.text((900, 782), "ABC ESTATE", font=_font(34), fill=(255, 255, 255))
    d.text((900, 826), "Call 0300-1234567", font=_font(20), fill=(200, 220, 255))
    return _jpeg(img)


def banner_bytes():
    img = house_scene()
    d = ImageDraw.Draw(img)
    d.rectangle([0, 790, W, 900], fill=(180, 30, 40))
    d.text((40, 828), "XYZ PROPERTIES  0321-9876543",
           font=_font(32), fill=(255, 255, 255))
    return _jpeg(img)


def diagonal_bytes():
    img = house_scene().convert("RGBA")
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    d.text((240, 420), "SAMPLE HOMES", font=_font(84), fill=(255, 255, 255, 150))
    overlay = overlay.rotate(18, resample=Image.BICUBIC, center=(W // 2, H // 2))
    return _jpeg(Image.alpha_composite(img, overlay).convert("RGB"))


def clean_bytes():
    return _jpeg(house_scene())


def _jpeg(img):
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return buf.getvalue()


# --------------------------------------------------------------------------
# API helpers
# --------------------------------------------------------------------------
def make_property(client, headers):
    r = client.post("/api/extract/manual", headers=headers, json={
        "fields": {"title": "Test House", "price_amount": 25000000,
                   "city": "Lahore", "bedrooms": 4}})
    assert r.status_code == 200, r.text
    return r.json()["property"]["id"]


def upload(client, headers, property_id, data, rights=None):
    form = {"rights_status": rights} if rights else {}
    r = client.post(f"/api/properties/{property_id}/images", headers=headers,
                    files=[("files", ("photo.jpg", data, "image/jpeg"))], data=form)
    assert r.status_code == 200, r.text
    images = r.json()["images"]
    assert images, r.text
    return images[0]


def wait_status(client, headers, image_id, targets, timeout=240):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        r = client.get(f"/api/images/{image_id}/clean-status", headers=headers)
        assert r.status_code == 200, r.text
        last = r.json()
        if last["status"] in targets:
            return last
        if last["status"] == "failed":
            raise AssertionError(f"clean job failed: {last}")
        time.sleep(0.5)
    raise AssertionError(f"timed out waiting for {targets}; last={last}")


def brochure_html(client, headers, property_id):
    r = client.post("/api/brochures", headers=headers,
                    json={"property_id": property_id})
    assert r.status_code == 200, r.text
    brochure = r.json()
    assert brochure["settings"].get("auto_clean") is True
    r = client.get(f"/api/brochures/{brochure['id']}/html", headers=headers)
    assert r.status_code == 200, r.text
    return r.text


def pixel(data: bytes, x, y):
    return Image.open(io.BytesIO(data)).convert("RGB").getpixel((x, y))


# --------------------------------------------------------------------------
# Tests
# --------------------------------------------------------------------------
def test_corner_logo_auto_cleaned(client, org_a):
    headers, _ = org_a
    pid = make_property(client, headers)
    im = upload(client, headers, pid, corner_logo_bytes(), rights="own")
    assert im["clean_status"] in ("pending", "cleaning", "cleaned")
    assert im["rights_status"] == "own"
    assert im["content_hash"]
    st = wait_status(client, headers, im["id"], {"cleaned"})
    assert st["confidence"] >= 0.65
    assert st["method"] in ("fast", "solid", "telea", "ns", "ai")
    assert st["cleaned_url"]
    cleaned = client.get(st["cleaned_url"], headers=headers)
    original = client.get(st["original_url"], headers=headers)
    assert cleaned.status_code == 200 and original.status_code == 200
    assert cleaned.content != original.content
    # Navy badge (20,55,120) at its centre must be gone from the cleaned copy…
    r, g, b = pixel(cleaned.content, 1025, 815)
    assert not (b > 90 and r < 60 and g < 90), (r, g, b)
    # …while the untouched original still has it (originals never overwritten).
    r, g, b = pixel(original.content, 1025, 815)
    assert b > 90 and r < 60, (r, g, b)
    # Effective /file now serves the cleaned copy.
    eff = client.get(f"/api/images/{im['id']}/file", headers=headers)
    assert eff.content == cleaned.content


def test_banner_auto_cleaned(client, org_a):
    headers, _ = org_a
    pid = make_property(client, headers)
    im = upload(client, headers, pid, banner_bytes(), rights="partner")
    # v3.3: banner body is removed but the repaint smear fails the
    # damage/ghost gate, so it is honestly flagged for review instead
    # of auto-accepted (no false-clean).
    st = wait_status(client, headers, im["id"], {"cleaned", "flagged"})
    assert st["cleaned_url"], "a cleaned candidate must exist"
    cleaned = client.get(st["cleaned_url"], headers=headers).content
    # Red banner strip (180,30,40) must be gone (sampled away from text).
    r, g, b = pixel(cleaned, 1000, 850)
    assert not (r > 140 and g < 80 and b < 80), (r, g, b)


def test_diagonal_text_auto_cleaned(client, org_a):
    headers, _ = org_a
    pid = make_property(client, headers)
    im = upload(client, headers, pid, diagonal_bytes(), rights="licensed")
    st = wait_status(client, headers, im["id"], {"cleaned", "flagged"})
    # v3.3: diagonal text over a scene is not fully removed without a
    # verified gate pass; it must be flagged, never false-cleaned with
    # inflated confidence (the old >0.5 came from a deblend outline).
    if st["status"] == "cleaned":
        assert st["confidence"] >= 0.65
    assert st["cleaned_url"], "a cleaned candidate must exist"
    if st["status"] == "flagged":  # accept the candidate like a user would
        r = client.post(f"/api/images/{im['id']}/use-cleaned", headers=headers)
        if r.status_code == 409:
            # 2026-12-27 damaged gate: a candidate that damaged the
            # photo is not usable and must stay flagged, never chosen.
            assert r.json()["code"] == "damaged_not_usable", r.text
            st2 = client.get(f"/api/images/{im['id']}/clean-status",
                             headers=headers).json()
            assert st2["status"] == "flagged", st2
        else:
            assert r.json()["status"] == "cleaned"


def test_clean_image_untouched(client, org_a):
    headers, _ = org_a
    pid = make_property(client, headers)
    im = upload(client, headers, pid, clean_bytes(), rights="own")
    st = wait_status(client, headers, im["id"], {"none"})
    assert st["cleaned_url"] is None
    assert st["confidence"] == 0.0
    eff = client.get(f"/api/images/{im['id']}/file", headers=headers).content
    orig = client.get(st["original_url"], headers=headers).content
    assert eff == orig, "clean image must be byte-identical to the original"
    r = client.post(f"/api/images/{im['id']}/use-cleaned", headers=headers)
    assert r.status_code == 409


def test_rights_gate_blocks_until_confirmed(client, org_a):
    headers, _ = org_a
    pid = make_property(client, headers)
    im = upload(client, headers, pid, corner_logo_bytes())  # rights unknown
    st = wait_status(client, headers, im["id"], {"flagged"})
    assert st["cleaned_url"] is None, "nothing may be removed without rights"
    assert st["rights_notice"]
    assert st["confidence"] > 0.5, "detection still runs without rights"
    html = brochure_html(client, headers, pid)
    assert "-cleaned.jpg" not in html
    # Confirm rights -> automatic clean starts.
    r = client.patch(f"/api/images/{im['id']}", headers=headers,
                     json={"rights_status": "permission"})
    assert r.status_code == 200, r.text
    assert r.json()["rights_confirmed"] is True
    assert r.json()["rights_confirmed_at"]
    st = wait_status(client, headers, im["id"], {"cleaned"})
    assert st["cleaned_url"]


def test_low_confidence_flagged_uses_original(client, org_a, monkeypatch):
    headers, _ = org_a

    def fake_detect(bgr, prefer, allow_clean):
        return {"detected": True, "confidence": 0.5, "coverage": 0.02,
                "regions": [{"x": 1, "y": 1, "w": 10, "h": 10,
                             "type": "logo", "confidence": 0.5}],
                "method": "fast",
                "cleaned_bgr": bgr.copy() if allow_clean else None}

    monkeypatch.setattr(wm, "_detect_and_clean", fake_detect)
    pid = make_property(client, headers)
    # Watermarked photo: a clean photo now correctly short-circuits
    # at classification and never reaches the cleaner.
    im = upload(client, headers, pid, corner_logo_bytes(), rights="own")
    st = wait_status(client, headers, im["id"], {"flagged"})
    assert st["confidence"] == 0.5
    assert st["cleaned_url"], "candidate is kept for user review"
    html = brochure_html(client, headers, pid)
    assert "-cleaned.jpg" not in html, "flagged image must render the original"
    r = client.post(f"/api/images/{im['id']}/use-cleaned", headers=headers)
    assert r.json()["status"] == "cleaned"
    html = brochure_html(client, headers, pid)
    assert "-cleaned.jpg" in html


def test_keep_original(client, org_a):
    headers, _ = org_a
    pid = make_property(client, headers)
    im = upload(client, headers, pid, banner_bytes(), rights="own")
    wait_status(client, headers, im["id"], {"cleaned"})
    r = client.post(f"/api/images/{im['id']}/keep-original", headers=headers)
    assert r.json()["status"] == "kept_original"
    html = brochure_html(client, headers, pid)
    assert "-cleaned.jpg" not in html
    eff = client.get(f"/api/images/{im['id']}/file", headers=headers).content
    orig = client.get(f"/api/images/{im['id']}/original-file",
                      headers=headers).content
    assert eff == orig


def test_cache_hit_on_duplicate_hash(client, org_a):
    headers, _ = org_a
    data = corner_logo_bytes()
    pid1 = make_property(client, headers)
    im1 = upload(client, headers, pid1, data, rights="own")
    wait_status(client, headers, im1["id"], {"cleaned"})
    pid2 = make_property(client, headers)
    im2 = upload(client, headers, pid2, data, rights="own")
    assert im2["content_hash"] == im1["content_hash"]
    st = wait_status(client, headers, im2["id"], {"cleaned"})
    assert st["cached"] is True
    assert st["confidence"] >= 0.65


def test_brochure_render_uses_cleaned_image(client, org_a):
    headers, _ = org_a
    pid = make_property(client, headers)
    im = upload(client, headers, pid, corner_logo_bytes(), rights="own")
    wait_status(client, headers, im["id"], {"cleaned"})
    html = brochure_html(client, headers, pid)
    assert "-cleaned.jpg" in html
    # Image payload carries the full contract for the UI workstream.
    r = client.get(f"/api/properties/{pid}/images", headers=headers)
    payload = r.json()[0]
    for key in ("clean_status", "clean_confidence", "cleaned_url",
                "original_url", "rights_status"):
        assert key in payload, key
    assert payload["clean_status"] == "cleaned"


def test_auto_clean_toggle_off(client, org_a):
    headers, _ = org_a
    pid = make_property(client, headers)
    im = upload(client, headers, pid, corner_logo_bytes())  # detection only
    wait_status(client, headers, im["id"], {"flagged"})
    r = client.patch(f"/api/images/{im['id']}", headers=headers,
                     json={"auto_clean": False, "rights_status": "own"})
    assert r.json()["auto_clean"] is False
    time.sleep(2)
    st = client.get(f"/api/images/{im['id']}/clean-status",
                    headers=headers).json()
    assert st["status"] == "flagged", "auto_clean off must not auto-start"
    r = client.post(f"/api/images/{im['id']}/clean", headers=headers, json={})
    assert r.status_code == 202
    wait_status(client, headers, im["id"], {"cleaned"})


def test_clean_endpoints_org_scoped(client, org_a, org_b):
    headers_a, _ = org_a
    headers_b, _ = org_b
    pid = make_property(client, headers_a)
    im = upload(client, headers_a, pid, clean_bytes(), rights="own")
    r = client.get(f"/api/images/{im['id']}/clean-status", headers=headers_b)
    assert r.status_code == 404
    r = client.post(f"/api/images/{im['id']}/clean", headers=headers_b, json={})
    assert r.status_code == 404
    r = client.get(f"/api/images/{im['id']}/cleaned-file", headers=headers_b)
    assert r.status_code == 404


def test_ai_status_and_setup_contract(client, org_a, monkeypatch):
    headers, _ = org_a
    r = client.get("/api/watermark/ai-status", headers=headers)
    assert r.status_code == 200, r.text
    st = r.json()
    assert "model_ready" in st and "model_size_mb" in st
    assert isinstance(st["model_size_mb"], (int, float))
    assert st["fast_available"] is True

    def fake_setup(db, job, progress=None):
        job.status = "done"; job.progress = 100; job.message = "AI model ready."
        db.commit()

    monkeypatch.setattr(wm, "run_ai_setup_job", fake_setup)
    r = client.post("/api/watermark/ai-setup", headers=headers)
    assert r.status_code == 202, r.text
    # Models preinstalled in installer: setup is a no-op when ready
    # (job_id None, ready message); otherwise a repair job starts.
    body = r.json()
    assert body["job_id"] or body["model_ready"]


_MODEL_DIR = Path.home() / "workspace" / "watermark-remover" / "models"


@pytest.mark.skipif(
    not (_MODEL_DIR / "lama_fp32.onnx").exists()
    or not wm.ai_status()["runtime_available"],
    reason="LaMa model/runtime not present; AI path skipped (no download in CI)")
def test_ai_clean_when_model_present(client, org_a, monkeypatch):
    headers, _ = org_a
    monkeypatch.setenv("BROCHURE_WM_MODEL_DIR", str(_MODEL_DIR))
    assert wm.ai_status()["model_ready"] is True
    pid = make_property(client, headers)
    im = upload(client, headers, pid, diagonal_bytes())  # detection only first
    wait_status(client, headers, im["id"], {"flagged", "none"})
    r = client.post(f"/api/images/{im['id']}/clean", headers=headers,
                    json={"prefer": "ai", "confirm_rights": True})
    assert r.status_code == 202, r.text
    st = wait_status(client, headers, im["id"], {"cleaned", "flagged"},
                     timeout=600)
    assert st["method"] == "ai"
    assert st["cleaned_url"]


# --------------------------------------------------------------------------
# v2.3 regression tests: honest failure states + OpenCV 4/5 robustness
# --------------------------------------------------------------------------
def test_edge_text_regions_survives_hough_shape():
    """OpenCV 5 HoughLinesP returns (N,4), OpenCV 4 returns (N,1,4).

    The detector must work on both; the old lines[:, 0] indexing crashed
    every clean job under OpenCV 5 with an IndexError.
    """
    import cv2
    import numpy as np
    from app.watermark.autodetect import _edge_text_regions, detect_watermark_mask
    img = np.full((900, 1200, 3), 180, np.uint8)
    cv2.rectangle(img, (40, 40), (260, 120), (30, 30, 160), -1)
    cv2.putText(img, "SKYLINE", (55, 95), cv2.FONT_HERSHEY_SIMPLEX, 1.0,
                (255, 255, 255), 2)
    mask, regions = _edge_text_regions(img)  # must not raise
    assert mask.shape == (900, 1200)
    det = detect_watermark_mask(img)
    assert det.detected and det.confidence > 0.5


def test_plain_clean_error_mapping():
    code, plain, fix = wm.plain_clean_error(
        ModuleNotFoundError("No module named 'cv2'"))
    assert code == "engine_missing"
    assert "ModuleNotFoundError" not in plain and "cv2" not in plain
    assert "reopen" in fix and "start-windows" not in fix
    code, plain, _ = wm.plain_clean_error(
        IndexError("invalid index to scalar variable."))
    assert code == "engine_error"
    assert "IndexError" not in plain
    code, _, _ = wm.plain_clean_error(ValueError("Image file is missing on the server."))
    assert code == "file_missing"


def test_engine_missing_failure_is_plain_and_coded(client, org_a, monkeypatch):
    """Simulate cv2 missing: job fails with a plain reason + stable code,
    never a raw traceback string."""
    headers, _ = org_a
    pid = make_property(client, headers)
    def boom(*a, **k):
        raise ModuleNotFoundError("No module named 'cv2'")
    monkeypatch.setattr(wm, "_detect_and_clean", boom)
    im = upload(client, headers, pid, corner_logo_bytes(), rights="own")
    deadline = time.time() + 60
    last = None
    while time.time() < deadline:
        last = client.get(f"/api/images/{im['id']}/clean-status",
                          headers=headers).json()
        if last["status"] == "failed":
            break
        time.sleep(0.5)
    assert last["status"] == "failed", last
    assert last["error_code"] == "engine_missing"
    assert "ModuleNotFoundError" not in last["error"]
    assert "packages are missing" in last["error"]
    assert last["image"]["clean_error_code"] == "engine_missing"


def test_none_found_is_distinguishable(client, org_a):
    """A checked photo with no logo reports code none_found so the UI can
    say 'No logo found' instead of 'Not cleaned yet'."""
    headers, _ = org_a
    pid = make_property(client, headers)
    im = upload(client, headers, pid, clean_bytes(), rights="own")
    st = wait_status(client, headers, im["id"], {"none"})
    assert st["error_code"] == "none_found"
    assert st["image"]["clean_checked"] is True


def test_rights_notice_bilingual(client, org_a):
    headers, _ = org_a
    pid = make_property(client, headers)
    im = upload(client, headers, pid, corner_logo_bytes())  # rights unknown
    st = wait_status(client, headers, im["id"], {"flagged"})
    assert st["error_code"] == "rights_needed"
    assert st["rights_notice"] and st["rights_notice_ur"]
    assert st["rights_notice_ur"] != st["rights_notice"]
