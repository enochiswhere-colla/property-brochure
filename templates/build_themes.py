#!/usr/bin/env python3
"""Generate the 15 v2.8 theme CSS files from one shared base + per-style
overrides. Run: python3 templates/build_themes.py

Design source: owner-approved gradient previews (2026-12-21, corrected
straight-text sheet) lifted with DESIGN-RESEARCH-v2.5 principles: 3-second
hierarchy (photo -> price -> place -> stats -> phone), price as largest
text with a smaller currency token, Beds/Baths/Area stat order, hero
40-60% of the cover, neighbouring-hue oklch gradients, Urdu Nastaliq at
line-height 2.1 with no letter-spacing. Hard rules: gradient in every
style, no harsh red/yellow, ZERO rotate transforms anywhere.

v2.8: NO full-page SVG feTurbulence grain overlay. Chromium rasterized
it into a ~12 MB image per PDF page (Minimal Editorial/Dark Tech PDFs
were ~13 MB, Bold Poster 3.8 MB); at opacity .03 it was visually
negligible and the multi-stop radial+linear gradients stay smooth
without it. Guarded by test_no_raster_grain_overlay_inflating_pdfs.
"""
from pathlib import Path

HERE = Path(__file__).resolve().parent

BASE = """
*{margin:0;padding:0;box-sizing:border-box}
.brochure{font-family:var(--font-body);color:var(--ink);background:var(--paper);
 -webkit-print-color-adjust:exact;print-color-adjust:exact;line-height:1.55;font-size:11pt}
.brochure img{max-width:100%;display:block;object-fit:cover;object-position:center 35%}
.brochure a{color:inherit;text-decoration:none}
.brochure[data-layout="a4"] .page{width:210mm;height:297mm;padding:14mm;overflow:hidden;
 position:relative;page-break-after:always;break-after:page;background:var(--paper)}
.brochure[data-layout="a4"] .page:last-child{page-break-after:auto;break-after:auto}
.brochure[data-layout="digital"]{max-width:1080px;margin:0 auto}
.brochure[data-layout="digital"] .page{width:100%;padding:56px;overflow:hidden;position:relative;background:var(--paper)}
.brochure.bleed[data-layout="a4"] .page{width:216mm;height:303mm;padding:17mm}
@page{size:A4;margin:0}
@media print{body{margin:0}.brochure[data-layout="digital"]{max-width:none}
 .brochure .page{box-shadow:none!important;margin:0!important}}
@media screen{.brochure[data-layout="a4"] .page{margin:0 auto 24px;box-shadow:0 10px 40px rgba(0,0,0,.18)}}
/* cover */
.brand-bar{display:flex;align-items:center;gap:14px}
.logo{height:52px;width:auto;max-width:200px;object-fit:contain}
.brand-bar .brand-name{font-family:var(--font-display);font-size:15pt;font-weight:700;line-height:1.15}
.brand-bar .brand-tagline{font-size:9pt;color:var(--ink-soft)}
.hero-img{width:100%;object-fit:cover}
.badge{display:inline-block;padding:5px 14px;font-size:8.5pt;font-weight:700;letter-spacing:.18em;
 text-transform:uppercase;background:var(--brand-accent);color:#fff}
.title{font-family:var(--font-display);font-size:32pt;line-height:1.08;font-weight:700;overflow-wrap:break-word}
.subtitle{font-size:13pt;color:var(--ink-soft);line-height:1.45;overflow-wrap:break-word}
.price{font-family:var(--font-display);font-size:28pt;line-height:1.05;font-weight:700;
 font-variant-numeric:tabular-nums lining-nums;margin-top:3mm}
.price-currency{font-size:.52em;font-weight:600}
.stats-strip{display:flex;flex-wrap:wrap}
.stat{text-align:center;break-inside:avoid}
.stat-value{font-family:var(--font-display);font-size:19pt;font-weight:700;line-height:1.1;
 font-variant-numeric:tabular-nums lining-nums}
.stat-label{font-size:8pt;letter-spacing:.14em;text-transform:uppercase;color:var(--ink-soft)}
/* content blocks */
.block{margin-top:6mm;break-inside:avoid}
.block-title{font-family:var(--font-display);font-size:16pt;font-weight:700;margin-bottom:3mm;overflow-wrap:break-word}
.overview{font-size:11.5pt;line-height:1.65}
.description{font-size:11pt;line-height:1.7}
.specs-table{width:100%;border-collapse:collapse;font-size:10.5pt}
.specs-table th,.specs-table td{padding:2mm 3mm;text-align:start;vertical-align:top;overflow-wrap:anywhere}
.specs-table th{font-weight:600;color:var(--ink-soft);width:38%}
.features-grid{display:grid;grid-template-columns:1fr 1fr;gap:2.5mm}
.feature{font-size:10.5pt;padding:2.4mm 3.5mm;line-height:1.4;overflow-wrap:break-word}
.feature::before{content:"✓ ";color:var(--brand-accent);font-weight:700}
.gallery{display:grid;gap:4mm}
.gallery-item{position:relative;overflow:hidden;break-inside:avoid}
.gallery-item img{width:100%;height:100%;object-fit:cover}
/* Caption overlays the photo bottom: img is height:100% of the item, so a
   caption in normal flow was pushed past the item and clipped by
   overflow:hidden. Keep in sync with _safety_css in backend/app/brochure.py. */
.gallery-item figcaption{position:absolute;left:0;right:0;bottom:0;z-index:2;
 font-size:8.5pt;color:#fff;text-align:center;padding:6mm 3mm 2mm;
 background:linear-gradient(to top,rgba(10,6,3,.78),rgba(10,6,3,0))}
.address-block{padding:5mm 6mm;font-size:11pt;line-height:1.65}
.contact-card{padding:7mm}
.contact-card .contact-name{font-family:var(--font-display);font-size:19pt;font-weight:700}
.contact-card .contact-line{font-size:11.5pt;margin-top:2mm;line-height:1.6}
.qr-block{display:flex;align-items:center;gap:5mm}
.qr-block img{width:25mm;height:25mm;object-fit:contain;background:#fff;padding:4px}
.brochure .qr{background:#fff;padding:2.2mm;object-fit:contain}
.footer{font-size:8.5pt;color:var(--ink-soft);line-height:1.6}
.page-footer .foot-name{font-family:var(--font-display)}
/* structure: poster */
.brochure .page.struct-poster{padding:0}
.brochure .struct-poster .page-body{padding:14mm 14mm 8mm}
.brochure[data-layout="digital"] .struct-poster .page-body{padding:56px 56px 32px}
.brochure[data-structure="poster"] .page-footer{margin:0;padding:3mm 14mm}
/* structure: split */
.brochure .page.struct-split{padding:0}
.brochure .split-cover{display:grid;grid-template-columns:58% 42%;flex:1 1 auto;min-height:0}
.brochure .split-cover.split-no-photo{grid-template-columns:1fr}
.brochure .split-photo{min-height:0}
.brochure .split-photo .hero-img{height:100%!important;width:100%}
.brochure .split-panel{padding:14mm 10mm;display:flex;flex-direction:column;gap:5mm;overflow:hidden}
.brochure[data-layout="digital"] .split-panel{padding:56px 40px}
.brochure[data-structure="split"] .page-footer{margin:0;padding:3mm 14mm}
.brochure[data-structure="split"] .detail-page,.brochure[data-structure="split"] .gallery-page{border-inline-start:6mm solid var(--brand-primary)}
.brochure[data-structure="split"] .split-alt{border-inline-start:none;border-inline-end:6mm solid var(--brand-primary)}
/* structure: cinematic */
.brochure .page.struct-cinematic{padding:0}
.brochure .struct-cinematic .page-body{position:relative}
.brochure .struct-cinematic .hero-img{position:absolute;inset:0;width:100%;height:100%!important}
.brochure .cine-scrim{position:absolute;inset:0;background:linear-gradient(to top in oklch,rgba(18,13,8,.86),rgba(18,13,8,.35) 42%,rgba(18,13,8,0) 68%),linear-gradient(to bottom in oklch,rgba(18,13,8,.45),rgba(18,13,8,0) 30%)}
.brochure .cine-content{position:relative;z-index:2;flex:1 1 auto;display:flex;flex-direction:column;padding:14mm;color:#fff}
.brochure[data-layout="digital"] .cine-content{padding:56px}
.brochure .cine-spacer{flex:1 1 auto}
.brochure[data-structure="cinematic"] .page-footer{margin:0;padding:3mm 14mm}
/* structure: magazine */
.brochure .struct-magazine .hero-img{width:calc(100% + 14mm);margin-inline-start:10mm}
.brochure .pull-quote{font-family:var(--font-display);font-size:13.5pt;line-height:1.4;font-style:italic;
 border-top:2px solid var(--brand-accent);border-bottom:1px solid var(--line);padding:4mm 0;margin-top:6mm}
/* structure: infographic */
.brochure .flow-steps{display:flex;flex-wrap:wrap;gap:3mm;list-style:none;margin-top:6mm;width:100%}
.brochure .flow-step{flex:1 1 24mm;position:relative;text-align:center;padding:4mm 2mm}
.brochure .flow-step .stat-value{display:block}
.brochure .flow-step .stat-label{display:block;margin-top:1.5mm}
.brochure .flow-bar{height:2.2mm;border-radius:99px;margin-top:4mm;background:var(--grad)}
/* structure: sidebar */
.brochure .page.has-sidebar{display:grid;grid-template-columns:40mm 1fr;grid-template-rows:1fr auto;padding:0}
.brochure[data-layout="digital"] .page.has-sidebar{grid-template-columns:210px 1fr}
.brochure .side-nav{grid-row:1/3;padding:14mm 7mm;color:#fff;display:flex;flex-direction:column;gap:3mm}
.brochure .side-num{font-family:var(--font-display);font-size:30pt;font-weight:800;line-height:1}
.brochure .side-title{font-size:10pt;font-weight:700;letter-spacing:.18em;text-transform:uppercase}
.brochure .side-company{margin-top:auto;font-family:var(--font-display);font-weight:700;font-size:12pt;overflow-wrap:anywhere}
.brochure .side-phone{font-size:11pt;font-weight:700;font-variant-numeric:tabular-nums}
.brochure .has-sidebar .page-body{padding:14mm 12mm 6mm;min-width:0}
.brochure[data-layout="digital"] .has-sidebar .page-body{padding:56px 48px 24px}
.brochure[data-structure="sidebar"] .page-footer{grid-column:2;margin:0;padding:3mm 12mm}
.brochure[data-structure="sidebar"] .contact{margin:6mm 0 0}
/* RTL / Urdu: Nastaliq, tall leading, no spacing/caps tricks */
.brochure[dir="rtl"]{font-family:"Noto Nastaliq Urdu","Noto Sans Arabic",serif;line-height:2.1}
.brochure[dir="rtl"] .title,.brochure[dir="rtl"] .block-title,.brochure[dir="rtl"] .price,
.brochure[dir="rtl"] .brand-bar .brand-name,.brochure[dir="rtl"] .side-title{font-family:"Noto Nastaliq Urdu","Noto Sans Arabic",serif;line-height:1.9}
.brochure[dir="rtl"] .badge,.brochure[dir="rtl"] .stat-label,.brochure[dir="rtl"] .side-title{letter-spacing:0;text-transform:none}
.brochure[dir="rtl"] .specs-table th,.brochure[dir="rtl"] .specs-table td{text-align:right}
.brochure[dir="rtl"] .price,.brochure[dir="rtl"] .stat-value,.brochure[dir="rtl"] .side-phone{direction:ltr;unicode-bidi:isolate}
.brochure[dir="rtl"] .price{text-align:right}
"""

