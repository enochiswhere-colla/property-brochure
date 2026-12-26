"""Responsive proof: screenshot key screens at phone->desktop sizes and
assert no horizontal scrolling. Usage: python packaging/responsive_proof.py <base_url> <out_dir>
Requires playwright + chromium (PLAYWRIGHT_BROWSERS_PATH)."""
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE = sys.argv[1]
OUT = Path(sys.argv[2]); OUT.mkdir(parents=True, exist_ok=True)
SIZES = [("360-portrait", 360, 740), ("740-landscape", 740, 360),
         ("768-tablet", 768, 1024), ("1280-desktop", 1280, 800)]

with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True, args=["--no-sandbox"])
    for name, w, h in SIZES:
        page = browser.new_page(viewport={"width": w, "height": h})
        page.goto(BASE, wait_until="networkidle", timeout=60000)
        page.wait_for_timeout(800)
        overflow = page.evaluate(
            "document.documentElement.scrollWidth - document.documentElement.clientWidth")
        page.screenshot(path=str(OUT / f"login-{name}.png"))
        print(f"{name}: horizontal overflow {overflow}px "
              f"({'PASS' if overflow <= 1 else 'FAIL'})")
        page.close()
    browser.close()
print("screenshots in", OUT)
