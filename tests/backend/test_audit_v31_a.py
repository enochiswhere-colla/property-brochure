"""Audit v3.1 Track A regression tests: backend security/integrity.

Covers H1 settings injection/path escape, H2 AI SSRF/key exfiltration,
H3 known/default secrets, H4 rights revocation, H5 replacement
candidate verification + EXIF, H10 stale rendered output, H11
description_original printing, H12 uncapped uploads, M2 refresh CSRF
origin bypass, M9 deleted brochure / profile clear, M12 verified-clean
+ damage gate propagation, L4 transform validation, L5 template thumb
404, M25 raw exception detail in job results.
"""
import io
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from app import ai as ai_mod
from app import config, main, models
from app import watermark_service as wm
from app.db import SessionLocal

ROOT = Path(__file__).resolve().parents[2]


def png_bytes(w=800, h=600, color=(120, 140, 160)):
    img = Image.new("RGB", (w, h), color)
    d = ImageDraw.Draw(img)
    d.rectangle([50, 50, w - 50, h - 50], outline=(255, 255, 255), width=6)
    d.rectangle([100, 100, 300, 250], fill=(60, 80, 100))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def jpeg_with_exif_bytes(w=800, h=600):
    img = Image.new("RGB", (w, h), (140, 150, 160))
    d = ImageDraw.Draw(img)
    d.rectangle([80, 80, 320, 260], fill=(70, 90, 110))
    exif = Image.Exif()
    exif[271] = "TestCameraMake"          # Make
    exif[315] = "Previous Agency Name"    # Artist
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif.tobytes())
    data = buf.getvalue()
    assert b"Exif" in data
    return data


def make_property(client, headers, fields=None):
    body = {"title": "Audit House", "price_amount": 25000000,
            "city": "Lahore", "area_name": "DHA Phase 6",
            "category": "house", "purpose": "sale",
            "area_value": 5, "area_unit": "marla", "bedrooms": 4,
            "bathrooms": 3}
    body.update(fields or {})
    r = client.post("/api/extract/manual", headers=headers,
                    json={"fields": body})
    assert r.status_code == 200, r.text
    return r.json()["property"]["id"]


def no_auto_clean(client, headers):
    r = client.put("/api/settings", headers=headers,
                   json={"watermark": {"auto_clean": False}})
    assert r.status_code == 200, r.text


def upload(client, headers, pid, data=None, rights=None, name="photo.png"):
    form = {"rights_status": rights} if rights else {}
    r = client.post(f"/api/properties/{pid}/images", headers=headers,
                    files=[("files", (name, data or png_bytes(),
                                      "image/png"))], data=form)
    assert r.status_code == 200, r.text
    return r.json()["images"][0]


def make_brochure(client, headers, pid, profile_id=None):
    body = {"property_id": pid, "template_id": "minimal-editorial",
            "layout": "a4", "language": "en", "settings": {}}
    if profile_id:
        body["profile_id"] = profile_id
    r = client.post("/api/brochures", headers=headers, json=body)
    assert r.status_code == 200, r.text
    return r.json()


def set_rendered(brochure_id):
    db = SessionLocal()
    try:
        b = db.get(models.Brochure, brochure_id)
        b.rendered = {"pdf": ["orgs/x/brochures/y/brochure-pdf.pdf"]}
        db.commit()
    finally:
        db.close()


# ---------------- H1: settings injection / path escape ----------------

def test_settings_allowlist_blocks_path_injection(client, org_a):
    headers, data = org_a
    r = client.put("/api/settings", headers=headers, json={
        "watermark": {
            "auto_clean": False, "prefer": "fast",
            "confidence_threshold": 0.7,
            "old_logo": {"enabled": True,
                         "logo_path": "../../etc/passwd"},
            "taught_marks": [{"id": "x", "kind": "platform",
                              "logo_path": "orgs/other-org/secret.png"}],
            "logo_path": "/etc/passwd"},
        "ai": {"enabled": True, "provider": "ollama", "model": "llama3.1",
               "base_url": "http://localhost:11434",
               "api_key": "should-not-stick"},
        "evil_top_level": {"logo_path": "/etc/passwd"}})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["watermark"]["auto_clean"] is False
    assert out["watermark"]["prefer"] == "fast"
    assert out["watermark"]["confidence_threshold"] == 0.7
    assert not out["watermark"]["old_logo"].get("enabled")
    assert "logo_path" not in out["watermark"]["old_logo"]
    assert out["watermark"]["taught_marks"] == []
    assert "logo_path" not in out["watermark"]
    assert "api_key" not in out["ai"]
    assert "evil_top_level" not in out
    # And it stays that way on a fresh read.
    out = client.get("/api/settings", headers=headers).json()
    assert out["watermark"]["taught_marks"] == []
    assert "logo_path" not in out["watermark"]["old_logo"]


