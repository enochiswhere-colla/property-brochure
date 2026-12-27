"""Agent B Track WATERMARK: versioned before/after, undo both ways,
manual brush, race/cancel/duplicate fixes. Synthetic files only."""
import io
import os
import time
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from PIL import Image, ImageDraw

from app import config, models
from app import watermark_service as wm
from app.db import SessionLocal


def _jpeg(color=(200, 210, 220), size=(400, 300), logo=True):
    img = Image.new("RGB", size, color)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 200, size[0], size[1]], fill=(90, 160, 80))
    if logo:
        d.rectangle([280, 240, 390, 290], fill=(20, 55, 120))
        d.text((290, 255), "OLD CO", fill=(255, 255, 255))
    buf = io.BytesIO(); img.save(buf, "JPEG", quality=92)
    return buf.getvalue()


def seed(org_data, *, status="cleaned", rights="own", cleaned=True,
         damaged=False):
    org_id = org_data["org"]["id"] if "org" in org_data else org_data["user"]["org_id"]
    user_id = org_data["user"]["id"]
    base = config.DATA_DIR / "orgs" / org_id / "images" / "seed"
    base.mkdir(parents=True, exist_ok=True)
    stamp = f"{int(time.time()*1000)}-{os.urandom(3).hex()}"
    working = base / f"{stamp}-working.jpg"      # cropped working copy
    original = base / f"{stamp}-original.jpg"    # uncropped original
    cleaned_p = base / f"{stamp}-working-cleaned.jpg"
    working.write_bytes(_jpeg())
    original.write_bytes(_jpeg(size=(800, 600)))
    if cleaned:
        cleaned_p.write_bytes(_jpeg(logo=False))
    rel = lambda p: str(p.resolve().relative_to(config.DATA_DIR.resolve()))
    with SessionLocal() as db:
        prop = models.Property(org_id=org_id, fields={}, status="review")
        db.add(prop); db.flush()
        im = models.PropertyImage(
            org_id=org_id, property_id=prop.id, file_path=rel(working),
            original_path=rel(original), width=400, height=300,
            clean_status=status, clean_confidence=0.9, clean_method="fast",
            cleaned_path=rel(cleaned_p) if cleaned else None,
            clean_progress=1.0, rights_status=rights,
            rights_confirmed_at=(datetime.now(timezone.utc)
                                 if rights != "unknown" else None),
            rights_confirmed_by=user_id if rights != "unknown" else None,
            clean_updated_at=datetime.now(timezone.utc),
            content_hash=wm.content_hash_of(working.read_bytes()),
            wm_evidence=({"clean_gate": {"damage_gate_pass": False,
                                         "damaged": True, "usable": False}}
                         if damaged else
                         {"clean_gate": {"damage_gate_pass": True,
                                         "damaged": False, "usable": True,
                                         "verified_clean": True}}),
            clean_error_code="damaged_not_usable" if damaged else "")
        db.add(im); db.commit()
        return {"id": im.id, "property_id": prop.id, "org_id": org_id,
                "user_id": user_id, "working": working,
                "original": original, "cleaned": cleaned_p}


