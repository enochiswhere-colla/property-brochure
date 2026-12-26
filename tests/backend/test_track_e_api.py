"""Track E/F API contract: checker fields, replacement endpoint,
enhancement toggles, taught marks (multi-template), user verdicts."""
import io
import time
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

FIXTURES = Path.home() / "workspace" / "watermark-remover" / "tests" \
    / "hard_fixtures" / "fixtures"
pytestmark = pytest.mark.skipif(
    not FIXTURES.exists(), reason="hard fixtures not present")

W, H = 1024, 768


def _font(size):
    try:
        return ImageFont.truetype(
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", size)
    except Exception:
        return ImageFont.load_default()


def badge_logo(rgb=(18, 52, 110), text="OLD CO"):
    img = Image.new("RGBA", (260, 120), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([4, 4, 256, 116], radius=18, fill=rgb + (255,))
    d.ellipse([22, 30, 82, 90], fill=(250, 200, 40, 255))
    d.text((96, 38), text, font=_font(34), fill=(255, 255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def fixture_bytes(name, kind):
    """Fixture photo downscaled to 768px wide (detector thresholds are
    scale-relative; keeps background jobs fast in tests)."""
    img = Image.open(FIXTURES / name / kind).convert("RGB")
    if img.width > 768:
        img = img.resize((768, int(img.height * 768 / img.width)),
                         Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def make_property(client, headers):
    r = client.post("/api/extract/manual", headers=headers, json={
        "fields": {"title": "Track E House", "price_amount": 25000000,
                   "city": "Lahore", "bedrooms": 4}})
    assert r.status_code == 200, r.text
    return r.json()["property"]["id"]


def upload(client, headers, property_id, data, rights=None,
           name="photo.png", ctype="image/png"):
    form = {"rights_status": rights} if rights else {}
    r = client.post(f"/api/properties/{property_id}/images", headers=headers,
                    files=[("files", (name, data, ctype))], data=form)
    assert r.status_code == 200, r.text
    images = r.json()["images"]
    assert images, r.text
    return images[0]


def wait_wm(client, headers, image_id, timeout=420):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        r = client.get(f"/api/images/{image_id}/clean-status",
                       headers=headers)
        assert r.status_code == 200, r.text
        last = r.json()
        if last["status"] in ("cleaned", "flagged", "none",
                              "kept_original", "failed"):
            return last
        time.sleep(0.5)
    raise AssertionError(f"timed out; last={last}")


def test_checker_fields_and_replacement_offer(client, org_a):
    headers, _ = org_a
    pid = make_property(client, headers)
    # Clean original first, then its watermarked twin.
    clean_im = upload(client, headers, pid,
                      fixture_bytes("c1_corner_badge_solid_exterior",
                                    "clean.png"),
                      rights="own", name="clean.png")
    wm_im = upload(client, headers, pid,
                   fixture_bytes("c1_corner_badge_solid_exterior",
                                 "watermarked.png"),
                   rights="own", name="wm.png")
    # Contract fields exist from the start (processing while unchecked).
    assert wm_im["wm_status"] in ("processing", "clean", "watermarked",
                                  "manual_review")
    assert wm_im["wm_class"] in ("platform", "own_branding", "uncertain",
                                 "none")
    assert set(wm_im["replacement"]) == {"available", "candidate_id",
                                         "match_confidence"}
    assert wm_im["enhanced"] is False and wm_im["enhanced_url"] is None

    st = wait_wm(client, headers, wm_im["id"])
    assert st["wm_status"] == "watermarked", st
    assert st["wm_class"] == "platform", st
    assert 0.0 <= st["wm_confidence"] <= 1.0
    # The clean sibling is offered as the replacement original.
    assert st["replacement"]["available"] is True, st
    assert st["replacement"]["candidate_id"] == clean_im["id"], st
    assert st["replacement"]["match_confidence"] >= 0.7

    r = client.get(f"/api/properties/{pid}/watermark-checker",
                   headers=headers)
    assert r.status_code == 200, r.text
    counts = r.json()["counts"]
    assert counts["total"] == 2 and counts["watermarked"] >= 1, counts
    assert counts["replacement_offered"] >= 1, counts

    # Accept the offered replacement by candidate_id (JSON body).
    r = client.post(f"/api/images/{wm_im['id']}/replace-original",
                    headers=headers,
                    json={"candidate_id": clean_im["id"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["replacement_status"] == "accepted", body
    assert body["replacement"]["available"] is True
    assert body["message"] and body["message_ur"]
    # The replacement file is the candidate stored as-is.
    r1 = client.get(f"/api/images/{wm_im['id']}/replacement-file",
                    headers=headers)
    r2 = client.get(f"/api/images/{clean_im['id']}/original-file",
                    headers=headers)
    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.content == r2.content
    # Effective file now serves the replacement.
    r3 = client.get(f"/api/images/{wm_im['id']}/file", headers=headers)
    assert r3.content == r2.content


def test_replace_low_match_and_rights_gate(client, org_a):
    headers, _ = org_a
    pid = make_property(client, headers)
    wm_im = upload(client, headers, pid,
                   fixture_bytes("d1_banner_bottom_interior",
                                 "watermarked.png"),
                   rights="own", name="wm.png")
    # A different photo is refused with 422 low_match.
    other = fixture_bytes("z3_clean_control_exterior", "clean.png")
    r = client.post(f"/api/images/{wm_im['id']}/replace-original",
                    headers=headers,
                    files=[("file", ("other.png", other, "image/png"))])
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "low_match", r.text
    # Rights gate: unknown rights blocks replacement like cleaning.
    wm2 = upload(client, headers, pid,
                 fixture_bytes("d2_banner_top_exterior", "watermarked.png"),
                 name="wm2.png")
    orig = fixture_bytes("d2_banner_top_exterior", "clean.png")
    r = client.post(f"/api/images/{wm2['id']}/replace-original",
                    headers=headers,
                    files=[("file", ("orig.png", orig, "image/png"))])
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "rights_needed", r.text
    # Confirming rights in the same call lets it through.
    r = client.post(f"/api/images/{wm2['id']}/replace-original",
                    headers=headers,
                    files=[("file", ("orig.png", orig, "image/png"))],
                    data={"confirm_rights": "true"})
    assert r.status_code == 200, r.text
    assert r.json()["replacement_status"] == "accepted"


def test_patch_enhanced_and_wm_class(client, org_a):
    headers, _ = org_a
    pid = make_property(client, headers)
    im = upload(client, headers, pid,
                fixture_bytes("z1_clean_control_facade", "clean.png"),
                rights="own", name="clean.png")
    r = client.patch(f"/api/images/{im['id']}", headers=headers,
                     json={"enhanced": True})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["enhanced"] is True and body["enhanced_url"], body
    assert body["enhance_applied"], body
    r = client.get(f"/api/images/{im['id']}/enhanced-file", headers=headers)
    assert r.status_code == 200
    # User verdict: this is my own branding — persisted, kept clean.
    r = client.patch(f"/api/images/{im['id']}", headers=headers,
                     json={"wm_class": "own_branding"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["wm_status"] == "clean" and body["wm_class"] == "own_branding"
    assert body["wm_user_set"] is True
    # Bad verdict value is rejected.
    r = client.patch(f"/api/images/{im['id']}", headers=headers,
                     json={"wm_class": "banana"})
    assert r.status_code == 400, r.text
    # Enhancement off again.
    r = client.patch(f"/api/images/{im['id']}", headers=headers,
                     json={"enhanced": False})
    assert r.json()["enhanced"] is False


def test_enhance_toggles_and_taught_marks(client, org_a):
    headers, _ = org_a
    r = client.get("/api/watermark/enhance", headers=headers)
    assert r.status_code == 200 and r.json()["enabled"] is False
    r = client.put("/api/watermark/enhance", headers=headers,
                   json={"enabled": True})
    assert r.status_code == 200 and r.json()["enabled"] is True
    assert r.json()["message_ur"]
    # Multi-template teaching: two remove-templates + one own mark.
    for name, kind, rgb, text in (
            ("portal-a", "platform", (18, 52, 110), "PORTAL"),
            ("agency-b", "platform", (150, 30, 30), "AGENCY"),
            ("mine", "own", (16, 90, 60), "MY CO")):
        r = client.post("/api/watermark/taught-marks", headers=headers,
                        files=[("file", ("mark.png",
                                         badge_logo(rgb, text),
                                         "image/png"))],
                        data={"name": name, "kind": kind})
        assert r.status_code == 200, r.text
    r = client.get("/api/watermark/taught-marks", headers=headers)
    body = r.json()
    assert len(body["remove_templates"]) == 2, body
    assert len(body["own_marks"]) == 1, body
    # Old-logo store exposes the multi-template view too.
    r = client.post("/api/watermark/old-logo", headers=headers,
                    files=[("file", ("old.png", badge_logo(), "image/png"))])
    assert r.status_code == 200, r.text
    r = client.get("/api/watermark/old-logo", headers=headers)
    body = r.json()
    assert body["has_logo"] and body["template_count"] >= 3, body
    assert len(body["own_marks"]) == 1, body
    # Deleting the old logo removes its taught copies, keeps the rest.
    r = client.delete("/api/watermark/old-logo", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["template_count"] == 2, r.json()
    # Summary endpoint.
    r = client.get("/api/watermark/summary", headers=headers)
    assert r.status_code == 200 and "counts" in r.json()