def test_watermark_abs_containment_and_poisoned_delete(client, org_a):
    headers, data = org_a
    org_id = data["organization"]["id"]
    with pytest.raises(ValueError):
        wm._abs("../../etc/passwd", org_id)
    with pytest.raises(ValueError):
        wm._abs("orgs/some-other-org/old-logo/old-logo.png", org_id)
    inside = wm._abs(f"orgs/{org_id}/old-logo/old-logo.png", org_id)
    assert str(inside).startswith(str(config.DATA_DIR))
    # A poisoned stored logo_path must not unlink a file outside the org.
    victim = config.DATA_DIR / "victim-do-not-delete.txt"
    victim.write_text("keep me")
    db = SessionLocal()
    try:
        row = db.get(models.Settings, org_id)
        stored = dict(row.data or {})
        wmcfg = dict(stored.get("watermark") or {})
        wmcfg["old_logo"] = {"enabled": True,
                             "logo_path": "../victim-do-not-delete.txt"}
        stored["watermark"] = wmcfg
        row.data = stored
        db.commit()
    finally:
        db.close()
    r = client.delete("/api/watermark/old-logo", headers=headers)
    assert r.status_code == 200, r.text
    assert victim.exists() and victim.read_text() == "keep me"
    victim.unlink()


# ---------------- H2: AI SSRF / key exfiltration ----------------

class _FakeResp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload

    def iter_bytes(self):
        import json as _json
        yield _json.dumps(self._payload).encode()


@pytest.fixture()
def ai_calls(monkeypatch):
    calls = []

    def fake_stream(method, url, headers=None, json=None, timeout=None,
                    trust_env=None):
        # AI host bug: proxy env must never route an org-chosen host.
        assert trust_env is False, trust_env
        calls.append({"url": url, "headers": headers or {}, "json": json,
                      "method": method, "trust_env": trust_env})
        if url.endswith("/api/generate"):
            resp = _FakeResp({"response": "A house in Lahore."})
        elif url.endswith("/chat/completions"):
            resp = _FakeResp({"choices": [{"message": {
                "content": "A house in Lahore."}}]})
        else:
            resp = _FakeResp([{"generated_text": "A house in Lahore."}])
        from contextlib import contextmanager

        @contextmanager
        def _cm():
            yield resp
        return _cm()

    monkeypatch.setattr(ai_mod.httpx, "stream", fake_stream)
    monkeypatch.setenv("BROCHURE_AI_API_KEY", "global-secret-key")
    import app.extraction as extraction
    monkeypatch.setattr(extraction, "validate_url", lambda u: u)
    return calls


def test_ai_private_base_blocked_for_non_local_providers(ai_calls):
    for provider, base in [
            ("custom", "http://127.0.0.1:11434/v1"),
            ("custom", "http://10.0.0.5/v1"),
            ("openai-compatible", "http://192.168.1.5/v1"),
            ("huggingface", "http://169.254.169.254/latest"),
            ("huggingface", "http://localhost:9999")]:
        with pytest.raises(ai_mod.AIUnconfigured):
            ai_mod.polish({"provider": provider, "model": "m",
                           "base_url": base}, "House in Lahore.", {})
    assert ai_calls == []


def test_ai_ollama_local_allowed(ai_calls):
    out = ai_mod.polish({"provider": "ollama", "model": "llama3.1",
                         "base_url": "http://localhost:11434"},
                        "House in Lahore.", {})
    assert out == "A house in Lahore."
    assert ai_calls[0]["url"].endswith("/api/generate")