def theme(vars_, css):
    return vars_ + css

THEMES = {}

THEMES["minimal-editorial"] = theme(
""".brochure{--brand-primary:#17130f;--brand-secondary:#241c14;--brand-accent:#d9a441;
--ink:#f3ead9;--ink-soft:#c4b096;--paper:#1b1510;--line:#453322;
--grad:linear-gradient(90deg in oklch,#e8c87e,#d9a441)}""",
"""
.brochure .page{background:radial-gradient(90mm 60mm at 100% 0%,rgba(140,90,43,.35),rgba(140,90,43,0) 70%),linear-gradient(160deg in oklch,#17130f,#241c14 60%,#2e2015)}
.brochure[data-layout="a4"] .page{padding:17mm}
.brochure .brand-bar{border-bottom:1px solid var(--line);padding-bottom:4mm}
.brochure .brand-bar .brand-name{font-size:13pt;letter-spacing:.14em;text-transform:uppercase;color:#f3ead9}
.brochure .brand-bar .brand-tagline{letter-spacing:.18em;text-transform:uppercase;font-size:8pt}
.brochure .page .hero-img{width:86%;height:118mm;margin:8mm 0 0 auto;border:1px solid #8c5a2b;outline:5mm solid rgba(140,90,43,.18);outline-offset:-6mm;box-shadow:0 3mm 10mm rgba(0,0,0,.5)}
.brochure .cover-text{margin-inline-start:12mm;max-width:150mm}
.brochure .badge{background:none;color:#e8c87e;padding:0;border-bottom:2px solid;border-image:var(--grad) 1}
.brochure .title{font-size:34pt;font-weight:500;margin-top:4mm;color:#f7f0df}
.brochure .price{font-size:28pt;font-weight:600}
.brochure .subtitle{font-style:italic;font-family:var(--font-display);font-size:13pt;margin-top:2mm}
.brochure .stats-strip{margin:7mm 0 0 12mm;border-top:1px solid var(--line);border-bottom:1px solid var(--line);padding:4mm 0;gap:7mm;justify-content:flex-start}
.brochure .page .stat{background:none;border:none;padding:0;text-align:start;flex:none;min-width:0;color:var(--ink)}
.brochure .stat-value{font-size:17pt;color:#e8c87e}
.brochure .block-title{font-size:15pt;font-weight:500;border-bottom:1px solid var(--line);padding-bottom:2mm;color:#f3ead9}
.brochure .specs-table tr{border-bottom:1px solid var(--line)}
.brochure .feature{border-bottom:1px solid var(--line);padding-inline-start:0}
.brochure .gallery-item{border:1px solid #8c5a2b;box-shadow:0 2mm 8mm rgba(0,0,0,.45)}
.brochure .address-block{border-inline-start:2px solid #d9a441}
.brochure .contact-page .company-name{font-weight:500}
""")

THEMES["bold-poster"] = theme(
""".brochure{--brand-primary:#8c5a2b;--brand-secondary:#2e2015;--brand-accent:#e8c87e;
--ink:#f3ead9;--ink-soft:#d8c49a;--paper:#33200f;--line:#5c3d24;
--grad:linear-gradient(135deg in oklch,#8c5a2b 0%,#6b4423 45%,#33200f 100%)}""",
"""
.brochure .page.struct-poster{background:radial-gradient(100mm 70mm at 100% 0%,rgba(232,200,126,.28),rgba(232,200,126,0) 70%),var(--grad);color:#fff}
.brochure .struct-poster .page-body{position:relative}
.brochure .struct-poster .brand-bar{color:#fff}
.brochure .struct-poster .brand-tagline{color:#efe3cb}
.brochure .struct-poster .badge{background:#f3ead9;color:#33241a;border-radius:99px}
.brochure .struct-poster .title{font-size:46pt;line-height:.98;text-transform:uppercase;letter-spacing:.005em;margin-top:5mm;max-width:170mm}
.brochure .struct-poster .price{font-size:40pt;margin-top:4mm;color:#ffe9b8}
.brochure .struct-poster .subtitle{color:#f3ead9;font-family:var(--font-label);font-weight:600;font-size:14pt;margin-top:2mm}
.brochure .struct-poster .hero-img{height:72mm;margin-top:7mm;border:2px solid #e8c87e;box-shadow:0 3mm 10mm rgba(0,0,0,.45)}
.brochure .struct-poster.no-hero .title{font-size:54pt;margin-top:16mm}
.brochure .struct-poster .stats-strip{gap:3mm;margin-top:6mm;justify-content:flex-start}
.brochure .struct-poster .stat{background:rgba(20,12,6,.45);border:1px solid rgba(232,200,126,.55);border-radius:3mm;color:#fff}
.brochure .struct-poster .stat-value,.brochure .struct-poster .stat-label{color:#fff}
.brochure .detail-page,.brochure .gallery-page{background:linear-gradient(160deg in oklch,#241708,#33200f 60%,#1f150e)}
.brochure .block-title{text-transform:uppercase;font-family:var(--font-label);font-size:14pt;letter-spacing:.06em;color:#ffe9b8;border-bottom:3px solid;border-image:linear-gradient(90deg in oklch,#e8c87e,#8c5a2b) 1;padding-bottom:2mm}
.brochure .specs-table tr:nth-child(even){background:rgba(243,234,217,.06)}
.brochure .feature{background:rgba(243,234,217,.08);border-radius:2mm}
.brochure .gallery-item{border:2px solid #8c5a2b}
.brochure .contact-page{background:var(--grad);color:#fff;border-radius:4mm;padding:10mm}
.brochure .contact-page .company-name{color:#fff}
""")

THEMES["corporate-grid"] = theme(
""".brochure{--brand-primary:#16100b;--brand-secondary:#2a1d12;--brand-accent:#d9a441;
--ink:#f3ead9;--ink-soft:#c4b096;--paper:#1a120b;--line:#453322;
--grad:linear-gradient(90deg in oklch,#16100b,#3a2817)}""",
"""
.brochure .page{background:linear-gradient(170deg in oklch,#16100b,#241a12 55%,#2e2015)}
.brochure .brand-bar{background:linear-gradient(90deg in oklch,#0f0b07,#2a1d12);color:#fff;margin:-14mm -14mm 7mm;padding:7mm 14mm;border-bottom:2.2mm solid #d9a441}
.brochure.bleed .brand-bar{margin:-17mm -17mm 7mm;padding:10mm 17mm}
.brochure[data-layout="digital"] .brand-bar{margin:-56px -56px 32px;padding:32px 56px}
.brochure .brand-bar .brand-name{font-size:14pt;letter-spacing:.1em;text-transform:uppercase}
.brochure .brand-bar .brand-tagline{color:#d8c49a;letter-spacing:.16em;text-transform:uppercase;font-size:8pt}
.brochure .page .hero-img{height:108mm;border-radius:2mm;border:1px solid #5c3d24}
.brochure .badge{border-radius:1mm;margin-top:6mm;background:linear-gradient(90deg in oklch,#6b4423,#8c5a2b);color:#fff}
.brochure .title{font-size:28pt;font-weight:800;margin-top:3.5mm;color:#f7f0df}
.brochure .price{display:inline-block;background:linear-gradient(135deg in oklch,#8c5a2b,#6b4423);color:#fff;padding:3mm 6mm;border-radius:2mm;font-size:26pt}
.brochure .subtitle{margin-top:3mm}
.brochure .stats-strip{gap:3mm;margin-top:6mm}
.brochure .page .stat{background:rgba(243,234,217,.07);border:1px solid #5c3d24;border-top:3px solid #d9a441;border-radius:2mm;color:#fff}
.brochure .page .stat .stat-value{color:#ffe9b8}
.brochure .page .stat .stat-label{color:#d8c49a}
.brochure .block-title{font-size:13pt;text-transform:uppercase;letter-spacing:.08em;color:#ffe9b8;border-bottom:2px solid #d9a441;display:inline-block;padding-bottom:1.5mm}
.brochure .specs-table tr:nth-child(even){background:rgba(243,234,217,.05)}
.brochure .specs-table td{text-align:end;font-variant-numeric:tabular-nums}
.brochure .feature{background:rgba(243,234,217,.06);border-inline-start:4px solid #d9a441;border-radius:1mm}
.brochure .gallery-item{border-radius:2mm;border:1px solid #5c3d24}
.brochure .address-block{background:rgba(243,234,217,.06);border-radius:2mm}
.brochure .contact-page{background:linear-gradient(135deg in oklch,#2a1d12,#4a3520);color:#fff;border-radius:3mm;padding:10mm}
.brochure .contact-page .company-name{color:#fff}
""")

