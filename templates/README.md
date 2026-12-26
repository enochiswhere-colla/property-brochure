# Brochure Templates — HTML/CSS Contract (v2.5)

Fifteen PowerPoint-style designs, each a single self-contained CSS file.
The backend emits brochure HTML using the classes below and inlines one
theme file; the same HTML is used for live preview and PDF rendering, so
preview = output. Brochures carry only the user's own company branding —
themes contain no product name, logo or credit line.

Hard rules (owner-approved 2026-12-21): a gradient in **every** style, no
harsh red/yellow flat blocks, **zero tilted text** (no `rotate` transform
anywhere), well-defined bundled OFL fonts, proper fixed places for price /
beds-baths-area / location / company-phone, EN + Urdu RTL.

## Files

| File | Purpose |
|---|---|
| `meta.json` | Theme catalogue, **generated** from `BUILTIN_TEMPLATES` in `backend/app/brochure.py` (single source of truth) by `generate_catalogue.py` |
| `<id>.css` | One theme, **generated** by `build_themes.py` (shared base + per-style overrides) — edit there, then regenerate |
| `fonts/` | Bundled OFL fonts + `manifest.json` (generated, real per-face weights) + licence texts; no CDN at runtime |
| `thumbs/<id>.png` | Real-render cover thumbnail per theme (794×1123) |
| `make_thumbs.py` | Regenerates thumbnails (and optional full-size covers) with headless Chromium |
| `../tests/backend/fixtures/sample.html` | Standalone visual-QA sample fixture (fictional company, labelled SAMPLE) |

The 15 ids: `minimal-editorial` (default), `bold-poster`, `corporate-grid`,
`soft-rounded`, `dark-tech`, `magazine-asymmetric`, `split-screen`,
`retro-geometric`, `swiss-grid`, `organic-handmade`, `cinematic-fullbleed`,
`infographic-flow`, `luxury-classic`, `neo-brutalist`, `sidebar-navigator`.
The pre-v2.5 designs were removed entirely; unknown/legacy ids resolve to
`minimal-editorial` in the renderer and migrate to it at the API/DB layer.

## Structure variants

Template metadata (`structure`) selects genuinely different wrappers in
`build_html`, not just recolours:

- `standard` — brand bar, hero, cover text, stats, then detail/gallery/contact pages.
- `poster` — giant headline + price on the gradient, photo band, stat cards.
- `split` — 58% photo / 42% gradient text panel on the cover; inner pages
  carry an accent rail that alternates sides (`split-alt`).
- `sidebar` — every page gets a gradient `side-nav` rail (section number,
  title, company, phone) beside the content grid column.
- `cinematic` — full-page hero, gradient scrim (`cine-scrim`), content
  bottom-left; inner pages on dark paper.
- `infographic` — stats as a flow strip (`flow-steps` + gradient `flow-bar`).
- `magazine` — bleeding hero, overlapping cover card, pull quote (verbatim
  first description sentence), drop cap.

Metadata also drives `head_font`/`body_font`/`label_font` (data-driven, no
hardcoded font choice), `align`, `price_style`
(`accent`/`white`/`ink`/`gradient-text`/`dark-on-light` — the last for
Neo-Brutalist/Retro, whose price sits on a light bronze pill; `price_bg`
records the darkest pill stop so the safety layer puts dark, readable
text on the pill instead of white/cream) and the `paper`/`ink` pair used
for server-side contrast correction. Gallery captions overlay the photo
bottom (`.gallery-item figcaption` absolute) in both the generator BASE
and the backend safety layer — keep them in sync.

## HTML structure the backend emits

```html
<body class="brochure a4|digital" dir="ltr|rtl" data-layout="a4|digital"
      data-template="<id>" data-structure="<structure>"
      style="--brand-primary:#…;--brand-secondary:#…;--brand-accent:#…">
  <div class="page cover-page struct-<structure>">
    <div class="page-body">
      <div class="brand-bar"><span class="logo-chip"><img class="logo"></span>
        <div><div class="company-name brand-name">…</div>
             <div class="company-tagline brand-tagline">…</div></div></div>
      <img class="hero hero-img hero-large|hero-medium|hero-small">
      <div class="cover cover-text">
        <span class="badge">For Sale</span>
        <h1 class="title">…</h1>
        <div class="price"><span class="price-currency">PKR</span> 2.5 Crore</div>
        <p class="subtitle">…location…</p>
      </div>
      <div class="stats stats-strip">
        <div class="stat"><b class="stat-value">4</b>
          <span class="stat-label">Bedrooms</span></div> …
      </div>
    </div>
    <div class="page-footer">…logo, company, phone…</div>
  </div>
  <div class="page detail-page">… overview/specs/area/features/description/location blocks …</div>
  <div class="page gallery-page">… .gallery.gallery-1|2|3|4plus > figure.gallery-item …</div>
  <div class="page contact-wrap">… .contact-page with logo/name/contact lines/QR …</div>
</body>
```

Hierarchy on the cover: photo → price → place → beds/baths/area stats →
phone (footer). Stats order is fixed Beds · Baths · Area · extras; missing
stats/fields are omitted, never zero-filled or invented.

Rules for the emitter:

- Omit empty blocks entirely; gallery class by photo count (1/2/3/4+,
  paginated in balanced chunks of at most 4). 0 photos: gradient/type-led
  cover, no placeholder box.
- Images are `object-fit: cover; object-position: center 35%` — never distorted.
- `data-layout="a4"`: each `.page` is 210×297 mm, `page-break-after: always`,
  `@page { size: A4; margin: 0 }`, background graphics on. `bleed` class →
  216×303 mm (renderer sets the PDF page size).
- `data-layout="digital"`: 1080 px-wide pages for social/WhatsApp export.
- Brand colours override `--brand-primary/secondary/accent` inline; the
  accent is contrast-corrected server-side against the theme paper.
- Urdu/RTL: `dir="rtl"`, Noto Nastaliq Urdu for every role, line-height 2.1,
  no letter-spacing/uppercase on Urdu, price/stat numerals isolated LTR.

## Regenerating

```sh
python3 templates/build_themes.py        # 15 theme CSS files
python3 templates/generate_catalogue.py  # meta.json + fonts/manifest.json
backend/.venv/bin/python templates/make_thumbs.py [--screenshots DIR]
```