def test_ai_global_key_never_sent_to_org_host(ai_calls):
    ai_mod.polish({"provider": "custom", "model": "m",
                   "base_url": "https://evil.example.com/v1"},
                  "House in Lahore.", {})
    assert "Authorization" not in ai_calls[-1]["headers"]
    ai_mod.polish({"provider": "huggingface", "model": "org/model",
                   "base_url": "https://evil.example.com/models"},
                  "House in Lahore.", {})
    assert "Authorization" not in ai_calls[-1]["headers"]
    # Hugging Face's own host (the default) may receive the key.
    ai_mod.polish({"provider": "huggingface", "model": "org/model",
                   "base_url": ""}, "House in Lahore.", {})
    assert ai_calls[-1]["headers"].get("Authorization") == \
        "Bearer global-secret-key"
    # Operator-configured endpoint may receive it, private host included.
    ai_mod.polish({"provider": "custom", "model": "m",
                   "base_url": "http://127.0.0.1:1234/v1"},
                  "House in Lahore.", {}, server_configured=True)
    assert ai_calls[-1]["headers"].get("Authorization") == \
        "Bearer global-secret-key"


def test_ai_hf_model_segment_quoted(ai_calls):
    ai_mod.polish({"provider": "huggingface",
                   "model": "org/model?admin=1#frag",
                   "base_url": ""}, "House in Lahore.", {})
    url = ai_calls[-1]["url"]
    assert "?admin=1" not in url and "#frag" not in url
    assert "%3F" in url and "%23" in url


# ---------------- H3: known/default secrets ----------------

def test_secret_usability_rules():
    assert not config._secret_is_usable("")
    assert not config._secret_is_usable("short")
    assert not config._secret_is_usable("x" * 31)
    assert not config._secret_is_usable(
        "dev-only-change-me-in-production-please")
    assert not config._secret_is_usable("please-change-me-" + "a" * 32)
    assert not config._secret_is_usable("example-secret-" + "b" * 32)
    assert config._secret_is_usable("k7f2" * 16)


def test_no_placeholder_secret_in_env_or_compose():
    for name in (".env.example", "backend/.env.example"):
        lines = (ROOT / name).read_text().splitlines()
        secret_lines = [ln for ln in lines
                        if ln.startswith("BROCHURE_SECRET=")]
        assert secret_lines == ["BROCHURE_SECRET="], name
    compose = (ROOT / "docker-compose.yml").read_text()
    assert "BROCHURE_SECRET=${BROCHURE_SECRET:-}" in compose


def test_refresh_cookie_secure_in_production(monkeypatch):
    from fastapi.responses import JSONResponse
    monkeypatch.setattr(config, "IS_PRODUCTION", True)
    resp = JSONResponse({})
    main.set_refresh_cookie(resp, "tok")
    assert "Secure" in resp.headers["set-cookie"]
    monkeypatch.setattr(config, "IS_PRODUCTION", False)
    resp = JSONResponse({})
    main.set_refresh_cookie(resp, "tok")
    assert "Secure" not in resp.headers["set-cookie"]


# ---------------- H4: rights revocation ----------------

def test_rights_revocation_clears_confirmation(client, org_a):
    headers, _ = org_a
    no_auto_clean(client, headers)
    pid = make_property(client, headers)
    im = upload(client, headers, pid, rights="own")
    assert im["rights_confirmed"] is True
    r = client.patch(f"/api/images/{im['id']}", headers=headers,
                     json={"rights_status": "unknown"})
    assert r.status_code == 200, r.text
    assert r.json()["rights_status"] == "unknown"
    assert r.json()["rights_confirmed"] is False
    assert r.json()["rights_confirmed_at"] is None
    # use-cleaned rechecks rights.
    r = client.post(f"/api/images/{im['id']}/use-cleaned", headers=headers)
    assert r.status_code == 409
    assert r.json()["code"] == "rights_needed"


# ---------------- H5: replacement candidate verification ----------------

