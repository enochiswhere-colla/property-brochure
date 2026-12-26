# Real Estate Brochure Generator — Phase 1 Architecture

Status: Phase 1 (research/architecture) design record, 2026-12-18.
Companion documents: `API_CONTRACT.md` (endpoint contract),
`SITE_FEASIBILITY.md`, `HOSTING.md`, `WRAPPER_FEASIBILITY.md`,
`PHASE_REPORTS.md`. The master specification is `MASTER_PROMPT.md`.

## 1. Product in one paragraph

A real-estate employee pastes a listing URL (or supplies the content another
permitted way), reviews extracted data field-by-field with provenance,
confirms branding changes, picks one of six templates, previews/edits, and
downloads a professional PDF brochure. One codebase serves Windows, macOS,
Linux, Android and iOS as an installable PWA; the same server runs locally
(Docker or one command, SQLite, LAN phones) or hosted multi-organisation
(PostgreSQL). Brochures carry only the user's own company branding.

## 2. Architecture

```
┌──────────────────────────── Browser / installed PWA ───────────────────────────┐
│ React + TS + Vite + Tailwind · Router · TanStack Query · Zustand               │
│ react-hook-form + zod · i18next (EN/Urdu, RTL) · lucide · Framer Motion        │
│ dnd-kit · react-easy-crop · hand-written service worker (app shell, fonts,     │
│ templates, thumbnails, draft queue) · IndexedDB offline store                  │
└──────────────────────────────────┬─────────────────────────────────────────────┘
                                   │ HTTPS JSON /api (see API_CONTRACT.md)
┌──────────────────────────────────▼─────────────────────────────────────────────┐
│ FastAPI (Python) · Pydantic v2 · SQLAlchemy 2 + Alembic                        │
│ Auth: argon2id, JWT access + httpOnly refresh cookie, CSRF, rate limit         │
│ DB-backed job queue (extraction, PDF render) with progress polling             │
│ Extraction: httpx + BeautifulSoup/lxml + extruct (JSON-LD/OG/microdata),       │
│             Playwright Chromium for public JS pages, adapter plugins           │
│ Processing: deterministic EN/Urdu rule parser (Layer 1); optional LLM          │
│             (Layer 2, Ollama / Hugging Face / user provider) + facts-lock      │
│ Brochures: HTML + CSS theme (templates/) → Playwright page.pdf / screenshot    │
│ Images: Pillow (+ optional OpenCV, imagehash); QR: segno                       │
│ Storage: private org-scoped files on disk; SQLite (local) / PostgreSQL (hosted)│
└────────────────────────────────────────────────────────────────────────────────┘
```

Key flows:

1. **Create** — Source → Review → Images → Branding → Template →
   Preview/Edit → Download (stepper). Extraction runs as a queued job;
   blocked/failed extraction stops with a plain message and offers
   paste/upload/manual capture, which feed the same review screen.
2. **Review** — every field shows value, source, confidence and
   needs-verification state; inline edit/accept/reject; conflicts block
   progress until resolved; authorization attestation is audit-logged.
3. **Branding** — previous branding is detected, never silently replaced:
   a "Proposed Changes" diff with a checkbox per change. Only
   contact/branding fields change; price/area/rooms/location/legal/agent
   identity never change without explicit authorized correction.
4. **Render** — backend emits brochure HTML per the template contract
   (`templates/README.md`), links one of six CSS themes, and renders PDF/PNG
   with headless Chromium. Preview and output use the same engine and HTML,
   so they match. Drafts autosave; revisions are kept and restorable.
5. **Offline** — service worker caches the app shell, fonts, templates and
   thumbnails; IndexedDB holds saved brochures/drafts/profiles for viewing
   and editing offline. URL extraction, server PDF, optional AI and map
   tiles are online-only, clearly bannered, individually disabled offline.

## 3. Stack justification

