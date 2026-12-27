# Final report — 2026-12-27 (Agent A + Agent B, local, not pushed)

Nothing here is proven on Waleed's Windows PC or phone. That retest
closes every claim. Seth confirmed Agent B; no further B edits were
made in this regression round — only Agent A fixes + packaging.

## Full-suite regression (dev VM, commit f4d07c2 + A fixes below)

| Suite | Result | Evidence |
|---|---|---|
| Frontend `npm test` | **Pass 311/311, 26 files** | vitest run 2026-12-27 |
| Frontend `npm run build` | **Pass** | tsc + vite, one pre-existing >500 kB chunk warning |
| Extension `npm test` | **Pass 32/32** | incl. new per-site permission pattern test |
| Backend `pytest tests/backend` (647 collected) | **638 passed, 6 failed, 3 skipped** in 36:21 | failures dispositioned below |
| Backend targeted rerun | source-merge 22/22 pass; upload-limit 1/1 pass after /tmp cleanup | see below |

### Backend failures — disposition

1. `test_old_logo_*` ×3 — **Fail (known, feature hidden)**. Old-logo
   batch job does not finish inside the 300 s test timeout on this
   VM. `OldLogoCard` stays hidden in Settings (zero tolerance).
   Not a new regression; not fixed in this round (Agent B area,
   Seth confirmed B).
2. `test_track_e_api` replacement ×2 — **Fail (pre-existing)**.
   Verified earlier to fail identically on unmodified 13c9435
   (watermark classification offers no replacement / candidate
   judged not clean). Not a new regression.
3. `test_saved_page_upload_limit_at_least_60mb` — **Pass on rerun**.
   Full-suite failure was `OSError: No space left on device`: the
   VM /tmp (512 MB tmpfs) was 99% full of accumulated test data
   dirs, so the 11 MB multipart spool failed. After cleanup the
   same test passes in 1.4 s. Not a code regression. (A real
   hardening was still added: app-level
   `form_limits max_part_size = MAX_UPLOAD_BYTES`, so large
   non-file form fields are not capped at Starlette's 1 MB default.)

## Agent A fixes in this round

- **Extension host permissions narrowed.** Was
  `host_permissions: http://*/*, https://*/*`. Now: `activeTab` +
  `scripting` + `storage`; `host_permissions` only
  `http://127.0.0.1/*` + `http://localhost/*` (the local app);
  `optional_host_permissions: http://*/*, https://*/*` declared but
  not granted at install. On capture click the popup requests that
  listing site only (site + its subdomains, e.g.
  `https://*.zameen.com/*`, plus a non-loopback app origin if
  configured); denying stops with a plain EN/Urdu message. The
  background worker fetches photo bytes only from granted origins;
  an unrelated CDN photo keeps its link with reason
  `permission_not_granted`. Tests: manifest minimum-permissions +
  pattern cases (zameen, co.pk, bare domain, LAN app) — 32/32.
  Extension zip rebuilt: 46,142 bytes, SHA-256
  `838678c239515078fca3c8a31f0ac2b2519820be3c2cf6bf19ffd5e9cf59760c`.
  **Not tested** in real Edge/Chrome: permission prompt wording,
  activeTab injection, CDN-subdomain grant covering Zameen photos.
- **Shared image format: `room_label` separate from `type`.**
  `backend/app/source_merge.py` image record now carries
  `room_label` (front|lounge|bedroom|kitchen|bathroom|floor_plan|
  other, same enum as `photos.ROOM_LABELS`), 
  `room_label_confidence`, `room_label_user_set`. Unlabelled photo
  defaults `other` (never a guessed room); `floor_plan` type
  defaults label `floor_plan`; junk labels dropped. Duplicate merge
  completes a missing label, never overwrites a user-set label.
  TS contract `frontend/src/lib/source-merge.ts` updated
  (`RoomLabel` type). Tests: 2 new, source-merge suite 22/22.

## Pass / Fail / Not tested (summary; detail in FEATURE-MATRIX)

Pass here (tests on dev VM): searching-first restricted flow +
same-screen options; permitted-URL progress + bot-check
false-positive fixes; extraction isolation (55038956: 27500000
only, Lahore/Education Town, 6/5/5 Marla, no conflicts); screenshot
OCR EN-first on Waleed's exact screenshots + CSP
`wasm-unsafe-eval`; source merging wired all routes, never erase,
conflicts block PDF, photo dedupe, merge report EN/Urdu;
screenshot photo detect/crop/review (gallery 9/9); arranging
dedupe-sharpest/labels/cover/order/drag; watermark versioned
before/after, undo both ways, manual brush rights-gated,
cancel/race fixes; brochure export=preview hash, long-text
pagination all 15 templates A4/digital/Urdu no clip; speed
background jobs/progress/cancel/queue, no fake bars; extension
capture logic + per-site permissions (unit).

Fail / hidden: old-logo batch (hidden); track_e replacement offer
(2 tests); in-app visible browser **not built** (no Rust/Windows
in VM; extension is the shipped route); settings gaps remain
(presets/audit/revisions/restore-from-list); screenshot-photo
detect is an offloaded request, not a cancellable job.

Not tested: everything on Waleed's PC/phone; real Zameen capture
with extension + permission prompt in his Edge; bundled-AI
(LaMa/MI-GAN) watermark quality + seconds/photo; permitted-site
live fetch (VM DNS synthetic, SSRF guard refuses); template look
judgement; Android/iPhone same-Wi-Fi flow; clean-Windows install.

## Installer release steps (next, needs Waleed approval tap)

1. Bump version 3.3.0 → 3.4.0 in `frontend/package.json`,
   `desktop/package.json`, `desktop/src-tauri/tauri.conf.json`,
   `desktop/src-tauri/Cargo.toml`, `backend/app/config.py`
   (VERSION). Commit.
2. Push `installable-app` to GitHub
   `enochiswhere-colla/property-brochure` (snapshot-sync chunks;
   ordinary push needs Waleed's Approve tap). No push done here.
3. Create tag `v3.4.0` via signed-in browser (Muse GitHub app
   cannot create tags/releases or write workflow files). Tag push
   triggers `.github/workflows/build-installers.yml`: Windows
   NSIS `.exe`, macOS Apple-Silicon `.dmg`, Linux AppImage/.deb,
   Android test-signed APK (uninstall old first); release job
   publishes installer files only. Models fetched+verified in CI,
   preinstalled — no user download.
4. Verify release assets (names/sizes) and CI smoke test green.
5. Send Waleed **one direct Windows link first/alone**
   (`PropertyBrochure-windows-setup.exe`), simple steps one at a
   time: install over old (SmartScreen More info → Run anyway),
   screenshot; then extension folder Load-unpacked + per-site
   Allow; same Zameen listing retest (2.75 Crore/6/5/5 Marla, real
   photos, no false conflicts); watermark judgement/seconds;
   templates; PDF; other inputs; Android; iPhone.
6. Contact number +923276606609 into company/contact if he wants
   it on the brochure (not yet confirmed entered).

## Zip v3 for Seth

`brochure-project-upload-2026-12-27-v3.zip` — source + frontend
dist + extension + docs, same exclusions as v2 (.git, node_modules,
models, secrets, evidence, caches, APK/keystore, build staging).
Root contains `AGENT-B-MERGE-SUMMARY.md` (B audit summary, B
changes, B files-touched `git diff --name-status 82abbfd..f4d07c2`)
for a clean merge; full audit at
`docs/AGENT-B-GAP-AUDIT-2026-12-27.md` inside the zip.
