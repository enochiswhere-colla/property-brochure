"""End-to-end smoke test against a RUNNING packaged app (frozen sidecar).

Usage: python packaging/smoke_packaged.py [base_url]
Checks the feature checklist that must survive packaging: health,
frontend served, register, 15 templates, paste extraction, brochure
create + PDF render/download, backup, export. Prints PASS/FAIL lines.
"""
import sys
import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f" — {detail}" if detail else ""))
    if not ok:
        fails.append(name)


with httpx.Client(base_url=BASE, timeout=120, trust_env=False) as c:
    r = c.get("/api/health"); check("health", r.status_code == 200, r.text[:120])
    r = c.get("/"); check("frontend served", r.status_code == 200 and "<div" in r.text)
    r = c.post("/api/auth/register", json={
        "org_name": "Smoke Homes", "name": "Smoke", "email": "smoke@example.com",
        "password": "smoke-pass-123"})
    check("register", r.status_code in (200, 201), r.text[:160])
    token = r.json().get("access_token") or r.json().get("token", "")
    h = {"Authorization": f"Bearer {token}"}
    r = c.get("/api/templates", headers=h)
    templates = r.json() if r.status_code == 200 else []
    if isinstance(templates, dict):
        templates = templates.get("templates", [])
    check("15 templates", len(templates) == 15, f"got {len(templates)}")
    r = c.post("/api/extract/paste", headers=h, json={"kind": "text", "content":
        "5 Marla House for Sale in DHA Phase 6, Lahore. Price PKR 2.5 Crore. "
        "4 Bedrooms. 5 Bathrooms. 5 Marla. A bright family home near the park."})
    check("paste extraction", r.status_code in (200, 201, 202), r.text[:200])
    # Demo data gives a complete property path incl. photos; then brochure.
    r = c.post("/api/demo/load", headers=h)
    check("demo load", r.status_code in (200, 201), r.text[:160])
    r = c.get("/api/properties", headers=h)
    props = r.json() if r.status_code == 200 else []
    if isinstance(props, dict):
        props = props.get("properties", props.get("items", []))
    check("properties listed", len(props) >= 1, f"got {len(props)}")
    if props and templates:
        tid = templates[0].get("id") or templates[0].get("template_id")
        r = c.post("/api/brochures", headers=h,
                   json={"property_id": props[0]["id"], "template_id": tid})
        check("brochure create", r.status_code in (200, 201), r.text[:200])
    r = c.get("/api/brochures", headers=h)
    brochures = r.json() if r.status_code == 200 else []
    if isinstance(brochures, dict):
        brochures = brochures.get("brochures", brochures.get("items", []))
    check("brochures listed", len(brochures) >= 1, f"got {len(brochures)}")
    if brochures:
        bid = brochures[0]["id"]
        r = c.post(f"/api/brochures/{bid}/render", headers=h, json={})
        check("render", r.status_code in (200, 201, 202), r.text[:160])
        job = r.json().get("job_id")
        if job:
            import time
            status = ""
            for _ in range(90):
                jr = c.get(f"/api/jobs/{job}", headers=h)
                status = jr.json().get("status", "") if jr.status_code == 200 else ""
                if status in ("done", "complete", "completed", "succeeded", "failed", "error"):
                    break
                time.sleep(2)
            # A job still queued/running after the wait is a FAIL,
            # not a pass: the PDF below would be stale or missing.
            check("render job done",
                  status in ("done", "complete", "completed", "succeeded"),
                  status or "no status")
        r = c.get(f"/api/brochures/{bid}/download", headers=h)
        check("PDF download", r.status_code == 200 and r.content[:4] == b"%PDF"
              and len(r.content) > 10_000,
              f"{len(r.content)//1024} KB")
        for fmt, magic in (("png", b"\x89PNG"), ("jpg", b"\xff\xd8")):
            r = c.post(f"/api/brochures/{bid}/render", headers=h,
                       json={"format": fmt})
            job = r.json().get("job_id") if r.status_code in (200, 201, 202) else None
            status = ""
            if job:
                import time
                for _ in range(90):
                    jr = c.get(f"/api/jobs/{job}", headers=h)
                    status = jr.json().get("status", "") if jr.status_code == 200 else ""
                    if status in ("done", "complete", "completed", "succeeded", "failed", "error"):
                        break
                    time.sleep(2)
            r = c.get(f"/api/brochures/{bid}/download?format={fmt}", headers=h)
            # Multi-page PNG/JPG downloads arrive as a ZIP of pages.
            ok = r.status_code == 200 and (
                r.content.startswith(magic) or r.content.startswith(b"PK\x03\x04"))
            check(f"{fmt.upper()} download",
                  status in ("done", "complete", "completed", "succeeded") and ok,
                  f"job={status} {len(r.content)//1024} KB")
    r = c.post("/api/backup", headers=h)
    check("backup", r.status_code in (200, 201), r.text[:160])
    r = c.get("/api/export", headers=h)
    check("export", r.status_code == 200, f"{len(r.content)//1024} KB")
    r = c.get("/api/watermark/ai-status", headers=h)
    st = r.json() if r.status_code == 200 else {}
    # Packaged builds preinstall both models: ready AND bundled,
    # with the runtime inside the installer. Anything less means
    # the user would face a download the installer promised away.
    check("watermark AI preinstalled",
          bool(st.get("model_ready") and st.get("migan_ready")
               and st.get("bundled") and st.get("runtime_available")),
          str({k: st.get(k) for k in ("model_ready", "migan_ready",
               "bundled", "runtime_available")}))

print("RESULT:", "ALL PASS" if not fails else f"{len(fails)} FAILED: {fails}")
raise SystemExit(1 if fails else 0)