| Choice | Why | Cost / risk accepted |
|---|---|---|
| React + TS + Vite + Tailwind | Largest component ecosystem for a rich stepper/editor UI; typed; fast builds; PWA tooling mature | Bundle size must be watched for low-end phones; code-split per route |
| TanStack Query + Zustand | Server state (jobs, lists) vs small client state (stepper, editor) kept separate; polling built in | Two state libraries to learn |
| react-hook-form + zod | Review/profile forms are large and validation-heavy; zod schemas shared with API types | — |
| i18next EN + Urdu | Full RTL is a release-1 requirement, not an afterthought | Every string needs Urdu translation; layout must be tested mirrored |
| FastAPI + Pydantic v2 | Typed request/response models double as validation; async fits fetch/queue work; Python has the best scraping/PDF/image libraries | GIL: CPU work (PDF, images) goes to job workers, not request handlers |
| SQLAlchemy 2 + Alembic, SQLite/Postgres | One data layer for local single-file SQLite and hosted Postgres; migrations from day one | SQLite write concurrency caps local mode at small-team scale (acceptable, documented) |
| DB-backed job queue | No Redis/broker to install for local mode; jobs survive restarts; progress is a row update | Polling instead of push; throughput is modest (fine at this scale) |
| httpx + BS4/lxml + extruct, then Playwright | Cheap static fetch first (JSON-LD/OG/microdata covers most listing data); browser only for public JS pages | Playwright/Chromium ≈ 1 GB RAM when rendering — drives hosting choice (see HOSTING.md) |
| Playwright `page.pdf` for PDF | Preview = output exactly; full CSS (flex/grid, Nastaliq Urdu, RTL) that ReportLab/WeasyPrint only partially support | Chromium dependency; WeasyPrint kept as optional fallback |
| CSS-theme templates | Six themes are plain CSS over one HTML contract (`templates/`); brand colours are CSS variables; adding a theme = adding a file + `meta.json` entry | Theme quality depends on disciplined contract use by the HTML emitter |
| Pillow (+optional OpenCV/imagehash) | Validation, thumbnails, EXIF-GPS stripping, duplicate/blur warnings | OpenCV is heavy; optional extra, never required |
| argon2id + JWT + httpOnly refresh | Current password-hashing guidance; short access tokens, refresh not readable by JS | CSRF protection needed on cookie endpoints |
| Hand-written service worker | See deviations below | More code to test; cache-versioning discipline required |

### Deviations and scope decisions

- **Hand-written service worker** instead of a PWA plugin (e.g.
  vite-plugin-pwa/Workbox): the caching rules are unusual — app shell +
  fonts + templates + thumbnail cache + an offline draft queue with
  replay-on-reconnect — and a small explicit worker is easier to audit for
  "never cache API responses containing another org's data" than generated
  config. Trade-off: we own cache invalidation; mitigated by versioned cache
  names and a kill-switch (worker that clears caches) shipped in advance.
- **CSS-theme templates** instead of component-per-template rendering:
  preview, PDF and PNG all consume identical HTML+CSS, brand theming is
  variable substitution, and Urdu/RTL is a `dir` attribute plus theme rules.
  A React-component template set would need a second print rendering path
  and would drift from the PDF.
- **No native wrappers in v1** — PWA only; Tauri/Capacitor assessed in
  `WRAPPER_FEASIBILITY.md` for Phase 7 / Release 1.1.
- **Rule-based processing first, AI optional** — Layer 1 is deterministic
  and offline; Layer 2 LLM output must pass a facts-lock validator (no
  number/amenity/location/claim absent from source) or fall back to Layer 1
  with a notice. No essential paid API or key anywhere.
- **Scope held to Release 1** as specified: multiple profiles/presets
  polish, bulk URLs, custom fonts, AI providers, browser extension and
  wrappers are Release 1.1, after Release 1 passes and the owner approves.
  Nothing was moved out of Release 1 in this phase; if a later phase must
  move scope, the move and reason are recorded here and in
  `PHASE_REPORTS.md`.

## 4. Data model

Every extracted/derived field is stored as a provenance record, never a bare
value:

```json
{ "value": …, "unit": "marla", "source": "url|pasted_html|pasted_text|upload|manual|ai_derived",
  "source_ref": "https://…#price", "confidence": 0.0–1.0,
  "verified_by_user": false, "original_text": "Rs 6.5 Crore" }
```

Entities (all rows org-scoped; every query filters by `organization_id`):

- **Organization**, **User** (role: owner/admin/staff), **CompanyProfile**
  (multiple per org; name, logo, tagline, phones, WhatsApp, email, address,
  website, social, brand colours, fonts, footer, language, default
  template), **BrandPreset**.
- **Property** — title, category, purpose (sale/rent), price
  (amount/currency/formatted/period), location (country/city/area/address/
  lat-long), area (value+unit, original + conversions marla/kanal/sq ft/
  sq yd/sq m/acre), beds, baths, floors, kitchens, parking, construction,
  features[], amenities[], nearby[], description_original/clean,
  extra_specs{}, previous_branding{}, source_url, extracted_at, warnings[],
  conflicts[], completeness.
- **PropertyImage** — original + optimized copies, caption, included,
  is_main, sort_order, dimensions, warnings (low-res/blur/duplicate/
  watermark FYI), source.
- **ExtractionJob**, render jobs (status queued/running/done/failed/blocked,
  progress, message, error + fix), **Brochure** (draft/final, template,
  layout, language, settings), **BrochureRevision**, **TemplateSettings**.
