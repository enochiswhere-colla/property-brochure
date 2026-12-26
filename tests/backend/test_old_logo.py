"""Track C: "Remove my old logo" exact-logo template tests.

Batch behaviour is essential: a property's photos are added together, so
the saved old-logo template must be searched in EVERY photo (each at its
own scale/position/opacity) with a per-photo status, while the rights
gate still blocks removal without confirmed reuse rights.
"""
import io
import time

import pytest
from PIL import Image, ImageDraw, ImageFont

W, H = 1200, 900


def _font(size):
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
              "DejaVuSans-Bold.ttf"):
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
    for y in range(560, H):
        t = (y - 560) / (H - 560)
        d.line([(0, y), (W, y)], fill=(int(92 - 18 * t), int(152 - 22 * t),
                                       int(74 - 12 * t)))
    d.rectangle([330, 380, 870, 700], fill=(238, 228, 205))
    d.polygon([(300, 385), (600, 240), (900, 385)], fill=(165, 70, 55))
    d.rectangle([555, 540, 645, 700], fill=(110, 70, 45))
    for (x, y) in [(380, 440), (700, 440), (380, 580), (700, 580)]:
        d.rectangle([x, y, x + 110, y + 90], fill=(170, 210, 235),
                    outline=(255, 255, 255), width=5)
    return img


def badge_logo():
    img = Image.new("RGBA", (260, 120), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([4, 4, 256, 116], radius=18, fill=(18, 52, 110, 255))
    d.ellipse([22, 30, 82, 90], fill=(250, 200, 40, 255))
    d.text((96, 30), "OLD CO", font=_font(34), fill=(255, 255, 255, 255))
    d.text((96, 72), "ESTATE", font=_font(24), fill=(170, 205, 255, 255))
    return img


def photo_bytes(scale=None, opacity=1.0, xy=(850, 740)):
    img = house_scene().convert("RGBA")
    if scale:
        logo = badge_logo()
        lw = max(4, int(round(logo.width * scale)))
        lh = max(4, int(round(logo.height * scale)))
        scaled = logo.resize((lw, lh), Image.LANCZOS)
        if opacity < 1.0:
            scaled.putalpha(scaled.getchannel("A").point(
                lambda v: int(v * opacity)))
        img.alpha_composite(scaled, dest=xy)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=90)
    return buf.getvalue()


def logo_png_bytes():
    buf = io.BytesIO()
    badge_logo().save(buf, "PNG")
    return buf.getvalue()


def make_property(client, headers):
    r = client.post("/api/extract/manual", headers=headers, json={
        "fields": {"title": "Test House", "price_amount": 25000000,
                   "city": "Lahore", "bedrooms": 4}})
    assert r.status_code == 200, r.text
    return r.json()["property"]["id"]


def upload(client, headers, property_id, data, rights=None, name="photo.jpg"):
    form = {"rights_status": rights} if rights else {}
    r = client.post(f"/api/properties/{property_id}/images", headers=headers,
                    files=[("files", (name, data, "image/jpeg"))], data=form)
    assert r.status_code == 200, r.text
    images = r.json()["images"]
    assert images, r.text
    return images[0]


def wait_status(client, headers, image_id, targets, timeout=300):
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


def save_old_logo(client, headers):
    r = client.post("/api/watermark/old-logo", headers=headers,
                    files=[("file", ("old-logo.png", logo_png_bytes(),
                                     "image/png"))])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["has_logo"] and body["enabled"] and body["logo_hash"]
    return body


def test_old_logo_batch_applies_to_every_photo(client, org_a):
    headers, _ = org_a
    save_old_logo(client, headers)
    pid = make_property(client, headers)
    cases = [
        ("scale05.jpg", photo_bytes(0.5, 1.0, (1000, 800))),
        ("scale10.jpg", photo_bytes(1.0, 0.5, (850, 740))),
        ("scale18.jpg", photo_bytes(1.8, 0.3, (650, 620))),
        ("topleft.jpg", photo_bytes(0.8, 0.6, (40, 40))),
        ("centre.jpg", photo_bytes(1.2, 0.4, (430, 380))),
        ("clean.jpg", photo_bytes(None)),
    ]
    images = [upload(client, headers, pid, data, rights="own", name=name)
              for name, data in cases]
    results = [wait_status(client, headers, im["id"],
                           ("cleaned", "flagged", "none", "kept_original"))
               for im in images]
    for (name, _data), res in zip(cases, results):
        if name == "clean.jpg":
            assert res["status"] == "none", (name, res)
            assert res["logo_found"] is False, (name, res)
        else:
            assert res["logo_found"] is True, (name, res)
            assert res["status"] in ("cleaned", "flagged"), (name, res)
            assert res["cleaned_url"], (name, res)
            assert any((r or {}).get("type") == "exact_logo"
                       for r in res["regions"]), (name, res)
            assert res["image"]["clean_logo_hash"], (name, res)


def test_old_logo_rights_gate_blocks_removal(client, org_a):
    headers, _ = org_a
    save_old_logo(client, headers)
    pid = make_property(client, headers)
    im = upload(client, headers, pid, photo_bytes(1.0, 1.0))  # rights unknown
    res = wait_status(client, headers, im["id"], ("flagged", "none"))
    assert res["status"] == "flagged", res
    assert res["logo_found"] is True, res
    assert res["error_code"] == "rights_needed", res
    assert not res["cleaned_url"], res  # detection only: nothing removed


def test_old_logo_extract_from_photo_and_toggle(client, org_a):
    headers, _ = org_a
    sample = photo_bytes(1.0, 1.0, (850, 740))
    r = client.post("/api/watermark/old-logo/extract", headers=headers,
                    files=[("file", ("sample.jpg", sample, "image/jpeg"))])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["has_logo"] and body["enabled"] and body["source"] == "extract"
    # Turn it off: new cleans must not use the template.
    r = client.put("/api/watermark/old-logo", headers=headers,
                   json={"enabled": False})
    assert r.status_code == 200 and r.json()["enabled"] is False
    pid = make_property(client, headers)
    im = upload(client, headers, pid, photo_bytes(1.0, 1.0), rights="own")
    res = wait_status(client, headers, im["id"],
                      ("cleaned", "flagged", "none", "kept_original"))
    assert res["logo_found"] is False, res
    assert res["image"]["clean_logo_hash"] == "", res
    # Delete clears the template.
    r = client.delete("/api/watermark/old-logo", headers=headers)
    assert r.status_code == 200 and r.json()["has_logo"] is False