THEMES["soft-rounded"] = theme(
""".brochure{--brand-primary:#3a2417;--brand-secondary:#2e1c11;--brand-accent:#e8c87e;
--ink:#f7f0df;--ink-soft:#d8c49a;--paper:#2a1a10;--line:#5c4030;
--grad:linear-gradient(135deg in oklch,#b07d42,#8c5a2b)}""",
"""
.brochure .page{background:radial-gradient(90mm 60mm at 100% 0%,rgba(217,164,65,.30),rgba(217,164,65,0) 70%),radial-gradient(90mm 70mm at 0% 100%,rgba(140,90,43,.35),rgba(140,90,43,0) 70%),linear-gradient(160deg in oklch,#241610,#3a2417 60%,#2e1c11)}
.brochure .brand-bar .brand-name{font-weight:800;color:#f7f0df}
.brochure .page .hero-img{height:122mm;border-radius:8mm;border:1px solid rgba(232,200,126,.5);box-shadow:0 3mm 10mm rgba(0,0,0,.5)}
.brochure .badge{background:linear-gradient(90deg in oklch,#b07d42,#d9a441);color:#241610;border-radius:99px;text-transform:none;letter-spacing:.02em;font-size:10pt;padding:2mm 5mm;margin-top:6mm}
.brochure .title{font-size:30pt;font-weight:800;color:#f7f0df;margin-top:4mm}
.brochure .price{display:inline-block;background:var(--grad);color:#fff;padding:3mm 7mm;border-radius:99px;font-size:26pt;box-shadow:0 2mm 6mm rgba(0,0,0,.4)}
.brochure .subtitle{margin-top:3mm}
.brochure .stats-strip{gap:3.5mm;margin-top:6mm}
.brochure .page .stat{background:rgba(247,240,223,.09);border:1px solid rgba(232,200,126,.4);border-radius:6mm;color:var(--ink)}
.brochure .page .stat .stat-value{color:#ffe9b8}
.brochure .block-title{font-weight:800;color:#ffe9b8}
.brochure .specs-table{background:rgba(247,240,223,.06);border-radius:5mm;overflow:hidden}
.brochure .specs-table tr:nth-child(even){background:rgba(247,240,223,.05)}
.brochure .feature{background:rgba(247,240,223,.09);border-radius:99px}
.brochure .gallery-item{border-radius:7mm;border:1px solid rgba(232,200,126,.4)}
.brochure .gallery-3 .gallery-item:first-child{border-radius:50% 50% 7mm 7mm/16% 16% 7mm 7mm}
.brochure .address-block{background:rgba(247,240,223,.08);border-radius:6mm}
.brochure .contact-page{background:linear-gradient(150deg in oklch,#3a2417,#241610);border:1px solid rgba(232,200,126,.4);border-radius:8mm;padding:10mm}
""")

THEMES["dark-tech"] = theme(
""".brochure{--brand-primary:#120c07;--brand-secondary:#241a12;--brand-accent:#e8c87e;
--ink:#f3ead9;--ink-soft:#c4b096;--paper:#150e08;--line:#453322;
--grad:linear-gradient(135deg in oklch,#120c07 0%,#2e2015 55%,#1a120b 100%)}""",
"""
.brochure .page{background:radial-gradient(80mm 55mm at 100% 0%,rgba(217,164,65,.22),rgba(217,164,65,0) 70%),radial-gradient(80mm 60mm at 0% 100%,rgba(140,90,43,.30),rgba(140,90,43,0) 70%),var(--grad);color:var(--ink)}
.brochure .page-body{background-image:linear-gradient(rgba(255,255,255,.045) 1px,transparent 1px),linear-gradient(90deg,rgba(255,255,255,.045) 1px,transparent 1px);background-size:8mm 8mm}
.brochure .brand-bar .brand-name{letter-spacing:.08em;text-transform:uppercase;font-size:13pt}
.brochure .brand-bar .brand-tagline{color:#d8c49a;font-family:var(--font-label);font-size:8.5pt}
.brochure .page .hero-img{height:122mm;border:1px solid rgba(232,200,126,.45);border-radius:3mm}
.brochure .badge{background:none;border:1px solid #e8c87e;color:#ffe9b8;font-family:var(--font-label);margin-top:6mm}
.brochure .title{font-size:32pt;font-weight:700;margin-top:4mm}
.brochure .price{font-size:32pt;color:#ffe9b8;text-shadow:0 0 18px rgba(217,164,65,.45)}
.brochure .subtitle{color:#e0d2b4;margin-top:2mm}
.brochure .stats-strip{gap:3mm;margin-top:6mm}
.brochure .page .stat{background:rgba(21,14,8,.72);border:1px solid #5c3d24;border-radius:2mm;color:var(--ink)}
.brochure .page .stat .stat-value{color:#fff}
.brochure .page .stat .stat-label{color:#d8c49a;font-family:var(--font-label)}
.brochure .block-title{color:#ffe9b8;font-family:var(--font-label);font-size:12pt;letter-spacing:.14em;text-transform:uppercase}
.brochure .specs-table th{color:#d8c49a;font-family:var(--font-label);font-size:9.5pt}
.brochure .specs-table tr{border-bottom:1px solid #453322}
.brochure .feature{background:rgba(46,32,21,.75);border:1px solid #453322;border-radius:2mm}
.brochure .gallery-item{border:1px solid rgba(232,200,126,.4);border-radius:3mm}
.brochure .address-block{border:1px solid #453322;border-radius:3mm}
.brochure .contact-page{border:1px solid #453322;border-radius:4mm;padding:10mm}
.brochure .contact-page .company-name{color:#fff}
""")

THEMES["magazine-asymmetric"] = theme(
""".brochure{--brand-primary:#1d130c;--brand-secondary:#2e2015;--brand-accent:#e8c87e;
--ink:#f3ead9;--ink-soft:#c4b096;--paper:#20150d;--line:#4a3826;
--grad:linear-gradient(90deg in oklch,#d9a441,#8c5a2b)}""",
"""
.brochure .page{background:radial-gradient(90mm 60mm at 0% 0%,rgba(140,90,43,.32),rgba(140,90,43,0) 70%),linear-gradient(150deg in oklch,#1d130c,#2e2015 60%,#241708)}
.brochure .brand-bar{border-top:3px solid #e8c87e;border-bottom:1px solid var(--line);padding:3mm 0}
.brochure .brand-bar .brand-name{font-size:13pt;letter-spacing:.16em;text-transform:uppercase;color:#f3ead9}
.brochure .page .hero-img{height:110mm;margin-top:6mm;border:1px solid #5c3d24}
.brochure .cover-text{background:linear-gradient(150deg in oklch,#33200f,#241708);margin:-16mm 24mm 0 -4mm;padding:6mm 7mm;position:relative;z-index:2;box-shadow:0 3mm 10mm rgba(0,0,0,.55);border-top:4px solid;border-image:var(--grad) 1}
.brochure .badge{background:var(--grad);color:#241610}
.brochure .title{font-size:36pt;line-height:1.02;font-weight:400;margin-top:3mm;color:#f7f0df}
.brochure .price{font-size:27pt;color:#ffe9b8}
.brochure .subtitle{font-style:italic;font-family:var(--font-display);margin-top:2mm}
.brochure .stats-strip{margin-top:6mm;gap:0;justify-content:flex-start}
.brochure .page .stat{background:none;border:none;border-inline-start:1px solid var(--line);border-radius:0;padding:1mm 5mm;text-align:start;flex:none;color:var(--ink)}
.brochure .page .stat:first-child{border-inline-start:none;padding-inline-start:0}
.brochure .stat-value{color:#ffe9b8}
.brochure .block-title{font-size:18pt;font-weight:400;color:#f3ead9}
.brochure .description p::first-letter{font-family:var(--font-display);font-size:34pt;line-height:.9;float:inline-start;padding-inline-end:2mm;color:#e8c87e}
.brochure .specs-table tr{border-bottom:1px solid var(--line)}
.brochure .feature{border-bottom:1px solid var(--line)}
.brochure .gallery-3 .gallery-item:first-child{margin-inline-end:-6mm}
.brochure .gallery-item{border:1px solid #8c5a2b;box-shadow:0 2mm 8mm rgba(0,0,0,.45)}
.brochure .address-block{border-inline-start:3px solid #d9a441}
""")

