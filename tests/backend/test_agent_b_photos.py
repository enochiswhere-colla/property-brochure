"""Agent B Track PHOTOS: screenshot photo extraction + arranging.

Fail-before evidence (audit 2026-12-27 sections 1-2): screenshots sent
OCR text only and photos were discarded; dedupe kept larger/first, no
room labels, cover was first/largest, order was insertion order.
"""
import io
import json
import random
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFilter

from app import photos
from conftest import register

MEDIA = Path.home() / "workspace/user/media_library/image"


def _photo(w, h, seed=1):
    """Textured photo-like block: gradient sky/wall/floor + shapes."""
    rnd = random.Random(seed)
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    for y in range(h):
        t = y / max(h - 1, 1)
        d.line([(0, y), (w, y)],
               fill=(int(170 - 60 * t), int(190 - 70 * t), int(215 - 60 * t)))
    d.rectangle([0, int(h * .62), w, h], fill=(120, 92, 64))
    for i in range(14):
        x, y = rnd.randint(0, w - 40), rnd.randint(0, h - 40)
        d.rectangle([x, y, x + rnd.randint(25, 90), y + rnd.randint(20, 80)],
                    fill=(rnd.randint(60, 230), rnd.randint(60, 200),
                          rnd.randint(60, 200)))
    d.ellipse([w * .62, h * .12, w * .9, h * .45], fill=(240, 210, 130))
    return img.filter(ImageFilter.GaussianBlur(0.6))


def synthetic_screenshot():
    """Listing screenshot: hero photo + thumb, text, buttons, avatar,
    map, ad banner. Returns (png_bytes, hero_bbox, thumb_bbox)."""
    img = Image.new("RGB", (1280, 900), (246, 247, 248))
    d = ImageDraw.Draw(img)
    hero = (24, 90, 760, 560)          # x, y, w, h
    thumb = (800, 90, 300, 220)
    img.paste(_photo(hero[2], hero[3], seed=3), hero[:2])
    img.paste(_photo(thumb[2], thumb[3], seed=7), thumb[:2])
    # Title + price text lines (dark bars like glyphs)
    for i, wline in enumerate((520, 340)):
        d.rectangle([24, 24 + i * 30, 24 + wline, 42 + i * 30], fill=(30, 30, 30))
    for i in range(5):
        d.rectangle([800, 340 + i * 34, 800 + 260 - i * 22, 356 + i * 34],
                    fill=(70, 70, 70))
    # Call button (solid) + avatar (small square, initials)
    d.rounded_rectangle([800, 540, 1100, 610], 14, fill=(0, 170, 80))
    d.rectangle([800, 640, 864, 704], fill=(235, 235, 235), outline=(200, 200, 200))
    d.text((818, 662), "CD", fill=(60, 60, 60))
    # Map: pale with thin roads + a pin
    d.rectangle([24, 680, 500, 860], fill=(238, 242, 235), outline=(210, 215, 205))
    for i in range(6):
        d.line([(24, 700 + i * 28), (500, 680 + i * 30)], fill=(205, 212, 200), width=5)
        d.line([(70 + i * 70, 680), (50 + i * 75, 860)], fill=(215, 220, 210), width=4)
    d.ellipse([245, 750, 275, 790], fill=(220, 60, 50))
    # Ad banner: wide, short, bright with text bars
    d.rectangle([540, 680, 1256, 790], fill=(255, 190, 40))
    for i in range(3):
        d.rectangle([570, 705 + i * 26, 570 + 420 - i * 90, 720 + i * 26],
                    fill=(40, 40, 40))
    buf = io.BytesIO(); img.save(buf, "PNG")
    return buf.getvalue(), hero, thumb


def _iou(a, b):
    ax, ay, aw, ah = a["x"], a["y"], a["w"], a["h"]
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    return inter / max(aw * ah + bw * bh - inter, 1)


def test_detector_finds_photos_rejects_ui_junk():
    data, hero, thumb = synthetic_screenshot()
    cands = photos.detect_screenshot_photos(data)
    suggested = [c for c in cands if c["suggested"]]
    assert any(_iou(c["bbox"], hero) > 0.8 for c in suggested), cands
    assert any(_iou(c["bbox"], thumb) > 0.75 for c in suggested), cands
    # No suggested candidate is the button/avatar/map/ad/text area.
    junk = [(800, 540, 300, 70), (800, 640, 64, 64), (24, 680, 476, 180),
            (540, 680, 716, 110), (800, 330, 300, 200)]
    for c in suggested:
        for j in junk:
            assert _iou(c["bbox"], j) < 0.35, (c, j)
    assert all(0 < c["confidence"] <= 1 for c in cands)