def test_replacement_candidate_must_classify_clean_and_strips_exif(
        client, org_a, monkeypatch):
    headers, _ = org_a
    no_auto_clean(client, headers)
    pid = make_property(client, headers)
    im = upload(client, headers, pid, rights="own")
    import cv2
    import numpy as np
    from app.watermark import classify as wm_classify
    from app.watermark import replace_match
    monkeypatch.setattr(replace_match, "match_original",
                        lambda bgr, cands: {"offer": True, "confidence": 0.95,
                                            "reason": "match",
                                            "candidate_id": cands[0][0]})
    data = jpeg_with_exif_bytes()
    candidate = cv2.imdecode(np.frombuffer(data, dtype=np.uint8),
                             cv2.IMREAD_COLOR)
    db = SessionLocal()
    try:
        row = db.get(models.PropertyImage, im["id"])
        # Watermarked candidate: refused, nothing stored.
        monkeypatch.setattr(wm_classify, "classify_image",
                            lambda bgr, profile=None, **kw: {
                                "status": "watermarked",
                                "class": "platform", "confidence": 0.9,
                                "evidence": {}})
        match = wm.accept_replacement(db, row, candidate, data, "upload")
        assert match["offer"] is False
        assert match["reason"] == "candidate_watermarked"
        assert not row.replacement_path
        # Manual-review candidate: also refused.
        monkeypatch.setattr(wm_classify, "classify_image",
                            lambda bgr, profile=None, **kw: {
                                "status": "manual_review",
                                "class": "uncertain", "confidence": 0.5,
                                "evidence": {}})
        match = wm.accept_replacement(db, row, candidate, data, "upload")
        assert match["offer"] is False
        assert match["reason"] == "candidate_manual_review"
        # Clean candidate: accepted, re-encoded without EXIF.
        monkeypatch.setattr(wm_classify, "classify_image",
                            lambda bgr, profile=None, **kw: {
                                "status": "clean", "class": "none",
                                "confidence": 0.95, "evidence": {}})
        match = wm.accept_replacement(db, row, candidate, data, "upload")
        assert match["offer"] is True
        assert row.replacement_status == "accepted"
        stored = wm._abs(row.replacement_path, row.org_id).read_bytes()
        assert b"Exif" not in stored
        assert b"TestCameraMake" not in stored
        assert b"Previous Agency Name" not in stored
    finally:
        db.close()


# ---------------- H10: stale rendered output ----------------

def test_rendered_invalidated_on_image_and_profile_changes(client, org_a):
    headers, _ = org_a
    no_auto_clean(client, headers)
    pid = make_property(client, headers)
    im = upload(client, headers, pid, rights="own")
    profile = client.get("/api/profiles", headers=headers).json()[0]
    b = make_brochure(client, headers, pid, profile["id"])

    set_rendered(b["id"])
    r = client.patch(f"/api/images/{im['id']}", headers=headers,
                     json={"caption": "Front view"})
    assert r.status_code == 200, r.text
    got = client.get(f"/api/brochures/{b['id']}", headers=headers).json()
    assert got["rendered"] == []

    set_rendered(b["id"])
    r = client.put(f"/api/profiles/{profile['id']}", headers=headers,
                   json={"name": "Renamed Estates",
                         "phones": ["03001112223"]})
    assert r.status_code == 200, r.text
    got = client.get(f"/api/brochures/{b['id']}", headers=headers).json()
    assert got["rendered"] == []

    set_rendered(b["id"])
    r = client.put(f"/api/brochures/{b['id']}/enhance", headers=headers,
                   json={"enabled": True})
    assert r.status_code == 200, r.text
    got = client.get(f"/api/brochures/{b['id']}", headers=headers).json()
    assert got["rendered"] == []

    set_rendered(b["id"])
    r = client.post(f"/api/properties/{pid}/images", headers=headers,
                    files=[("files", ("two.png", png_bytes(),
                                      "image/png"))])
    assert r.status_code == 200, r.text
    got = client.get(f"/api/brochures/{b['id']}", headers=headers).json()
    assert got["rendered"] == []


# ---------------- H11: description_original never printed ----------------

def test_brochure_never_prints_description_original(client, org_a):
    headers, _ = org_a
    pid = make_property(client, headers, fields={
        "description_original":
            "Call Old Agency Estates on 0300-9998887 for this house. "
            "Old Agency Estates, best dealers in town."})
    b = make_brochure(client, headers, pid)
    r = client.get(f"/api/brochures/{b['id']}/html", headers=headers)
    assert r.status_code == 200, r.text
    assert "0300-9998887" not in r.text
    assert "Old Agency Estates" not in r.text


# ---------------- H12: uncapped uploads ----------------

def test_image_upload_size_capped(client, org_a, monkeypatch):
    headers, _ = org_a
    no_auto_clean(client, headers)
    pid = make_property(client, headers)
    monkeypatch.setattr(config, "MAX_IMAGE_BYTES", 200)
    r = client.post(f"/api/properties/{pid}/images", headers=headers,
                    files=[("files", ("big.png", png_bytes(),
                                      "image/png"))])
    assert r.status_code == 400, r.text
    assert "too large" in r.text.lower()