THEMES["split-screen"] = theme(
""".brochure{--brand-primary:#241708;--brand-secondary:#33200f;--brand-accent:#e8c87e;
--ink:#f3ead9;--ink-soft:#c4b096;--paper:#1f150e;--line:#4a3826;
--grad:linear-gradient(160deg in oklch,#241708,#6b4423 55%,#33200f)}""",
"""
.brochure .page{background:linear-gradient(170deg in oklch,#1a120b,#2a1d12)}
.brochure .split-panel{background:radial-gradient(70mm 50mm at 100% 0%,rgba(232,200,126,.25),rgba(232,200,126,0) 70%),var(--grad);color:#fff;border-inline-start:1.5mm solid #d9a441}
.brochure .split-panel .brand-tagline{color:#e9dcc2}
.brochure .split-panel .badge{background:#f3ead9;color:#2a1d12;border-radius:99px}
.brochure .split-panel .title{font-size:29pt;font-weight:800;margin-top:4mm}
.brochure .split-panel .price{font-size:30pt;color:#ffe9b8;border-top:1px solid rgba(255,255,255,.35);padding-top:4mm}
.brochure .split-panel .subtitle{color:#f3ead9;margin-top:2mm;font-size:12pt}
.brochure .split-panel .stats-strip{display:grid;grid-template-columns:1fr 1fr;gap:3mm;margin-top:auto}
.brochure .split-panel .stat{background:rgba(20,12,6,.45);border:1px solid rgba(232,200,126,.5);border-radius:3mm;color:#fff}
.brochure .split-panel .stat-value,.brochure .split-panel .stat-label{color:#fff}
.brochure .split-no-photo .split-panel{padding:18mm}
.brochure .detail-page,.brochure .gallery-page{background:linear-gradient(170deg in oklch,#1a120b,#2a1d12 60%,#241708)}
.brochure .block-title{color:#ffe9b8;font-weight:800}
.brochure .specs-table tr:nth-child(even){background:rgba(243,234,217,.05)}
.brochure .feature{background:rgba(243,234,217,.07);border-radius:2mm}
.brochure .gallery{display:grid;grid-template-columns:1fr}
.brochure .gallery-2,.brochure .gallery-3,.brochure .gallery-4plus{grid-template-columns:1fr 1fr}
.brochure .gallery-item{border-radius:3mm;border:1px solid #5c3d24}
.brochure .address-block{background:rgba(243,234,217,.06);border-radius:3mm}
.brochure .contact-page{background:var(--grad);color:#fff;border-radius:4mm;padding:10mm}
.brochure .contact-page .company-name{color:#fff}
""")

THEMES["retro-geometric"] = theme(
""".brochure{--brand-primary:#2a1a0e;--brand-secondary:#3a2410;--brand-accent:#e8c87e;
--ink:#f7f0df;--ink-soft:#d8c49a;--paper:#2a1a0e;--line:#6e4a26;
--grad:linear-gradient(135deg in oklch,#d9a441,#b07d42)}""",
"""
.brochure .page{background:radial-gradient(30mm 30mm at 96% 6%,rgba(217,164,65,.5),rgba(217,164,65,0) 70%),radial-gradient(20mm 20mm at 4% 92%,rgba(176,125,66,.45),rgba(176,125,66,0) 70%),linear-gradient(135deg in oklch,#2a1a0e,#4a2c14 55%,#33200f)}
.brochure .brand-bar{justify-content:center;text-align:center}
.brochure .brand-bar .brand-name{letter-spacing:.12em;text-transform:uppercase;font-size:13pt;color:#ffe9b8}
.brochure .page .hero-img{height:100mm;width:88%;margin:7mm auto 0;border-radius:999px 999px 5mm 5mm;border:3px solid #e8c87e;box-shadow:0 3mm 10mm rgba(0,0,0,.5)}
.brochure .cover-text{text-align:center}
.brochure .badge{background:var(--grad);color:#2a1a0e;border-radius:99px;margin-top:6mm}
.brochure .title{font-size:27pt;line-height:1.05;text-transform:uppercase;margin-top:4mm;color:#f7f0df}
/* dark-on-light price pill: catalogue price_style/price_bg in brochure.py must match */
.brochure .price{display:inline-block;font-size:29pt;color:#2a1a0e;background:linear-gradient(90deg in oklch,#fbbf24,#e8930c);padding:2.5mm 7mm;border-radius:99px;border:2px solid #f7f0df}
.brochure .subtitle{margin-top:3mm;font-family:var(--font-label);font-weight:600}
.brochure .stats-strip{gap:4mm;margin-top:6mm}
.brochure .page .stat{background:rgba(20,12,6,.55);border:2px solid #e8c87e;border-radius:50%;width:25mm;height:25mm;flex:none;display:flex;flex-direction:column;align-items:center;justify-content:center;padding:2mm;color:var(--ink)}
.brochure .stat-value{font-size:16pt;color:#ffe9b8}
.brochure .stat-label{font-size:7pt}
.brochure .block-title{text-transform:uppercase;font-size:14pt;color:#ffe9b8}
.brochure .specs-table{background:rgba(20,12,6,.5);border:2px solid #8c5a2b}
.brochure .specs-table tr:nth-child(even){background:rgba(243,234,217,.05)}
.brochure .feature{background:rgba(20,12,6,.5);border:2px solid #8c5a2b;border-radius:99px;text-align:center}
.brochure .feature::before{content:"● ";color:#e8c87e}
.brochure .gallery-item{border-radius:999px 999px 4mm 4mm;border:2px solid #e8c87e}
.brochure .address-block{background:rgba(20,12,6,.5);border:2px dashed #d9a441;border-radius:4mm;text-align:center}
.brochure .contact-page{text-align:center;align-items:center}
""")

THEMES["swiss-grid"] = theme(
""".brochure{--brand-primary:#0e0d0c;--brand-secondary:#1c1917;--brand-accent:#e8c87e;
--ink:#f5f0e6;--ink-soft:#b8ab90;--paper:#12100e;--line:#3a332a;
--grad:linear-gradient(180deg in oklch,#e8c87e,#b07d42)}""",
"""
.brochure .page{background:radial-gradient(90mm 60mm at 100% 0%,rgba(140,90,43,.28),rgba(140,90,43,0) 70%),linear-gradient(180deg in oklch,#0e0d0c,#1c1917 60%,#241c14)}
.brochure[data-layout="a4"] .page{padding:15mm}
.brochure .brand-bar{border-bottom:4px solid #e8c87e;padding-bottom:3mm}
.brochure .brand-bar .brand-name{font-size:12pt;font-weight:800;letter-spacing:.06em;text-transform:uppercase;color:#f5f0e6}
.brochure .brand-bar .brand-tagline{letter-spacing:.16em;text-transform:uppercase;font-size:8pt}
.brochure .page .hero-img{height:112mm;width:82%;margin:7mm 0 0 auto;border:1px solid #5c4a30}
.brochure .badge{background:#e8c87e;color:#12100e;border-radius:0;margin-top:6mm}
.brochure .title{font-size:40pt;line-height:.98;font-weight:800;letter-spacing:-.02em;margin-top:3mm;max-width:165mm;color:#f7f2e7}
.brochure .price{font-size:34pt;font-weight:800;letter-spacing:-.01em;color:#ffe9b8}
.brochure .subtitle{font-size:12pt;margin-top:2mm}
.brochure .stats-strip{margin-top:7mm;gap:0;justify-content:flex-start}
.brochure .page .stat{background:none;border:none;border-top:3px solid;border-image:var(--grad) 1;border-radius:0;padding:3mm 6mm 0 0;text-align:start;flex:1 1 0;min-width:0;color:var(--ink)}
.brochure .stat-value{font-family:var(--font-label);font-size:26pt;font-weight:400;letter-spacing:.02em;color:#ffe9b8}
.brochure .block-title{font-size:13pt;font-weight:800;text-transform:uppercase;letter-spacing:.1em;color:#f5f0e6}
.brochure .specs-table tr{border-bottom:1px solid var(--line)}
.brochure .specs-table th{text-transform:uppercase;font-size:9pt;letter-spacing:.1em}
.brochure .feature{border-top:1px solid var(--line);padding-inline-start:0}
.brochure .gallery{gap:3mm}
.brochure .gallery-item{border-radius:0;border:1px solid #3a332a}
.brochure .address-block{border-inline-start:4px solid #e8c87e}
.brochure .contact-page .company-name{font-weight:800;letter-spacing:-.01em}
""")

