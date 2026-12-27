# Feature status — 2026-12-26 (friend prompt pass, frontend scope)

Honest status per feature area. **Tested** means a test ran in this pass;
**inspected** means code was read but not exercised; **unrun** means it
cannot or did not run here and is not claimed working.

Evidence base for this list:

- Frontend tests: **200 passed / 13 files** after the smart-add pass,
  then **208 passed / 14 files** after the hidden-features pass below
  (`npm test` in `frontend/`; +8 in
  `frontend/src/hidden-features.test.tsx`, checker unavailable/teach
  tests updated). Production build passes (`npm run build`,
  `tsc -b && vite build`); one pre-existing chunk-size warning
  (>500 kB main chunk).
- Backend results now known from the backend tracks (not run in this
  frontend-only pass): **263 passed**, then the mhtml fixture was
  fixed; the remaining run was **191 passed / 6 failed**, all 6 in
  `test_track_e_classify` (watermark classification). That area is
  **still broken / unproven — not claimed working** below.
- Capture evidence: `docs/evidence/capture-fix-2026-12-26/`
  (`1-blocked-link-instant*.png`, `2-step2-summary*.png`) shows the
  instant blocked-link notice and the Step 2 summary with price
  27500000, beds 6, baths 5, area 5 marla, 2 photos saved and
  1 photo failed, stated honestly.
- No real Windows PC, phone, live listing site, or live server was
  used in this pass. Anything needing those is marked unrun.

## Fixed in this pass (friend prompt B / C-UI / UI-UX)

| Area | What changed | Tested how |
|---|---|---|
| Instant blocked-link notice | Entering/pasting a Zameen, Graana, OLX (`.com.pk`/`.com`) or PropertyOnline link in the smart box or the link box shows a plain EN/Urdu notice immediately — before submit, no server call — with one-tap buttons: Send open page / Paste listing text / Upload saved page / Screenshot. Start/Continue is disabled for such links; the link is kept as source for paste/upload. Host matching is exact/dot-suffix (lookalikes like `notzameen.com` never match), mirroring backend `SITE_TABLE`. | `smart-add.test.tsx`: all four sites, subdomains, lookalikes, Urdu, no `/extract/url` call in Create integration test |
| Single Add-property box | One large box on top of Step 1 auto-detects link vs listing text vs page HTML vs capture JSON vs dropped/chosen file (`.html`/`.mhtml`/`.mht` saved page, `.json` capture, image → screenshot reading) and routes to the existing method. Detected kind is shown in plain words. Method tabs remain below under "Other ways to add". Large targets (≥44 px), phone layout (stacked buttons). | `classifySmartInput`/`classifySmartFile` unit tests + SmartAddBox routing/drop tests + Create integration (text → `/extract/paste`, summary appears) |
| Rich clipboard | Paste event and Paste button read `text/html` clipboard where allowed (`navigator.clipboard.read`, `readText` fallback, FileReader fallback for blob text), extract photo links (og:image, `src`/`data-src`/`srcset` largest, relative resolved via canonical/og:url), route as HTML paste with a photo-link count. Copied screenshot image routes to screenshot reading. Denied/empty clipboard gives honest EN/Urdu guidance to use Ctrl+V / long-press paste. Also applied to the Paste-text tab and link box (href extraction). | `readRichClipboard`, `extractImageLinksFromHtml`, paste-event and Paste-button tests incl. denial |
| Import summary (Step 2 top) | Details found, missing count, photos saved, photos failed with plain-language reasons (from capture `photo_failures` + extraction metadata, de-duplicated). Only real problems, grouped — conflicts / missing / needs-check / photo failures / other warnings — one fix button each (open missing section, jump to conflict cards, jump to photos + focus Add photos). Duplicate generic warnings are not repeated. EN/Urdu. | `ImportSummary` tests: counts, reasons (no raw codes), de-dupe, fix-button routing, all-good state |
| One-tap conflict pick | Conflict cards show every value as a large tap target with a source label; tapping patches the field as user-verified and dismisses the other value at once (card + property + summary state). | `FieldCards` pick tests (object values with sources, plain values), `conflictChoices` unit test |

