# Real Estate Brochure Generator — Test Report (repair release, 2026-12-18)

Supersedes the Release 1 report. Baseline before the extraction repair
(Phase 1 audit, `docs/REPAIR_AUDIT.md`): **backend 107 passed, frontend
45 passed, 0 failed (152 total)**.

## Automated tests (final regression, 2026-12-18)

- Backend pytest: **154 passed, 0 failed**, 75 warnings
  (`backend/.venv/bin/python -m pytest tests/backend -q`, 24.8 s).
  Warnings are pre-existing: short test HMAC key, Pillow `getdata`
  deprecation, FastAPI `on_event` deprecation. No test was removed or
  weakened; one pre-existing assertion was updated for the honest-currency
  contract (`test_update_backend.py`).
  Coverage includes everything from Release 1 (auth/lockout/reset, Org A/B
  tenant isolation, SSRF cases, EN/Urdu parser cases, branding-diff safety,
  facts-lock, brochure PDF job, image pipeline, backup roundtrip,
  company-profile auto-placement on 10 templates) plus the repair suites:
  - `test_repair_parser.py` — context scoring (area/city/category/purpose),
    no invented PKR/Pakistan defaults, lounges/drawing/servant counts,
    amenities vs nearby split, extra specs.
  - `test_repair_extraction.py` — site-policy gate (Zameen/Graana/OLX/
    PropertyOnline direct fetch refused without fetching), exact host
    matching (`notzameen.com`, `zameen.com.evil.example` do not match),
    structured-data (JSON-LD) field mapping incl. beds/baths/kitchens/
    floors/parking/currency/address/floorSize/images, image discovery,
    bounded fetch bodies, redirect/robots/status handling with mocked HTTP,
    Playwright SSRF/status guard, mhtml embedded photos.
  - `test_repair_api.py` — extraction metadata contract on every path
    (url/paste_text/paste_html/upload_html/bookmarklet_capture/manual:
    site/adapter/method/status/fields_count/photos_count/missing/conflicts/
    error_code), capture-import endpoint, empty/invalid input errors,
    manual field allowlist, token-free bookmarklet, brochure rendering of
    lounges/drawing/servant/nearby/extra-specs/non-PKR price, SPA deep-link
    fallback (`/login`, `/create` serve the app shell; `/api/*` keeps 404).
- Frontend Vitest: **78 passed, 0 failed**, 3 test files (`npm test`).
  Release 1/update suites (wizard, paste validation, no demo data by
  default, 10 templates, i18n parity) plus `repair.test.tsx`: extraction
  result screen for all 7 statuses, failure alternatives, bookmarklet code
  (downloads capture JSON first, never stores/sends a token, href set via
  ref not React `javascript:`), capture import preview, authenticated image
  previews, attestation gate, draft scoping, and method labels for
  `paste_text` / `paste_html` / `bookmarklet_capture` in English and Urdu
  (raw backend method names are never shown).
- Frontend build: `npm run build` **PASS** (tsc + Vite; only the known
  >500 kB chunk-size warning and a zod annotation note).
  `dist/assets/index-*.js` 825.10 kB (gzip 259.11 kB), CSS 27.23 kB.

Net change vs baseline: **107 + 45 = 152 → 154 + 78 = 232 tests, 0 failed.**

## End-to-end smoke (live local server, 2026-12-18)

Backend serving the built frontend as designed (`uvicorn app.main:app`,
`BROCHURE_FRONTEND_DIST=frontend/dist`, fresh temp data dir,
`BROCHURE_DOWNLOAD_IMAGES=0`), driven over HTTP + headless Chromium:

1. Register → login → company profile update ("Smoke Estates"): all 200.
2. Capture-JSON import (simulated `listing-capture.json` built from the
   generic fixture listing, source `https://example.com/listing/5-marla-dha`):
   `status: successful`, `method: bookmarklet_capture`, **16 fields**,
   0 missing — title, PKR 15,000,000, 5 marla, 3 bed / 2 bath / 1 kitchen /
   1 parking, DHA Phase 6, Lahore, lat/lng, clean description with the old
   agency contact removed.
3. Review fetch 200. Attestation: `authorized:false` → 400,
   `authorized:true` → 200 "Authorization recorded."
4. Brochure created (modern-minimal-white, A4, EN) → preview 3 pages
   (page 1 PNG 162,834 bytes, `docs/screenshots/repair-e2e-brochure.png`) →
   render job `done` → PDF download 200, **153,194 bytes, `%PDF`**.
5. Paste-text import: `status: successful`, `method: paste_text`,
   **17 fields** incl. 2 lounges / 1 drawing room / 1 servant room,
   PKR 35,000,000, 10 marla, Bahria Town, Lahore.
6. Policy-blocked direct URL (`https://www.zameen.com/Property/example-123.html`):
   job `blocked`, extraction `status: access_restricted`,
   `error_code: access_restricted`, 0 fields, message states the listing
   was **not fetched** and the fix text offers Paste / Upload / capture /
   manual. No fetch was made (policy gate fires before any request).
7. UI in headless Chromium: login at `/login`, dashboard, `/create`,
   Paste-text tab → Continue → Review shows "Extraction result: Successful",
   "Method: Pasted text", 15 details found, completeness 100%
   (`docs/screenshots/repair-e2e-result.png`). This run found and fixed one
   integration bug: SPA deep links (`/login`, `/create`) returned 404 when
   the backend serves the frontend; they now fall back to `index.html`
   (regression test added, counted above).
8. Ilaan direct URL: **UNTESTED in this smoke** (not fetched). Prior
   permitted test 2026-12-18 (`docs/LIVE_EXTRACTION_TESTS.md`): robots
   `Allow: /`, no terms prohibition found, generic extraction returned
   11–15 fields per listing. It was not re-fetched here, so treat live
   Ilaan as previously verified, not re-verified today.

## Live-site status (honest, unchanged by this repair)

- **Zameen**: direct fetch blocked by the site (HTTP 401 live test) and now
  refused by policy before fetching. Use capture/paste/upload/manual.
- **Graana**: direct fetch blocked by the site (HTTP 403 x5 live test) and
  now refused by policy before fetching. Use capture/paste/upload/manual.
- **OLX / PropertyOnline**: terms prohibit automated scraping — direct
  fetch is refused by policy and was never attempted. Capture/paste/
  upload/manual only.
- **Ilaan**: permitted generic extraction (robots allow, no prohibition
  found); previously verified live, UNTESTED in this smoke.
- No CAPTCHA, login, paywall, robots or terms bypass exists anywhere in
  the app, and none was used in testing.

## UNTESTED / not verified

- Live re-fetch of any listing site in this smoke (see above); live
  listing-photo download from real sites.
- Real iOS Safari / Android / Windows / macOS devices — UNTESTED
  (headless Chromium on Linux only). Bookmarklet drag-to-bookmarks-bar on
  a real desktop browser and capture on a real blocked listing page need
  a human browser check (the generated code and import path are tested).
- Postgres hosted mode UNTESTED (SQLite tested). Docker image build
  UNTESTED in this environment (Dockerfile/compose provided).
- AI Layer 2 provider calls UNTESTED; unconfigured error + facts-lock
  validator tested. SMTP sending UNTESTED (local reset-log path tested).
- Lighthouse scores not measured.