THEMES["organic-handmade"] = theme(
""".brochure{--brand-primary:#2e2013;--brand-secondary:#3d2c1a;--brand-accent:#e8c87e;
--ink:#f3ead9;--ink-soft:#cbb894;--paper:#33240f;--line:#6e5638;
--grad:linear-gradient(135deg in oklch,#2e2013,#45301b 60%,#382712)}""",
"""
.brochure .page{background:radial-gradient(70mm 50mm at 0% 0%,rgba(217,164,65,.25),rgba(217,164,65,0) 70%),radial-gradient(70mm 55mm at 100% 100%,rgba(140,90,43,.35),rgba(140,90,43,0) 70%),var(--grad)}
.brochure .brand-bar{justify-content:center;text-align:center}
.brochure .brand-bar .brand-name{color:#ffe9b8}
.brochure .brand-bar .brand-tagline{font-family:var(--font-label);font-size:14pt;color:#d8c49a}
.brochure .page .hero-img{height:100mm;width:92%;margin:7mm auto 0;border:4mm solid #f3ead9;box-shadow:3mm 3mm 0 rgba(217,164,65,.45);border-radius:2mm}
.brochure .cover-text{text-align:center}
.brochure .badge{background:none;color:#ffe9b8;font-family:var(--font-label);font-size:16pt;text-transform:none;letter-spacing:0;border-bottom:2px dashed #d9a441;margin-top:5mm}
.brochure .title{font-size:31pt;font-weight:600;margin-top:3mm;color:#f7f0df}
.brochure .price{font-size:27pt;font-weight:600;color:#ffe9b8}
.brochure .subtitle{font-family:var(--font-label);font-size:16pt;color:#d8c49a;margin-top:1mm}
.brochure .stats-strip{gap:5mm;margin-top:6mm}
.brochure .page .stat{background:rgba(20,12,6,.5);border:1.5px dashed #d9a441;border-radius:4mm;color:var(--ink)}
.brochure .stat-value{color:#ffe9b8}
.brochure .block-title{font-size:19pt;font-weight:600;color:#ffe9b8;border-bottom:2px dashed #8a6a3d;padding-bottom:2mm}
.brochure .specs-table tr{border-bottom:1px dashed var(--line)}
.brochure .feature{background:rgba(20,12,6,.45);border-radius:3mm}
.brochure .feature::before{content:"❀ ";color:#e8c87e}
.brochure .gallery-item{border:3mm solid #f3ead9;box-shadow:2mm 2mm 0 rgba(217,164,65,.4);border-radius:2mm}
.brochure .address-block{border:1.5px dashed #d9a441;border-radius:4mm;text-align:center}
.brochure .contact-page{text-align:center;align-items:center}
""")

THEMES["cinematic-fullbleed"] = theme(
""".brochure{--brand-primary:#0d0a07;--brand-secondary:#1f150e;--brand-accent:#e8c87e;
--ink:#f5efe4;--ink-soft:#cbb894;--paper:#120d08;--line:#453322;
--grad:linear-gradient(to top in oklch,rgba(18,13,8,.88),rgba(18,13,8,.35) 42%,rgba(18,13,8,0) 68%)}""",
"""
.brochure .page{background:linear-gradient(160deg in oklch,#0d0a07,#241708)}
.brochure .struct-cinematic.no-hero .page-body{background:linear-gradient(160deg in oklch,#120d08,#2e2015 60%,#6b4423)}
.brochure .cine-content .brand-name{letter-spacing:.22em;text-transform:uppercase;font-size:12pt;font-weight:600}
.brochure .cine-content .brand-tagline{color:rgba(255,255,255,.85);letter-spacing:.18em;text-transform:uppercase;font-size:8pt}
.brochure .cine-content .badge{background:rgba(20,12,6,.55);border:1px solid #e8c87e;color:#ffe9b8;letter-spacing:.24em}
.brochure .cine-content .title{font-size:36pt;font-weight:300;letter-spacing:.01em;margin-top:4mm;max-width:160mm}
.brochure .cine-content .price{font-size:32pt;font-weight:600;color:#ffe9b8}
.brochure .cine-content .subtitle{color:rgba(255,255,255,.9);letter-spacing:.14em;text-transform:uppercase;font-size:10.5pt;margin-top:2mm}
.brochure .cine-content .stats-strip{margin-top:6mm;gap:0;justify-content:flex-start;border-top:1px solid rgba(232,200,126,.55);padding-top:4mm}
.brochure .cine-content .stat{background:none;border:none;border-inline-end:1px solid rgba(255,255,255,.35);border-radius:0;padding:0 6mm;text-align:start;flex:none;color:#fff}
.brochure .cine-content .stat:first-child{padding-inline-start:0}
.brochure .cine-content .stat:last-child{border-inline-end:none}
.brochure .cine-content .stat-value,.brochure .cine-content .stat-label{color:#fff}
.brochure .detail-page,.brochure .gallery-page{color:var(--ink);background:linear-gradient(160deg in oklch,#120d08,#241708 60%,#1a120b)}
.brochure .block-title{font-weight:300;letter-spacing:.14em;text-transform:uppercase;font-size:13pt;color:#ffe9b8}
.brochure .specs-table tr{border-bottom:1px solid var(--line)}
.brochure .specs-table th{color:#cbb894}
.brochure .feature{border:1px solid var(--line);border-radius:1mm}
.brochure .gallery-page{padding:8mm}
.brochure .gallery-item{border-radius:0;border:1px solid #5c3d24}
.brochure .address-block{border-inline-start:2px solid #e8c87e}
.brochure .contact-page .company-name{font-weight:300;letter-spacing:.06em}
""")

THEMES["infographic-flow"] = theme(
""".brochure{--brand-primary:#191008;--brand-secondary:#2e2015;--brand-accent:#e8c87e;
--ink:#f3ead9;--ink-soft:#c4b096;--paper:#1f150e;--line:#4a3826;
--grad:linear-gradient(90deg in oklch,#d9a441,#8c5a2b)}""",
"""
.brochure .page{background:radial-gradient(90mm 60mm at 100% 0%,rgba(217,164,65,.22),rgba(217,164,65,0) 70%),linear-gradient(180deg in oklch,#191008,#2e2015 60%,#241708)}
.brochure .brand-bar{border-bottom:2px solid var(--line);padding-bottom:3.5mm}
.brochure .brand-bar .brand-name{font-weight:800;color:#ffe9b8}
.brochure .page .hero-img{height:96mm;border-radius:3mm;margin-top:6mm;border:1px solid #5c3d24}
.brochure .badge{background:var(--grad);color:#241610;border-radius:99px;margin-top:6mm}
.brochure .title{font-size:29pt;font-weight:800;margin-top:3.5mm;color:#f7f0df}
.brochure .price{font-size:34pt;font-weight:800;color:#ffe9b8}
.brochure .subtitle{margin-top:2mm}
.brochure .flow-step{background:rgba(20,12,6,.55);border:1px solid #5c3d24;border-top:4px solid #e8c87e;border-radius:3mm}
.brochure .flow-step:nth-child(2){border-top-color:#d9a441}
.brochure .flow-step:nth-child(3){border-top-color:#b07d42}
.brochure .flow-step:nth-child(4){border-top-color:#8c5a2b}
.brochure .flow-step:nth-child(5){border-top-color:#6b4423}
.brochure .flow-step .stat-value{font-size:21pt;color:#ffe9b8}
.brochure .flow-step .stat-label{color:#d8c49a}
.brochure .block-title{font-size:13pt;font-weight:800;text-transform:uppercase;letter-spacing:.07em;color:#ffe9b8}
.brochure .block{border-inline-start:2px solid var(--line);padding-inline-start:6mm;position:relative}
.brochure .specs-table{background:rgba(20,12,6,.5);border-radius:3mm;overflow:hidden}
.brochure .specs-table tr:nth-child(even){background:rgba(243,234,217,.05)}
.brochure .feature{background:rgba(20,12,6,.5);border-radius:99px;border:1px solid #5c3d24}
.brochure .gallery-item{border-radius:3mm;border:1px solid #5c3d24}
.brochure .address-block{background:rgba(20,12,6,.5);border-radius:3mm;border:1px solid #5c3d24}
.brochure .contact-page{background:rgba(20,12,6,.55);border-radius:4mm;padding:10mm;border-top:5px solid;border-image:var(--grad) 1}
""")

THEMES["luxury-classic"] = theme(
""".brochure{--brand-primary:#0f0d0a;--brand-secondary:#241a0f;--brand-accent:#e8c87e;
--ink:#f5eeda;--ink-soft:#cbb894;--paper:#14100b;--line:#5c4a26;
--grad:linear-gradient(135deg in oklch,#0f0d0a,#241a0f 60%,#33240f)}""",
"""
.brochure .page{background:radial-gradient(80mm 55mm at 50% 0%,rgba(217,164,65,.20),rgba(217,164,65,0) 70%),var(--grad);outline:1px solid #c9a24b;outline-offset:-7mm;box-shadow:inset 0 0 0 8mm #14100b,inset 0 0 0 8.4mm #c9a24b}
.brochure[data-layout="a4"] .page{padding:19mm}
.brochure .brand-bar{justify-content:center;text-align:center;flex-direction:column;gap:2mm}
.brochure .brand-bar .brand-name{font-size:14pt;letter-spacing:.24em;text-transform:uppercase;font-weight:600;color:#ffe9b8}
.brochure .brand-bar .brand-tagline{letter-spacing:.2em;text-transform:uppercase;font-size:8pt;color:#d9a441}
.brochure .page .hero-img{height:118mm;margin-top:7mm;border:1px solid #c9a24b;outline:3mm solid rgba(201,162,75,.25);outline-offset:-4mm}
.brochure .cover-text{text-align:center}
.brochure .badge{background:none;color:#e8c87e;letter-spacing:.26em;margin-top:7mm}
.brochure .title{font-size:36pt;font-weight:500;margin-top:3mm;color:#f7f0df}
.brochure .price{font-size:30pt;font-weight:600;color:#ffe9b8}
.brochure .subtitle{letter-spacing:.18em;text-transform:uppercase;font-size:10.5pt;color:#d9a441;margin-top:2mm}
.brochure .stats-strip{gap:10mm;margin-top:7mm}
.brochure .page .stat{background:none;border:none;padding:0;flex:none;color:var(--ink)}
.brochure .stat-value{font-size:20pt;font-weight:600;color:#ffe9b8}
.brochure .stat-label{letter-spacing:.2em}
.brochure .block-title{text-align:center;font-size:17pt;font-weight:500;letter-spacing:.1em;text-transform:uppercase;color:#ffe9b8}
.brochure .specs-table tr{border-bottom:1px solid var(--line)}
.brochure .feature{text-align:center;border-bottom:1px solid var(--line)}
.brochure .feature::before{content:"◆ ";color:#e8c87e;font-size:8pt}
.brochure .gallery-item{border:1px solid #c9a24b;outline:2.5mm solid rgba(201,162,75,.22);outline-offset:-3.5mm}
.brochure .address-block{text-align:center;border-top:1px solid var(--line);border-bottom:1px solid var(--line)}
.brochure .contact-page{text-align:center;align-items:center}
.brochure .contact-page .company-name{letter-spacing:.14em;text-transform:uppercase;font-weight:600}
""")