Known limit of the conflict labels: the backend currently sends plain
conflict values without a per-value source, so the UI labels the saved
value with its field source and other values "also found on the page"
(unless the server sends `{value, source}`, which the UI already
shows). True per-source labels (structured data vs details table vs
header) need the backend to send candidate sources — **not done here**.

Known limit of the blocked list: the five blocked domains are
hardcoded in the frontend (`BLOCKED_LINK_SITES` in
`frontend/src/lib/repair.ts`) mirroring backend `SITE_TABLE`. If the
backend policy table changes, the frontend list must change with it.

## Hidden features (no non-working feature is shown)

Owner standard applied 2026-12-26: anything that does not work for the
user is hidden, not shown with an "unavailable" message. Backend
endpoints are untouched; only the frontend stopped advertising them.

| Hidden | Where | Behaviour now |
|---|---|---|
| AI provider settings (Ollama / Hugging Face / Custom) | Settings (`Pages.tsx`) | Section removed entirely. Optional AI text help is not configured for the user. The photo-cleaning AI model card (`AiCleanCard`) is a different, working feature and stays. |
| AI polish description button | Create Step 2 (`Create.tsx`) | Rendered only when `GET /settings` returns `ai.enabled === true`; hidden by default and while loading/on error. |
| Replace-original panel | `checker.tsx` | If the server has no replace endpoint (404/405) the panel hides itself; no "not available on this server yet" panel. Low-match and success states unchanged. |
| Teach-this-logo panel | `checker.tsx` | If the server cannot store the teaching (404/405, or keep-mark not stored) the panel hides; a local own-branding mark still applies to this brochure. Remove-teach and stored keep-teach unchanged. |
| Photo-cleaning controls | `clean.tsx` `ImageCleanPanel`, Create brochure-level toggle | When cleaning is unavailable on the server, the cleaning header/status/toggles and the brochure-level auto-clean toggle hide. **Untouched:** the rights gate selector, Needs-review flag, and Use cleaned / Use original choice. |
| AI clean setup card / old-logo card | `clean.tsx`, `Pages.tsx` | Hidden when the cleaning engine is missing (`engine_available === false`) or the endpoint is absent (404/405). A plain load error still shows Retry. |
| Load demo data | Dashboard (`Pages.tsx`) | Button removed from the dashboard (sample data is not a user feature). The `DemoDataButton` component and `POST /demo/load` remain, unused by any screen. |
| Install app | `App.tsx` | Already shown only on `beforeinstallprompt` or iOS and never when standalone; now also never inside the desktop (Tauri) app when detectable (`__TAURI__` / `__TAURI_INTERNALS__`). |

Audit for other fake/dead controls (grep, frontend only): no
`onClick` no-ops, no `href="#"`, no "coming soon" / placeholder
buttons found. Kept, with reason: "Regenerate with updated profile"
and demo-load error toasts only appear on a 404/405 from an older
server — both endpoints exist in the current backend
(`POST /brochures/{id}/regenerate-profile`, `POST /demo/load`), so the
buttons themselves work; the enhance before/after preview is a
labelled approximation (`enhancePreviewNote`) while the toggle itself
patches the server; WhatsApp share is labelled text-only by design;
the bookmarklet anchor is a real generated `javascript:` capture link.

Tests: `hidden-features.test.tsx` (8) asserts Settings has no AI
provider section, polish hidden by default and shown only when
`ai.enabled`, clean-unavailable hides cleaning but keeps rights +
Use cleaned, engine-missing cards hide, and the dashboard has no demo
button. `checker.test.tsx` unavailable/teach tests now assert the
panels hide.

## Every feature area

