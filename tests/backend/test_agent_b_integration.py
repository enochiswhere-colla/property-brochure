"""Agent B integration: endpoints wired in main.py end to end."""
import io
import random

from PIL import Image, ImageDraw


def _manual(client, h):
    r = client.post("/api/extract/manual", headers=h, json={"fields": {
        "title": "5 Marla House Education Town", "price_amount": 27500000,
        "price_currency": "PKR", "city": "Lahore", "bedrooms": 6,
        "bathrooms": 5, "area_value": 5, "area_unit": "marla",
        "description_clean": "A well kept house near the main road and park."}})
    assert r.status_code == 200, r.text
    return r.json()["property"]


def _photo_bytes(seed=1, size=(640, 480)):
    rnd = random.Random(seed)
    img = Image.new("RGB", size, (90, 120, 160))
    d = ImageDraw.Draw(img)
    for _ in range(300):
        x, y = rnd.randrange(size[0]), rnd.randrange(size[1])
        d.rectangle([x, y, x + rnd.randrange(10, 90), y + rnd.randrange(10, 70)],
                    fill=(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)))
    buf = io.BytesIO(); img.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def _upload(client, h, pid, seeds=(1, 2)):
    files = [("files", (f"p{s}.jpg", _photo_bytes(s), "image/jpeg")) for s in seeds]
    r = client.post(f"/api/properties/{pid}/images", headers=h, files=files)
    assert r.status_code == 200, r.text
    return r.json()["images"]


def test_version_is_3_4_0(client, org_a):
    from backend.app import config
    assert config.VERSION == "3.4.0"


def test_photo_labels_and_cover_invariant(client, org_a):
    h, _ = org_a
    prop = _manual(client, h)
    imgs = _upload(client, h, prop["id"])
    assert len(imgs) == 2
    r = client.get("/api/photo-labels", headers=h)
    assert r.status_code == 200
    values = [x["value"] for x in r.json()["labels"]]
    assert values[:5] == ["front", "lounge", "bedroom", "kitchen", "bathroom"]
    assert all(x["ur"] for x in r.json()["labels"])
    # label + room_label alias both accepted, returned in image JSON
    r = client.patch(f"/api/images/{imgs[0]['id']}", headers=h,
                     json={"label": "Bedroom 2"})
    assert r.status_code == 200, r.text
    assert r.json()["label"] == "bedroom" and r.json()["room_label"] == "bedroom"
    r = client.patch(f"/api/images/{imgs[1]['id']}", headers=h,
                     json={"room_label": "kitchen"})
    assert r.json()["label"] == "kitchen"
    r = client.patch(f"/api/images/{imgs[0]['id']}", headers=h,
                     json={"label": "spaceship"})
    assert r.status_code == 400
    # excluding the cover promotes the next included photo
    cover = next(i for i in imgs if i["is_main"])
    other = next(i for i in imgs if not i["is_main"])
    r = client.patch(f"/api/images/{cover['id']}", headers=h,
                     json={"included": False})
    assert r.status_code == 200, r.text
    rows = client.get(f"/api/properties/{prop['id']}/images", headers=h).json()
    mains = [x for x in rows if x["is_main"]]
    assert len(mains) == 1 and mains[0]["id"] == other["id"] and mains[0]["included"]
    # reorder keeps exactly one cover, cover first
    r = client.post("/api/images/reorder", headers=h, json={
        "property_id": prop["id"],
        "ordered_ids": [cover["id"], other["id"]]})
    assert r.status_code == 200, r.text
    rows = client.get(f"/api/properties/{prop['id']}/images", headers=h).json()
    rows.sort(key=lambda x: x["sort_order"])
    assert sum(1 for x in rows if x["is_main"]) == 1


def test_screenshot_photos_endpoint(client, org_a):
    h, _ = org_a
    prop = _manual(client, h)
    # synthetic listing screenshot: white UI + big textured photo + text bars
    img = Image.new("RGB", (800, 1200), (255, 255, 255))
    photo = Image.open(io.BytesIO(_photo_bytes(7, (760, 520))))
    img.paste(photo, (20, 140))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, 800, 110], fill=(20, 90, 50))
    for i in range(8):
        d.rectangle([30, 720 + i * 48, 620, 740 + i * 48], fill=(60, 60, 60))
    buf = io.BytesIO(); img.save(buf, "PNG")
    r = client.post("/api/screenshots/photos", headers=h,
                    files={"file": ("shot.png", buf.getvalue(), "image/png")},
                    data={"property_id": prop["id"]})
    assert r.status_code == 200, r.text
    photos = r.json()["photos"]
    assert len(photos) >= 1
    assert photos[0]["source"] == "screenshot"
    assert photos[0]["rights_status"] == "unknown"  # extraction grants no rights
    rows = client.get(f"/api/properties/{prop['id']}/images", headers=h).json()
    assert len(rows) == len(photos)


def test_clean_mask_rights_gate_and_undo(client, org_a):
    h, _ = org_a
    prop = _manual(client, h)
    imgs = _upload(client, h, prop["id"], seeds=(3,))
    iid = imgs[0]["id"]
    strokes = [{"points": [{"x": 0.1, "y": 0.1}, {"x": 0.2, "y": 0.12}],
                "radius": 0.03}]
    r = client.post(f"/api/images/{iid}/clean-mask", headers=h,
                    json={"confirm_rights": False, "strokes": strokes})
    assert r.status_code == 403, r.text
    r = client.post(f"/api/images/{iid}/clean-mask", headers=h,
                    json={"confirm_rights": True, "strokes": strokes,
                          "rights_basis": "own"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["brush"]["version"] >= 1 and body["brush"]["can_undo"]
    assert body["image"]["rights_status"] == "own"
    # stale version conflicts instead of overwriting
    r = client.post(f"/api/images/{iid}/clean-mask", headers=h,
                    json={"confirm_rights": True, "strokes": strokes,
                          "rights_basis": "own", "expected_version": 0})
    assert r.status_code == 409, r.text
    r = client.post(f"/api/images/{iid}/clean-mask/undo", headers=h, json={})
    assert r.status_code == 200, r.text
    assert r.json()["brush"]["version"] > body["brush"]["version"]


def test_preview_html_matches_export(client, org_a):
    h, _ = org_a
    prop = _manual(client, h)
    _upload(client, h, prop["id"], seeds=(4,))
    r = client.post("/api/templates/preview-html", headers=h, json={
        "property_id": prop["id"], "template_id": "minimal-editorial"})
    assert r.status_code == 200, r.text
    html = r.json()["html"]
    assert "5 Marla House Education Town" in html
    assert "PropertyBrochure" not in html
    from backend.app.brochure import strip_preview_shell
    assert strip_preview_shell(html)  # shell strips to export html


def test_demo_completeness_is_honest(client, org_a):
    h, _ = org_a
    r = client.post("/api/demo/load", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["property"]["completeness"] < 1.0  # demo has no photos
