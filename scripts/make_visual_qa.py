#!/usr/bin/env python3
"""Visual-regression screenshots + sample PDF (clearly-labelled SAMPLE data).

Usage: backend/.venv/bin/python scripts/make_visual_qa.py
Writes docs/screenshots/update-*.png (10 styles EN + Urdu cover/gallery/
contact, 1/5/15-photo cases, empty-profile case) and docs/sample-brochure.pdf.
"""
import sys, tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app import brochure as B  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

SHOTS = ROOT / "docs" / "screenshots"

def sample_images(folder: Path, n: int):
    folder.mkdir(parents=True, exist_ok=True)
    palettes = [(43, 58, 85), (93, 115, 99), (125, 140, 163), (168, 198, 159),
                (201, 180, 138), (70, 90, 120), (110, 80, 90), (60, 110, 90)]
    out = []
    for i in range(n):
        im = Image.new("RGB", (1200, 850), palettes[i % len(palettes)])
        d = ImageDraw.Draw(im)
        d.rectangle([0, 620, 1200, 850], fill=(30, 40, 30))
        d.polygon([(250, 620), (600, 330), (950, 620)], fill=(25, 22, 18))
        d.rectangle([330, 600, 870, 760], fill=(25, 22, 18))
        for x in (400, 560, 700):
            d.rectangle([x, 640, x + 80, 720], fill=(247, 201, 72))
        d.ellipse([950, 90, 1090, 230], fill=(244, 213, 138))
        d.text((40, 790), "SAMPLE IMAGE", fill=(255, 255, 255))
        p = folder / f"sample-{i}.jpg"
        im.save(p, quality=88)
        out.append(p)
    return out

def prop(lang="en"):
    if lang == "ur":
        fields = {"title": {"value": "نمونہ مکان"}, "category": {"value": "house"},
                  "purpose": {"value": "sale"}, "price_amount": {"value": 25000000},
                  "city": {"value": "لاہور"}, "area_name": {"value": "ڈی ایچ اے فیز ۶"},
                  "address": {"value": "نمونہ اسٹریٹ، ڈی ایچ اے فیز ۶، لاہور"},
                  "area_value": {"value": 5}, "area_unit": {"value": "marla"},
                  "bedrooms": {"value": 4}, "bathrooms": {"value": 4},
                  "kitchens": {"value": 1}, "floors": {"value": 2}, "parking": {"value": 2},
                  "description_clean": {"value": "یہ نمونہ تفصیل ہے۔ روشن خاندانی مکان پارک کے قریب ہے۔ " * 4}}
        feats = [{"value": "چھت"}, {"value": "پارک کے قریب"}]
    else:
        fields = {"title": {"value": "Sample house"}, "category": {"value": "house"},
                  "purpose": {"value": "sale"}, "price_amount": {"value": 25000000},
                  "city": {"value": "Lahore"}, "area_name": {"value": "DHA Phase 6"},
                  "address": {"value": "Sample Street, DHA Phase 6, Lahore"},
                  "area_value": {"value": 5}, "area_unit": {"value": "marla"},
                  "bedrooms": {"value": 4}, "bathrooms": {"value": 4},
                  "kitchens": {"value": 1}, "floors": {"value": 2}, "parking": {"value": 2},
                  "description_clean": {"value": "Sample description. A bright family "
                                          "home near the park with a terrace. " * 5}}
        feats = [{"value": "Terrace"}, {"value": "Near Park"}, {"value": "Solar System"}]
    return SimpleNamespace(fields=fields, features=feats, amenities=[],
                           source_url="https://example.com/sample")

PROFILE = dict(name="Sample Company", tagline="Sample tagline",
               phones=["0300 0000000"], whatsapp="0300 0000000",
               email="demo@example.com", address="Sample Street, Lahore",
               website="https://example.com", social={}, colors={}, font="",
               footer="Sample footer text")

def brochure(tid, lang="en"):
    return SimpleNamespace(template_id=tid, layout="a4", language=lang, settings={})

def render_pages(tid, lang, images, profile, tmp):
    html = B.build_html(brochure(tid, lang), prop(lang), profile, images)
    return B.render(html, tmp, f"{tid}-{lang}", "a4", "png")

def main():
    SHOTS.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        imgs5 = sample_images(tmp / "imgs", 15)
        for t in B.BUILTIN_TEMPLATES:
            tid = t["id"]
            for lang in ("en", "ur"):
                pages = render_pages(tid, lang, imgs5[:5], PROFILE, tmp / tid)
                # cover = first, gallery = a middle page, contact = last
                picks = {"cover": pages[0], "gallery": pages[-2], "contact": pages[-1]}
                for name, src in picks.items():
                    dest = SHOTS / f"update-{tid}-{lang}-{name}.png"
                    dest.write_bytes(src.read_bytes())
                print("OK", tid, lang, len(pages), "pages")
        for n in (1, 5, 15):
            pages = render_pages("sidebar-navigator", "en", imgs5[:n], PROFILE, tmp / f"case{n}")
            for i, src in enumerate(pages):
                (SHOTS / f"update-case-{n}photos-p{i+1}.png").write_bytes(src.read_bytes())
            print("OK case", n, "photos", len(pages), "pages")
        pages = render_pages("organic-handmade", "en", imgs5[:5], {"name": "Only Name Co"}, tmp / "empty")
        for i, src in enumerate(pages):
            (SHOTS / f"update-case-empty-profile-p{i+1}.png").write_bytes(src.read_bytes())
        print("OK case empty-profile", len(pages), "pages")
        # Regenerated sample PDF (demo data only, clearly labelled Sample)
        html = B.build_html(brochure("sidebar-navigator"), prop(), PROFILE, imgs5[:5])
        files = B.render(html, tmp / "sample", "sample-brochure", "a4", "pdf")
        (ROOT / "docs" / "sample-brochure.pdf").write_bytes(files[0].read_bytes())
        print("OK docs/sample-brochure.pdf", files[0].stat().st_size)

if __name__ == "__main__":
    main()
