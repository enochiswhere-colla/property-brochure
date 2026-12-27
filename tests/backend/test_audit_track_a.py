"""Audit track A regressions (2026-12-26): parser performance, IPv6 /
numeric-host URL validation, image order/main integrity, stale brochure
render, field/status validation, malformed brochure settings, snapshot
logo 403, restore validation/settings/counts, transparent images,
AI-status crash, password caps."""
import io
import json
import time
import zipfile

import pytest
from PIL import Image

from conftest import register
from app import extraction
from app.parser import parse_text


def make_property(client, headers, **fields):
    base = {"title": "5 Marla House DHA Lahore", "category": "house",
            "purpose": "sale", "price_amount": 15000000,
            "price_currency": "PKR", "city": "Lahore", "area_name": "DHA",
            "area_value": 5, "area_unit": "marla", "bedrooms": 3,
            "bathrooms": 2}
    base.update(fields)
    r = client.post("/api/extract/manual", headers=headers,
                    json={"fields": base, "features": ["Garden"]})
    assert r.status_code == 200, r.text
    return r.json()["property"]


def png_bytes(color=(200, 50, 50), size=(800, 600), mode="RGB"):
    buf = io.BytesIO()
    Image.new(mode, size, color).save(buf, "PNG")
    return buf.getvalue()


def upload(client, headers, prop_id, data, name="p.png"):
    return client.post(f"/api/properties/{prop_id}/images", headers=headers,
                       files=[("files", (name, data, "image/png"))])


# ---------- parser performance ----------
def test_parser_long_repeated_text_is_not_quadratic():
    chunk = ("5 Marla house for sale in DHA Lahore. 3 bedrooms, 2 bathrooms, "
             "1 kitchen, 2 floors. Price 1.5 crore. ")
    text = chunk * 4000  # ~460 KB of repeated listing text
    start = time.time()
    out = parse_text(text)
    elapsed = time.time() - start
    assert elapsed < 10, f"parse_text took {elapsed:.1f}s on repeated text"
    fields = out["fields"] if isinstance(out, dict) else {}
    assert fields.get("bedrooms", {}).get("value") == 3


def test_parser_room_assignment_semantics_kept():
    out = parse_text("Bedrooms: 4, bathrooms 3. 2 kitchens and 1 lounge.")
    f = out["fields"]
    assert f["bedrooms"]["value"] == 4
    assert f["bathrooms"]["value"] == 3
    assert f["kitchens"]["value"] == 2


# ---------- URL validation ----------
def test_public_ipv6_url_accepted_with_brackets():
    u = extraction.normalize_url_syntax(
        "https://[2606:4700:4700::1111]:443/listing/12345")
    assert u.startswith("https://[2606:4700:4700::1111]:443/")


@pytest.mark.parametrize("url", [
    "https://[::1]/x",
    "https://[fe80::1]/x",
    "https://[::ffff:127.0.0.1]/x",
    "https://127.1/x",
    "https://0177.0.0.1/x",
    "https://0x7f.0.0.1/x",
    "https://2130706433/x",
])
def test_private_and_numeric_host_forms_rejected(url):
    with pytest.raises(extraction.SSRFError):
        extraction.normalize_url_syntax(url)


# ---------- image order / main ----------
def test_delete_main_then_upload_keeps_main_and_unique_order(client):
    headers, _ = register(client, "ImgOrg")
    prop = make_property(client, headers)
    ids = []
    for i, color in enumerate([(255, 0, 0), (0, 255, 0), (0, 0, 255)]):
        r = upload(client, headers, prop["id"], png_bytes(color))
        assert r.status_code == 200, r.text
        ids.append(r.json()["images"][0]["id"])
    assert client.delete(f"/api/images/{ids[0]}",
                         headers=headers).status_code == 200
    r = upload(client, headers, prop["id"], png_bytes((255, 255, 0)))
    assert r.status_code == 200, r.text
    imgs = client.get(f"/api/properties/{prop['id']}/images",
                      headers=headers).json()
    orders = [im["sort_order"] for im in imgs]
    assert len(orders) == len(set(orders)), orders
    assert sum(1 for im in imgs if im["is_main"]) == 1


def test_reorder_partial_list_has_no_collisions(client):
    headers, _ = register(client, "ReorderOrg")
    prop = make_property(client, headers)
    ids = []
    for color in [(255, 0, 0), (0, 255, 0), (0, 0, 255)]:
        r = upload(client, headers, prop["id"], png_bytes(color))
        ids.append(r.json()["images"][0]["id"])
    r = client.post("/api/images/reorder", headers=headers, json={
        "property_id": prop["id"], "ordered_ids": [ids[2], ids[2], "nope"]})
    assert r.status_code == 200, r.text
    imgs = client.get(f"/api/properties/{prop['id']}/images",
                      headers=headers).json()
    orders = sorted(im["sort_order"] for im in imgs)
    assert orders == [0, 1, 2]
    assert min(imgs, key=lambda im: im["sort_order"])["id"] == ids[2]


