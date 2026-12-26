# Real Estate Brochure Generator
## Master Development Instructions (Waleed's spec, 2026-12-18)

> This file records Waleed's master prompt faithfully in condensed form. His overrides for this build: no phase reports to him, ONE final report at the end; free tools + Hugging Face allowed; questions only if truly blocked. Internal phase exit-criteria checks are kept in `docs/PHASE_REPORTS.md`.

## Mission
Build (not describe) a complete, working, installable product "Real Estate Brochure Generator". A real-estate employee: paste listing URL (or supply content another permitted way) → review extracted data → confirm branding changes → pick template → preview/edit → download professional PDF brochure. Usable by a non-technical person on Windows, macOS, Linux, Android, iOS from one codebase. Any reference brochure is a visual-quality benchmark only — never copy branding/text/images/layout.

## Non-negotiables
1. Real working software. No fake buttons, placeholder screens, mock-as-real, "coming soon" UI.
2. No feature claimed complete until run/tested with evidence; untested = "UNTESTED".
3. Phases with written exit-criteria checks; do not skip.
4. Preserve working functionality; tests before/after; git small meaningful commits.
5. FREE/open-source only; no essential paid API/key; external services optional with offline fallback.
6. Never invent property facts; every fact traces to a source.
7. Never bypass auth/CAPTCHA/paywalls/rate limits/bot protection/robots/terms; never remove watermarks.
8. Honest impossibility + closest practical alternative.
9. Maintainable typed modular code, lint/format, README per module.
10. Progress report format §17 (here: one final report per Waleed's override).

## Platform
Responsive installable PWA (manifest, maskable icons, standalone, service worker app-shell/fonts/templates cache, thumbnail cache, draft queue). Offline: open, view/search/rename/delete saved brochures, view generated PDFs, edit drafts/profiles/library/settings. Online-only: URL extraction, server PDF, optional AI, QR/map tiles — clear offline banner, disable only those. Custom install prompt (Chromium) + iOS Add-to-Home-Screen steps; honest iOS limits. No wrappers v1; Phase 7 Tauri/Capacitor feasibility report.
Deploy A) local/self-hosted Docker Compose AND non-Docker one-command, SQLite, LAN phones. B) hosted multi-org PostgreSQL; honest free-tier research (Playwright/Chromium ≈1 GB RAM; many free tiers insufficient/sleep; never present free as unlimited).

## Stack
Frontend React+TS+Vite+Tailwind, Router, TanStack Query, Zustand, react-hook-form+zod, i18next EN+Urdu, lucide, Framer Motion, dnd-kit, react-easy-crop. Backend Python FastAPI, Pydantic v2, SQLAlchemy 2+Alembic, SQLite/Postgres, DB-backed job queue with progress. Extraction httpx, BS4+lxml, extruct, Playwright Chromium, robots respect, rate-limit/cache, honest UA. PDF Playwright page.pdf HTML/CSS (preview=output, Urdu Nastaliq); WeasyPrint optional fallback; no ReportLab main. Pillow, optional OpenCV, imagehash. QR segno/qrcode. AI optional: rule-based first, Ollama/HF free provider-agnostic, facts-lock. Auth argon2id, JWT+httpOnly refresh, CSRF, rate limit. Tests pytest, Playwright e2e, Vitest, Lighthouse. Open fonts bundled locally, no CDN.

## Data model
Every field: `{value, unit?, source: url|pasted_html|pasted_text|upload|manual|ai_derived, source_ref, confidence, verified_by_user, original_text}`. Entities: Organization, User (owner/admin/staff), CompanyProfile (multiple/org), BrandPreset, Property, PropertyImage, ExtractionJob, Brochure (draft/final), BrochureRevision, TemplateSettings, AuditLog, Backup. Property: title, category, purpose, price (amount/currency/formatted/period), location (country/city/area/address/lat-long), area (value+unit, original + conversions marla/kanal/sq ft/sq yd/sq m/acre), beds, baths, floors, kitchens, parking, construction, features[], amenities[], nearby[], description_original/clean, extra_specs{}, previous_branding{}, source_url, extracted_at, warnings[]. Pakistani formatting default (PKR, lakh/crore, marla/kanal), configurable international.