| Area | Status | How verified | Still broken / unproven |
|---|---|---|---|
| Auth (register, login, reset, sign-out, account delete) | Partly tested | `auth-reset.test.tsx` (reset submit, email only); routes/guards + capture-receiver-before-login inspected in `App.tsx`; `capture-handshake.test.tsx` signed-out queue | Login/register/delete flows not exercised end-to-end in this pass; live server unrun |
| Company profile / logo | Inspected + partly tested | `setup.test.tsx` profile completeness, wizard, no-demo-data; `logo.test.tsx` logo mark (no name/wordmark), server-address config; `checker.test.tsx` teach-logo; ProfilePage/OldLogoCard code inspected | Real logo upload + old-logo removal against a live backend unrun here |
| Input: property link | Tested (frontend) | `setup.test.tsx` link validation + PropertyLinkBox; new blocked-link tests; `api-extraction.test.tsx` metadata propagation | Live fetching of any real site unrun; blocked sites intentionally never fetched directly |
| Input: paste text / HTML | Tested (frontend) | `audit-fixes.test.tsx` TEXT/HTML toggle auto-detect; new rich-paste + smart-box HTML routing tests | Server parsing of pasted HTML/photos is backend — unrun in this pass |
| Input: upload saved page | Tested (frontend) | `audit-fixes.test.tsx` upload tab (.mht accept, drag state, multi-file toast, capture-JSON errors); smart-box file routing tests | Large `.mhtml` upload limit is a backend setting — not verified here |
| Input: manual entry | Tested (frontend) | `audit-fixes.test.tsx` validation (crore/lakh price, counts, lists) + submit payload | — |
| Input: Send open page (bookmarklet/capture) | Tested (frontend) | `capture-handshake.test.tsx` receiver queue, photo_failures alignment, bookmarklet photo selection; `repair.test.tsx` bookmarklet generation + capture import | Real bookmarklet run on a live Zameen/Graana/OLX page unrun here; popup-blocker behaviour varies by browser |
| Input: screenshot OCR | Tested (frontend) | `screenshots.test.tsx` merge, clipboard files, multi-screenshot panel; smart-box image drop/paste routing; `initialFiles` handover added this pass | Real OCR accuracy (EN/Urdu) on real screenshots unrun here |
| Review / edit details (Step 2) | Tested (frontend) | `capture-handshake.test.tsx` summary-first review; new ImportSummary + conflict-pick tests; missing-field marks in `workstream-b.test.tsx` | Per-value conflict source labels limited (see above) |
| Photo ops (upload, reorder, crop, rotate, main, include, caption, camera) | Inspected + partly tested | Create.tsx photo section inspected (dnd-kit reorder, cropper, transform/delete/main/include PATCH calls); `repair.test.tsx` authenticated previews; checker UI tests | No live upload/crop/rotate against a backend in this pass |
| Photo cleaning + AI model | UI tested; engine unrun; watermark classification **still broken/unproven** (backend `test_track_e_classify` 6 failed, see above) | `workstream-b.test.tsx` cleaning UI, `checker.test.tsx` checker/replace/teach flows, rights gate inspected in `clean.tsx` | Cleaning quality, AI model download, and seconds-per-photo on the owner's PC unproven here; backend engine tests not run in this pass |
| Branding (proposed changes, source credit, attestation) | Inspected + partly tested | Create.tsx branding section inspected; attestation gate in `repair.test.tsx`; mandate text (price/area/rooms never changed) in UI | Live branding apply unrun here |
| Templates (15 designs, gallery, default) | Tested (frontend) | `slides.test.tsx` gallery + slide viewer; `setup.test.tsx` template normalization/rendering/live preview; `workstream-b.test.tsx` picker | Server-rendered look of all 15 designs unrun here; owner's visual judgement still the gate |
| Preview / edit (slides, blocks, colours, font, footer/tagline, bleed) | Tested (frontend) + inspected | `slides.test.tsx` viewer; Create.tsx style-apply/auto-preview/autosave code inspected; profile-switch share test in `audit-fixes.test.tsx` | Live preview rendering is backend — unrun here |
| PDF / PNG / JPG download + share / WhatsApp | Partly tested | `audit-fixes.test.tsx` share renders+polls before downloading; Create.tsx render-then-download for pdf/png/jpg, Web Share with download fallback, WhatsApp text link inspected | Actual rendered files from a live backend unrun here; WhatsApp link is text-only (no file attach) by design |
| QR / contacts on brochure | Inspected + partly tested | `app.test.tsx` contact visibility; `contact.tsx` QR target (WhatsApp/source/etc.) + visibility controls inspected | QR scanning from a printed brochure unrun |
| EN/Urdu + RTL | Tested | `app.test.tsx` every EN key has non-empty Urdu; new smart keys checked EN+Urdu and different; Urdu blocked-notice + summary-first tests; `applyLang` sets `dir=rtl` | Urdu wording quality is plain-language best effort, not owner-reviewed yet |
| Dashboard / saved brochures / settings | Inspected | `Pages.tsx` Dashboard/Brochures/Settings (backup export/restore, account, old-logo card) code inspected; routes in `App.tsx` | Not exercised against a live backend in this pass |
| Phone layout | Inspected | Responsive classes, bottom nav (6 items, safe-area), ≥44 px targets, stacked smart-box buttons inspected in `App.tsx`/`smartadd.tsx`/`index.css` | No real phone or emulator run in this pass |
| Windows start/stop | **Unrun — cannot run here (Linux)** | Static read of `start-windows.bat` / `stop-windows.bat` only (below) | Must be proven on the owner's Windows PC |