def test_detector_rejects_ocr_text_boxes():
    data, hero, _ = synthetic_screenshot()
    # OCR boxes covering the hero = it is really a text block.
    boxes = [{"x": hero[0] + 10 + i * 90, "y": hero[1] + 20 + j * 90,
              "w": 80, "h": 24, "text": "words here"}
             for i in range(8) for j in range(6)]
    cands = photos.detect_screenshot_photos(data, ocr_boxes=boxes)
    assert not any(c["suggested"] and _iou(c["bbox"], hero) > 0.8
                   for c in cands), cands


@pytest.mark.skipif(not (MEDIA / "image-7c6b3d27.png").exists(),
                    reason="Waleed gallery screenshot not on this machine")
def test_detector_on_waleed_gallery_screenshot():
    data = (MEDIA / "image-7c6b3d27.png").read_bytes()
    cands = [c for c in photos.detect_screenshot_photos(data) if c["suggested"]]
    # 9 photos in the grid (5 top + 4 bottom); allow one miss/merge.
    assert 8 <= len(cands) <= 10, [(c["bbox"], c["confidence"]) for c in cands]
    for c in cands:
        assert c["bbox"]["w"] >= 200 and c["bbox"]["h"] >= 150


@pytest.mark.skipif(not (MEDIA / "image-075c05ce.png").exists(),
                    reason="Waleed listing screenshot not on this machine")
def test_detector_on_waleed_listing_screenshot():
    data = (MEDIA / "image-075c05ce.png").read_bytes()
    cands = [c for c in photos.detect_screenshot_photos(data) if c["suggested"]]
    # Hero + 3 thumbnails; price card / Call button / avatar rejected.
    assert 3 <= len(cands) <= 5, [(c["bbox"], c["confidence"]) for c in cands]
    assert max(c["bbox"]["w"] for c in cands) > 700  # the hero


def test_room_label_classifier_defaults_other():
    assert photos.classify_room_label("Floor plan")[0] == "floor_plan"
    assert photos.classify_room_label("Front elevation")[0] == "front"
    assert photos.classify_room_label("Master bedroom")[0] == "bedroom"
    assert photos.classify_room_label("Kitchen")[0] == "kitchen"
    assert photos.classify_room_label("Attached bath")[0] == "bathroom"
    assert photos.classify_room_label("TV lounge")[0] == "lounge"
    label, conf = photos.classify_room_label("")
    assert label == "other" and conf < 0.5
    assert photos.normalize_room_label("BEDROOM") == "bedroom"
    assert photos.normalize_room_label("garage") is None


def test_cover_scoring_prefers_front_sharp_landscape():
    front = {"room_label": "front", "width": 1600, "height": 1100,
             "blur_score": 900, "included": True}
    big_blurry_bath = {"room_label": "bathroom", "width": 3000, "height": 2000,
                       "blur_score": 40, "included": True}
    plan = {"room_label": "floor_plan", "width": 2000, "height": 1400,
            "blur_score": 1500, "included": True}
    assert photos.cover_score(front) > photos.cover_score(big_blurry_bath)
    assert photos.cover_score(front) > photos.cover_score(plan)
    assert photos.choose_cover([big_blurry_bath, plan, front]) is front


def test_dedupe_clusters_keep_sharpest_not_largest():
    small_sharp = {"id": "a", "phash": "0123456789abcdef", "width": 900,
                   "height": 650, "blur_score": 1600}
    big_blurry = {"id": "b", "phash": "0123456789abcdee", "width": 2400,
                  "height": 1700, "blur_score": 45}
    other = {"id": "c", "phash": "fedcba9876543210", "width": 1200,
             "height": 900, "blur_score": 800}
    kept, dropped = photos.dedupe_clusters([big_blurry, small_sharp, other])
    assert [k["id"] for k in kept] == ["a", "c"] or \
        sorted(k["id"] for k in kept) == ["a", "c"]
    assert [d["id"] for d in dropped] == ["b"]


def test_auto_order_label_rank_cover_first():
    items = [
        {"id": "bath", "room_label": "bathroom", "sort_order": 0},
        {"id": "plan", "room_label": "floor_plan", "sort_order": 1},
        {"id": "bed", "room_label": "bedroom", "sort_order": 2},
        {"id": "front", "room_label": "front", "sort_order": 3},
        {"id": "lounge", "room_label": "lounge", "sort_order": 4},
    ]
    ordered = photos.auto_order(items, cover_id="lounge")
    assert [i["id"] for i in ordered] == \
        ["lounge", "front", "bed", "bath", "plan"]


# ---------------- API level ----------------

