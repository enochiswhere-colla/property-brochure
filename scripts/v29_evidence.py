#!/usr/bin/env python3
"""v2.9 evidence: fixture completeness table + live app screenshots
(one-click capture panel, capture -> filled check-details)."""
import json, os, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))
OUT = Path.home() / "workspace" / "brochure-generator-v2.9-screenshots"
OUT.mkdir(parents=True, exist_ok=True)
PY = sys.executable


def completeness_table():
    from backend.app import extraction
    fix = ROOT / "tests/backend/fixtures/v29"
    expected = json.loads((fix / "expected.json").read_text())
    rows, lines = [], ["# v2.9 fixture completeness", "",
                       "| Fixture | Fields found/expected | Photos | Features | Desc chars | Floor plans | Result |",
                       "|---|---|---|---|---|---|---|"]
    for name, exp in sorted(expected.items()):
        html = (fix / name).read_text()
        if exp.get("blocked"):
            try:
                extraction.extract_from_html(html, exp.get("source_url", ""))
                rows.append((name, "FAIL: not blocked"))
                lines.append(f"| {name} | - | - | - | - | - | FAIL not blocked |")
            except extraction.BlockedError as e:
                rows.append((name, f"blocked:{e.block_type}"))
                lines.append(f"| {name} | - | - | - | - | - | blocked ({e.block_type}) |")
            continue
        r = extraction.extract_from_html(html, exp.get("source_url", ""))
        fields = {k: v.get("value") for k, v in r["fields"].items()}
        want = exp.get("fields") or {}
        found = sum(1 for k in want if fields.get(k) not in (None, ""))
        nfeat = len(r.get("features") or []) + len(r.get("amenities") or [])
        desc = len(str(fields.get("description_clean") or ""))
        ok = found == len(want) and len(r["images"]) >= exp.get("min_photos", 0)
        rows.append((name, f"{found}/{len(want)}"))
        lines.append(f"| {name} | {found}/{len(want)} | {len(r['images'])} | {nfeat} | "
                     f"{desc} | {len(r.get('floor_plan_images') or [])} | "
                     f"{'PASS' if ok else 'CHECK'} |")
    (OUT / "COMPLETENESS.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return rows


def screenshots():
    env = dict(os.environ, BROCHURE_DATA_DIR="/tmp/v29-evidence-data",
               BROCHURE_DOWNLOAD_IMAGES="0")
    proc = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
         "--port", "8029"], cwd=ROOT / "backend", env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        import httpx
        httpx = httpx.Client(trust_env=False, timeout=30)
        base = "http://127.0.0.1:8029"
        for _ in range(60):
            try:
                if httpx.get(base + "/api/health").status_code == 200:
                    break
            except Exception:
                time.sleep(1)
        r = httpx.post(base + "/api/auth/register", json={
            "email": "evidence@example.com", "password": "evidence-pass-123",
            "name": "Evidence", "org_name": "Sample Company"}, )
        token = r.json()["access_token"]
        auth = {"Authorization": f"Bearer {token}"}
        fixture = (ROOT / "tests/backend/fixtures/v29/zameen-rich.html").read_text()
        r = httpx.post(base + "/api/extract/capture", headers=auth, json={
            "source_url": "https://www.zameen.com/Property/lahore_dha-1-1.html",
            "title": "5 Marla House", "html": fixture, "image_urls": []}, )
        print("capture status", r.status_code)
        prop = r.json().get("property") or {}
        print("fields", len(prop.get("fields") or {}),
              "extraction", (prop.get("extraction") or {}).get("status"))
        from playwright.sync_api import sync_playwright
        sys.path.insert(0, str(ROOT / "backend"))
        from app.browser import launch_chromium
        with sync_playwright() as pw:
            browser = launch_chromium(pw)
            page = browser.new_page(viewport={"width": 1400, "height": 1000})
            page.goto(base + "/login")
            page.wait_for_timeout(1500)
            page.evaluate(f"localStorage.setItem('app_token', {json.dumps(token)})")
            page.goto(base + "/create?mode=bookmarklet")
            page.wait_for_timeout(2500)
            page.screenshot(path=str(OUT / "one-click-capture-panel.png"))
            # Simulate the bookmarklet handoff exactly as the browser does it.
            import base64
            photo = ROOT / "templates/sample-photo.jpg"
            img_data = ["data:image/jpeg;base64," +
                        base64.b64encode(photo.read_bytes()).decode()] if photo.exists() else []
            page.evaluate("""([html, imgData]) => window.postMessage({type:'brochure-capture',
              payload:{source_url:'https://www.zameen.com/Property/lahore_dha-1-1.html',
              title:'5 Marla House', html:html, text:'', image_urls:[],
              image_data:imgData, captured_at:new Date().toISOString()}}, '*')""",
              [fixture, img_data])
            page.wait_for_timeout(6000)
            page.screenshot(path=str(OUT / "capture-filled-details.png"))
            browser.close()
        print("screenshots in", OUT)
    finally:
        proc.terminate()


if __name__ == "__main__":
    completeness_table()
    if "--shots" in sys.argv:
        screenshots()