THEMES["neo-brutalist"] = theme(
""".brochure{--brand-primary:#17130f;--brand-secondary:#2b2118;--brand-accent:#e8c87e;
--ink:#f7f0df;--ink-soft:#d8c49a;--paper:#1c1610;--line:#0d0a07;
--grad:linear-gradient(135deg in oklch,#17130f 0%,#2b2118 50%,#3a2817 100%)}""",
"""
.brochure .page{background:radial-gradient(70mm 50mm at 100% 0%,rgba(217,164,65,.25),rgba(217,164,65,0) 70%),var(--grad)}
.brochure[data-layout="a4"] .page{padding:12mm}
.brochure .brand-bar{background:#f3ead9;border:2.5px solid #0d0a07;box-shadow:4px 4px 0 #d9a441;padding:3.5mm 5mm;color:#17130f}
.brochure .brand-bar .brand-name{text-transform:uppercase;font-size:13pt;color:#17130f}
.brochure .brand-bar .brand-tagline{color:#5c4a30}
.brochure .page .hero-img{height:110mm;margin-top:7mm;border:2.5px solid #f3ead9;box-shadow:6px 6px 0 #d9a441}
.brochure .badge{background:#e8c87e;color:#17130f;border:2px solid #0d0a07;box-shadow:3px 3px 0 rgba(0,0,0,.6);margin-top:7mm}
.brochure .title{font-size:34pt;line-height:1.0;text-transform:uppercase;margin-top:4mm;color:#f7f0df}
/* dark-on-light price pill: catalogue price_style/price_bg in brochure.py must match */
.brochure .price{display:inline-block;color:#17130f;background:linear-gradient(135deg in oklch,#fbbf24,#e8930c);border:2.5px solid #0d0a07;box-shadow:5px 5px 0 #000;padding:3mm 6mm;font-size:30pt}
.brochure .subtitle{font-weight:700;margin-top:3.5mm;background:#f3ead9;color:#17130f;border:2px solid #0d0a07;display:inline-block;padding:1.5mm 4mm}
.brochure .stats-strip{gap:3.5mm;margin-top:6mm;justify-content:flex-start}
.brochure .page .stat{background:#f3ead9;border:2.5px solid #0d0a07;box-shadow:4px 4px 0 #d9a441;border-radius:0;color:#17130f}
.brochure .page .stat .stat-value{color:#17130f}
.brochure .page .stat .stat-label{color:#5c4a30}
.brochure .block-title{display:inline-block;background:#e8c87e;color:#17130f;padding:2mm 5mm;font-size:13pt;text-transform:uppercase}
.brochure .specs-table{background:rgba(20,12,6,.55);border:2.5px solid #f3ead9}
.brochure .specs-table tr{border-bottom:2px solid #453322}
.brochure .feature{background:#f3ead9;color:#17130f;border:2px solid #0d0a07;box-shadow:3px 3px 0 #d9a441;font-weight:600}
.brochure .gallery-item{border:2.5px solid #f3ead9;box-shadow:5px 5px 0 #d9a441}
.brochure .address-block{background:#f3ead9;color:#17130f;border:2.5px solid #0d0a07;box-shadow:4px 4px 0 #d9a441}
.brochure .contact-page{background:#f3ead9;color:#17130f;border:2.5px solid #0d0a07;box-shadow:6px 6px 0 #d9a441;padding:10mm}
.brochure .contact-page .company-name{color:#17130f}
.brochure[data-template="neo-brutalist"] .page-footer{margin:6mm -12mm -12mm;padding:3mm 12mm}
.brochure[data-template="neo-brutalist"] .contact{margin:7mm -12mm -12mm;padding:6mm 12mm}
""")

THEMES["sidebar-navigator"] = theme(
""".brochure{--brand-primary:#1f150e;--brand-secondary:#2a1d12;--brand-accent:#e8c87e;
--ink:#f3ead9;--ink-soft:#c4b096;--paper:#1a120b;--line:#4a3826;
--grad:linear-gradient(90deg in oklch,#e8c87e,#d9a441)}""",
"""
.brochure .page{background:linear-gradient(170deg in oklch,#1a120b,#2a1d12 60%,#241708)}
.brochure .side-nav{background:radial-gradient(60mm 45mm at 50% 0%,rgba(232,200,126,.30),rgba(232,200,126,0) 70%),linear-gradient(180deg in oklch,#241708,#6b4423 55%,#33200f);border-inline-end:1.5mm solid #d9a441}
.brochure .side-num{opacity:.95;color:#ffe9b8}
.brochure .side-title{border-bottom:1px solid rgba(232,200,126,.55);padding-bottom:3mm}
.brochure .side-company{border-top:1px solid rgba(232,200,126,.55);padding-top:4mm}
.brochure .brand-bar .brand-name{font-weight:800;color:#ffe9b8}
.brochure .page .hero-img{height:104mm;border-radius:3mm;margin-top:6mm;border:1px solid #5c3d24}
.brochure .badge{background:linear-gradient(90deg in oklch,#b07d42,#d9a441);color:#241610;border-radius:99px;margin-top:6mm}
.brochure .title{font-size:30pt;font-weight:800;margin-top:3.5mm;color:#f7f0df}
.brochure .price{font-size:30pt;font-weight:800}
.brochure .subtitle{margin-top:2mm}
.brochure .stats-strip{gap:3mm;margin-top:6mm;justify-content:flex-start}
.brochure .page .stat{background:rgba(243,234,217,.07);border:1px solid #5c3d24;border-radius:3mm;color:var(--ink)}
.brochure .page .stat .stat-value{color:#ffe9b8}
.brochure .block-title{color:#ffe9b8;font-weight:800}
.brochure .specs-table tr:nth-child(even){background:rgba(243,234,217,.05)}
.brochure .feature{background:rgba(243,234,217,.07);border-radius:99px}
.brochure .gallery-item{border-radius:3mm;border:1px solid #5c3d24}
.brochure .address-block{background:rgba(243,234,217,.06);border-radius:3mm}
.brochure .contact-page{background:linear-gradient(150deg in oklch,#33200f,#241708);border:1px solid #5c3d24;border-radius:4mm;padding:10mm}
""")

# --- 2026-12-27 owner direction: distinct colours (several light/white,
# not all dark brown) + a distinct page-2 layout per design. OVERRIDES is
# appended after each theme's own CSS; PAGE2 carries that design's
# detail/gallery-page layout (class p2-<variant> from brochure.py).
def _palette(primary, secondary, accent, ink, soft, paper, line, grad,
             badge_ink="#ffffff", extra=""):
    return f"""
.brochure{{--brand-primary:{primary};--brand-secondary:{secondary};--brand-accent:{accent};
--ink:{ink};--ink-soft:{soft};--paper:{paper};--line:{line};--grad:{grad}}}
.brochure .page{{background:{paper};color:{ink}}}
.brochure .detail-page,.brochure .gallery-page{{background:{paper};color:{ink}}}
.brochure .title,.brochure .block-title,.brochure .brand-bar .brand-name{{color:{ink}}}
.brochure .subtitle,.brochure .brand-bar .brand-tagline{{color:{soft}}}
.brochure .badge{{background:{accent};color:{badge_ink}}}
.brochure .page .stat{{background:{secondary};color:{ink};border-color:{line}}}
.brochure .page .stat .stat-value{{color:{accent}}}
.brochure .page .stat .stat-label{{color:{soft}}}
.brochure .specs-table th{{color:{soft}}}
.brochure .specs-table tr{{border-bottom:1px solid {line}}}
.brochure .feature{{background:{secondary};color:{ink}}}
.brochure .feature::before{{color:{accent}}}
.brochure .address-block{{background:{secondary};color:{ink}}}
.brochure .contact-page{{background:{secondary};color:{ink}}}
.brochure .contact-page .company-name,.brochure .contact-page h2{{color:{ink}}}
.brochure .gallery-item{{border-color:{line}}}
.brochure .area-table th{{background:{secondary};color:{ink}}}
.brochure .area-table tr.area-original td{{background:{secondary};color:{ink}}}
.brochure .specs-table{{background:transparent}}
.brochure .specs-table tr:nth-child(even){{background:{secondary}}}
{extra}
"""