SHOT_TEXT = ("5 Marla House for Sale in DHA Lahore\nPrice: PKR 1.5 Crore\n"
             "3 bedrooms\nBathrooms: 2")


def _upload_screenshots(client, headers, files, texts, crops=None):
    data = {"ocr_texts": json.dumps(texts)}
    if crops is not None:
        data["accepted_crops"] = json.dumps(crops)
    return client.post("/api/extract/screenshots-upload", headers=headers,
                       files=[("files", f) for f in files], data=data)


def test_screenshots_upload_saves_photos_rights_unknown(client):
    headers, _ = register(client, "ShotPhotos")
    data, hero, thumb = synthetic_screenshot()
    r = _upload_screenshots(client, headers,
                            [("shot.png", data, "image/png")], [SHOT_TEXT])
    assert r.status_code == 200, r.text
    body = r.json()
    imgs = body["property"]["images"]
    assert len(imgs) >= 2, body
    assert all(i["source"] == "screenshot" for i in imgs)
    assert all(i["rights_status"] == "unknown" for i in imgs)
    assert all(i["source_bbox"].get("w") for i in imgs)
    assert all(i["room_label"] in photos.ROOM_LABELS for i in imgs)
    assert body["screenshots"]["photos_saved"] == len(imgs)
    assert sum(1 for i in imgs if i["is_main"]) == 1


def test_screenshots_upload_reviewed_crops_and_reject_all(client):
    headers, _ = register(client, "ShotReview")
    data, hero, thumb = synthetic_screenshot()
    # User kept only the thumb, adjusted its crop slightly.
    crops = [{"screenshot_index": 0,
              "bbox": {"x": thumb[0] + 5, "y": thumb[1] + 5,
                       "w": thumb[2] - 10, "h": thumb[3] - 10},
              "confidence": 0.9}]
    r = _upload_screenshots(client, headers,
                            [("shot.png", data, "image/png")], [SHOT_TEXT],
                            crops=crops)
    assert r.status_code == 200, r.text
    imgs = r.json()["property"]["images"]
    assert len(imgs) == 1
    assert imgs[0]["source_bbox"]["x"] == thumb[0] + 5
    # Rejecting every crop saves no photos but keeps the details.
    r2 = _upload_screenshots(client, headers,
                             [("shot.png", data, "image/png")], [SHOT_TEXT],
                             crops=[])
    assert r2.status_code == 200, r2.text
    assert r2.json()["property"]["images"] == []


def test_gallery_only_screenshot_still_saves_photos(client):
    headers, _ = register(client, "ShotGalleryOnly")
    data, _, _ = synthetic_screenshot()
    r = _upload_screenshots(client, headers,
                            [("shot.png", data, "image/png")], [""])
    assert r.status_code == 200, r.text
    prop = r.json()["property"]
    assert len(prop["images"]) >= 2
    # No details invented for a photo-only screenshot.
    assert not (prop["fields"].get("price_amount") or {}).get("value")


def test_detect_endpoint_returns_review_candidates(client):
    headers, _ = register(client, "ShotDetect")
    data, hero, _ = synthetic_screenshot()
    r = client.post("/api/extract/screenshot-photos/detect", headers=headers,
                    files=[("files", ("shot.png", data, "image/png"))])
    assert r.status_code == 200, r.text
    shots = r.json()["screenshots"]
    assert shots[0]["width"] == 1280
    cands = shots[0]["candidates"]
    assert any(c["suggested"] and _iou(c["bbox"], hero) > 0.8 for c in cands)
    assert all(c["thumb_data_url"].startswith("data:image/") for c in cands)


def _jpeg(img):
    buf = io.BytesIO(); img.save(buf, "JPEG", quality=92); return buf.getvalue()


def _make_property(client, headers):
    r = client.post("/api/extract/manual", headers=headers, json={
        "fields": {"title": "Photo arrange house", "price_amount": 100}})
    assert r.status_code == 200, r.text
    return r.json()["property"]["id"]


