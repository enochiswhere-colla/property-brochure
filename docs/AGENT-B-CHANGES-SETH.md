# Agent B changes — Brochures v3.4.0

Base: Dean Agent A zip v2 (commit 82abbfd). Agent A code kept intact except
Agent B integration points in `backend/app/main.py`, `backend/app/models.py`,
`backend/app/db.py`, `frontend/src/pages/Create.tsx`, `frontend/src/lib/i18n.ts`,
plus the plain-name User-Agent/robots string in `extraction.py`/`brochure.py`.
Version: **3.4.0 everywhere** (PC test was 3.3.3, code stamped 3.3.0).

## What was built

### Photos from screenshots
- Backend `backend/app/screenshot_photos.py`: detects/crops large photo regions
  from listing screenshots (Pillow-first, cv2 never required), rejects text/UI
  strips, dedupes by sha256 + phash (incl. already-saved photos), reports
  confidence. Endpoint `POST /api/screenshots/photos` (multipart `file`,
  optional `property_id`); saved photos enter with `rights_status="unknown"` —
  extraction grants no rights.
- Frontend `ScreenshotPhotosPanel` + on-device crop fallback in
  `lib/screenshots.ts` when the server endpoint is absent; honest message,
  never invents photos. Wired into Create → Photos.

### Arranging / deduping / labelling / cover
- Labels: front, lounge, bedroom, kitchen, bathroom, dining, study, terrace,
  garden, parking, other — backend `photo_labels.py` (EN+Urdu, aliases,
  strict validation), `label` column + migration, `GET /api/photo-labels`,
  PATCH accepts `label` or `room_label`, image JSON returns both.
- `PhotoArrangePanel` in Create: drag + Earlier/Later buttons, cover
  set/badge, room-label select, include toggle, delete, duplicate warning +
  remove-duplicates. Cover invariant enforced in UI logic, PATCH (excluding
  cover promotes next included), reorder (exactly one cover, cover first),
  and delete (existing promotion kept).

### Watermark tool — own/permission photos only
- Explicit rights confirmation checkbox gates every clean action in the UI
  (per-photo, batch auto-clean, brush painting/apply, use-cleaned) and in
  the backend service (`RightsConfirmationRequired`); basis must be
  own/partner/permission/licensed. Plain wording only; nothing markets
  removing other agencies' marks.
- Brush mask editor (paint, brush size, undo stroke, clear) →
  `POST /api/images/{id}/clean-mask {confirm_rights, strokes, rights_basis,
  expected_version}`; versioned atomic outputs, original never overwritten,
  `POST .../clean-mask/undo`, stale-version 409 conflict, per-image lock —
  race-free. Before/after slider kept with aria-pressed toggles.
- Clean UI strings reworded EN+Urdu (no "another company logo" wording).

### Templates / live preview = export / long text
- All 15 templates audited structurally distinct (pairwise minimum 52
  non-colour declaration differences); automated pairwise test guards it.
- `build_preview_html()` = same `build_html()` path/data as export plus a
  marked screen-only shell; `strip_preview_shell(preview) == export`
  byte-for-byte (tested). `POST /api/templates/preview-html` wired;
  Designs live preview click-to-apply, scrollable, cancellable.
- Long-text clipping fixed: full description (20k cap), chunked across
  pages (EN/Urdu measured), wrap-anywhere CSS; evidence PDFs/HTML in
  `evidence/` — Chromium overflow check 0px on every page (was up to
  517px/page), preview=export asserted per case, incl. Urdu RTL.

### Speed / background progress / cancel
- `brochure.render(progress=, cancel_check=)` stage+per-page progress,
  cancel between stages/pages, partial outputs removed; render job in
  main.py wires real progress + cancel (separate DB session for the
  render thread). Frontend download/preview/checker progress + cancel
  consistent, chunked polling, no UI freeze. Honest limit: cancel cannot
  interrupt inside a single Chromium `page.pdf()` call.

### Packaging / version truth / stale screens / no name
- 3.4.0 stamped in config, frontend/desktop/extension package files,
  Cargo, Tauri, lockfile root fields, docs, User-Agent.
- Stale-dist prevention: `packaging/frontend_dist_stamp.py` (version +
  source hash in `frontend/dist/version.txt`); `start-windows.bat` and
  `scripts/run-local.sh` rebuild when stale, stop with a plain message
  when stale and Node is missing, never run stale screens;
  `scripts/package-release.sh` uses the same check and restamps.
  Shipped dist rebuilt and stamped; checker exits 0.
- No product name user-facing: plain "Brochures" in UI docs, download
  page, installer file names (`Brochures-windows-setup.exe` etc.),
  desktop productName/window/errors, API title, extension name.
  No developer info. No demo company data in production/fresh install
  (demo remains explicit opt-in, clearly labelled; its completeness is
  now honest — 0.9 with no photos, not a hardcoded 1.0).
- Manual-entry completeness: `manual_completeness.honest_completeness`
  (fields + real photo count, missing incl. "photos", capped below 100%
  when photo state unknown) used by demo + screenshot-photo save.

## Tests (run here, not on Waleed's PC)
- Frontend: **314/314 vitest** (23 files; was 283 before Agent B), `tsc -b`
  clean, production build succeeds, dist stamped 3.4.0.
- Extension: **31/31**.
- Backend Agent B + integration + Agent A targeted suites pass
  (see final report for exact counts); full backend suite result in
  final report. Render/PDF tests need Playwright+Chromium in the venv —
  without it they fail on environment, not code (verified by rerun with
  Playwright present).
- Evidence: `evidence/` sample PDFs/HTML (3 templates long-text, Urdu RTL),
  overflow 0px/page, preview=export+shell.

## Untested / honest limits
- Nothing proven on Waleed's PC/phone: Windows `.bat` execution, Tauri/
  NSIS installer + upgrade with new productName, Edge extension on a real
  listing, real-screenshot photo crop quality, touch drag (move buttons
  are the phone path), macOS/Linux/Android installer builds.
- Screenshot detection tested on synthetic screenshots; mostly-white/flat
  photos may be missed — confidence is shown for user checking.
- Brush quality: cv2 Telea for small marks; Pillow blur-fill fallback
  (honest `method`); large/complex marks look filled, not reconstructed.
- In-app visible browser still not built (Agent A gap, unchanged).
- Extension host permissions still all-websites (Agent A area, unchanged).

## Merge conflicts / notes for Dean (Agent A)
- `label` column is the stored room label; API accepts/returns both
  `label` and `room_label` so source_merge can carry `room_label`
  without a fork. Screenshot-saved photos have `source="screenshot"`,
  rights unknown.
- Kept internal identifiers (renaming would orphan existing installs):
  app-data folder `PropertyBrochure/data`, Linux `.deb` package name
  `property-brochure`. Everything user-facing says "Brochures".
- main.py integration points: imports, image_json label fields,
  ImagePatchIn label, CleanMask/TemplatePreview models, demo
  completeness, patch cover invariant, reorder arrange, preview param
  in build_brochure_html, render progress/cancel, new endpoints
  (/api/photo-labels, /api/screenshots/photos, /api/images/{id}/clean-mask
  + /undo, /api/templates/preview-html).
- Transform/delete do not yet unlink `<stem>-brush-v*.jpg` +
  `<stem>-brush.json` sidecars (orphan files only, no data loss).
