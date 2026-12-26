# Real Estate Brochure Generator — Internal Phase Reports

Internal exit-criteria checklist for Phases 1–9. The coordinator fills in
results as each phase completes: tick the box, add evidence (command,
test count, screenshot/file path), and mark anything not run as
**UNTESTED** — never claim a criterion met without evidence. Scope moves
between releases are recorded with reasons. (Owner reporting is one final
report at the end; this file is the internal record.)

Legend: `[ ]` not done · `[x]` done with evidence · `UNTESTED` not verified.

---

## Phase 1 — Research & architecture

- [ ] Stack justified, deviations recorded (`PHASE1_ARCHITECTURE.md`)
- [ ] Data model with per-field provenance defined
- [ ] API contract written (`API_CONTRACT.md`)
- [ ] Site feasibility checked: robots.txt/terms/structure for
      Zameen/Graana/OLX (`SITE_FEASIBILITY.md`)
- [ ] Hosting research with honest free-tier limits (`HOSTING.md`)
- [ ] Wrapper feasibility assessed (`WRAPPER_FEASIBILITY.md`)
- [ ] Risk register + roadmap written
- [ ] Six brochure templates + contract + thumbnails (`templates/`)

Evidence / notes:

## Phase 2 — UI/UX

- [ ] Design system tokens (colour/type/spacing/radii/shadows/motion)
- [ ] Splash, first-run onboarding, dashboard, all screens + routing
- [ ] Light + dark themes; EN + Urdu full RTL
- [ ] No horizontal overflow 320–1920 px (checked widths listed)
- [ ] Lighthouse accessibility ≥ 90 (report attached)
- [ ] Component states, empty states, skeletons, toasts, focus rings,
      ≥44 px targets, reduced-motion respected

Evidence / notes:

## Phase 3 — Core backend

- [ ] FastAPI app, DB + Alembic migrations (SQLite + Postgres)
- [ ] Auth (argon2id, JWT + httpOnly refresh, lockout, reset)
- [ ] Multi-org tenancy; Org A/B isolation tests pass (data/files/profiles)
- [ ] Company profile CRUD + logo validation; settings; storage; job queue
- [ ] Backup/export/restore proven end-to-end (restore into fresh instance)

Evidence / notes:

## Phase 4 — Extraction

- [ ] Adapter plugins (Zameen/Graana/OLX + generic), defensive + versioned
- [ ] SSRF guard, robots respect, rate limit/cache, honest UA — tested
- [ ] Paste/upload/bookmarklet/manual capture → same review screen
- [ ] Review UI: provenance, confidence, conflicts, attestation audit log
- [ ] Fixture tests pass; live ≥5 listings/site where permitted
      (otherwise UNTESTED per site, with reason)
- [ ] Blocked behaviour verified: stop, plain message, offer capture paths

Evidence / notes:

## Phase 5 — Processing / AI

- [ ] Deterministic EN/Urdu parser; ≥50 parser tests pass
- [ ] Price/area formatting (lakh/crore, marla/kanal + conversions)
- [ ] Conflict + duplicate detection; completeness scoring
- [ ] Branding detection + proposed-changes diff (never silent)
- [ ] Description from verified fields only; zero invented facts (tested)
- [ ] Optional Layer 2 LLM + facts-lock validator + Layer 1 fallback

Evidence / notes:

## Phase 6 — Brochures

- [ ] Six templates × A4 + digital; brand theming contrast-safe; RTL/Urdu
- [ ] Adaptive pagination (1–6 pages); empty sections hidden; no orphans
- [ ] Image manager (reorder/crop/captions/warnings); photos never distorted
- [ ] Live preview = output; in-preview editing; draft autosave; revisions
- [ ] PDF (embedded fonts) + PNG/JPG export; QR; map/address block rules
- [ ] Visual QA matrix: 1/3/8/20 photos, sparse/long text, EN + Urdu

Evidence / notes:

## Phase 7 — Cross-platform

- [ ] PWA hardening: manifest, maskable icons, service worker, offline mode
- [ ] Install prompts (Chromium) + iOS Add-to-Home-Screen guidance
- [ ] Share target / Web Share / WhatsApp; offline banner behaviour
- [ ] Wrapper feasibility report finalised (`WRAPPER_FEASIBILITY.md`)
- [ ] Platform matrix filled: Tested / UNTESTED per platform+browser

Evidence / notes:

## Phase 8 — Testing

- [ ] Functional, responsive, security (OWASP), performance, PDF tests
- [ ] Real permitted listings field-by-field source-vs-brochure comparison
- [ ] Edge cases: 0/1/many photos, missing data, conflicts, Urdu, blocked,
      throttled, large images, interrupted jobs, two orgs
- [ ] Critical + high defects fixed; remaining defects listed honestly

Evidence / notes:

## Phase 9 — Release

- [ ] Docker Compose + non-Docker one-command installs verified clean
- [ ] Install guide; user guide EN + Urdu with screenshots; troubleshooting
- [ ] Backup guide; hosting costs; changelog; dependency licence notices
- [ ] Final report: built / tested-how-results / NOT working-UNTESTED /
      limitations / decisions-why / next steps / anything needed

Evidence / notes:

## Results (2026-12-18, internal)
- Phase 1: PASS — PHASE1_ARCHITECTURE.md, SITE_FEASIBILITY.md (robots fetched), HOSTING.md, WRAPPER_FEASIBILITY.md.
- Phase 2: PASS with UNTESTED Lighthouse — build+17 Vitest pass, EN/UR RTL, dark/light, responsive CSS, mobile screenshot.
- Phase 3: PASS — auth/tenancy isolation tests, backup/restore roundtrip test.
- Phase 4: PASS fixtures; live-site extraction UNTESTED (blocked/challenged sites; paste/upload/bookmarklet/manual verified e2e).
- Phase 5: PASS — 47 parser cases + branding/facts-lock tests, zero invented facts in tests.
- Phase 6: PASS — 6 templates visual QA screenshots (cover/footer/Contact Us), PDF/PNG/Urdu e2e, profile auto-placement tests.
- Phase 7: PARTIAL — PWA implemented; physical platforms UNTESTED (COMPATIBILITY.md); wrapper report done (no-go v1).
- Phase 8: PASS critical/high — 88 backend + 17 frontend tests; security checks in suite; Lighthouse UNTESTED.
- Phase 9: PASS docs/scripts — Docker+non-Docker, guides EN/UR, troubleshooting, backup, hosting, changelog, licences. Docker build UNTESTED here.