def test_upload_dedupe_keeps_sharpest_and_transfers_caption(client):
    headers, _ = register(client, "DedupeSharp")
    pid = _make_property(client, headers)
    sharp = _photo(900, 650, seed=11)
    blurry_big = sharp.resize((1800, 1300)).filter(ImageFilter.GaussianBlur(6))
    r = client.post(f"/api/properties/{pid}/images", headers=headers,
                    files=[("files", ("a.jpg", _jpeg(blurry_big), "image/jpeg"))])
    assert r.status_code == 200, r.text
    first = r.json()["images"][0]
    r = client.patch(f"/api/images/{first['id']}", headers=headers,
                     json={"caption": "Front view", "is_main": True})
    assert r.status_code == 200, r.text
    r = client.post(f"/api/properties/{pid}/images", headers=headers,
                    files=[("files", ("b.jpg", _jpeg(sharp), "image/jpeg"))])
    assert r.status_code == 200, r.text
    imgs = client.get(f"/api/properties/{pid}/images",
                      headers=headers).json()
    assert len(imgs) == 1, imgs  # duplicate removed, sharpest kept
    assert imgs[0]["width"] == 900
    assert imgs[0]["caption"] == "Front view"      # transferred
    assert imgs[0]["room_label"] == "front"        # transferred/classified
    assert imgs[0]["is_main"] is True              # transferred


def test_relabel_and_manual_order_flag(client):
    headers, _ = register(client, "Relabel")
    pid = _make_property(client, headers)
    files = [("files", (f"{n}.jpg", _jpeg(_photo(800, 600, seed=s)),
                        "image/jpeg"))
             for n, s in (("one", 21), ("two", 33))]
    r = client.post(f"/api/properties/{pid}/images", headers=headers,
                    files=files)
    assert r.status_code == 200, r.text
    imgs = client.get(f"/api/properties/{pid}/images", headers=headers).json()
    assert len(imgs) == 2
    # Relabel second as front -> auto order puts it first (not manual yet).
    r = client.patch(f"/api/images/{imgs[1]['id']}", headers=headers,
                     json={"room_label": "front"})
    assert r.status_code == 200, r.text
    assert r.json()["room_label"] == "front"
    assert r.json()["room_label_confidence"] == 1.0
    imgs = client.get(f"/api/properties/{pid}/images", headers=headers).json()
    assert imgs[0]["room_label"] == "front"
    # Bad label rejected.
    r = client.patch(f"/api/images/{imgs[0]['id']}", headers=headers,
                     json={"room_label": "swimming pool"})
    assert r.status_code == 400
    # Manual reorder sets the flag; later relabel must not re-order.
    ids = [i["id"] for i in reversed(imgs)]
    r = client.post("/api/images/reorder", headers=headers,
                    json={"property_id": pid, "ordered_ids": ids})
    assert r.status_code == 200, r.text
    prop = client.get(f"/api/properties/{pid}", headers=headers).json()
    assert prop["manual_photo_order"] is True
    r = client.patch(f"/api/images/{ids[1]}", headers=headers,
                     json={"room_label": "front"})
    assert r.status_code == 200, r.text
    imgs = client.get(f"/api/properties/{pid}/images", headers=headers).json()
    assert [i["id"] for i in imgs] == ids  # manual order preserved


def test_arrange_endpoint_chooses_cover(client):
    headers, _ = register(client, "ArrangeCover")
    pid = _make_property(client, headers)
    bath = _photo(1600, 1100, seed=41).filter(ImageFilter.GaussianBlur(4))
    front = _photo(1200, 850, seed=43)
    r = client.post(f"/api/properties/{pid}/images", headers=headers, files=[
        ("files", ("bath.jpg", _jpeg(bath), "image/jpeg")),
        ("files", ("front.jpg", _jpeg(front), "image/jpeg"))])
    assert r.status_code == 200, r.text
    imgs = client.get(f"/api/properties/{pid}/images", headers=headers).json()
    by_w = {i["width"]: i for i in imgs}
    client.patch(f"/api/images/{by_w[1600]['id']}", headers=headers,
                 json={"room_label": "bathroom"})
    client.patch(f"/api/images/{by_w[1200]['id']}", headers=headers,
                 json={"room_label": "front"})
    r = client.post(f"/api/properties/{pid}/photos/arrange",
                    headers=headers, json={})
    assert r.status_code == 200, r.text
    imgs = r.json()["images"]
    main = next(i for i in imgs if i["is_main"])
    assert main["room_label"] == "front"
    assert imgs[0]["id"] == main["id"]


def test_detector_without_opencv_and_full_bleed(monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "cv2", None)
    data, hero, thumb = synthetic_screenshot()
    cands = [c for c in photos.detect_screenshot_photos(data)
             if c["suggested"]]
    assert any(_iou(c["bbox"], hero) > 0.8 for c in cands), cands
    # Full-bleed photo screenshot: the whole frame is the photo.
    buf = io.BytesIO()
    _photo(900, 620, seed=5).save(buf, "JPEG", quality=90)
    cands = [c for c in photos.detect_screenshot_photos(buf.getvalue())
             if c["suggested"]]
    assert len(cands) == 1
    assert cands[0]["bbox"]["w"] >= 850 and cands[0]["bbox"]["h"] >= 570
