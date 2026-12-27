"""Agent B Track BROCHURE (audit 2026-12-27 section 4):

- Long text paginates WITHIN sections: a 4,500-char description + 60
  features must not clip on any of the 15 templates, A4 or digital
  (Urdu A4 too). Rendered-overflow check in real Chromium: no element
  may extend past its page's bottom/right edge. Before the fix this
  clipped 630-1080px (A4) on sampled templates.
- Export = preview: render hash covers full payload + template +
  photo bytes; preview stores it, download reuses an identical render
  and warns/refuses when content changed since the preview.
"""
import time
from types import SimpleNamespace

import pytest
from app import brochure as B
from conftest import register

F = lambda v: {"value": v}
ALL = [t["id"] for t in B.BUILTIN_TEMPLATES]

DESC_EN = ("A bright family home near the park with wide rooms and a "
           "sunny terrace. " * 70)[:4400] + " UNIQUE-TAIL-MARKER-4500 end."
DESC_UR = ("یہ ایک روشن خاندانی گھر ہے جو پارک کے قریب واقع ہے اور اس میں "
           "کشادہ کمرے ہیں۔ " * 90)[:4400] + " آخری نشانی اختتام"


def _prop(lang="en"):
    fields = {
        "title": F("5 Marla House in DHA Phase 6"), "category": F("house"),
        "purpose": F("sale"), "price_amount": F(25000000),
        "price_currency": F("PKR"), "city": F("Lahore"),
        "area_name": F("DHA Phase 6"),
        "address": F("Street 12, DHA Phase 6, Lahore"),
        "area_value": F(5), "area_unit": F("marla"),
        "bedrooms": F(4), "bathrooms": F(4), "kitchens": F(1),
        "floors": F(2), "lounges": F(1), "parking": F(2),
        "description_clean": F(DESC_UR if lang == "ur" else DESC_EN),
    }
    feats = ([F(f"خصوصیت نمبر {i} تفصیل کے ساتھ") for i in range(60)]
             if lang == "ur" else
             [F(f"Feature number {i} with some detail") for i in range(60)])
    return SimpleNamespace(fields=fields, features=feats, amenities=[],
                           nearby=[], extra_specs=[],
                           source_url="https://example.com/l/1")


def _profile():
    return dict(name="Sample Company", tagline="Homes with trust",
                phones=["+92 300 1234567"], whatsapp="+92 300 1234567",
                email="hello@example.com", address="Main Boulevard, Lahore",
                website="https://example.com", social={}, colors={},
                font="", footer="Call us today")


def _imgs(tmp_path, n=4):
    from PIL import Image
    out = []
    for i in range(n):
        p = tmp_path / f"img{i}.jpg"
        Image.new("RGB", (900, 650), (90 + i * 20, 120, 90)).save(p)
        out.append(p)
    return out


OVERFLOW_JS = """()=>[...document.querySelectorAll('.page')].map(p=>{
  const pr=p.getBoundingClientRect(); let maxB=0,maxR=0;
  p.querySelectorAll('*').forEach(el=>{const r=el.getBoundingClientRect();
    if(r.height||r.width){maxB=Math.max(maxB,r.bottom-pr.bottom);
    maxR=Math.max(maxR,r.right-pr.right)}});
  return {bottom:Math.round(maxB),right:Math.round(maxR)}})"""


def test_long_text_no_clip_all_templates(tmp_path):
    """4,500-char description + 60 features, all 15 templates,
    A4 + digital (EN) and A4 (Urdu): nothing past the page edge,
    description tail and last feature actually present."""
    from playwright.sync_api import sync_playwright
    from app.browser import launch_chromium
    imgs = _imgs(tmp_path)
    cases = [("en", "a4"), ("en", "digital"), ("ur", "a4")]
    failures = []
    with sync_playwright() as pw:
        browser = launch_chromium(pw)
        for lang, layout in cases:
            prop = _prop(lang)
            for tid in ALL:
                bro = SimpleNamespace(template_id=tid, layout=layout,
                                      language=lang, settings={})
                html = B.build_html(bro, prop, _profile(), imgs)
                hp = tmp_path / "case.html"
                hp.write_text(html)
                vp = ({"width": 1080, "height": 1350} if layout == "digital"
                      else {"width": 794, "height": 1123})
                pg = browser.new_page(viewport=vp)
                pg.goto(hp.as_uri())
                pg.wait_for_timeout(120)
                ov = pg.evaluate(OVERFLOW_JS)
                txt = pg.evaluate("()=>document.body.innerText")
                pg.close()
                tail = ("UNIQUE-TAIL-MARKER-4500" in txt if lang == "en"
                        else "آخری نشانی" in txt)
                last_feat = ("Feature number 59" in txt if lang == "en"
                             else "59" in txt)
                worst_b = max(o["bottom"] for o in ov)
                worst_r = max(o["right"] for o in ov)
                if worst_b > 2 or worst_r > 2 or not tail or not last_feat:
                    failures.append((lang, layout, tid, worst_b, worst_r,
                                     tail, last_feat))
        browser.close()
    assert not failures, failures


def test_description_not_truncated_and_chunks_preserve_text():
    html = B.build_html(
        SimpleNamespace(template_id="minimal-editorial", layout="a4",
                        language="en", settings={}),
        _prop(), _profile(), [])
    assert "UNIQUE-TAIL-MARKER-4500" in html  # no 4,000-char cap
    assert html.count("Feature number") == 60
    text = ("First sentence here. Second one follows! " * 60).strip()
    chunks = B._split_text_chunks(text, 300)
    assert all(len(c) <= 300 for c in chunks)
    assert " ".join(chunks).split() == text.split()
    assert B._split_text_chunks("x" * 1000, 300)[-1] == "x" * 100