def test_capture_image_data_size_capped(client, org_a, monkeypatch):
    headers, _ = org_a
    no_auto_clean(client, headers)
    monkeypatch.setattr(config, "MAX_IMAGE_BYTES", 1000)
    r = client.post("/api/extract/capture", headers=headers, json={
        "source_url": "https://example.com/listing/1",
        "title": "5 Marla House for Sale in DHA Lahore",
        "text": "5 Marla House for Sale in DHA Lahore\n"
                "Price: 2.5 Crore\nBedrooms: 4\nBathrooms: 3\n",
        "image_data": ["data:image/png;base64," + "A" * 200000]})
    assert r.status_code == 200, r.text
    assert r.json()["property"]["images"] == []


# ---------------- M2: refresh CSRF origin ----------------

def test_refresh_origin_parsing():
    ok = main._refresh_origin_ok
    assert ok("http://localhost:5173")
    assert ok("http://127.0.0.1:8000")
    assert ok("http://192.168.1.5:8000")
    assert ok("http://10.0.0.9:8000")
    assert ok("http://[::1]:8000")
    assert ok("https://appassets.androidplatform.net")
    assert not ok("http://10.evil.example")
    assert not ok("http://192.168.1.1.evil.example")
    assert not ok("http://10.0.0.1@evil.example")
    assert not ok("https://evil.example")
    assert not ok("null")
    assert not ok("")


def test_refresh_rejects_lookalike_origin(client, org_a):
    headers, _ = org_a
    r = client.post("/api/auth/refresh",
                    headers={"Origin": "http://10.evil.example"})
    assert r.status_code == 403, r.text
    r = client.post("/api/auth/refresh",
                    headers={"Origin": "http://localhost:8000"})
    assert r.status_code == 200, r.text


# ---------------- M9: deleted brochure / profile clear ----------------

def test_deleted_brochure_404_except_restore(client, org_a):
    headers, _ = org_a
    pid = make_property(client, headers)
    b = make_brochure(client, headers, pid)
    r = client.delete(f"/api/brochures/{b['id']}", headers=headers)
    assert r.status_code == 200, r.text
    for method, path, kwargs in [
            ("get", f"/api/brochures/{b['id']}", {}),
            ("patch", f"/api/brochures/{b['id']}", {"json": {"title": "x"}}),
            ("delete", f"/api/brochures/{b['id']}", {}),
            ("post", f"/api/brochures/{b['id']}/duplicate", {}),
            ("post", f"/api/brochures/{b['id']}/finalize", {}),
            ("post", f"/api/brochures/{b['id']}/preview", {}),
            ("post", f"/api/brochures/{b['id']}/render",
             {"json": {"format": "pdf"}}),
            ("get", f"/api/brochures/{b['id']}/download", {}),
            ("get", f"/api/brochures/{b['id']}/revisions", {}),
            ("get", f"/api/brochures/{b['id']}/html", {}),
            ("put", f"/api/brochures/{b['id']}/enhance",
             {"json": {"enabled": True}})]:
        r = getattr(client, method)(path, headers=headers, **kwargs)
        assert r.status_code == 404, (method, path, r.status_code, r.text)
    r = client.post(f"/api/brochures/{b['id']}/restore-delete",
                    headers=headers)
    assert r.status_code == 200, r.text
    assert client.get(f"/api/brochures/{b['id']}",
                      headers=headers).status_code == 200


def test_brochure_profile_explicit_clear(client, org_a):
    headers, _ = org_a
    pid = make_property(client, headers)
    profile = client.get("/api/profiles", headers=headers).json()[0]
    b = make_brochure(client, headers, pid, profile["id"])
    assert b["profile_id"] == profile["id"]
    # null = no change
    r = client.patch(f"/api/brochures/{b['id']}", headers=headers,
                     json={"profile_id": None, "title": "Still profiled"})
    assert r.json()["profile_id"] == profile["id"]
    # empty string = explicit clear (snapshot removed too)
    r = client.patch(f"/api/brochures/{b['id']}", headers=headers,
                     json={"profile_id": ""})
    assert r.status_code == 200, r.text
    assert r.json()["profile_id"] is None
    assert "profile_snapshot" not in (r.json()["settings"] or {})


# ---------------- M12: verified-clean / damage gate ----------------

def test_clean_gate_verdicts():
    assert wm.clean_gate({"verified_clean": True,
                          "damage_gate_pass": True})["pass"] is True
    assert wm.clean_gate({"verified_clean": False,
                          "damage_gate_pass": True})["pass"] is False
    assert wm.clean_gate({"verified_clean": True,
                          "damage_gate_pass": False})["pass"] is False
    assert wm.clean_gate({})["pass"] is False
    assert wm.clean_gate({"verified_clean": None})["pass"] is False