OVERRIDES = {
 "minimal-editorial": _palette("#faf7f0", "#efe6d4", "#8a5a12", "#262019",
   "#6f6152", "#faf7f0", "#ddd0b8", "linear-gradient(90deg,#8a5a12,#6b4423)",
   extra=""".brochure .page{background:linear-gradient(165deg,#fffdf8,#faf7f0 55%,#f3ecdd)}
.brochure .page .hero-img{border:1px solid #c9a45c;box-shadow:0 3mm 10mm rgba(90,64,20,.18)}
.brochure .page .stat{background:none;border:none;border-top:1px solid #ddd0b8;border-radius:0}
.brochure .badge{background:none;color:#8a5a12;border-bottom:2px solid #8a5a12;border-radius:0}"""),
 "bold-poster": _palette("#8c5a2b", "#2e2015", "#e8c87e", "#f3ead9",
   "#d8c49a", "#33200f", "#5c3d24",
   "linear-gradient(135deg,#8c5a2b 0%,#6b4423 45%,#33200f 100%)",
   badge_ink="#33241a",
   extra=""".brochure .page.struct-poster{background:radial-gradient(100mm 70mm at 100% 0%,rgba(232,200,126,.28),rgba(232,200,126,0) 70%),var(--grad);color:#fff}
.brochure .struct-poster .title,.brochure .struct-poster .brand-bar .brand-name{color:#fff}
.brochure .struct-poster .subtitle{color:#f3ead9}
.brochure .detail-page,.brochure .gallery-page{background:linear-gradient(160deg,#241708,#33200f 60%,#1f150e)}
.brochure .area-table th,.brochure .area-table td{padding:1.3mm 3mm;font-size:10.5pt}
.brochure .contact-page{background:var(--grad);color:#fff}
.brochure .contact-page .company-name,.brochure .contact-page h2{color:#fff}"""),
 "corporate-grid": _palette("#14213d", "#e3ebf7", "#1d4ed8", "#16233c",
   "#52637d", "#ffffff", "#c9d6ea", "linear-gradient(90deg,#14213d,#1d4ed8)",
   extra=""".brochure .brand-bar{background:linear-gradient(90deg,#14213d,#1d4ed8);color:#fff}
.brochure .brand-bar .brand-name{color:#fff}
.brochure .brand-bar .brand-tagline{color:#c9d6ea}
.brochure .price{background:linear-gradient(135deg,#14213d,#1d4ed8);color:#fff}
.brochure .block-title{color:#14213d;border-bottom:2px solid #1d4ed8}
.brochure .page .stat{border-top:3px solid #1d4ed8}"""),
 "soft-rounded": _palette("#fff8f1", "#f6e0cf", "#b44a26", "#472a24",
   "#8a6558", "#fff8f1", "#eccdb4", "linear-gradient(135deg,#f6e0cf,#eec9ae)",
   extra=""".brochure .page{background:linear-gradient(160deg,#fffaf4,#fff8f1 55%,#fdeede)}
.brochure .page .hero-img{border-radius:6mm}
.brochure .page .stat{border-radius:5mm}
.brochure .badge{border-radius:99px}
.brochure .gallery-item{border-radius:5mm}"""),
 "dark-tech": _palette("#0b1220", "#16233a", "#38bdf8", "#e6f2ff",
   "#93a9c4", "#0b1220", "#27405e", "linear-gradient(135deg,#0b1220,#12314d)",
   badge_ink="#06202b",
   extra=""".brochure .page{background:linear-gradient(160deg,#0b1220,#0e1a2e 60%,#0b1220)}
.brochure .block-title{color:#38bdf8}
.brochure .page .stat .stat-value{color:#38bdf8}"""),
 "magazine-asymmetric": _palette("#fdfaf5", "#f1e4da", "#7f1d2d", "#2e211a",
   "#7a665c", "#fdfaf5", "#e0cbbd", "linear-gradient(90deg,#7f1d2d,#a63d50)",
   extra=""".brochure .page{background:linear-gradient(170deg,#fffdf9,#fdfaf5 60%,#f8efe6)}
.brochure .pull-quote{border-top:2px solid #7f1d2d;border-bottom:1px solid #e0cbbd;color:#5c2430}
.brochure .block-title{color:#7f1d2d}
.brochure .struct-magazine .cover-text{background:#fdfaf5;color:#2e211a}
.brochure .struct-magazine .title{color:#2e211a}
.brochure .struct-magazine .subtitle{color:#7a665c}"""),
 "split-screen": _palette("#0f2e2b", "#17453f", "#2dd4bf", "#eafff8",
   "#a7d8cf", "#102f2b", "#25685e", "linear-gradient(160deg,#0f2e2b,#17685c)",
   badge_ink="#06302a",
   extra=""".brochure .split-panel{background:linear-gradient(160deg,#0f2e2b,#17685c);color:#fff}
.brochure .split-panel .title,.brochure .split-panel .brand-bar .brand-name{color:#fff}
.brochure .split-panel .subtitle{color:#d9fff5}
.brochure[data-structure="split"] .detail-page,.brochure[data-structure="split"] .gallery-page{border-inline-start:6mm solid #17685c}
.brochure[data-structure="split"] .split-alt{border-inline-start:none;border-inline-end:6mm solid #17685c}"""),
 "retro-geometric": _palette("#fff6e5", "#fde8c8", "#c2410c", "#3d2b1f",
   "#8a6a52", "#fff6e5", "#f0d3a0", "linear-gradient(135deg,#e8930c,#d97706)",
   extra=""".brochure .page{background:radial-gradient(80mm 55mm at 100% 0%,rgba(245,158,11,.25),rgba(245,158,11,0) 70%),linear-gradient(165deg,#fffaf0,#fff6e5 60%,#ffedd0)}
.brochure .page .hero-img{border-radius:24mm 24mm 3mm 3mm}
.brochure .price{background:linear-gradient(135deg,#fbbf24,#e8930c)}
.brochure .block-title{color:#9a3412}"""),
 "swiss-grid": _palette("#ffffff", "#eeeeee", "#b91c1c", "#141414",
   "#5c5c5c", "#ffffff", "#d4d4d4", "linear-gradient(180deg,#ffffff,#eeeeee)",
   extra=""".brochure .page{background:#ffffff}
.brochure .block-title{color:#141414;border-bottom:3px solid #b91c1c}
.brochure .page .stat{background:#fff;border:1px solid #141414;border-radius:0}
.brochure .page .stat .stat-value{color:#b91c1c}
.brochure .gallery-item{border:1px solid #141414;border-radius:0}
.brochure .page .stat{padding:2.5mm 1.5mm}
.brochure .stats-strip{margin-top:4mm}"""),
 "organic-handmade": _palette("#f7f3e8", "#e3ead2", "#3f5c26", "#2f3d24",
   "#67755a", "#f7f3e8", "#cbd8b4", "linear-gradient(135deg,#e3ead2,#c9d8ae)",
   extra=""".brochure .page{background:linear-gradient(165deg,#fbf8ef,#f7f3e8 60%,#eef2df)}
.brochure .page .hero-img{border:2mm solid #fff;box-shadow:0 2mm 7mm rgba(70,90,50,.25)}
.brochure .block-title{color:#3f5c26}"""),
 "cinematic-fullbleed": _palette("#101010", "#1e1e1e", "#eab308", "#f5f5f4",
   "#b8b8b4", "#121212", "#3a3a3a",
   "linear-gradient(to top,rgba(10,10,10,.88),rgba(10,10,10,.35) 42%,rgba(10,10,10,0))",
   badge_ink="#1a1402",
   extra=""".brochure .page.struct-cinematic{background:#000;color:#fff}
.brochure .cine-content .title,.brochure .cine-content .brand-bar .brand-name{color:#fff}
.brochure .cine-content .subtitle{color:#e7e5e0}
.brochure .block-title{color:#eab308;letter-spacing:.14em;text-transform:uppercase}"""),
 "infographic-flow": _palette("#f0f7ff", "#d7e9fb", "#0369a1", "#12304d",
   "#4d6d8a", "#f0f7ff", "#b9d6f2", "linear-gradient(90deg,#0369a1,#0284c7)",
   extra=""".brochure .page{background:linear-gradient(170deg,#f7fbff,#f0f7ff 60%,#e2f0fd)}
.brochure .flow-step{background:#fff;border:1px solid #b9d6f2;border-radius:3mm}
.brochure .flow-step .stat-value{color:#0369a1}
.brochure .flow-bar{background:linear-gradient(90deg,#0369a1,#0284c7)}
.brochure .block-title{color:#075985}
.brochure .flow-step{flex:1 1 18mm;padding:3mm 1mm}"""),
 "luxury-classic": _palette("#0f0d0a", "#241a0f", "#e8c87e", "#f5eeda",
   "#cbb98f", "#14100b", "#4a3a22",
   "linear-gradient(135deg,#0f0d0a,#241a0f 60%,#33240f)", badge_ink="#241a0f",
   extra=""".brochure .page{background:linear-gradient(160deg,#0f0d0a,#1c1409 60%,#14100b)}
.brochure .block-title{color:#e8c87e}
.brochure .page .hero-img{height:96mm}"""),
 "neo-brutalist": _palette("#fffdf5", "#fde68a", "#b45309", "#171410",
   "#5c5546", "#fffdf5", "#171410", "linear-gradient(135deg,#fde68a,#e8930c)",
   badge_ink="#171410",
   extra=""".brochure .page{background:#fffdf5}
.brochure .badge{background:#e8930c;border:2px solid #171410;box-shadow:1.2mm 1.2mm 0 #171410}
.brochure .price{background:linear-gradient(135deg,#fbbf24,#e8930c);border:2px solid #171410;box-shadow:1.5mm 1.5mm 0 #171410;padding:2mm 5mm}
.brochure .page .stat{background:#fff;border:2px solid #171410;border-radius:0;box-shadow:1.2mm 1.2mm 0 #171410}
.brochure .gallery-item{border:2px solid #171410}"""),
 "sidebar-navigator": _palette("#241038", "#381a57", "#c084fc", "#f3eaff",
   "#c9b3e8", "#1e0f31", "#4c2a73", "linear-gradient(90deg,#d8b4fe,#c084fc)",
   badge_ink="#2a1245",
   extra=""".brochure .page{background:linear-gradient(165deg,#241038,#1e0f31 65%,#170a26)}
.brochure .side-nav{background:linear-gradient(180deg,#381a57,#241038);color:#fff}
.brochure .block-title{color:#d8b4fe}"""),
}