## Extraction
Adapter plugins `BaseAdapter: can_handle/fetch/parse`. Pipeline: URL validate/normalize + SSRF block (localhost/private/file/metadata + redirects) → robots.txt + per-domain rate limit/cache + honest UA → HTTP fetch → JSON-LD/OG/microdata/embedded JSON → Playwright public JS pages (no stealth/CAPTCHA solving) → site adapter else generic heuristics → rule parser → partial results + provenance + warnings. Adapters Zameen/Graana/OLX from actual current public structure, defensive/versioned/fixture-tested, "adapter may be outdated" message. Blocked → STOP, plain message, offer paste/upload. User capture v1: paste source/text, upload .html/.mhtml, bookmarklet, manual form, own photos — all feed same review screen. Mandatory review: field+source+confidence+needs-verification, inline edit/accept/reject, source URL prominent. Authorization attestation checkbox stored in audit log + copyright explanation.

## Branding
Profiles: name, logo (validated, transparency check), tagline, phones, WhatsApp, email, address, website, social, brand colors + contrast checker, fonts, footer, language, default template. Detect previous branding (names, PK phones normalized incl. Urdu digits, emails, URLs, handles, agents, logos). NEVER silent: "Proposed Changes" diff, checkbox per change. Only contact/branding changed; NEVER price/area/rooms/location/legal/permit/agent identity without explicit authorized correction. Mandate warning. Optional "Source: <URL>" credit. "Branding Applied" summary.

## Processing / AI
Layer 1 offline deterministic parser EN/Urdu: beds/baths/kitchens/floors/parking/area+units/price ("1.5 crore", "85 lakh", "PKR 45,000/month"), Urdu keywords/numerals, feature taxonomy EN+Urdu, duplicate detection, conflict detection (blocking warnings), missing-field completeness, cleanup never changing numbers/meaning, template description from verified fields only. Layer 2 optional LLM (Ollama/HF/user provider), structured JSON referencing source spans, facts-lock validator rejecting numbers/amenities/locations/claims not in source → Layer 1 fallback + notice; "AI-polished" label, editable; honest model/RAM docs, no GPU required.

## Brochures
Six distinct templates: Luxury Black & Gold, Modern Minimal White, Corporate Blue, Premium Beige & Black, Luxury Editorial, Contemporary Real Estate. A4 print (bleed/safe option) + digital/social layout, brand theming contrast-safe, RTL/Urdu variant, real-render thumbnails. Adaptive 1 vs 2–6 pages by content/photos. Blocks: cover, hero, key stats, overview, specs, features/amenities, description, gallery grid variants, map only with reliable coordinates (free tiles + attribution, else styled address block), QR, contact/footer. Hide empty sections, rebalance, no dead space/orphans, long/short text rules, never distort photos (object-fit/cover focal crop, originals untouched). PDF embedded fonts, ~200–300 DPI where source allows, size optimizer; PNG/JPG export; live preview = output, re-render, page nav; in-preview editing (titles, description, blocks, order, footer, colors, font); draft autosave; revision history with restore.

## Images
Authorized downloads only; originals + optimized copies. Gallery: thumbnails, main select, drag reorder, include/exclude, captions, crop presets, rotate, upload own, drag-drop + mobile camera picker. Quality warnings: low-res, blur, tiny, duplicates, watermark FYI (never remove). Type/size validation, decompression-bomb protection, EXIF GPS strip on exports, caps with clear messages.

## UI/UX
Design system tokens (color/type/spacing/radii/shadows/motion), light+dark, component states. Apple-like restraint, premium SaaS, whitespace, refined type, soft shadows, subtle gradients, fast motion, prefers-reduced-motion. Splash (logo, ~1.5 s, skippable, cold start only), first-run 3-step onboarding, dashboard transition, original SVG wordmark/logo. Desktop sidebar collapsible; mobile bottom tab bar; no overflow ≥320 px. Screens: Dashboard, Create stepper (Source→Review→Images→Branding→Template→Preview/Edit→Download), Company Profile, Templates, My Brochures (search/filter/preview/download/rename/duplicate/delete confirm-undo), Settings (account/appearance/language/export-backup-restore/AI/storage). Empty states, tooltips, skeletons, toasts, errors with how-to-fix, keyboard, focus rings, WCAG AA, SR labels, ≥44 px targets. EN+Urdu full RTL, Urdu fonts, locale numbers/dates; verify Urdu UI+PDF. Mobile share target, image page-preview fallback, Web Share/WhatsApp.

