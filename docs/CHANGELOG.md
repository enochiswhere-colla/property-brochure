# Changelog

## 3.4.0 — 2026-12-27
- Version truth: every version field now reads 3.4.0 (backend, frontend,
  desktop shell, browser extension, lockfile root entries, docs examples,
  user-agent). Historical note: the PC test build was called 3.3.3 while
  the code said 3.3.0; both are superseded by 3.4.0.
- Stale screens prevention: `start-windows.bat` and `scripts/run-local.sh`
  check `frontend/dist/version.txt` (version + source hash) and source
  timestamps before starting, rebuild the screens when they are stale,
  and stop with a plain message instead of running stale screens when
  Node.js is missing. A present, fresh `frontend/dist` needs no Node.
- No product name: user-facing labels and installer file names now use
  the plain label "Brochures" (`Brochures-windows-setup.exe` etc.).
  Internal identifiers that existing installs depend on (the app-data
  folder name, Linux package name) are kept so updates keep user data.

## 2.5.0 — 2026-12-23
- Template replacement (backend): all 15 old themes removed, replaced by
  15 PowerPoint-style gradient designs (minimal-editorial … sidebar-navigator)
  with structure variants (standard/poster/split/sidebar/cinematic/
  infographic/magazine), data-driven head/body/label fonts, align and
  price_style metadata, one DEFAULT_TEMPLATE_ID, generated meta.json and
  fonts manifest, 9 new bundled OFL font families. Unknown/legacy template
  ids resolve to the default (never empty CSS); API accept-and-migrates
  legacy ids; DB migration (init_db + alembic 0005) resets stored
  template_id/default_template. Zero rotate transforms; gradient in every
  style. See WHATS-NEW-v2.5.md.

## 2.2 — 2026-12-19
- Automatic photo logo/watermark removal: background auto-detection and
  cleaning (Fast OpenCV path; optional one-time LaMa AI model setup),
  0.65 confidence gate with before/after review, rights/source record per
  photo (unknown rights = detection only), originals kept, content-hash
  cache, per-org/brochure/photo toggles, progress via clean-status API.
- Link reading completed: JSON-LD/embedded-JSON/microdata/DOM coverage for
  Zameen/Graana/OLX-style and generic pages; listing id, agent/agency/phone,
  per-unit price, year, geo, largest-variant deduped images; per-field
  provenance; fixed area/currency/negation bugs. Facts are never invented.
- Screenshot reading restored: on-device OCR (English + Urdu) in the app,
  `POST /api/extract/screenshot` on the server (Tesseract when installed,
  honest 422 otherwise).
- UI: clear 4-step create flow, missing-field marks, photo-cleaning panel
  with rights selector and before/after choice, progress states, Urdu RTL
  and mobile polish. 15 templates: 10 polished + 5 new layouts
  (magazine-split, fullbleed-cover, gallery-filmstrip, formal-letterhead,
  price-hero) with regenerated thumbnails.
- Android: native PC-address setup with connection test and offline
  recovery (v2.2, versionCode 6). Same-key update APK requires the original
  release.keystore (not in the shared zip) — see WHATS-NEW-v2.2.md.
- Windows: launcher Python discovery (Python312 path first), LAN address
  printout, pause-on-error, stop-windows.bat; release packaging script.
- Tests: backend 182 passed + 1 skipped, frontend 100 passed.

## 1.0.0 — 2026-12-18 (Release 1)
- Installable PWA (offline drafts/brochures, install prompt, iOS instructions,
  share target), EN + Urdu RTL, light/dark.
- Auth + multi-organization isolation, roles, audit log, backup/export/restore.
- Company Profile with automatic placement on every brochure: cover
  logo+name, footer every page, full Contact Us last page, QR
  (WhatsApp/phone/website/source), per-brochure show/hide + footer/tagline
  edit, profile snapshot + "Regenerate with updated profile".
- Extraction: URL (SSRF/robots/rate-limit safeguards, generic +
  Zameen/Graana/OLX adapters), paste text/source, upload saved page,
  bookmarklet, manual entry; review with provenance/confidence/conflicts;
  authorization attestation.
- Rule-based EN/Urdu parser, branding-replacement diff (facts never altered),
  optional AI polish with facts-lock validator (off by default).
- Image manager (reorder/crop/rotate/captions/quality warnings).
- Six templates, A4 + digital, adaptive pages, PDF/PNG/JPG export, revisions.
- Docker Compose + non-Docker one-command local run; hosted-mode docs.
