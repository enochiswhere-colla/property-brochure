"""Agent B SPEED+BUTTONS: background jobs, real progress, cancel, queue.

Fail-before (82abbfd): paste/capture/upload/preview were synchronous,
clean/AI-download cancel left photos pending forever, no queue position,
heavy sync work in async endpoints blocked the event loop (polling and
cancel froze), photo-save progress stuck at 95%, zero cancel tests.
"""
import io
import threading
import time

import pytest
from PIL import Image
from sqlalchemy import select

from app import main as main_mod
from app import models
from app.db import SessionLocal
from conftest import register


@pytest.fixture()
def paused_jobs():
    """Hold the job runner so queued jobs stay queued deterministically."""
    main_mod._jobs_paused.set()
    try:
        yield
    finally:
        main_mod._jobs_paused.clear()


def _png(w=64, h=64, color=(200, 40, 40)):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "PNG")
    return buf.getvalue()


def _pattern_png(seed):
    import random
    rng = random.Random(seed)
    img = Image.new("RGB", (300, 300))
    px = img.load()
    for y in range(300):
        for x in range(300):
            px[x, y] = (rng.randrange(256), rng.randrange(256),
                        rng.randrange(256))
    buf = io.BytesIO(); img.save(buf, "PNG"); return buf.getvalue()


def _manual_property(client, h, title="Speed Test House"):
    r = client.post("/api/extract/manual", headers=h, json={
        "fields": {"title": title, "price_amount": 25000000,
                   "bedrooms": 5, "city": "Lahore"}})
    assert r.status_code == 200, r.text
    return r.json()["property"]