## Accounts/security/privacy
Register/login/logout/reset (configurable SMTP; local admin-reset CLI), optional email verification. Multi-tenant isolation, every query org-scoped, automated Org A/B tests (data/files/brochures/profiles). Roles owner/admin/staff. Secrets env only, .env.example, zero frontend keys. OWASP: SQLi (ORM), XSS (sanitize scraped HTML), CSRF, SSRF, path traversal, uploads, brute-force lockout, headers + strict CSP. Private storage, access-controlled downloads. Export ZIP (JSON+files), restore, scheduled local backups, delete account/data, retention config. Audit log: logins, extraction jobs, attestation, deletions.

## Errors/reliability
Plain messages + recommended fix: invalid URL, unsupported site, blocked/CAPTCHA (stop, offer paste/upload), timeouts (progress/retry backoff/cancel), partial extraction, missing photos, conflicts, giant images, PDF failure (retry/cause/fallback), interrupted ops (resumable jobs, drafts never lost), restart mid-job. Correlation IDs, no sensitive logs. Uncertain data flagged, never silent.

## Scope
Release 1: PWA+offline, splash/onboarding, auth+multi-org, company profile (one + colors + logo), extraction generic+Zameen/Graana/OLX+paste/upload/manual, review+provenance+conflicts, branding diff, rule processing, image manager, 6 templates A4+digital, PDF+image export, drafts, My Brochures, settings, backup/export/restore, EN+Urdu RTL, price/area formatting, QR, share/WhatsApp, docs.
Release 1.1 (after R1 passes + owner approves): multiple profiles/presets polish, revision UI polish, bulk URLs, duplicate UI, custom fonts, AI Layer 2 providers, browser extension, wrappers. Later: collaboration, template editor, analytics, CRM, landing pages.

## Phases & exit criteria
1 Research/architecture (stack justification, data model, API, site feasibility robots/terms/structure, risks, roadmap). 2 UI/UX (design system, splash, onboarding, screens+routing+local state; no overflow 320–1920; Lighthouse a11y ≥90; dark/light EN/UR). 3 Core (backend, DB+migrations, auth, tenancy, profile CRUD, settings, storage, queue; isolation tests; backup/restore proven). 4 Extraction (adapters, capture, bookmarklet, safeguards, review; fixture tests; live ≥5 listings/site where permitted; blocked behavior). 5 Processing/AI (parser, conflict/duplicate, description, branding diff, LLM validator; ≥50 EN/Urdu parser tests; zero invented facts). 6 Brochures (6 templates print+digital, adaptive, images, preview/edit, PDF/PNG, revisions; visual QA 1/3/8/20 photos, sparse/long, EN/Urdu). 7 Cross-platform (PWA hardening, install, share target, wrapper report; platform matrix Tested/UNTESTED). 8 Testing (functional/responsive/security OWASP/perf/PDF/real URLs; critical+high fixed). 9 Release (builds, Docker+non-Docker, install guide, user guide EN+Urdu screenshots, troubleshooting, backup guide, hosting costs, changelog, licence notices).

## Testing
Real permitted listings + fixtures; house/apartment/plot/commercial, sale/rent, missing data, 0/1/many photos, long descriptions, conflicts, Urdu, blocked, throttled, large images, interrupted jobs, two orgs. Field-by-field source-vs-brochure comparison. Compatibility matrix (platform/browser/install/offline/PDF/status).

## Deliverables
Clean repo (frontend/, backend/, templates/, docs/, scripts/, tests/, docker/); working app; responsive UI; installable PWA; six templates; company profile; PDF; setup/deployment; user docs; troubleshooting; test report; compatibility matrix; wrapper feasibility; limitations; next improvements.

## Report format (§17)
Built / tested-how-results / NOT working-UNTESTED / limitations / decisions-why / next steps / anything needed. Factual, no inflation. Impossible/risky → state plainly, closest alternative, continue.