def test_render_hash_covers_payload_template_and_photo_bytes(tmp_path):
    imgs = _imgs(tmp_path, 2)
    bro = SimpleNamespace(template_id="corporate-grid", layout="a4",
                          language="en", settings={})
    prop = _prop()
    html = B.build_html(bro, prop, _profile(), imgs)
    h1 = B.render_hash(html, imgs)
    assert h1 == B.render_hash(html, imgs)
    # Same-length field edit (the old stale key missed this).
    prop2 = _prop()
    prop2.fields["price_amount"] = F(26000000)
    html2 = B.build_html(bro, prop2, _profile(), imgs)
    assert B.render_hash(html2, imgs) != h1
    # Template change.
    bro2 = SimpleNamespace(template_id="dark-tech", layout="a4",
                           language="en", settings={})
    assert B.render_hash(B.build_html(bro2, prop, _profile(), imgs),
                         imgs) != h1
    # Photo bytes replaced at the same path (re-clean/crop).
    from PIL import Image
    Image.new("RGB", (900, 650), (1, 2, 3)).save(imgs[0])
    assert B.render_hash(html, imgs) != h1
    # Photo order matters.
    assert B.render_hash(html, list(reversed(imgs))) != \
        B.render_hash(html, imgs)


def _make_brochure(client, h):
    r = client.post("/api/extract/manual", headers=h, json={
        "fields": {"title": "5 Marla House", "category": "house",
                   "purpose": "sale", "price_amount": 25000000,
                   "city": "Lahore", "area_value": 5, "area_unit": "marla",
                   "bedrooms": 4, "bathrooms": 4,
                   "description_clean": "A bright family home near the park."},
        "features": ["Terrace"]})
    assert r.status_code == 200, r.text
    prop = r.json()["property"]
    r = client.post("/api/brochures", headers=h, json={
        "property_id": prop["id"], "template_id": "corporate-grid"})
    assert r.status_code == 200, r.text
    return prop, r.json()


def _wait_job(client, h, job_id):
    for _ in range(120):
        job = client.get(f"/api/jobs/{job_id}", headers=h).json()
        if job["status"] in ("done", "failed", "blocked"):
            return job
        time.sleep(0.5)
    raise AssertionError("render job did not finish")


def test_preview_hash_download_reuse_warn_and_stale_refusal(client):
    h, _ = register(client, "HashOrg")
    prop, b = _make_brochure(client, h)
    # Preview stores and returns the render hash.
    r = client.post(f"/api/brochures/{b['id']}/preview", headers=h)
    assert r.status_code == 200, r.text
    preview_hash = r.json()["render_hash"]
    assert preview_hash and len(preview_hash) == 64
    got = client.get(f"/api/brochures/{b['id']}", headers=h).json()
    assert got["preview_render_hash"] == preview_hash
    assert "_hashes" not in got["rendered"]
    # PNG download reuses the preview render (export = preview).
    r = client.post(f"/api/brochures/{b['id']}/render", headers=h,
                    json={"format": "png"})
    assert r.status_code == 200, r.text
    assert r.json()["reused"] is True and r.json()["job_id"] is None
    assert r.json()["changed_since_preview"] is False
    assert r.json()["render_hash"] == preview_hash
    r = client.get(f"/api/brochures/{b['id']}/download?format=png",
                   headers=h)
    assert r.status_code == 200 and len(r.content) > 1000
    # Edit after preview: render warns it changed since preview, and
    # the rendered PDF is then reusable byte-for-byte (same hash).
    r = client.patch(f"/api/brochures/{b['id']}", headers=h,
                     json={"settings": {"footer": "Call today"}})
    assert r.status_code == 200, r.text
    assert not r.json()["rendered"]  # files cleared, hashes kept
    assert r.json()["preview_render_hash"] == preview_hash
    r = client.post(f"/api/brochures/{b['id']}/render", headers=h,
                    json={"format": "pdf"})
    assert r.json()["changed_since_preview"] is True
    assert r.json()["reused"] is False
    job = _wait_job(client, h, r.json()["job_id"])
    assert job["status"] == "done", job
    assert job["result"]["changed_since_preview"] is True
    assert job["result"]["render_hash"] != preview_hash
    r = client.get(f"/api/brochures/{b['id']}/download?format=pdf",
                   headers=h)
    assert r.status_code == 200 and r.content[:4] == b"%PDF"
    r = client.post(f"/api/brochures/{b['id']}/render", headers=h,
                    json={"format": "pdf"})
    assert r.json()["reused"] is True  # unchanged: no re-render
    # Content changed behind the rendered file's back: download refuses
    # the stale file instead of silently serving it.
    from app.db import SessionLocal
    from app import models
    db = SessionLocal()
    row = db.get(models.Property, prop["id"])
    fields = dict(row.fields)
    fields["price_amount"] = {"value": 26000000}
    row.fields = fields
    db.commit(); db.close()
    r = client.get(f"/api/brochures/{b['id']}/download?format=pdf",
                   headers=h)
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "stale_render"
    r = client.post(f"/api/brochures/{b['id']}/render", headers=h,
                    json={"format": "pdf"})
    assert r.json()["changed_since_preview"] is True
    assert r.json()["reused"] is False
