#!/usr/bin/env python3
"""v2.7 evidence: live gallery + click-each-style browser screenshots,
API preview/PDF per style with realistic sample photo, proof summary.
Run with backend venv python. Output: ~/workspace/brochure-generator-v2.7-screenshots
"""
import hashlib, io, json, os, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path.home() / "workspace/brochure-generator-v2.7-screenshots"
OUT.mkdir(parents=True, exist_ok=True)
PORT = 8768
BASE = f"http://127.0.0.1:{PORT}"

def req(method, path, token=None, body=None, files=None):
    import httpx
    h = {"Authorization": f"Bearer {token}"} if token else {}
    r = httpx.Client(trust_env=False, timeout=180).request(method, BASE + path, headers=h, json=body, files=files)
    r.raise_for_status()
    return r

def main():
    data = tempfile.mkdtemp(prefix="v27-evidence-")
    env = {**os.environ, "BROCHURE_DATA_DIR": data, "BROCHURE_SECRET": "evidence-secret-0123456789abcdef",
           "BROCHURE_DOWNLOAD_IMAGES": "0"}
    srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app",
                            "--host", "127.0.0.1", "--port", str(PORT)],
                           cwd=ROOT / "backend", env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                if req("GET", "/api/health").status_code == 200: break
            except Exception: time.sleep(1)
        reg = req("POST", "/api/auth/register", body={
            "org_name": "Sample Company", "name": "Waleed",
            "email": "evidence@example.com", "password": "password123"}).json()
        token = reg["access_token"]
        req("POST", "/api/profiles", token, {
            "name": "Sample Company", "tagline": "Homes with trust",
            "phones": ["+92 300 1234567"], "whatsapp": "+92 300 1234567",
            "email": "hello@example.com", "address": "Main Boulevard, Lahore"})
        prop = req("POST", "/api/extract/manual", token, {
            "fields": {"title": "5 Marla House in DHA Phase 6", "category": "house",
                       "purpose": "sale", "price_amount": 25000000, "price_currency": "PKR",
                       "city": "Lahore", "area_name": "DHA Phase 6",
                       "address": "Street 12, DHA Phase 6, Lahore", "area_value": 5,
                       "area_unit": "marla", "bedrooms": 4, "bathrooms": 4,
                       "kitchens": 1, "floors": 2, "lounges": 1, "parking": 2,
                       "description_clean": "A bright family home near the park with a spacious lounge, modern kitchen and a sunny terrace. " * 3},
            "features": ["Terrace", "Modern Kitchen", "Car Porch"]}).json()["property"]
        photo = (ROOT / "templates/sample-photo.jpg").read_bytes()
        for i in range(3):
            req("POST", f"/api/properties/{prop['id']}/images", token,
                files={"files": (f"photo{i}.jpg", io.BytesIO(photo), "image/jpeg")})
        templates = req("GET", "/api/templates", token).json()
        bro = req("POST", "/api/brochures", token,
                  {"property_id": prop["id"], "template_id": templates[0]["id"]}).json()
        summary = {"gallery_cards": len(templates), "styles": {}}

        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            page.goto(BASE + "/templates")
            page.evaluate(f"localStorage.setItem('app_token', {json.dumps(token)})")
            page.reload()
            page.wait_for_timeout(3500)
            # dismiss splash if present
            splash = page.locator('[data-testid="splash"]')
            if splash.count(): splash.first.click(); page.wait_for_timeout(800)
            page.screenshot(path=str(OUT / "browser-gallery.png"), full_page=True)
            cards = page.locator("button:has(img)")
            summary["gallery_card_buttons"] = cards.count()
            for t in templates:
                tid = t["id"]
                card = page.locator(f"[data-template-id='{tid}'] button[role='radio']").first
                if card.count():
                    card.scroll_into_view_if_needed(); card.click(); page.wait_for_timeout(900)
                page.evaluate("window.scrollTo(0,0)"); page.wait_for_timeout(400)
                page.screenshot(path=str(OUT / f"browser-{tid}.png"))
                fonts = page.evaluate("""() => {
                  const fams=['Playfair Display','Anton','Montserrat','Nunito','Space Grotesk','DM Serif Display','Archivo Black','Inter','Cormorant Garamond','Poppins','Bebas Neue','Caveat','JetBrains Mono'];
                  return Object.fromEntries(fams.map(f=>[f, document.fonts.check(`16px "${f}"`)]));}""")
                # API preview + PDF for this style
                if "--browser-only" in sys.argv and (OUT / f"preview-{tid}.png").exists():
                    png = (OUT / f"preview-{tid}.png").read_bytes()
                    pdf = (OUT / f"brochure-{tid}.pdf").read_bytes()
                    summary["styles"][tid] = {
                        "browser_png": f"browser-{tid}.png",
                        "browser_sha": hashlib.sha256((OUT / f"browser-{tid}.png").read_bytes()).hexdigest()[:16],
                        "preview_sha": hashlib.sha256(png).hexdigest()[:16],
                        "pdf_bytes": len(pdf), "pdf_magic": pdf[:4].decode("latin1"),
                        "fonts_loaded": fonts}
                    print("OK", tid, len(pdf)); continue
                req("PATCH", f"/api/brochures/{bro['id']}", token, {"template_id": tid})
                prev = req("POST", f"/api/brochures/{bro['id']}/preview", token).json()
                pages = prev.get("pages") or []
                first = pages[0] if pages else {}
                url = first.get("image_url") or ""
                png = req("GET", url if url.startswith("/") else "/" + url.split("/", 3)[-1], token).content if url else b""
                (OUT / f"preview-{tid}.png").write_bytes(png)
                req("POST", f"/api/brochures/{bro['id']}/render", token, {"format": "pdf"})
                pdf = b""
                for _ in range(90):
                    try:
                        pdf = req("GET", f"/api/brochures/{bro['id']}/download?format=pdf", token).content
                        if pdf[:4] == b"%PDF": break
                    except Exception: pass
                    time.sleep(2)
                (OUT / f"brochure-{tid}.pdf").write_bytes(pdf)
                summary["styles"][tid] = {
                    "browser_png": f"browser-{tid}.png",
                    "browser_sha": hashlib.sha256((OUT / f"browser-{tid}.png").read_bytes()).hexdigest()[:16],
                    "preview_sha": hashlib.sha256(png).hexdigest()[:16],
                    "pdf_bytes": len(pdf), "pdf_magic": pdf[:4].decode("latin1"),
                    "fonts_loaded": fonts}
                print("OK", tid, len(pdf))
            browser.close()
        shas = [s["preview_sha"] for s in summary["styles"].values()]
        summary["unique_preview_hashes"] = len(set(shas))
        bshas = [s["browser_sha"] for s in summary["styles"].values()]
        summary["unique_browser_hashes"] = len(set(bshas))
        (OUT / "proof-summary.json").write_text(json.dumps(summary, indent=1))
        print(json.dumps({k: summary[k] for k in
              ("gallery_cards", "gallery_card_buttons", "unique_preview_hashes", "unique_browser_hashes")}))
    finally:
        srv.terminate()

if __name__ == "__main__":
    main()
