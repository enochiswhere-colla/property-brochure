#!/usr/bin/env python3
"""v3.0 evidence: every fallback route end-to-end to PDF + completeness
table + live-app screenshots (each Add-property tab, blocked-link
alternatives)."""
import base64, json, os, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path.home() / "workspace" / "brochure-generator-v3.0-screenshots"
OUT.mkdir(parents=True, exist_ok=True)
PY = sys.executable
PHOTO = (ROOT / "templates/sample-photo.jpg").read_bytes()

EN = """5 Marla House for Sale in DHA Phase 6, Lahore
Price: PKR 2.5 Crore
Location: Street 12, DHA Phase 6, Lahore
Bedrooms: 4
Bathrooms: 5
Kitchens: 1
Floors: 2
Parking: 2
Area: 5 Marla
Type: House
Purpose: For Sale
Description: A bright family home near the park with a spacious lounge, modern kitchen and a sunny terrace.
Features: Servant quarter, Store room, Terrace
Agent: Ahmed Raza, Skyline Homes
Phone: 0300 1234567
Listing ID: 12345678"""
UR = """ڈی ایچ اے فیز 6 لاہور میں 5 مرلہ گھر برائے فروخت
قیمت: 2.5 کروڑ روپے
بیڈروم: 4
باتھ روم: 5
رقبہ: 5 مرلہ
رابطہ: 0300 1234567"""
HTML = """<html><head><title>10 Marla House for Sale in Bahria Town, Lahore</title>
<script type="application/ld+json">{"@type":"House","name":"10 Marla House for Sale in Bahria Town, Lahore",
"description":"Corner house with basement and lawn.","offers":{"price":45000000,"priceCurrency":"PKR"},
"address":{"streetAddress":"Sector C, Bahria Town","addressLocality":"Lahore"},
"numberOfBedrooms":5,"numberOfBathroomsTotal":6,"floorSize":{"value":10,"unitText":"Marla"}}</script></head>
<body><h1>10 Marla House for Sale in Bahria Town, Lahore</h1>
<p>Price PKR 4.5 Crore. Bedrooms: 5. Bathrooms: 6. Kitchens: 2.</p>
<p>Agent: Sara Khan 0333 5551234</p></body></html>"""