# ---------- property patch validation ----------
def test_patch_rejects_bad_status_and_list_value_and_extra_keys(client):
    headers, _ = register(client, "PatchOrg")
    prop = make_property(client, headers)
    r = client.patch(f"/api/properties/{prop['id']}", headers=headers,
                     json={"status": "banana"})
    assert r.status_code == 400, r.text
    r = client.patch(f"/api/properties/{prop['id']}", headers=headers,
                     json={"fields": {"city": {"value": ["Lahore"]}}})
    assert r.status_code == 400, r.text
    r = client.patch(f"/api/properties/{prop['id']}", headers=headers,
                     json={"fields": {"city": {"value": "Karachi",
                                               "evil": 1,
                                               "confidence": 5}}})
    assert r.status_code == 200, r.text
    city = r.json()["fields"]["city"]
    assert city["value"] == "Karachi"
    assert "evil" not in city
    assert city["confidence"] == 1.0


# ---------- brochure settings / snapshot ----------
def test_malformed_brochure_settings_do_not_500(client):
    headers, _ = register(client, "MalformedOrg")
    prop = make_property(client, headers)
    r = client.post("/api/brochures", headers=headers, json={
        "property_id": prop["id"],
        "settings": {"colors": "red", "blocks": "cover",
                     "contact_visibility": "all",
                     "title_override": {"x": 1},
                     "description_override": ["nope"],
                     "profile_snapshot": {
                         "name": "Other Co",
                         "logo_path": "orgs/OTHERORG/logos/logo.png",
                         "phones": "0300-1234567"}}})
    assert r.status_code == 200, r.text
    bid = r.json()["id"]
    r = client.get(f"/api/brochures/{bid}/html", headers=headers)
    assert r.status_code == 200, r.text


def test_same_profile_patch_refreshes_snapshot_and_clears_render(client):
    headers, _ = register(client, "SnapOrg")
    prop = make_property(client, headers)
    prof = client.post("/api/profiles", headers=headers,
                       json={"name": "Org"}).json()
    b = client.post("/api/brochures", headers=headers, json={
        "property_id": prop["id"], "profile_id": prof["id"]}).json()
    # Simulate a rendered PDF, then rename the profile and re-apply it.
    from app import db as db_mod, models
    with db_mod.SessionLocal() as s:
        row = s.get(models.Brochure, b["id"])
        row.rendered = {"pdf": ["orgs/x/brochures/y/brochure-pdf.pdf"]}
        s.commit()
    client.put(f"/api/profiles/{prof['id']}", headers=headers,
               json={"name": "Renamed Co"})
    r = client.patch(f"/api/brochures/{b['id']}", headers=headers,
                     json={"profile_id": prof["id"]})
    assert r.status_code == 200, r.text
    assert r.json()["settings"]["profile_snapshot"]["name"] == "Renamed Co"
    assert not r.json().get("rendered")


# ---------- restore ----------
def _zip_payload(payload):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("data.json", json.dumps(payload))
    return buf.getvalue()


def test_restore_malformed_payload_is_400_not_500(client):
    headers, _ = register(client, "RestoreBadOrg")
    data = _zip_payload({"profiles": [],
                         "properties": [{"id": "p1", "fields": []}],
                         "images": ["bad"], "brochures": []})
    r = client.post("/api/restore", headers=headers,
                    files=[("file", ("b.zip", data, "application/zip"))])
    assert r.status_code == 400, r.text


def test_restore_applies_settings_and_reports_counts(client):
    ha, _ = register(client, "RestoreSrc")
    hb, _ = register(client, "RestoreDst")
    prop = make_property(client, ha)
    client.put("/api/settings", headers=ha,
               json={"language": "ur", "theme": "dark"})
    export = client.get("/api/export", headers=ha)
    assert export.status_code == 200, export.text
    r = client.post("/api/restore", headers=hb, files=[
        ("file", ("b.zip", export.content, "application/zip"))])
    assert r.status_code == 200, r.text
    assert r.json()["properties"] == 1
    settings = client.get("/api/settings", headers=hb).json()
    assert settings["language"] == "ur"
    assert settings["theme"] == "dark"
    props = client.get("/api/properties", headers=hb).json()
    assert len(props) == 1 and props[0]["id"] != prop["id"]


# ---------- transparent images ----------
def test_transparent_image_composites_on_white(tmp_path):
    from app.images import process_image
    data = png_bytes((255, 0, 0, 0), size=(400, 300), mode="RGBA")
    result = process_image(data, tmp_path, "t1")
    with Image.open(result["optimized"]) as img:
        px = img.convert("RGB").getpixel((5, 5))
    assert px[0] > 240 and px[1] > 240 and px[2] > 240, px


# ---------- AI status crash ----------
def test_ai_status_survives_engine_failure(monkeypatch):
    from app import watermark_service as wm
    from app.watermark import ai as wm_ai

    def boom():
        raise RuntimeError("engine exploded")

    monkeypatch.setattr(wm_ai, "ai_status", boom)
    out = wm.ai_status()
    assert out["model_ready"] is False
    assert out["migan_ready"] is False


# ---------- auth caps ----------
def test_login_password_length_capped(client):
    r = client.post("/api/auth/login", json={
        "email": "someone@example.com", "password": "x" * 5000})
    assert r.status_code == 422, r.text
