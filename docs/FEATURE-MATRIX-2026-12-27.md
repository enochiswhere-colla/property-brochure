# Feature matrix — 2026-12-27 (fix list item 9, integrator round)

Zero tolerance: a feature is **Pass** only with proof below, **Fail**
when proof shows it broken (then fixed or hidden), **Not tested**
when it cannot be proven on this dev VM. Nothing here is proven on
Waleed's Windows PC or real phone until his screenshots/judgement
(`docs/WINDOWS-PHONE-CHECKLIST-2026-12-27.md`).

Suite counts (this round, dev VM): frontend `npm test`
**260 passed / 17 files**; `npm run build` passes (one pre-existing
>500 kB chunk warning); backend full `pytest tests/backend`
**528 passed, 12 failed, 2 skipped** in 44 min. Failure disposition,
each rerun in isolation: 9 pass isolated (job-queue/render timeouts
under full-suite load on this shared CPU; one was a real warm-browser
thread bug, fixed by rendering on a dedicated thread, plus the
diagonal test updated for the damaged gate); old-logo batch still
times out (known speed failure, feature hidden, not rerun isolated
because it exceeds 900 s); 2 `test_track_e_api` replacement tests
fail identically on unmodified HEAD 13c9435 (pre-existing watermark
classification, verified in a clean worktree).
Evidence: `docs/evidence/fixlist-2026-12-27/` (contact sheets, map,
watermark before/after, phone screenshots, integrator/phone checks).

## Add property (entry methods)

| Feature | Status | Proof |
|---|---|---|
| One smart Add-property box (link/text/HTML/capture JSON/file routing, no duplicate boxes) | Pass | `frontend/src/track-c-add.test.tsx`, `smart-add.test.tsx` |
| Blocked sites (Zameen/Graana/OLX/PropertyOnline) direct link refused, clear EN/Urdu notice, one-click alternative | Pass | `test_fixlist_a.py` policy tests; `track-c-add.test.tsx` refused-link text |
| Permitted-site link fetch (real site) | **Not tested** | Opt-in live test in `test_fixlist_a.py` skips in this VM: its DNS gateway resolves public hosts to synthetic 198.18.0.0/15 addresses, which the SSRF guard rightly refuses. Fetch path is unit-tested; a real permitted listing fetch is unproven here and must be proven on a normal connection / owner's PC. No bypass added. |
| Send open page / one-click capture (bookmarklet) | Pass (synthetic) / **Not tested** (real Zameen tab) | `test_fixlist_a.py` capture opens Check details, embedded photos saved with no false download warning, really-missing photo still warns; frontend capture-handshake tests. Real bookmarklet on a live listing page: owner's PC checklist. |
| Paste listing text | Pass | frontend smart-add/audit tests; backend parser tests |
| Paste HTML / saved page upload (.html/.mhtml) | Pass | `test_fixlist_a.py` per-floor parts via paste HTML + saved-page upload + mhtml embeds |
| Multi-screenshot OCR (merge, up to 12; 13 → plain 413) | Pass (merge/limit) / **Not tested** (real OCR accuracy EN/Urdu) | `test_screenshots_multi.py`, `test_fixlist_integration.py::test_thirteen_screenshots_plain_413`; frontend screenshots tests |
| Manual entry (validation, crore/lakh) | Pass | frontend audit-fixes tests; backend manual tests |
| Per-floor bed/bath parts vs totals (5/6, no false conflict) | Pass | `test_fixlist_a.py` all HTML entry paths |
| Real blocking conflict stops brochure/PDF until user picks | Pass | `test_fixlist_a.py::test_blocking_conflict_stops_brochure_and_pdf_until_user_picks` |
| Check details / import summary / one-tap conflict pick | Pass | frontend capture-handshake, workstream-b, track-c tests |

## Photos and watermark

