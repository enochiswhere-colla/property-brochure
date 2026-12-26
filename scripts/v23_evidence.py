import io, os, subprocess, sys, tempfile, time
sys.path.insert(0, "tests/backend")
os.environ.setdefault("BROCHURE_DATA_DIR", tempfile.mkdtemp(prefix="v23-shots-"))
os.environ["BROCHURE_SECRET"] = "shots-secret"
os.environ["BROCHURE_DOWNLOAD_IMAGES"] = "0"
sys.path.insert(0, "backend")
from PIL import Image, ImageDraw
import test_watermark_integration as T
from fastapi.testclient import TestClient
from app.main import app

OUT = os.path.expanduser("~/workspace/brochure-generator-v2.3-screenshots")
os.makedirs(OUT, exist_ok=True)
SAMPLE = os.path.expanduser("~/workspace/proactivity/2026-12-20-morning/test-pack")

def coloured_logo_bytes():
    img = T.house_scene(); d = ImageDraw.Draw(img)
    d.ellipse([60, 700, 300, 880], fill=(230, 120, 20), outline=(255,255,255), width=4)
    d.text((95, 765), "SUNRISE", font=T._font(30), fill=(255,255,255))
    d.text((105, 800), "HOMES", font=T._font(30), fill=(255,255,255))
    return T._jpeg(img)

def side_by_side(before_b, after_b, name, label):
    b = Image.open(io.BytesIO(before_b)).convert("RGB")
    a = Image.open(io.BytesIO(after_b)).convert("RGB")
    w, h = 800, 600
    b = b.resize((w, h)); a = a.resize((w, h))
    canvas = Image.new("RGB", (w*2+30, h+70), (255,255,255))
    canvas.paste(b, (0, 70)); canvas.paste(a, (w+30, 70))
    d = ImageDraw.Draw(canvas)
    d.text((10, 18), f"{label} — BEFORE (with logo)", font=T._font(26), fill=(20,20,20))
    d.text((w+40, 18), "AFTER (auto-cleaned)", font=T._font(26), fill=(20,20,20))
    canvas.save(os.path.join(OUT, name))
    print("saved", name)

with TestClient(app) as c:
    r = c.post("/api/auth/register", json={"org_name": "Shots Org", "name": "Shots",
               "email": "shots@example.com", "password": "password123"})
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    token = r.json()["access_token"]
    # extraction from sample page
    html = open(os.path.join(SAMPLE, "1-SAMPLE-property-page.html"), "rb").read()
    r = c.post("/api/extract/upload-html", headers=h,
               files={"file": ("sample.html", html, "text/html")})
    print("extract", r.status_code)
    prop = r.json()["property"]; pid = prop["id"]
    fields = prop["fields"]
    filled = sum(1 for v in fields.values() if isinstance(v, dict) and v.get("value") not in (None, ""))
    print("fields filled:", filled, "of", len(fields))
    # confirm rights + upload fixtures
    c.post(f"/api/properties/{pid}/attest", headers=h, json={"authorized": True})
    fixtures = {"corner-badge": T.corner_logo_bytes(), "banner-strip": T.banner_bytes(),
                "diagonal-text": T.diagonal_bytes(), "coloured-logo": coloured_logo_bytes(),
                "sample-photo": open(os.path.join(SAMPLE, "2-SAMPLE-photo-with-logo.png"), "rb").read()}
    results = {}
    for name, data in fixtures.items():
        im = T.upload(c, h, pid, data, rights="own")
        iid = im["id"]
        try:
            st = T.wait_status(c, h, iid, {"cleaned", "flagged", "none_found", "kept_original"}, timeout=120)
        except AssertionError:
            st = c.get(f"/api/images/{iid}/clean-status", headers=h).json()
        results[name] = st
        print(name, st.get("status"), st.get("confidence"))
        if st.get("status") in ("cleaned", "flagged") and st.get("cleaned_url"):
            after = c.get(st["cleaned_url"], headers=h).content
            side_by_side(data, after, f"watermark-{name}-before-after.png", name.replace("-", " ").title())
    # UI screenshots with Playwright against a real server
    env = dict(os.environ); env["BROCHURE_DATA_DIR"] = os.environ["BROCHURE_DATA_DIR"]
    srv = subprocess.Popen(["backend/.venv/bin/python", "-m", "uvicorn", "app.main:app",
                            "--app-dir", "backend", "--port", "8765"],
                           env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(40):
            try:
                import urllib.request
                urllib.request.urlopen("http://127.0.0.1:8765/api/health", timeout=2); break
            except Exception:
                time.sleep(0.5)
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            b = p.chromium.launch()
            pg = b.new_page(viewport={"width": 1280, "height": 900})
            pg.goto("http://127.0.0.1:8765/login")
            pg.evaluate(f"localStorage.setItem('app_token', '{token}')")
            pg.goto("http://127.0.0.1:8765/create")
            pg.wait_for_timeout(1500)
            pg.get_by_text("Upload HTML file").first.click()
            pg.wait_for_timeout(800)
            pg.locator("input[type=file]").first.set_input_files(os.path.join(SAMPLE, "1-SAMPLE-property-page.html"))
            pg.wait_for_timeout(1200)
            for label in ("Start", "Read", "Upload", "Continue"):
                try:
                    pg.get_by_role("button", name=label).first.click(timeout=1500); break
                except Exception:
                    continue
            pg.wait_for_timeout(4000)
            pg.screenshot(path=os.path.join(OUT, "ui-check-details.png"))
            # add the sample photo in the photos area and let cleaning run
            try:
                pg.locator("input[type=file][accept*='image']").first.set_input_files(
                    os.path.join(SAMPLE, "2-SAMPLE-photo-with-logo.png"))
                pg.wait_for_timeout(1500)
                for label in ("My own photo", "I own", "Own", "Confirm", "Yes"):
                    try:
                        pg.get_by_text(label, exact=False).first.click(timeout=1500); break
                    except Exception:
                        continue
                pg.wait_for_timeout(6000)
            except Exception as e:
                print("photo ui step:", e)
            pg.screenshot(path=os.path.join(OUT, "ui-cleaning-states.png"))
            pg.goto("http://127.0.0.1:8765/settings")
            pg.wait_for_timeout(2000)
            pg.screenshot(path=os.path.join(OUT, "ui-settings-ai-clean.png"))
            pg.goto("http://127.0.0.1:8765/templates")
            pg.wait_for_timeout(2000)
            pg.screenshot(path=os.path.join(OUT, "ui-templates-picker.png"))
            b.close()
        print("ui shots done")
    finally:
        srv.terminate()
print("RESULTS", {k: (v.get("status"), v.get("confidence")) for k, v in results.items()})