# Distinct page-2 (detail/gallery) layout per design.
PAGE2 = {
 "hairline": """
.brochure .p2-hairline .block{border-top:1px solid var(--line);padding-top:4mm}
.brochure .p2-hairline .block-title{font-size:14pt;font-weight:500}
.brochure .p2-hairline .features-grid{grid-template-columns:repeat(3,1fr)}
.brochure .p2-hairline .feature{background:none;padding-inline:0}
.brochure .p2-hairline .specs-table th,.brochure .p2-hairline .specs-table td{padding:1.7mm 2mm}""",
 "poster-bands": """
.brochure .p2-poster-bands .block-title{background:var(--brand-secondary);color:#ffe9b8;padding:2.5mm 4mm;border:none}
.brochure .p2-poster-bands .specs-table tr:nth-child(even){background:rgba(243,234,217,.07)}
.brochure .p2-poster-bands .features-grid{grid-template-columns:1fr 1fr}
.brochure .p2-poster-bands .feature{border:1px solid var(--line);border-radius:2mm}""",
 "grid-cards": """
.brochure .p2-grid-cards .specs-table tbody{display:grid;grid-template-columns:1fr 1fr;gap:2.5mm}
.brochure .p2-grid-cards .specs-table tr{display:block;background:var(--brand-secondary);border-radius:2mm;padding:2.5mm 3.5mm}
.brochure .p2-grid-cards .specs-table th,.brochure .p2-grid-cards .specs-table td{display:block;border:none;padding:0;width:auto}
.brochure .p2-grid-cards .specs-table td{font-weight:700;font-size:12pt;text-align:start}
.brochure .p2-grid-cards .features-grid{grid-template-columns:repeat(3,1fr)}""",
 "soft-cards": """
.brochure .p2-soft-cards .block{background:rgba(255,255,255,.55);border:1px solid var(--line);border-radius:5mm;padding:5mm 6mm}
.brochure .p2-soft-cards .feature{border-radius:99px;text-align:center}
.brochure .p2-soft-cards .specs-table tr{border-bottom:1px dashed var(--line)}""",
 "tech-mono": """
.brochure .p2-tech-mono .block{border-inline-start:3px solid var(--brand-accent);padding-inline-start:5mm}
.brochure .p2-tech-mono .block-title{font-family:var(--font-label);text-transform:uppercase;letter-spacing:.12em;font-size:13pt}
.brochure .p2-tech-mono .specs-table td{font-family:var(--font-label)}
.brochure .p2-tech-mono .feature{background:none;border:1px solid var(--line);border-radius:1mm}""",
 "magazine-cols": """
.brochure .p2-magazine-cols .block{display:grid;grid-template-columns:34mm 1fr;gap:6mm}
.brochure .p2-magazine-cols .block-title{font-size:15pt;line-height:1.25}
.brochure .p2-magazine-cols .features-grid{grid-template-columns:1fr 1fr}
.brochure .p2-magazine-cols .feature{background:none;border-bottom:1px solid var(--line);border-radius:0}""",
 "split-rail": """
.brochure .p2-split-rail .specs-table tbody{display:grid;grid-template-columns:1fr 1fr;gap:0 8mm}
.brochure .p2-split-rail .specs-table tr{display:flex;justify-content:space-between;gap:3mm}
.brochure .p2-split-rail .specs-table th{width:auto;white-space:nowrap}
.brochure .p2-split-rail .specs-table td{text-align:end}
.brochure .p2-split-rail .block-title{text-transform:uppercase;letter-spacing:.1em;font-size:13pt}
.brochure .p2-split-rail .feature{border-inline-start:4px solid var(--brand-accent);border-radius:0}""",
 "retro-arch": """
.brochure .p2-retro-arch .block-title{display:inline-block;background:var(--brand-secondary);border-radius:99px;padding:1.5mm 5mm}
.brochure .p2-retro-arch .specs-table tr:nth-child(even){background:rgba(245,158,11,.12)}
.brochure .p2-retro-arch .gallery-item{border-radius:18mm 18mm 3mm 3mm}
.brochure .p2-retro-arch .feature{border-radius:3mm;text-align:center}""",
 "swiss-table": """
.brochure .p2-swiss-table .specs-table{border:2px solid var(--ink)}
.brochure .p2-swiss-table .specs-table th,.brochure .p2-swiss-table .specs-table td{border:1px solid var(--line);padding:2.2mm 3mm}
.brochure .p2-swiss-table .features-grid{grid-template-columns:repeat(3,1fr);gap:0;border:1px solid var(--line)}
.brochure .p2-swiss-table .feature{background:#fff;border:1px solid var(--line);border-radius:0}
.brochure .p2-swiss-table .block-title{text-transform:uppercase;letter-spacing:.08em}""",
 "organic-dashed": """
.brochure .p2-organic-dashed .block{border:1.5px dashed var(--line);border-radius:4mm;padding:5mm 6mm}
.brochure .p2-organic-dashed .block-title{font-family:var(--font-label);font-size:20pt}
.brochure .p2-organic-dashed .feature{border-radius:99px}
.brochure .p2-organic-dashed .gallery-item{border:2mm solid #fff;border-radius:2mm}""",
 "cine-dark": """
.brochure .p2-cine-dark .block{border-top:1px solid var(--line);padding-top:4mm}
.brochure .p2-cine-dark .specs-table td{text-align:end}
.brochure .p2-cine-dark .features-grid{grid-template-columns:repeat(3,1fr)}
.brochure .p2-cine-dark .feature{background:none;border:1px solid var(--line);text-align:center}
.brochure .p2-cine-dark .gallery-item{border:none;border-radius:0}""",
 "info-flow": """
.brochure .p2-info-flow .block{background:#fff;border:1px solid var(--line);border-radius:3mm;padding:5mm 6mm}
.brochure .p2-info-flow .specs-table tbody{display:grid;grid-template-columns:repeat(3,1fr);gap:2.5mm}
.brochure .p2-info-flow .specs-table tr{display:block;background:var(--brand-secondary);border-radius:2mm;padding:2.5mm 3mm}
.brochure .p2-info-flow .specs-table th,.brochure .p2-info-flow .specs-table td{display:block;border:none;padding:0;width:auto}
.brochure .p2-info-flow .specs-table td{font-weight:800;color:var(--brand-accent);text-align:start}
.brochure .p2-info-flow .feature{border-radius:99px}""",
 "luxury-frame": """
.brochure .p2-luxury-frame{box-shadow:inset 0 0 0 1px #8c6a2f,inset 0 0 0 3mm var(--paper),inset 0 0 0 calc(3mm + 1px) #8c6a2f}
.brochure .p2-luxury-frame .block-title{text-align:center;letter-spacing:.16em;text-transform:uppercase;font-size:13pt}
.brochure .p2-luxury-frame .specs-table th{text-align:end;width:46%}
.brochure .p2-luxury-frame .feature{background:none;border:1px solid var(--line);text-align:center}""",
 "brutalist": """
.brochure .p2-brutalist .block{border:2px solid #171410;background:#fff;box-shadow:1.5mm 1.5mm 0 #171410;padding:5mm 6mm}
.brochure .p2-brutalist .block-title{text-transform:uppercase}
.brochure .p2-brutalist .specs-table tr{border-bottom:2px solid #171410}
.brochure .p2-brutalist .feature{background:#fde68a;border:2px solid #171410;border-radius:0;font-weight:700}""",
 "sidebar-list": """
.brochure .p2-sidebar-list .specs-table tbody{display:grid;grid-template-columns:1fr 1fr;gap:0 8mm}
.brochure .p2-sidebar-list .specs-table tr{display:flex;justify-content:space-between;gap:3mm}
.brochure .p2-sidebar-list .specs-table th{width:auto;white-space:nowrap}
.brochure .p2-sidebar-list .specs-table td{text-align:end}
.brochure .p2-sidebar-list .feature{background:none;border-inline-start:3px solid var(--brand-accent);border-radius:0}
.brochure .p2-sidebar-list .block-title{border-bottom:1px solid var(--line);padding-bottom:2mm}""",
}
PAGE2_BY_THEME = {
 "minimal-editorial": "hairline", "bold-poster": "poster-bands",
 "corporate-grid": "grid-cards", "soft-rounded": "soft-cards",
 "dark-tech": "tech-mono", "magazine-asymmetric": "magazine-cols",
 "split-screen": "split-rail", "retro-geometric": "retro-arch",
 "swiss-grid": "swiss-table", "organic-handmade": "organic-dashed",
 "cinematic-fullbleed": "cine-dark", "infographic-flow": "info-flow",
 "luxury-classic": "luxury-frame", "neo-brutalist": "brutalist",
 "sidebar-navigator": "sidebar-list",
}


HEADER = ("/* theme — generated by templates/build_themes.py; edit there.\n"
          "   Distinct colours incl. light designs; distinct page-2 layout;\n"
          "   gradient in every style; zero tilted transforms. */\n")

def main():
    if len(THEMES) != 15:
        raise SystemExit(f"expected exactly 15 themes, got {len(THEMES)}")
    for tid, css in THEMES.items():
        full = HEADER + BASE + css + OVERRIDES[tid] + PAGE2[PAGE2_BY_THEME[tid]]
        if "gradient" not in full:
            raise SystemExit(f"{tid}: no gradient (hard rule)")
        if "rotate(" in full:
            raise SystemExit(f"{tid}: rotate transform (zero tilted text)")
        (HERE / f"{tid}.css").write_text(full)
        print("wrote", tid)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