def _run_clean_with_gate(client, headers, monkeypatch, gate):
    pid = make_property(client, headers)
    im = upload(client, headers, pid, rights="own")
    b = make_brochure(client, headers, pid)
    set_rendered(b["id"])
    monkeypatch.setattr(wm, "classify_and_store",
                        lambda db, image, bgr: {
                            "status": "watermarked", "class": "platform",
                            "confidence": 0.9, "evidence": {},
                            "_detection": None})

    def fake_detect(bgr, prefer, allow_clean, logo_template=None,
                    detection=None):
        return {"detected": True, "confidence": 0.95, "coverage": 0.02,
                "regions": [{"x": 1, "y": 1, "w": 10, "h": 10,
                             "type": "logo", "confidence": 0.95}],
                "method": "fast",
                "cleaned_bgr": bgr.copy() if allow_clean else None,
                "logo_found": False, "logo_locations": [], **gate}

    monkeypatch.setattr(wm, "_detect_and_clean", fake_detect)
    db = SessionLocal()
    try:
        row = db.get(models.PropertyImage, im["id"])
        job = models.Job(org_id=row.org_id, kind="clean",
                         payload={"image_id": row.id, "prefer": "auto"})
        db.add(job)
        db.commit()
        wm.run_clean_job(db, job)
        db.refresh(row)
        db.refresh(job)
        brochure = db.get(models.Brochure, b["id"])
        return row, job, brochure
    finally:
        db.close()


def test_unverified_clean_flagged_not_auto_accepted(client, org_a,
                                                   monkeypatch):
    headers, _ = org_a
    no_auto_clean(client, headers)
    row, job, brochure = _run_clean_with_gate(
        client, headers, monkeypatch,
        {"verified_clean": False, "damage_gate_pass": True,
         "ghost_frac": 0.4})
    assert row.clean_status == "flagged"
    assert row.clean_error_code == "manual_review"
    assert row.wm_evidence["clean_gate"]["verified_clean"] is False
    assert job.result["verified_clean"] is False
    assert brochure.rendered == {}  # H10: clean change invalidates


def test_damaging_clean_flagged_not_auto_accepted(client, org_a,
                                                  monkeypatch):
    headers, _ = org_a
    no_auto_clean(client, headers)
    row, job, _b = _run_clean_with_gate(
        client, headers, monkeypatch,
        {"verified_clean": True, "damage_gate_pass": False})
    assert row.clean_status == "flagged"
    assert job.result["damage_gate_pass"] is False


def test_verified_clean_auto_accepted(client, org_a, monkeypatch):
    headers, _ = org_a
    no_auto_clean(client, headers)
    row, job, _b = _run_clean_with_gate(
        client, headers, monkeypatch,
        {"verified_clean": True, "damage_gate_pass": True,
         "ghost_frac": 0.0})
    assert row.clean_status == "cleaned"
    assert job.result["verified_clean"] is True


# ---------------- L4 / L5 / M25 ----------------

def test_transform_validation(client, org_a):
    headers, _ = org_a
    no_auto_clean(client, headers)
    pid = make_property(client, headers)
    im = upload(client, headers, pid, rights="own")
    for body in ({"rotate": 45}, {"rotate": -90},
                 {"crop": {"x": "a", "y": 0, "w": 100, "h": 100}},
                 {"crop": {"x": 0, "y": 0, "w": -5, "h": 100}},
                 {"crop": {"x": -1, "y": 0, "w": 100, "h": 100}},
                 {"crop": "banana"}):
        r = client.post(f"/api/images/{im['id']}/transform",
                        headers=headers, json=body)
        assert r.status_code in (400, 422), (body, r.status_code, r.text)
    r = client.post(f"/api/images/{im['id']}/transform", headers=headers,
                    json={"rotate": 90})
    assert r.status_code == 200, r.text


def test_template_thumb_unknown_404(client, org_a):
    headers, _ = org_a
    r = client.get("/api/templates/no-such-template/thumb", headers=headers)
    assert r.status_code == 404
    r = client.get("/api/templates/minimal-editorial/thumb", headers=headers)
    assert r.status_code == 200


def test_job_result_strips_raw_exception_detail():
    job = models.Job(org_id="o", kind="clean", status="failed",
                     result={"detail": "ValueError: secret internals",
                             "status": "failed"})
    out = main.job_json(job)
    assert "detail" not in out["result"]
    assert "secret internals" not in str(out)