| Feature | Status | Proof |
|---|---|---|
| Photo upload/reorder/crop/rotate/main/include/caption | Pass (tests) / **Not tested** on owner's PC | frontend matrix/repair tests; backend image tests |
| Watermark detection + clean, never false-clean | Pass (gate) | Track B evidence: Fast clean damaged the sample, gate verdict `damaged=true, usable=false, needs_review=true` (`watermark-result.json`, `watermark2-result.json`); `test_fixlist_b.py` |
| Damaged cleaned copy cannot be chosen (UI + API 409) | Pass | `test_fixlist_integration.py::test_use_cleaned_damaged_copy_refused_409`; frontend clean tests |
| Print-time warning when a photo still has a watermark | Pass | API `photo_warnings` on property/brochure/preview/render (`test_fixlist_integration.py`); Create passes warnings into both SlideViewers + banner before download (`slides.test.tsx`) |
| Watermark removed perfectly, seconds per photo | **Fail / Not tested here** | AI (LaMa/MI-GAN) models are preinstalled in the installer only, absent on this VM; Fast clean took ~128–133 s/photo here and damaged the sample (honestly flagged). Quality + seconds must be proven on owner's PC with the bundled models. Not claimed. |
| Bundled models, no user download state | Pass (state logic) / **Not tested** (installer on PC) | `test_fixlist_b.py::test_bundled_models_no_download_state` |
| Remove my old logo (batch) | **Fail → hidden** | Measured 42 s single / batch >900 s on this VM: not proven seconds/photo, so `OldLogoCard` is **hidden in Settings** (zero tolerance; code/tests kept, card still unit-tested directly). Restore only after a bounded fast proof. `hidden-features.test.tsx` asserts Settings does not render it. |
| Rights gate (no clean without confirmed reuse rights) | Pass | backend watermark integration + audit tests |

## Design, preview, output

| Feature | Status | Proof |
|---|---|---|
| 15 templates, distinct colours incl. light designs, distinct page-2, contrast ≥4.5, zero tilted text | Pass (checks) / **Not tested** (owner visual judgement) | `test_fixlist_b.py`, updated `test_templates_v25.py` (dark-only assertions superseded by 2026-12-27 owner direction); contact sheets + per-template p1/p2 in evidence; render-checks overflow ≈0 |
| Slide preview (viewer, thumbnails, swipe/keys, fullscreen) | Pass | `slides.test.tsx`; phone-design screenshot shows real auto-preview |
| PDF/PNG/JPG render + download, share, WhatsApp text | Pass (here) / **Not tested** on owner's PC/phone | backend render/download tests; frontend matrix share tests |
| PDF speed (warm browser, load + fonts.ready, startup warm-up) | Pass (here) / **Not tested** (Windows first PDF) | `integrator-checks.json`: first render 7.54 s cold process / 2.58 s warm OS caches, second 0.93–0.98 s, valid PDF; extraction keeps fresh-browser isolation (`test_fixlist_integration.py`) |
| Map picture (single OSM tile z15, pin, credit, link; omit on failure/no coords) | Pass | Mocked-fetch tests (`test_fixlist_integration.py`) + one real tile fetch ok (~0.5 s, 38,894 bytes, `map-tile-proof.png`); `map-page.png` shows embedded tile + red pin + credit. Offline/no-coords omits picture, keeps address+link+credit, never guesses. |
| QR / contacts on brochure | Pass (tests) / **Not tested** (scan printed QR) | frontend contact tests; QR-on-white test in `test_fixlist_b.py` |
| Company profile + logo, branding proposal, attestation | Pass (tests) | frontend setup/matrix tests; backend profile tests |
| EN/Urdu labels + RTL | Pass (coverage) / **Not tested** (owner wording review) | i18n coverage tests (every EN key has Urdu) |

## App, accounts, platforms

| Feature | Status | Proof |
|---|---|---|
| Auth (register/login/reset/sign-out/delete) | Pass (tests) | frontend matrix/auth-reset tests; backend auth tests |
| Dashboard / saved brochures / settings / backup-restore | Pass (tests) | frontend matrix tests; phone-dashboard screenshot |
| AI polish (optional text help) | Hidden (not configured) | Settings section + button hidden unless server enables it; `hidden-features.test.tsx`. AI capped POST `trust_env=False` (`test_audit_v31_a.py` AI tests, `test_fixlist_integration.py`) |
| Load demo data | Removed | Dead `DemoDataButton` component + EN/Urdu strings deleted (was unrendered); `setup.test.tsx` asserts removal; dashboard has no demo button |
| Phone layout 390×844 (dashboard/create/design) | Pass (headless) | `phone-*.png` + `phone-checks.json`: no horizontal overflow (390/390) on all three; visually inspected, no clipping beyond normal scroll |
| Windows install/start/stop, real phone (Android/iPhone), same-Wi-Fi flow | **Not tested** | Cannot run here (Linux VM). Owner checklist: `docs/WINDOWS-PHONE-CHECKLIST-2026-12-27.md`. Nothing claimed until his screenshots. |

## Honest gaps that remain open

1. Owner's Windows PC: install-over, Zameen one-click capture with
   correct details/photos, watermark quality + seconds with bundled
   AI models, templates look, first-PDF time, Urdu look.
2. Real phone: layout on device, share/download, QR scan.
3. Permitted-link fetch on a normal connection (VM DNS is synthetic;
   SSRF guard correctly refuses it here).
4. Old-logo batch: hidden until a bounded fast proof exists.
5. Real OCR accuracy on real listing screenshots (EN/Urdu).
