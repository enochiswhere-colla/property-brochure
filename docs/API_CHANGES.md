# API changes — backend/templates update (2026-12-18)

For the frontend worker. No breaking response-shape changes: one additive
field and one new endpoint; the rest is behaviour inside existing shapes.

## `GET /api/templates` — ten templates, `best_for`, real thumbnails

- Now returns **10** templates (was 6). New ids:
  - `royal-navy-silver` — Royal Navy & Silver
  - `fresh-green-eco` — Fresh Green Eco Living
  - `bold-red-sales-flyer` — Bold Red & White Sales Flyer
  - `elegant-rose-cream` — Elegant Rose & Cream Boutique
- Every `description` now starts with "Best for …".
- **New additive field `best_for`**: the leading "Best for …" phrase from the
  description, for a short caption under the template name.
- `thumb_url` now serves the **real rendered thumbnail**
  (`templates/thumbs/<id>.png`) instead of a generated placeholder; the
  placeholder is only a fallback if the asset file is missing.
- `layouts` remains `["a4", "digital"]` for every template; `colors` and
  `font` are populated for the new four as for the existing six.

## `POST /api/demo/load` — new, explicit opt-in only

- No demo/sample company is seeded at registration or startup any more
  (fresh accounts have exactly one profile: their own organisation name,
  optional fields empty, no properties).
- `POST /api/demo/load` (authenticated) creates clearly labelled sample data
  **only when called**: profile `Demo Company (Sample)` and a property whose
  title starts `Sample:`. Idempotent — repeated calls return the same
  profile/property ids. Audit-logged as `demo_load`.
- Response: `{demo: true, message, profile, property}` (profile/property in
  the usual shapes). Frontend should only call this from an explicit
  "Load demo data" action, never automatically.

## Paste extraction — same shape, more found

`POST` paste-text extraction keeps its response shape, but the parser now
finds more from one big pasted text box (English and Urdu): labelled lines
(title/type/purpose/city/area/address/finish/status, محل وقوع …), combined
prices ("1 crore 20 lakh", "۱ کروڑ ۲۰ لاکھ"), BHK, "parking for 2 cars",
bullet features under Features/Amenities/خصوصیات headings, a headline title,
and a clean description with labelled/contact lines stripped. Measured:
14 fields + 5 features (EN fixture), 12 fields + 3 features (Urdu fixture).
See `docs/LIVE_EXTRACTION_TESTS.md`.

## Branding propose/apply — same shape, wider net

Propose/apply response shapes are unchanged, but detection and scrubbing now
cover **every** text field plus features/amenities/nearby (not just
title/description), handle phone variants (0300…, 92…, +92…, spaced/hyphenated,
Urdu digits), URL variants (scheme/www/trailing slash), and case-insensitive
email/handle/company/agent names. The user's own current phone/email/handles
are never proposed for removal. Numeric facts (price, area, rooms, …) are
never touched. An automated test renders the final PDF and scans its text
for old-branding leftovers.

## Brochure HTML/PDF — behaviour notes for preview UI

- Cover title precedence: `settings.title_override` → user-verified title →
  **generated title from verified fields** (e.g. "5 Marla House for Sale in
  DHA Phase 6, Lahore") → extracted title → "Property". Full location
  (address, area, city) is shown as the subtitle. Nothing is invented.
- A name-only company profile (all optional fields empty) renders cleanly:
  brand bar + footer carry the name and there is **no dedicated Contact Us
  page** (also when the only QR would be the source URL). Full contact info
  still produces the Contact Us page. Contact/footer name/tagline repetition
  is de-duplicated.
- Gallery pagination is balanced (max 4 photos/page, no silent truncation):
  15 photos → 7 pages. Few photos render larger; specifications get a photo
  accent where photos exist; sparse brochures merge sections instead of
  leaving near-empty pages. Preview page counts may therefore differ from
  Release 1 for the same property.
- Urdu brochures: `dir="rtl"` is now set on `<body>` as well as `<html>`, so
  theme RTL rules actually apply; headings/stat/spec labels are localised.

## Extraction robustness

- HTTP client creation now survives malformed proxy environment variables
  (e.g. an IPv6 `NO_PROXY` entry httpx cannot parse) by falling back to a
  direct client instead of crashing extraction.
- Live results per site (Zameen 401, Graana 403, OLX/PropertyOnline
  blocked-by-policy, Ilaan works) are in `docs/LIVE_EXTRACTION_TESTS.md`.
  Blocked sites already return the friendly Paste/Upload guidance; no
  frontend change needed.