def status(client, headers, image_id):
    r = client.get(f"/api/images/{image_id}/clean-status", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


# --- versioned before/after, same crop basis -------------------------------
def test_versioned_urls_and_working_before(client, org_a):
    headers, data = org_a
    s = seed(data)
    st = status(client, headers, s["id"])
    img = st["image"]
    assert "?v=" in img["cleaned_url"], img["cleaned_url"]
    assert "?v=" in st["cleaned_url"]
    # Before = working (cropped) file, not the uncropped original.
    before = img.get("working_url") or img.get("before_url")
    assert before and "working-file" in before and "?v=" in before
    r = client.get(before, headers=headers)
    assert r.status_code == 200 and r.content == s["working"].read_bytes()
    # Re-clean overwrites the same path: the version must change.
    old_url = img["cleaned_url"]
    s["cleaned"].write_bytes(_jpeg(color=(1, 2, 3), logo=False))
    os.utime(s["cleaned"], ns=(time.time_ns() + 2_000_000_000,) * 2)
    img2 = status(client, headers, s["id"])["image"]
    assert img2["cleaned_url"] != old_url


# --- undo both directions ---------------------------------------------------
def test_undo_both_directions(client, org_a):
    headers, data = org_a
    s = seed(data, status="cleaned")
    r = client.post(f"/api/images/{s['id']}/keep-original", headers=headers,
                    json={})
    assert r.status_code == 200 and r.json()["status"] == "kept_original"
    r = client.post(f"/api/images/{s['id']}/use-cleaned", headers=headers,
                    json={})
    assert r.status_code == 200 and r.json()["status"] == "cleaned"


def test_damaged_fast_still_unusable(client, org_a):
    headers, data = org_a
    s = seed(data, status="kept_original", damaged=True)
    r = client.post(f"/api/images/{s['id']}/use-cleaned", headers=headers,
                    json={})
    assert r.status_code == 409
    assert r.json()["code"] == "damaged_not_usable"


# --- manual brush -----------------------------------------------------------
BRUSH = {"strokes": [{"points": [[0.72, 0.82], [0.85, 0.88], [0.96, 0.95]],
                      "radius": 0.09}]}


def test_manual_brush_rights_gated(client, org_a):
    headers, data = org_a
    s = seed(data, status="flagged", rights="unknown", cleaned=False)
    r = client.post(f"/api/images/{s['id']}/manual-clean", headers=headers,
                    json=BRUSH)
    assert r.status_code == 409 and r.json()["code"] == "rights_needed"


def test_manual_brush_cleans_and_keeps_original(client, org_a):
    headers, data = org_a
    s = seed(data, status="flagged", rights="own", cleaned=False)
    before_working = s["working"].read_bytes()
    before_original = s["original"].read_bytes()
    r = client.post(f"/api/images/{s['id']}/manual-clean", headers=headers,
                    json=BRUSH)
    assert r.status_code == 200, r.text
    body = r.json()
    # Never false-clean: manual result waits for human accept.
    assert body["status"] == "flagged"
    assert body["image"]["cleaned_url"] and "?v=" in body["image"]["cleaned_url"]
    assert s["working"].read_bytes() == before_working
    assert s["original"].read_bytes() == before_original
    cleaned = Image.open(io.BytesIO(
        client.get(body["image"]["cleaned_url"], headers=headers).content))
    # Painted logo corner changed away from the dark-blue logo fill.
    px = cleaned.convert("RGB").getpixel((350, 270))
    assert not (px[2] > 90 and px[0] < 60), px
    r = client.post(f"/api/images/{s['id']}/use-cleaned", headers=headers,
                    json={})
    assert r.status_code == 200 and r.json()["status"] == "cleaned"


def test_manual_brush_rejects_empty_and_huge(client, org_a):
    headers, data = org_a
    s = seed(data, status="flagged", rights="own", cleaned=False)
    r = client.post(f"/api/images/{s['id']}/manual-clean", headers=headers,
                    json={"strokes": []})
    assert r.status_code == 422
    huge = {"strokes": [{"points": [[x / 10, y / 10] for y in range(11)
                                     for x in range(11)], "radius": 0.25}]}
    r = client.post(f"/api/images/{s['id']}/manual-clean", headers=headers,
                    json=huge)
    assert r.status_code == 422


# --- duplicate enqueue + cancel ---------------------------------------------
def test_duplicate_enqueue_same_job_and_cancel_resets(client, org_a):
    headers, data = org_a
    s = seed(data, status="cleaned")
    with SessionLocal() as db:
        user = db.get(models.User, s["user_id"])
        im = db.get(models.PropertyImage, s["id"])
        j1 = wm.enqueue_clean(db, user, im, force=True)
        j2 = wm.enqueue_clean(db, user, im, force=True)
        assert j1 is not None and j2 is not None and j1.id == j2.id
        queued = [j for j in db.query(models.Job).filter_by(
            kind="clean", status="queued").all()
            if (j.payload or {}).get("image_id") == s["id"]]
        assert len(queued) == 1
    r = client.post(f"/api/images/{s['id']}/clean/cancel", headers=headers,
                    json={})
    assert r.status_code == 200, r.text
    # Back to the pre-job choice, not stuck pending/cleaning.
    assert r.json()["status"] == "cleaned"
    assert status(client, headers, s["id"])["status"] == "cleaned"


def test_generic_job_cancel_resets_cleaning_status(client, org_a):
    headers, data = org_a
    s = seed(data, status="none", cleaned=False)
    with SessionLocal() as db:
        user = db.get(models.User, s["user_id"])
        im = db.get(models.PropertyImage, s["id"])
        job = wm.enqueue_clean(db, user, im, force=True)
        job_id = job.id
    r = client.post(f"/api/jobs/{job_id}/cancel", headers=headers, json={})
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert status(client, headers, s["id"])["status"] == "none"


def test_auto_enqueue_respects_kept_original(client, org_a):
    headers, data = org_a
    s = seed(data, status="kept_original")
    with SessionLocal() as db:
        user = db.get(models.User, s["user_id"])
        im = db.get(models.PropertyImage, s["id"])
        assert wm.enqueue_clean(db, user, im, force=False) is None
        db.refresh(im)
        assert im.clean_status == "kept_original"


# --- mid-job races ------------------------------------------------------------
def _run_job_with_detect(client, org_a, monkeypatch, mutate):
    headers, data = org_a
    s = seed(data, status="none", cleaned=False)
    monkeypatch.setattr(wm, "classify_and_store", lambda db, image, bgr: {
        "status": "watermarked", "class": "platform", "confidence": 0.9,
        "user_set": False, "_detection": None,
        "evidence": {"detection_confidence": 0.9, "regions": [],
                     "coverage": 0.05, "verified_regions": [{"x": 1}]}})

    def fake_detect(bgr, prefer, allow, logo_template=None, detection=None):
        mutate(s)
        return {"detected": True, "confidence": 0.95, "coverage": 0.05,
                "regions": [{"type": "text"}], "method": "fast",
                "cleaned_bgr": np.full_like(bgr, 180),
                "logo_found": False, "logo_locations": [],
                "verified_clean": True, "damage_gate_pass": True}
    monkeypatch.setattr(wm, "_detect_and_clean", fake_detect)
    with SessionLocal() as db:
        user = db.get(models.User, s["user_id"])
        im = db.get(models.PropertyImage, s["id"])
        job = wm.enqueue_clean(db, user, im, force=True)
        job.status = "running"; db.commit()
        wm.run_clean_job(db, job)
        db.refresh(job); db.refresh(im)
        return s, job.status, im.clean_status, im.clean_error_code, \
            bool(im.cleaned_path)


def test_mid_job_rights_revoke_not_overwritten(client, org_a, monkeypatch):
    def revoke(s):
        with SessionLocal() as db:
            im = db.get(models.PropertyImage, s["id"])
            im.rights_status = "unknown"
            im.rights_confirmed_at = None; im.rights_confirmed_by = None
            db.commit()
    s, job_status, clean_status, code, has_cleaned = \
        _run_job_with_detect(client, org_a, monkeypatch, revoke)
    assert clean_status == "flagged" and code == "rights_needed"


def test_mid_job_keep_original_respected(client, org_a, monkeypatch):
    def keep(s):
        with SessionLocal() as db:
            im = db.get(models.PropertyImage, s["id"])
            im.clean_status = "kept_original"
            im.clean_updated_at = datetime.now(timezone.utc) + timedelta(seconds=5)
            db.commit()
    s, job_status, clean_status, code, has_cleaned = \
        _run_job_with_detect(client, org_a, monkeypatch, keep)
    assert clean_status == "kept_original"
    assert has_cleaned  # candidate kept for Use-cleaned undo


def test_mid_job_cancel_resets_status(client, org_a, monkeypatch):
    def cancel(s):
        with SessionLocal() as db:
            for j in db.query(models.Job).filter_by(kind="clean").all():
                if (j.payload or {}).get("image_id") == s["id"]:
                    j.cancel_requested = True
            db.commit()
    s, job_status, clean_status, code, has_cleaned = \
        _run_job_with_detect(client, org_a, monkeypatch, cancel)
    assert job_status == "cancelled"
    assert clean_status not in ("pending", "cleaning")