## Windows start/stop — static check only (not run)

`start-windows.bat` (read, not executed):

- Finds Python (standard 3.12 install folder → `py -3` → `python` on
  PATH), requires 3.11+, plain-words install guidance + pause if absent.
- First run: creates `backend\.venv`, installs `backend\requirements.txt`,
  optional extras best-effort (never fatal), `playwright install chromium`
  with a warning (not fatal) if the browser download fails.
- Every start: repairs photo-cleaning packages if `cv2`/`numpy` import
  fails; optional `onnxruntime` best-effort; core-import check cached by
  requirements hash in `data\.core-imports-ok`.
- Uses shipped `frontend\dist` if present; rebuilds only if missing and
  Node is available, else plain-words error. (This pass rebuilt
  `frontend/dist`, so the shipped copy includes the smart box.)
- Sets data/templates/dist env vars, prints PC + phone (LAN IPv4) URLs,
  firewall hint, opens `http://localhost:8000` after 3 s, records the
  listening PID to `data\brochure.pid` via PowerShell after 6 s, runs
  uvicorn on `0.0.0.0:8000`, plain-words error + pause on failure
  (incl. port-in-use hint).

`stop-windows.bat` (read, not executed):

- Only stops a process verifiably this app: PID file first, then whoever
  listens on 8000; identity checked via PowerShell command line
  (`uvicorn` + `app.main:app` + this folder/venv path). A foreign process
  on 8000 is reported and **not** stopped.

Static risks to prove on the real PC: first run needs internet for pip +
Chromium; port 8000 is fixed (another app on 8000 blocks start); the LAN
IP pick takes the first IPv4 adapter (could be a VPN/virtual adapter, so
the printed phone address can be wrong); PID recording races server
startup (6 s) — the stop file's port fallback covers a miss; paths with
spaces rely on the existing quoting, unproven here.

## Not claimed

- No live portal (Zameen/Graana/OLX/PropertyOnline/ilaan) was fetched,
  captured, or saved-page-tested in this pass.
- Backend extraction/photo/conflict fixes from the friend prompt
  (A, C-data, D, E, F) are other tracks' scope; this pass only consumed
  their existing shapes (`photo_failures`, `conflicts`, warnings).
  Backend: 263 passed, mhtml fixture then fixed, remaining run
  191 passed / 6 failed in `test_track_e_classify` — watermark
  classification is still broken/unproven and is not claimed.
- Nothing here is proven on the owner's PC or phone yet.