- **AuditLog** (logins, extraction jobs, attestation, deletions),
  **Backup** (export ZIP = JSON + files; restore; scheduled local backups).

Formatting defaults are Pakistani (PKR, lakh/crore, marla/kanal) and
configurable for international use. Originals are never modified; exports
strip EXIF GPS.

## 5. API outline

Full contract: `API_CONTRACT.md`. Base `/api`, JSON, Bearer access JWT,
httpOnly `cf_refresh` cookie, errors `{detail, code, fix}` in plain
language. Groups: auth (register/login/logout/refresh/me/password-reset/
delete-account), dashboard/settings/audit, company profiles (+logo upload),
extraction & properties (url job, paste, upload-html, manual, attest),
images (upload/patch/reorder/transform/delete, signed URLs), branding
(propose/apply), templates & brochures (CRUD, duplicate, preview, render,
download, revisions, finalize), backup/export/restore, misc (health,
bookmarklet, optional AI polish).

## 6. Security & privacy posture

Multi-tenant isolation on every query and file path, proven by automated
Org A/B tests (data, files, brochures, profiles). OWASP basics: ORM-only
queries (SQLi), scraped HTML sanitized before display (XSS), CSRF tokens on
cookie-authenticated writes, SSRF guard on extraction (block
localhost/private/file/metadata targets and re-validate redirects), path
traversal checks, upload type/size validation + decompression-bomb
protection, brute-force lockout, security headers + strict CSP, secrets in
environment only (`.env.example`, zero frontend keys). Extraction respects
robots.txt, per-domain rate limits and caching, sends an honest user-agent,
and never bypasses auth/CAPTCHA/paywalls/bot protection — blocked means
stop and offer paste/upload (see `SITE_FEASIBILITY.md`).

## 7. Risk register

| # | Risk | Impact | Mitigation |
|---|---|---|---|
| R1 | Listing sites block automated fetching (Cloudflare etc.) | URL extraction fails for main sites | Robots-respecting fetch, honest UA, stop-on-block; paste/upload/bookmarklet/manual capture are first-class, same review screen |
| R2 | Site markup changes break adapters | Wrong/missing fields | Defensive, versioned adapters; fixture tests; JSON-LD/OG first; "adapter may be outdated" message; provenance + mandatory review catches errors |
| R3 | Terms of use restrict scraping/republishing | Legal exposure for users | Attestation + copyright explanation; source credit option; never remove watermarks; branding-only changes; see SITE_FEASIBILITY.md |
| R4 | Chromium memory (≈1 GB) exceeds free hosting | Hosted mode unreliable on free tiers | Local mode first-class; honest hosting guidance; render queue with concurrency cap; WeasyPrint fallback |
| R5 | Invented or altered property facts | Misleading brochures, liability | Provenance on every field, conflict blocking, facts-lock validator for AI, numbers never changed by cleanup |
| R6 | Urdu Nastaliq rendering/RTL bugs in PDF | Broken Urdu brochures | Bundled Nastaliq font, `dir=rtl` theme rules, visual QA in Phase 6, mixed-direction number wrapping |
| R7 | Cross-tenant data leak | Privacy breach | Org-scoped queries/files, signed download URLs, automated Org A/B isolation tests as exit criteria |
| R8 | iOS PWA limits (install prompts, storage eviction, share target) | Worse iPhone experience | Honest in-app guidance (Add-to-Home-Screen steps), server remains source of truth, wrapper option assessed Phase 7 |
| R9 | Low-end Android performance | Slow editor/preview | Code-splitting, image thumbnailing, render on server, Lighthouse budgets, test ≥320 px widths |
| R10 | Free-tier terms change (e.g. Oracle halved Always Free in 2026) | Hosted costs appear | Never present free as unlimited; export/backup so users can move; see HOSTING.md |
| R11 | Photo copyright/watermarks | Takedowns | Authorized-downloads-only flow, watermark FYI warnings, never remove watermarks, own-photo upload path |
| R12 | Service-worker cache serving stale/other-org data | Confusion, privacy | Versioned caches, API responses never cached, kill-switch worker, offline store keyed per user |

## 8. Roadmap

Phases 1–9 with exit criteria are tracked in `PHASE_REPORTS.md`:
1 Research/architecture → 2 UI/UX → 3 Core backend → 4 Extraction →
5 Processing/AI → 6 Brochures → 7 Cross-platform/PWA → 8 Testing →
9 Release. Release 1.1 (multiple-profile polish, bulk URLs, custom fonts,
AI Layer 2 providers, browser extension, wrappers) only after Release 1
passes and the owner approves.