def _wait_job(client, h, job_id, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        j = client.get(f"/api/jobs/{job_id}", headers=h).json()
        if j["status"] in ("done", "failed", "blocked", "cancelled"):
            return j
        time.sleep(0.2)
    raise AssertionError(f"job {job_id} never finished: {j}")


# ---------- background jobs: paste / capture / screenshots / upload ----------

def test_paste_background_job_completes_with_property(client):
    h, _ = register(client, "PasteJob")
    r = client.post("/api/extract/paste", headers=h, json={
        "content": "5 Marla House for Sale in Lahore\nPrice: PKR 2.5 Crore\n"
                   "5 Bedrooms, 6 Bathrooms\n",
        "kind": "text", "background": True})
    assert r.status_code == 200, r.text
    assert r.json().get("job_id"), r.json()
    j = _wait_job(client, h, r.json()["job_id"])
    assert j["status"] == "done", j
    assert j["progress"] == 100
    assert j["property_id"]
    assert j["result"]["property"]["id"] == j["property_id"]


def test_capture_background_job_completes(client):
    h, _ = register(client, "CaptureJob")
    r = client.post("/api/extract/capture", headers=h, json={
        "source_url": "https://example.com/listing/1",
        "title": "Capture House Lahore",
        "text": "Capture House for Sale in Lahore\nPrice: PKR 3 Crore\n"
                "4 Bedrooms, 5 Bathrooms\n",
        "image_urls": [], "background": True})
    assert r.status_code == 200, r.text
    assert r.json().get("job_id"), r.json()
    j = _wait_job(client, h, r.json()["job_id"])
    assert j["status"] == "done", j
    assert j["property_id"]


def test_screenshots_background_job_completes(client):
    h, _ = register(client, "ShotsJob")
    r = client.post("/api/extract/screenshots", headers=h, json={
        "ocr_texts": ["10 Marla House for Sale in Karachi\n"
                      "Price: PKR 4 Crore\n6 Bedrooms, 7 Bathrooms"],
        "background": True})
    assert r.status_code == 200, r.text
    assert r.json().get("job_id"), r.json()
    j = _wait_job(client, h, r.json()["job_id"])
    assert j["status"] == "done", j
    assert j["property_id"]
    assert j["result"]["screenshots"]["used"] == 1


def test_upload_html_background_job_completes(client):
    h, _ = register(client, "UploadJob")
    html = ("<html><head><title>Upload House Lahore</title></head><body>"
            "<h1>Upload House for Sale in Lahore</h1>"
            "<p>Price: PKR 2 Crore</p><p>3 Bedrooms, 4 Bathrooms</p>"
            "</body></html>")
    r = client.post("/api/extract/upload-html", headers=h,
                    files={"file": ("listing.html", html, "text/html")},
                    data={"background": "true"})
    assert r.status_code == 200, r.text
    assert r.json().get("job_id"), r.json()
    j = _wait_job(client, h, r.json()["job_id"])
    assert j["status"] == "done", j
    assert j["property_id"]


def test_background_job_failure_is_honest_not_done(client):
    h, _ = register(client, "FailJob")
    r = client.post("/api/extract/paste", headers=h, json={
        "content": "hello", "kind": "text", "background": True})
    assert r.json().get("job_id"), r.json()
    j = _wait_job(client, h, r.json()["job_id"])
    assert j["status"] == "failed", j
    assert j["error"]


def test_sync_paste_still_works_for_old_clients(client):
    h, _ = register(client, "SyncPaste")
    r = client.post("/api/extract/paste", headers=h, json={
        "content": "Sync House for Sale in Lahore\nPrice: PKR 2 Crore\n"
                   "3 Bedrooms, 4 Bathrooms\n", "kind": "text"})
    assert r.status_code == 200, r.text
    assert r.json()["property"]["id"]


# ---------- preview as a job ----------

def test_preview_background_job_and_cancel(client, paused_jobs, monkeypatch):
    h, _ = register(client, "PreviewJob")
    prop = _manual_property(client, h)
    b = client.post("/api/brochures", headers=h, json={
        "property_id": prop["id"]}).json()

    def fake_render(html_text, out_dir, stem, layout, fmt):
        out_dir.mkdir(parents=True, exist_ok=True)
        p = out_dir / f"{stem}-1.png"
        p.write_bytes(_png())
        return [p]
    monkeypatch.setattr(main_mod.brochure_mod, "render", fake_render)

    # Queued preview can be cancelled before it runs.
    r = client.post(f"/api/brochures/{b['id']}/preview", headers=h,
                    json={"background": True})
    assert r.status_code == 200, r.text
    job_id = r.json()["job_id"]
    assert r.json()["queue_position"] >= 1
    c = client.post(f"/api/jobs/{job_id}/cancel", headers=h, json={})
    assert c.json()["status"] == "cancelled", c.json()

    # A fresh preview job runs to done with real pages in the result.
    r = client.post(f"/api/brochures/{b['id']}/preview", headers=h,
                    json={"background": True})
    job_id = r.json()["job_id"]
    main_mod._jobs_paused.clear()
    j = _wait_job(client, h, job_id)
    assert j["status"] == "done", j
    assert j["result"]["pages"], j
    assert j["result"]["pages"][0]["image_url"].startswith(
        f"/api/brochures/{b['id']}/preview/1")


# ---------- queue position + priority lanes ----------

def test_queue_position_preview_jumps_clean_queue(client, paused_jobs):
    h, data = register(client, "QueuePos")
    org_id, user_id = data["organization"]["id"], data["user"]["id"]
    db = SessionLocal()
    # Queue position is global (one runner): earlier suites may leave
    # queued clean jobs behind, so clear them for a deterministic line.
    for stale in db.scalars(select(models.Job).where(
            models.Job.status == "queued")).all():
        stale.status = "cancelled"; stale.message = "Cancelled"
    db.commit()
    jobs = {}
    for kind in ("clean", "extract_input", "preview"):
        job = models.Job(org_id=org_id, user_id=user_id, kind=kind,
                         status="queued", payload={})
        db.add(job); db.commit(); jobs[kind] = job.id
    db.close()
    got = {k: client.get(f"/api/jobs/{v}", headers=h).json()
           for k, v in jobs.items()}
    # Interactive lane: preview first, then extract_input.
    assert got["preview"]["queue_position"] == 1, got
    assert got["extract_input"]["queue_position"] == 2, got
    # Heavy lane (clean/AI) is separate: first in its own lane.
    assert got["clean"]["queue_position"] == 1, got
    # Clean up so the runner does not execute dummy jobs later.
    for v in jobs.values():
        client.post(f"/api/jobs/{v}/cancel", headers=h, json={})


# ---------- cancel: clean / AI download / extract ----------

def _image_row(client, h):
    prop = _manual_property(client, h)
    r = client.post(f"/api/properties/{prop['id']}/images", headers=h,
                    files=[("files", ("a.png", _png(300, 300), "image/png"))])
    assert r.status_code == 200, r.text
    return prop, r.json()["images"][0]


def test_cancel_queued_clean_resets_photo_not_pending_forever(
        client, paused_jobs):
    h, data = register(client, "CleanCancel")
    prop, img = _image_row(client, h)
    # Auto-clean queued a job; the photo is pending.
    st = client.get(f"/api/images/{img['id']}/clean-status",
                    headers=h).json()
    assert st["status"] == "pending", st
    assert st.get("job_id"), st
    assert st.get("queue_position", 0) >= 1, st
    c = client.post(f"/api/jobs/{st['job_id']}/cancel", headers=h, json={})
    assert c.json()["status"] == "cancelled", c.json()
    st = client.get(f"/api/images/{img['id']}/clean-status",
                    headers=h).json()
    assert st["status"] != "pending", st  # poll must be able to stop
    assert st["status"] == "none", st


def test_cancel_running_clean_resets_photo(client, monkeypatch):
    h, data = register(client, "CleanRunCancel")
    prop, img = _image_row(client, h)
    db = SessionLocal()
    # Find (or make) the clean job and mark the photo cleaning.
    job = db.scalar(select(models.Job).where(
        models.Job.org_id == data["organization"]["id"],
        models.Job.kind == "clean"))
    if job is None:
        job = models.Job(org_id=data["organization"]["id"],
                         user_id=data["user"]["id"], kind="clean",
                         payload={"image_id": img["id"]})
        db.add(job)
    job.status = "running"; job.cancel_requested = True
    row = db.get(models.PropertyImage, img["id"])
    row.clean_status = "cleaning"; row.clean_progress = 0.4
    db.commit(); job_id = job.id

    def boom(db_, job_, progress=None, threshold=None):
        progress(0.5, "Cleaning…")  # raises InterruptedError via cancel
        raise AssertionError("progress should have raised")
    monkeypatch.setattr(main_mod.wm, "run_clean_job", boom)
    main_mod._run_job(db, db.get(models.Job, job_id))
    job = db.get(models.Job, job_id)
    row = db.get(models.PropertyImage, img["id"])
    assert job.status == "cancelled", job.status
    assert row.clean_status == "none", row.clean_status
    db.close()


def test_cancel_ai_download_is_cancelled_not_failed(client, monkeypatch):
    h, data = register(client, "AiCancel")
    db = SessionLocal()
    job = models.Job(org_id=data["organization"]["id"],
                     user_id=data["user"]["id"], kind="ai_setup",
                     status="running", cancel_requested=True, payload={})
    db.add(job); db.commit(); job_id = job.id

    def fake_setup(db_, job_, progress=None):
        # The real downloader swallows InterruptedError into "failed".
        job_.status = "failed"; job_.error = "download did not finish"
        db_.commit()
    monkeypatch.setattr(main_mod.wm, "run_ai_setup_job", fake_setup)
    main_mod._run_job(db, db.get(models.Job, job_id))
    assert db.get(models.Job, job_id).status == "cancelled"
    db.close()


def test_cancel_extract_during_reading(client, monkeypatch):
    h, data = register(client, "ExtractCancel")
    db = SessionLocal()
    job = models.Job(org_id=data["organization"]["id"],
                     user_id=data["user"]["id"], kind="extract",
                     status="running",
                     payload={"url": "https://example.com/listing/9"})
    db.add(job); db.commit(); job_id = job.id

    def fake_extract(url, progress):
        # User taps Cancel while the page is being read.
        other = SessionLocal()
        j = other.get(models.Job, job_id)
        j.cancel_requested = True; other.commit(); other.close()
        progress(50, "Reading…")  # must raise InterruptedError
        raise AssertionError("progress should have raised")
    monkeypatch.setattr(main_mod.extraction, "extract_from_url", fake_extract)
    main_mod._run_job(db, db.get(models.Job, job_id))
    assert db.get(models.Job, job_id).status == "cancelled"
    db.close()


def test_cancel_background_paste_before_run(client, paused_jobs):
    h, _ = register(client, "PasteCancel")
    r = client.post("/api/extract/paste", headers=h, json={
        "content": "Cancel House for Sale in Lahore\nPrice: PKR 2 Crore\n"
                   "3 Bedrooms, 4 Bathrooms\n",
        "kind": "text", "background": True})
    job_id = r.json()["job_id"]
    c = client.post(f"/api/jobs/{job_id}/cancel", headers=h, json={})
    assert c.json()["status"] == "cancelled"
    main_mod._jobs_paused.clear()
    time.sleep(1.0)
    j = client.get(f"/api/jobs/{job_id}", headers=h).json()
    assert j["status"] == "cancelled", j
    assert not j["property_id"]


# ---------- real per-photo save progress (no stuck 95%) ----------

def test_save_extracted_reports_per_photo_progress(client):
    h, data = register(client, "PhotoProgress")
    db = SessionLocal()
    user = db.get(models.User, data["user"]["id"])
    calls = []
    result = {
        "fields": {"title": {"value": "Progress House", "source": "paste",
                             "confidence": 0.9}},
        "features": [], "amenities": [], "nearby": [], "extra_specs": [],
        "warnings": [], "conflicts": [], "images": [],
        "embedded_images": [_pattern_png(0), _pattern_png(1)],
        "previous_branding": {}, "adapter": "paste",
        "extraction": {},
    }
    prop = main_mod.save_extracted(
        db, user, result, None, method="paste_text",
        progress_cb=lambda done, total: calls.append((done, total)))
    assert prop.id
    assert calls, "no per-photo progress reported"
    assert calls[-1][0] == calls[-1][1] >= 2, calls
    assert [c[0] for c in calls] == sorted(c[0] for c in calls)
    db.close()


# ---------- event loop never blocked by heavy sync work ----------

def test_upload_logo_does_not_block_polling(client, monkeypatch):
    h, _ = register(client, "LogoBlock")
    prof = client.post("/api/profiles", headers=h,
                       json={"name": "Block Co"}).json()
    real_process = main_mod.process_image

    def slow_process(data, dest, stem):
        time.sleep(2.0)
        return real_process(data, dest, stem)
    monkeypatch.setattr(main_mod, "process_image", slow_process)

    done = {}

    def upload():
        done["r"] = client.post(
            f"/api/profiles/{prof['id']}/logo", headers=h,
            files={"file": ("logo.png", _png(), "image/png")})
    t = threading.Thread(target=upload)
    t.start()
    time.sleep(0.3)  # upload is inside the slow sync work now
    start = time.time()
    health = client.get("/api/health")
    elapsed = time.time() - start
    t.join(timeout=10)
    assert health.status_code == 200
    assert elapsed < 1.0, f"health blocked {elapsed:.2f}s by logo upload"
    assert done["r"].status_code == 200, done["r"].text


def test_upload_images_does_not_block_cancel(client, monkeypatch):
    h, _ = register(client, "ImgBlock")
    prop = _manual_property(client, h)
    real_process = main_mod.process_image

    def slow_process(data, dest, stem):
        time.sleep(2.0)
        return real_process(data, dest, stem)
    monkeypatch.setattr(main_mod, "process_image", slow_process)

    done = {}

    def upload():
        done["r"] = client.post(
            f"/api/properties/{prop['id']}/images", headers=h,
            files=[("files", ("a.png", _png(300, 300), "image/png"))])
    t = threading.Thread(target=upload)
    t.start()
    time.sleep(0.3)
    start = time.time()
    health = client.get("/api/health")
    elapsed = time.time() - start
    t.join(timeout=10)
    assert health.status_code == 200
    assert elapsed < 1.0, f"health blocked {elapsed:.2f}s by image upload"
    assert done["r"].status_code == 200, done["r"].text
