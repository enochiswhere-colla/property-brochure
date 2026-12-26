# Extraction Repair Report (Phases 1–8, 2026-12-18)

Audit: `docs/REPAIR_AUDIT.md` (+ `repair-audit-backend.md`,
`repair-audit-frontend.md`, `repair-audit-tests.md`).
Baseline: backend 107 + frontend 45 = 152 tests passing.
Final: **backend 154 + frontend 78 = 232 tests passing, 0 failed**,
frontend build PASS. Detail: `docs/TEST_REPORT.md`.

## Why extraction was failing (audit findings, all addressed)

1. Zameen/Graana direct fetch is blocked by the sites (401/403) — not a
   parser bug. OLX/PropertyOnline terms prohibit scraping, yet there was
   no site-policy gate. → Policy gate now refuses direct fetch for
   Zameen/Graana/OLX/PropertyOnline before any request and returns
   `access_restricted` with capture/paste/upload/manual alternatives.
   No bypass of CAPTCHA/auth/paywall/robots/terms anywhere.
2. Bookmarklet was 100% broken (React rewrote the `javascript:` href;
   CORS/CSP/mixed-content; token prompt that never appeared; access
   token stored on the listing site). → Rebuilt: href set via ref,
   capture downloads `listing-capture.json` first (reliable route),
   optional direct-send second, no token ever stored or sent to the
   listing site, capture-import UI (upload/drop/paste + preview) and
   `POST /api/extract/capture` endpoint; capture JSON also accepted in
   the Upload tab.
3. Structured data was parsed then discarded. → JSON-LD/OG mapping now
   feeds beds/baths/kitchens/floors/parking/currency/address/floorSize/
   geo/images, merged with adapter/text results with conflicts surfaced.
4. Parser context errors + invented defaults + substring host matching.
   → Context scoring for area/city/category/purpose, honest currency
   (nothing invented), exact/dot-suffix host matching only.
5. Missing fields. → lounges/drawing_rooms/servant_rooms counts,
   amenities vs nearby split, extra_specs — extracted, editable,
   rendered in brochures (incl. non-PKR prices).
6. No extraction result screen. → Result panel on every path: status
   (successful/partial/manual_review/access_restricted/unsupported/
   invalid_url/failed), site, reader, method (labelled EN/Urdu incl.
   `paste_text`/`paste_html`/`bookmarklet_capture`), fields/photos
   counts, missing, conflicts, error code/message, restriction note and
   working alternative buttons. Backend sends this metadata contract on
   every extraction path, including errors.
7. Photo/logo previews 401'd. → Authenticated image fetching in the UI.
8. Live-URL path untested. → Mocked-HTTP tests for status/robots/
   redirects/bounded bodies/rate limit, Playwright SSRF + status guard,
   image discovery, mhtml embedded photos, empty/invalid input errors,
   manual field allowlist.
9. Integration bug found in the Phase 7–8 smoke: SPA deep links
   (`/login`, `/create`) 404'd when the backend serves the built
   frontend. → `index.html` fallback for non-API GET routes, API 404s
   preserved, regression test added. No feature was removed.

## End-to-end smoke (local, 2026-12-18)

Register/login → company profile → capture-JSON import from fixture
listing (16 fields, successful) → review → attestation (false 400 /
true 200) → brochure preview (3 pages) → PDF render job done →
153,194-byte `%PDF` download. Paste-text import: 17 fields incl.
lounges/drawing/servant. Zameen direct URL: `access_restricted`,
not fetched, alternatives offered. Headless-Chromium UI run to the
Review result screen. Screenshots:
`docs/screenshots/repair-e2e-result.png`,
`docs/screenshots/repair-e2e-brochure.png`.

## Honest live-site status

- **Zameen** — blocked (live 401); policy-refused, never fetched now.
- **Graana** — blocked (live 403 x5); policy-refused, never fetched now.
- **OLX / PropertyOnline** — policy-prohibited (terms); never fetched.
- **Ilaan** — permitted generic (robots allow, no prohibition found);
  verified live earlier 2026-12-18 (11–15 fields/listing), UNTESTED
  (not re-fetched) in the repair smoke.
- Live Zameen/Graana/OLX extraction does **not** work and is not claimed
  to work. Those listings enter via the user's own browser capture,
  paste, saved-page upload, or manual entry.

## Still needs manual / browser assistance

- A human desktop-browser check: drag the bookmarklet to the bookmarks
  bar, capture a real Zameen/Graana listing you may use, import the
  JSON, confirm fields/photos. (Code + import are automated-tested;
  the real-browser drag/CSP behaviour is not.)
- Physical device checks (Android/iOS/Windows/macOS), Docker build,
  Postgres, SMTP, AI provider — all UNTESTED here, see TEST_REPORT.md.
- Staff must only use listings they own or are authorised to use, and
  tick the attestation; the app records it but cannot verify rights.

## Modified files since ed8f2dd

28 files changed, 3,497 insertions(+), 505 deletions(-)
(`git diff --stat ed8f2dd..HEAD` at integration commit 4a180e9; docs in
this final commit are additional).

Backend:
- `backend/app/extraction.py` — policy gate, host matching, structured
  data, image discovery, bounded fetch, Playwright guard, metadata.
- `backend/app/parser.py` — context scoring, honest currency, new room
  counts, amenities/nearby, extra specs.
- `backend/app/main.py` — metadata contract, capture endpoint, input
  errors, manual allowlist, token-free bookmarklet, SPA fallback.
- `backend/app/brochure.py`, `backend/app/db.py`,
  `backend/app/models.py`, `backend/app/utils.py` — nearby/extra-specs/
  currency rendering and supporting fields/helpers.

Frontend:
- `frontend/src/components/extraction.tsx` — result panel, capture
  import, bookmarklet panel, method labels.
- `frontend/src/components/authimg.tsx` — authenticated previews.
- `frontend/src/lib/repair.ts`, `frontend/src/lib/i18n.ts`,
  `frontend/src/lib/api.ts`, `frontend/src/lib/setup.ts`,
  `frontend/src/components/setup.tsx` — contracts, EN/Urdu strings.
- `frontend/src/pages/Create.tsx`, `frontend/src/pages/Pages.tsx`,
  `frontend/src/pages/Setup.tsx` — result/failure flow, attestation
  gate, draft scoping, no template fallback.
- `frontend/src/repair.test.tsx`, `frontend/src/setup.test.tsx` — tests.

Tests:
- `tests/backend/test_repair_parser.py`,
  `tests/backend/test_repair_extraction.py`,
  `tests/backend/test_repair_api.py` — new repair suites.
- `tests/backend/test_update_backend.py` — one assertion updated for
  honest currency.

Docs:
- `docs/BLOCKED_SITE_IMPORT.md` — blocked-site guide (EN + Urdu).
- `docs/USER_GUIDE.md`, `docs/USER_GUIDE_UR.md` — ten templates,
  capture flow.
- `docs/screenshots/repair-e2e-brochure.png`,
  `docs/screenshots/repair-e2e-result.png` — smoke evidence.
- Final docs commit also updates `docs/TEST_REPORT.md`,
  `docs/LIMITATIONS.md`, `docs/INSTALL.md`, `docs/TROUBLESHOOTING.md`,
  adds this report and the Phase 1 audit files.
