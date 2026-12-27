#!/usr/bin/env python3
"""Render a cover thumbnail per theme from the REAL brochure output.

Thumbnails are generated with backend build_html() + the same Playwright
render used for customer PDFs, so the picker shows what users actually
get (fonts, layout defaults, footers) instead of a separate contract
document. Writes thumbs/<theme-id>.png (794x1123, A4 at 96dpi).

Usage: backend/.venv/bin/python templates/make_thumbs.py [--screenshots DIR]
With --screenshots, also writes full-size cover-<id>.png renders to DIR.
"""
import sys, tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app import brochure as B  # noqa: E402
from PIL import Image  # noqa: E402

SAMPLE = ROOT / "templates" / "sample-photo.jpg"

def _photo(path: Path, seed: int) -> Path:
    """Realistic sample property photo (AI-generated for this software,
    templates/sample-photo.jpg) with a seed-varied crop so gallery pages
    show varied but real photography — never a cartoon illustration."""
    img = Image.open(SAMPLE).convert("RGB")
    w, h = img.size
    crops = [(0, 0, w, h), (0, 0, int(w * .72), h), (int(w * .28), 0, w, h),
             (int(w * .14), 0, int(w * .86), int(h * .82)),
             (0, int(h * .12), int(w * .8), h), (int(w * .2), int(h * .1), w, h),
             (int(w * .08), 0, int(w * .92), int(h * .9)),
             (int(w * .32), int(h * .05), w, int(h * .95))]
    img.crop(crops[seed % len(crops)]).resize((1200, 800)).save(path, quality=88)
    return path

def _prop():
    F = lambda v: {"value": v}
    fields = {
        "title": F("5 Marla House in DHA Phase 6"), "category": F("house"),
        "purpose": F("sale"), "price_amount": F(25000000),
        "price_currency": F("PKR"), "city": F("Lahore"),
        "area_name": F("DHA Phase 6"), "address": F("Street 12, DHA Phase 6, Lahore"),
        "area_value": F(5), "area_unit": F("marla"),
        "covered_area": F(2450), "covered_area_unit": F("sqft"),
        "bedrooms": F(4), "bathrooms": F(4), "kitchens": F(1), "floors": F(2),
        "lounges": F(1), "parking": F(2), "construction_year": F(2022),
        "description_clean": F(
            "A bright family home near the park with a spacious lounge, "
            "modern kitchen and a sunny terrace. Close to schools, markets "
            "and the main boulevard, in a quiet and secure street. " * 3),
    }
    return SimpleNamespace(
        fields=fields,
        features=[F("Terrace"), F("Modern Kitchen"), F("Car Porch")],
        amenities=[F("Near Park"), F("Near School"), F("Near Market")],
        nearby=[F("Near Park"), F("Near School")],
        extra_specs=[], source_url="https://example.com/l/1")

def _profile():
    return dict(name="Sample Company", tagline="Homes with trust",
                phones=["+92 300 1234567"], whatsapp="+92 300 1234567",
                email="hello@example.com", address="Main Boulevard, Lahore",
                website="https://example.com", social={"facebook": "fb.com/sample"},
                colors={}, font="", footer="Call us today")

def main() -> int:
    out_dir = ROOT / "templates" / "thumbs"
    out_dir.mkdir(exist_ok=True)
    shots_dir = None
    if "--screenshots" in sys.argv:
        shots_dir = Path(sys.argv[sys.argv.index("--screenshots") + 1]).expanduser()
        shots_dir.mkdir(parents=True, exist_ok=True)
    ok = True
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        imgs = [_photo(tmp / f"photo{i}.jpg", i) for i in range(8)]
        for t in B.BUILTIN_TEMPLATES:
            tid = t["id"]
            bro = SimpleNamespace(template_id=tid, layout="a4", language="en", settings={})
            html = B.build_html(bro, _prop(), _profile(), imgs)
            files = B.render(html, tmp / tid, tid, "a4", "png")
            first = next((f for f in files if f.suffix == ".png"), None)
            out = out_dir / f"{tid}.png"
            if first and first.exists():
                im = Image.open(first).convert("RGB")
                im.resize((560, 792)).quantize(colors=192).save(out, optimize=True)
                if shots_dir:
                    im.save(shots_dir / f"cover-{tid}.png")
            # A stale thumbnail from an earlier run must never mask
            # a failed render: require a fresh file from this run.
            good = bool(first and first.exists()
                        and out.exists() and out.stat().st_size > 5000)
            print(("OK  " if good else "FAIL"), tid, out.stat().st_size if out.exists() else 0)
            ok = ok and good
    return 0 if ok else 1

if __name__ == "__main__":
    raise SystemExit(main())