def main():
    env = dict(os.environ, BROCHURE_DATA_DIR="/tmp/v30-evidence-data",
               BROCHURE_DOWNLOAD_IMAGES="0", BROCHURE_SECRET="evidence-secret-0123456789abcdef")
    subprocess.run(["rm", "-rf", "/tmp/v30-evidence-data"])
    proc = subprocess.Popen([PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                             "--port", "8030"], cwd=ROOT / "backend", env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    rows = []
    try:
        import httpx
        c = httpx.Client(trust_env=False, timeout=60)
        base = "http://127.0.0.1:8030"
        for _ in range(60):
            try:
                if c.get(base + "/api/health").status_code == 200:
                    break
            except Exception:
                time.sleep(1)
        r = c.post(base + "/api/auth/register", json={
            "email": "evidence@example.com", "password": "evidence-pass-123",
            "name": "Evidence", "org_name": "Sample Company"})
        token = r.json()["access_token"]
        H = {"Authorization": f"Bearer {token}"}

        def finish(name, want, resp):
            if resp.status_code != 200:
                rows.append((name, f"FAIL {resp.status_code}", "-", "-", "-"))
                return
            prop = resp.json()["property"]; pid = prop["id"]
            f = {k: v.get("value") for k, v in prop["fields"].items()}
            found = sum(1 for k in want if f.get(k) not in (None, ""))
            c.post(f"{base}/api/properties/{pid}/attest", headers=H, json={"authorized": True})
            imgs = prop.get("images") or []
            if not imgs:
                up = c.post(f"{base}/api/properties/{pid}/images", headers=H,
                            files=[("files", ("house.jpg", PHOTO, "image/jpeg"))])
                imgs = up.json().get("images") or []
            chk = c.get(f"{base}/api/properties/{pid}/watermark-checker", headers=H)
            b = c.post(base + "/api/brochures", headers=H, json={
                "property_id": pid, "template_id": "minimal-editorial",
                "layout": "a4", "language": "en", "settings": {}}).json()
            pv = c.post(f"{base}/api/brochures/{b['id']}/preview", headers=H)
            rj = c.post(f"{base}/api/brochures/{b['id']}/render", headers=H, json={"format": "pdf"})
            job = rj.json().get("job_id"); status = None
            for _ in range(180):
                j = c.get(f"{base}/api/jobs/{job}", headers=H).json(); status = j.get("status")
                if status in ("done", "failed", "cancelled", "blocked"):
                    break
                time.sleep(1)
            dl = c.get(f"{base}/api/brochures/{b['id']}/download?format=pdf", headers=H)
            ok = (found == len(want) and dl.status_code == 200
                  and dl.content[:4] == b"%PDF" and chk.status_code == 200)
            rows.append((name, f"{found}/{len(want)}", str(len(imgs)),
                         f"{len(dl.content)//1024} KB" if dl.status_code == 200 else "-",
                         "PASS" if ok else f"CHECK preview={pv.status_code} job={status}"))
            (OUT / f"brochure-{name}.pdf").write_bytes(dl.content)

        want_en = ["title", "price_amount", "bedrooms", "bathrooms", "kitchens", "floors",
                   "parking", "area_value", "city", "agent_name", "agency_name",
                   "agent_phone", "listing_id", "description_clean"]
        finish("paste-english", want_en, c.post(base + "/api/extract/paste", headers=H,
               json={"kind": "text", "content": EN}))
        finish("paste-urdu", ["title", "price_amount", "bedrooms", "bathrooms",
               "area_value", "agent_phone"],
               c.post(base + "/api/extract/paste", headers=H, json={"kind": "text", "content": UR}))
        finish("paste-roman-urdu", ["price_amount", "bedrooms", "bathrooms", "area_value", "agent_phone"],
               c.post(base + "/api/extract/paste", headers=H, json={"kind": "text", "content":
                   "DHA Phase 6 Lahore mein 5 marla ghar for sale hai. Qeemat 2.5 crore. "
                   "4 bedroom, 5 bathroom. Rabta 0300 1234567."}))
        want_html = ["title", "price_amount", "bedrooms", "bathrooms", "kitchens",
                     "area_value", "city", "agent_phone", "description_clean"]
        finish("paste-html", want_html, c.post(base + "/api/extract/paste", headers=H,
               json={"kind": "html", "content": HTML, "source_url": "https://example.com/listing/99"}))
        finish("upload-html", want_html, c.post(base + "/api/extract/upload-html", headers=H,
               files={"file": ("listing.html", HTML.encode(), "text/html")},
               data={"source_url": "https://example.com/listing/99"}))
        b64 = base64.b64encode(PHOTO).decode()
        mhtml = ("MIME-Version: 1.0\nContent-Type: multipart/related; boundary=\"B\"\n\n--B\n"
                 "Content-Type: text/html\nContent-Location: https://example.com/listing/77\n\n"
                 "<html><head><title>1 Kanal House in Model Town</title></head><body>"
                 "<h1>1 Kanal House for Sale in Model Town, Lahore</h1>"
                 "<p>Price: PKR 8 Crore. Bedrooms: 6. Bathrooms: 7. Area: 1 Kanal.</p>"
                 "<img src=\"cid:img1\"></body></html>\n--B\nContent-Type: image/jpeg\n"
                 "Content-ID: <img1>\nContent-Transfer-Encoding: base64\n\n" + b64 + "\n--B--\n")
        finish("upload-mhtml", ["title", "price_amount", "bedrooms", "bathrooms", "area_value"],
               c.post(base + "/api/extract/upload-html", headers=H,
                      files={"file": ("listing.mhtml", mhtml.encode(), "multipart/related")}))
        finish("screenshot-english", want_en, c.post(base + "/api/extract/screenshot", headers=H,
               files={"file": ("shot.png", PHOTO, "image/jpeg")}, data={"ocr_text": EN}))
        finish("screenshot-urdu", ["title", "price_amount", "bedrooms", "bathrooms", "agent_phone"],
               c.post(base + "/api/extract/screenshot", headers=H,
                      files={"file": ("shot2.png", PHOTO, "image/jpeg")}, data={"ocr_text": UR}))
        finish("one-click-capture", want_html, c.post(base + "/api/extract/capture", headers=H, json={
            "source_url": "https://www.zameen.com/Property/lahore-123.html", "title": "10 Marla House",
            "html": HTML, "text": "", "image_urls": [],
            "image_data": ["data:image/jpeg;base64," + b64]}))
        finish("manual-full", ["title", "price_amount", "bedrooms", "bathrooms", "area_value", "city"],
               c.post(base + "/api/extract/manual", headers=H, json={"fields": {
                   "title": "7 Marla House for Sale in Valencia Town, Lahore",
                   "price_amount": 32000000, "price_currency": "PKR", "city": "Lahore",
                   "area_name": "Valencia Town", "bedrooms": 4, "bathrooms": 4,
                   "area_value": 7, "area_unit": "Marla", "purpose": "sale",
                   "description_clean": "Neat house near main boulevard."},
                   "features": ["Terrace", "Store room"]}))
        finish("manual-minimal-photos", ["title"],
               c.post(base + "/api/extract/manual", headers=H,
                      json={"fields": {"title": "House for Sale"}}))
        # Blocked link -> honest failure (alternatives shown in UI screenshot)
        r = c.post(base + "/api/extract/url", headers=H,
                   json={"url": "https://www.zameen.com/Property/lahore_dha-12345.html"})
        job_id = r.json()["job_id"]; job = {}
        for _ in range(60):
            job = c.get(f"{base}/api/jobs/{job_id}", headers=H).json()
            if job.get("status") in ("done", "failed", "cancelled", "blocked"):
                break
            time.sleep(0.5)
        rows.append(("blocked-link", f"status={job.get('status')}", "-", "-",
                     "PASS" if job.get("status") in ("blocked", "failed") else "CHECK"))

        lines = ["# v3.0 fallback routes — completeness + PDF proof", "",
                 "| Route | Fields found/expected | Photos | PDF | Result |",
                 "|---|---|---|---|---|"]
        lines += [f"| {a} | {b} | {cc} | {d} | {e} |" for a, b, cc, d, e in rows]
        (OUT / "COMPLETENESS.md").write_text("\n".join(lines) + "\n")
        print("\n".join(lines))

        # Live-app screenshots: each fallback tab + blocked alternatives.
        sys.path.insert(0, str(ROOT / "backend"))
        from playwright.sync_api import sync_playwright
        from app.browser import launch_chromium
        with sync_playwright() as pw:
            browser = launch_chromium(pw)
            page = browser.new_page(viewport={"width": 1400, "height": 1000})
            page.goto(base + "/login"); page.wait_for_timeout(1200)
            page.evaluate(f"localStorage.setItem('app_token', {json.dumps(token)})")
            for mode in ("paste", "screenshot", "upload", "manual", "bookmarklet"):
                page.goto(f"{base}/create?mode={mode}"); page.wait_for_timeout(2200)
                page.screenshot(path=str(OUT / f"tab-{mode}.png"))
            page.goto(base + "/create?mode=url"); page.wait_for_timeout(2200)
            page.screenshot(path=str(OUT / "tab-url-alternatives.png"))
            browser.close()
        print("screenshots in", OUT)
    finally:
        proc.terminate()


if __name__ == "__main__":
    main()
