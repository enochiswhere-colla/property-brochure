# Phase 1 Audit — Tests + Baseline (2026-12-18)

Scope: test inventory, baseline run, fixture inventory, and docs-vs-evidence
check for the brochure generator. **No application code was changed.** Audit
probes (small read-only Python snippets against `app.extraction` /
`app.parser`) are labelled as such; everything else is from reading the
tests/code/docs or from the baseline runs below.

## 1. Baseline (exact, run this audit)

Environment already present, nothing installed: `backend/.venv`
(Python 3.12.3, pytest 9.2.0, per `backend/requirements.txt`),
`frontend/node_modules` (Node v24.22.1, npm 10.9.4, Vitest 3.2.4).
How to run is documented only in `backend/README.md:48` and
`frontend/README.md:11`; the root README does not mention tests.
There is no `pytest.ini`/`pyproject.toml`, no CI (`.github/` absent),
and no coverage tool installed (`coverage` module missing; no Vitest
coverage dependency) — so **no coverage percentage exists or was measured**.

| Suite | Command (from repo root unless noted) | Result |
|---|---|---|
| Backend | `backend/.venv/bin/python -m pytest tests/backend -q` | **107 passed, 0 failed**, 52 warnings, 27.34 s |
| Frontend | `cd frontend && npm test` (= `vitest run`, jsdom) | **45 passed (45), 2 files**, 9.19 s |
| **Total** | | **152 passed, 0 failed** |

Backend per file (`--collect-only`): `test_api.py` 28 cases / 17 functions,
`test_parser.py` 54 / 10, `test_profile_placement.py` 6 / 6,
`test_update_backend.py` 19 / 19. Frontend: `app.test.tsx` 17,
`setup.test.tsx` 28.

Warnings (not failures, but real): backend — Starlette `httpx` TestClient
deprecation, FastAPI `on_event` deprecation (`backend/app/main.py:1384`),
PyJWT `InsecureKeyLengthWarning` (test secret is 11 bytes, set in
`tests/backend/conftest.py`), Pillow `Image.getdata` deprecation
(`backend/app/images.py:27`). Frontend — repeated React "update not wrapped
in act(...)" stderr warnings in `setup.test.tsx` (wizard, link box, demo
button); tests still pass.

Test isolation is good: `conftest.py` uses a temp `BROCHURE_DATA_DIR`,
sets `BROCHURE_DOWNLOAD_IMAGES=0` (so listing-photo download is never
exercised), and registers fresh orgs per test. Session-scoped `client`.

## 2. Test inventory — what is actually covered

### Backend (`tests/backend/`, 52 functions → 107 cases)

- **`test_api.py` (28)** — auth flow/lockout (423)/password-reset local log,
  security headers + health, Org A/B tenant isolation (property, profile,
  brochure, image file/patch, signed URL, bad token), SSRF (9 parametrized
  URLs + 1 via API), extraction fixtures (4 parametrized, see §4), blocked
  fixture (1), paste-text + upload-HTML API (1 test), branding diff
  (price/area/beds untouched, attestation gate), facts-lock validator,
  AI-unconfigured 501, image validation/low-res/duplicate/rotate/reorder,
  brochure preview + real PDF job (`%PDF`, >5 KB) + revisions/duplicate/
  soft-delete/restore/finalize + Urdu RTL HTML, templates list (≥6, thumb
  served), backup/export/restore roundtrip into another org, dashboard/
  audit/settings, bookmarklet code starts with `javascript:`.
- **`test_parser.py` (54)** — 47 parametrized EN/Urdu cases (price 16,
  area 15, rooms 16) + features EN/Urdu, full Urdu parse, conflict
  detection (blocking + within-1% tolerance), duplicates/cleanup,
  description-from-verified-fields-only, formatting/conversions,
  branding detection with Urdu digits.
- **`test_profile_placement.py` (6)** — company profile on cover/footer/
  Contact Us for the original 6 templates × A4/digital, multi-page footer,
  visibility toggles, missing logo + long name, Urdu labels/RTL, QR targets
  (whatsapp/phone/website/source produce a QR image).
- **`test_update_backend.py` (19)** — no demo company in production code
  (string scan for "Sunrise"), fresh registration has no demo data, demo
  load explicit + idempotent, exactly 10 templates with "Best for" text and
  real >5 KB thumbs served byte-identical, 10 distinct template CSS layouts
  (hash after stripping colours/fonts), new-4-template profile placement
  EN/Urdu × A4/digital, contrast correction ≥4.5 for all templates,
  stat-box sizes, generated title + full location (+ fallbacks/override),
  area-conversion table, specs photo accent + 15-photo gallery balance
  (7 pages, 13 gallery figures), 1-photo/sparse merging, contact/footer
  dedupe, name-only profile rebalancing all 10 templates, branding
  replacement everywhere + final-PDF text scan via `pdftotext`
  (present at `/usr/bin/pdftotext`, so that branch really ran),
  paste parser EN/Urdu field assertions + paste endpoint end-to-end,
  malformed proxy env survival.

### Frontend (`frontend/src/`, 45 tests)

- **`app.test.tsx` (17)** — contrast/formatting/`asArray` utils, bundled
  `TEMPLATES` has length **6** (see gap G7), Mark/Empty/TemplateThumb
  render, i18n Urdu key parity, contact-visibility defaults/normalization,
  QR-target validation, contact controls, profile-completeness hint.
- **`setup.test.tsx` (28)** — paste-link validation (full/www/bare/chat-text
  extraction, empty/nonsense/`ftp:`/`javascript:` rejection), PropertyLinkBox
  (error, start+clear, clipboard allowed/denied, alternatives wiring, Urdu
  errors + RTL), paste-text summary (found-details only), profile
  completeness/setup detection, template normalization (6 fallback, 10 from
  API, duplicates), template picker + live preview, setup wizard (name-only
  required, 3 steps, skip/prefill), no hardcoded demo data (source scan of
  5 files), i18n parity incl. new keys.

There are **no end-to-end/browser tests** in the repo (Playwright is a
backend dependency for extraction/PDF rendering, not a test runner here),
and no tests under `frontend/` besides the two files above.

## 3. Coverage vs required extraction areas

Legend: ✅ covered by automated test · ◐ partial/indirect · ❌ missing.

| Required area | Status | Evidence |
|---|---|---|
| Every adapter (generic, Zameen, Graana, OLX) | ◐ | One parametrized fixture test each (`test_api.py:114-124`) asserting 2–3 fields + non-empty images/title. But `GraanaAdapter`/`OLXAdapter` are empty subclasses of `ZameenAdapter` (`extraction.py:337-340`) — only name/hosts differ, so no site-specific behaviour exists to distinguish, and none is tested (e.g. OLX/Graana labelled rows, agency capture). `adapter_for` host matching itself is untested (see G4). |
| Valid URLs | ◐ | Frontend link validation is well tested; backend `validate_url` has **no positive test** (a valid public URL passing, incl. DNS) and `extract_from_url`/`fetch_url` have **zero tests** (grep: 0 references in tests). URL extraction is only evidenced by the manual live run in `LIVE_EXTRACTION_TESTS.md`. |
| Invalid URLs | ◐ | SSRF: 9 cases (localhost, 127.0.0.1, 10/8, 192.168/16, metadata IP, `file:`, `ftp:`, `[::1]`, `gopher:`) + API 400 with `fix`. Missing: empty/no-host, `.local`/`.internal`, DNS-resolution failure, DNS rebinding to private IP, userinfo/port tricks, redirect-to-private (redirect revalidation in `fetch_url` untested), too-many-redirects. |
| HTTP 401/403/429 | ❌ | No test references 403 or 429 at all (grep: 0); the three "401" hits are auth tests, not extraction. `detect_blocked` status branch (`extraction.py:74-77`) and the `BlockedError` → job `blocked` path (`main.py:1356-1357`) are untested. Audit probe confirmed the function returns the right message for 401/403/429 — behaviour exists, regression protection does not. |
| CAPTCHA / verification detection | ◐ | Exactly one fixture (`blocked.html`: "verify you are human" + "CAPTCHA") via `extract_from_html`. The other 8 markers (`cf-challenge`, `checking your browser`, `access denied`, `unusual traffic`, …), marker-in-legit-listing false positives, login-wall pages, and the Playwright-render blocked path are untested. |
| JSON-LD | ◐ | `generic.html` contains JSON-LD, but every asserted value (price 15,000,000, 3 bed) is **also** in the visible text/OG tags, so the JSON-LD path is never isolated — it could break silently. Geo lat/long in the fixture is never asserted. Microdata: no fixture, no test. Malformed JSON-LD: untested. |
| HTML (generic parsing) | ◐ | OG tags, h1, labelled spec rows, paragraphs are exercised only through the 4 small fixtures with 2–3 field assertions each. No assertions on description quality, features, amenities, provenance/confidence, completeness, or warnings from `generic_parse`. |
| Saved HTML upload | ◐ | One happy-path upload (`zameen.html` via `/api/extract/upload-html`). Missing: `.mhtml`/`.mht` (`extract_from_mhtml` — 0 test references), wrong extension 400, oversize 413, blocked saved page 422, no-`source_url` upload. Audit probe: bad mhtml raises the intended `ValueError`. |
| Paste (text + HTML) | ✅/◐ | Text paste is the best-covered extraction path: EN (≥13 fields asserted individually) + Urdu (combined crore+lakh price) + endpoint test + frontend summary. Paste-**HTML** kind (`kind:"html"`, also the bookmarklet payload) has no direct API test; oversize paste 413 untested; empty/garbage paste untested at API level. |
| Bookmarklet / capture | ❌ | Only assertion in the suite: returned code `startswith("javascript:")` (`test_api.py:288`). The capture round-trip (outerHTML → `/api/extract/paste` kind=html with `source_url`, auth token, error alert) is untested end-to-end; nothing checks the generated JS is valid or that a captured page extracts. |
| Missing fields | ◐ | Sparse/name-only brochure rendering is tested; extraction-side missing-field behaviour is not: no test for a page with no price/beds/photos asserting fields stay absent + warnings issued. Audit probe: empty HTML yields only `country="Pakistan"` (a default, see G5), completeness 0.0, both expected warnings — untested behaviour. |
| Conflicts | ◐ | `detect_conflicts` unit-tested (blocking, 1% tolerance). End-to-end conflict surfacing from `generic_parse` (candidates → `conflicts` + warning) untested. Audit probe: JSON-LD price 10,000,000 vs text 2 Crore correctly produced a blocking conflict and kept the structured value. |
| Images | ◐ | Upload validation, low-res + duplicate warnings, rotate, reorder: tested. Extraction-side `_images` (srcset largest, `data-src`/lazy, logo/icon/placeholder filtering, dedupe, 30 cap, og:image prepend, relative-URL resolution): **no dedicated test** — fixtures only assert `result["images"]` non-empty. Listing-photo download in `save_extracted` is disabled in tests (`BROCHURE_DOWNLOAD_IMAGES=0`) and its redirect/SSRF/size handling is untested. Audit probe: logo filtered, duplicate deduped, srcset largest chosen — works, unprotected. |
| PDF | ✅/◐ | Real PDF render job + `%PDF` + size, preview pages, Urdu RTL, branding PDF-text scan, gallery/page-balance HTML assertions. Missing: PNG/JPG export formats, digital-layout PDF, all-10-templates × EN/Urdu actual PDF (HTML-level only for most), PDF page-count/text assertions beyond the branding scan. |
| Branding | ✅ | Diff safety (facts untouched), attestation gate, replacement in title/address/description/features/amenities, old tokens absent from property + HTML + rendered PDF text, Urdu-digit phone detection. Missing: partial selection of changes (apply subset), source-credit toggle on, branding in image captions. |
| Regression | ◐ | The suite itself is the regression net and is green; but no CI runs it, no coverage gate, and several behaviours above have no test to regress against. Visual regression = 124 committed screenshots in `docs/screenshots/` (manual eye-check per TEST_REPORT; `scripts/make_visual_qa.py` exists) — no automated pixel/HTML snapshot comparison. |

Also untested extraction machinery with zero test references (grep):
`robots_allowed` (robots.txt honouring — a headline compliance claim),
`_rate_limit`, response cache, honest user-agent header, Playwright
JS-render fallback (`render_with_playwright`, completeness < 0.3 trigger),
`structured_data` directly, `extract_from_url` progress/job integration
(extract job → property saved; blocked job status).

## 4. Fixtures available per adapter

All in `tests/backend/fixtures/` — hand-written synthetic mini-pages,
**not** saved real listing pages:

| File | Size | Used by | Content |
|---|---|---|---|
| `generic.html` | 1,082 B | fixture test | OG tags + JSON-LD Product (price, geo) + h1/paragraphs + 2 imgs + old-agency contact line |
| `zameen.html` | 982 B | fixture test + upload test | OG + `__NEXT_DATA__` embedded JSON + labelled `<li>` specs (incl. Agency) + 2 imgs |
| `graana.html` | 632 B | fixture test | OG + labelled `<div>` specs, rent/month price, 1 img |
| `olx.html` | 580 B | fixture test | OG + labelled specs, lakh price, plot, 1 img |
| `blocked.html` | 150 B | blocked test | "Attention Required / verify you are human / CAPTCHA" |
| `sample.html` | 8,773 B | **nothing** | Fictional visual-QA brochure sample; no test/script/doc references it (grep) — dead fixture or undocumented manual aid |

Per adapter that is exactly **one** happy-path fixture each; none for:
blocked-per-site (401/403/429 bodies), login wall, JS-only shell,
missing-fields page, conflicting-values page, malformed HTML/JSON-LD,
Urdu listing page, rent vs sale variants per site, `.mhtml` sample,
bookmarklet-captured page. Paste fixtures are inline strings in
`test_update_backend.py` (`PASTE_EN`, `PASTE_UR`) — good, but only one
shape each. Frontend tests use inline data only (no fixture files).

Note the Zameen fixture's `__NEXT_DATA__` is likewise non-isolating:
price/beds/baths asserted are duplicated in the visible spec list, so
embedded-JSON extraction could break unnoticed. Same for generic JSON-LD.

## 5. Docs: claimed vs evidenced

### `docs/TEST_REPORT.md` (Release 1, 2026-12-18) — stale
- Claims 88 backend + 17 frontend. Actual now: **107 + 45**. The delta is
  exactly the update phase (+19 `test_update_backend.py`, +28
  `setup.test.tsx`), which this report predates and never mentions
  (10 templates, wizard, paste-link box, demo opt-in). Anyone trusting it
  understates the suite and misses the newest coverage.
- Claims "templates list = exactly 6" and 6-template visual QA — superseded
  by 10 templates (tested). Screenshots for the update do exist
  (124 files total in `docs/screenshots/`, incl. `update-*` EN/Urdu and
  1/5/15-photo cases), but the report doesn't reference them.
- Claims parking ("parking for 2 cars") was **not** extracted — known gap.
  That is now fixed and tested (`test_paste_parser_english_field_count`
  asserts `parking == 2`; audit probe: `parse_rooms` also returns it).
  The report (and `LIMITATIONS.md`, same example) still presents it as a
  current gap. Conversely `test_parser.py:35` still carries the stale
  comment "pattern is '2 parking'" with a deliberately weak assertion
  (`isinstance(r, dict)`) for that case — the one place that should lock
  the fix doesn't.
- E2E proof numbers (278 KB PDF, completeness 0.89, etc.) are narrative
  only: no e2e script in the repo reproduces them. `docs/sample-brochure.pdf`
  exists (286 KB). UNTESTED list (live sites, devices, Postgres, Docker,
  AI, SMTP, Lighthouse) is honest and still accurate, except live
  extraction has since been partly tested (next doc).

### `docs/LIVE_EXTRACTION_TESTS.md` (2026-12-18) — detailed, honest, not reproducible from repo
- Results: Zameen blocked 401 (1 listing fetched, 4 identified-not-fetched),
  Graana blocked 403 (5/5), OLX blocked-by-policy (0 fetched, terms quoted),
  Ilaan works (5 listings, 11–15 fields), PropertyOnline blocked-by-policy
  (0 fetched). Against the requirement "≥5 real listings each from
  Zameen/Graana/OLX + 5 other": only Graana (blocked) and Ilaan (works)
  reach 5 attempted; the doc says so plainly and gives the policy reasons —
  claimed = evidenced **as a report**, but there is no committed script,
  raw log, or saved response in the repo to re-verify it, and the harness
  stubbed the SSRF DNS guard (disclosed in the doc; guard itself is
  unit-tested only for literal IPs, not DNS answers).
- Paste field counts claimed: EN 14 fields, Urdu 12. Tests lock only
  ≥13 / ≥9 with named-field assertions — exact counts could drift down
  without a test failing. (Field lists in the doc match the test's
  asserted fields plus `price_currency`/`area_name` etc.)
- "Adapters remain covered by fixture tests only" for Zameen/Graana —
  accurate, and the fixture coverage is thinner than that phrase suggests
  (one 0.6–1 KB synthetic page each, §4).

### `docs/LIMITATIONS.md` — mostly accurate, partly stale
- Accurate: site blocking/terms, Chromium RAM, iOS PWA limits, no live map
  tiles, Postgres/Docker/SMTP/AI untested.
- Stale: "parking for 2 cars" parser-gap example (fixed, above);
  "some long Urdu helper sentences remain English" sits next to i18n
  parity tests that only prove keys exist/non-empty, not translation
  quality — neither confirms nor refutes it. Single-chunk size figure
  (743 kB) not re-measured in this audit.

### `docs/SITE_FEASIBILITY.md` — strategy claims ahead of test evidence
- Describes the pipeline (SSRF + redirect revalidation, robots obey +
  crawl-delay, per-domain rate limit, cache, honest UA, structured-data
  first, Playwright fallback, blocked = hard stop, "adapter may be
  outdated" warning). Code for all of these exists in `extraction.py`,
  but as §3 shows, robots/rate-limit/cache/UA/redirects/Playwright/
  401-403-429 handling have **zero automated tests** — the compliance-
  critical behaviours are precisely the untested ones. Crawl-delay is
  claimed in the strategy; `robots_allowed` does not implement it
  (only `can_fetch`). `docs/PHASE_REPORTS.md:53` even lists "SSRF guard,
  robots respect, rate limit/cache, honest UA — tested" as a checklist
  item (box unchecked) while later lines claim phase PASS — robots/
  rate-limit/cache/UA are not in fact tested.
- Adapter strategy says "fixture-tested against saved sample pages" —
  fixtures are synthetic mini-pages, not saved pages (§4).

## 6. Actual problems / gaps (with evidence)

- **G1 — Blocked-status handling untested.** 401/403/429, robots-disallow,
  redirect chains, and the extract-job `blocked` outcome have no tests,
  though they are the product's core compliance promise. (Grep evidence §3;
  behaviour probe-verified working today.)
- **G2 — `extract_from_url`/`fetch_url` entirely untested.** The whole
  URL path (the headline "paste a link" feature) relies on one manual
  live report; no mocked-HTTP test exists. A refactor could break fetching,
  caching, rate limiting, or the Playwright fallback silently.
- **G3 — Structured-data paths not isolated.** JSON-LD, `__NEXT_DATA__`,
  OG, and microdata values are duplicated in visible text in fixtures, so
  assertions pass even if those parsers break. Microdata has no fixture.
- **G4 — Adapter host matching is substring-based** (`extraction.py:197`:
  `h in hostname`). Audit probe: `adapter_for("https://notzameen.com/x")`
  and `https://www.zameen.com.evil.example/x` both return the **zameen**
  adapter (same for olx). Impact is limited (wrong adapter label/spec
  heuristics + "adapter may be outdated" warning on a non-Zameen site),
  but it is a real correctness bug with no test pinning host matching.
- **G5 — Defaults presented as extracted fields.** `generic_parse` always
  injects `country="Pakistan"` (confidence 0.5) and `price_currency="PKR"`
  (0.6) when absent (`extraction.py:260-263`), even for an empty page
  (probe §3). Against the "never invent property facts" rule these are
  guesses entering the review screen as fields; no test documents or
  bounds this behaviour.
- **G6 — Graana/OLX adapters are nominal.** Empty subclasses inheriting
  Zameen heuristics; docs speak of per-site adapters. Either implement
  site specifics or document them as generic-with-label — currently
  neither code nor tests differentiate them.
- **G7 — Frontend/backend template-count drift is baked into tests.**
  `app.test.tsx` asserts bundled `TEMPLATES` length 6 while backend serves
  10 and `setup.test.tsx` tests the 6-fallback/10-API normalization. That
  is intentional fallback behaviour, but the 6 is a stale bundle: if the
  API is down, users silently get 6 styles. No test flags the drift.
- **G8 — Weak/stale assertions.** `test_parser.py:35` parking case asserts
  only `isinstance(r, dict)`; `test_templates_list` asserts `>= 6` while
  the update test asserts `== 10`; fixture tests assert title/images
  merely non-empty; bookmarklet test asserts only the `javascript:` prefix.
- **G9 — Docs stale vs suite** (§5): TEST_REPORT counts/templates/parking,
  LIMITATIONS parking example, PHASE_REPORTS "robots…tested" line.
  Risk: future work trusts wrong baselines.
- **G10 — No CI, no coverage, act() warnings, deprecation warnings.**
  Nothing runs the 152 tests automatically; frontend stderr warnings and
  52 backend warnings will mask new real warnings.
- **G11 — Dead fixture** `tests/backend/fixtures/sample.html` referenced
  nowhere; and no `.mhtml`, blocked-status, missing-field, conflict, or
  Urdu-HTML fixtures exist (§4).

No invented problems: items above are each tied to a file/line, a grep
result, or a labelled audit probe. The suite itself is green and the
paste/branding/PDF/profile areas are genuinely well tested.

## 7. Repair / test plan (ordered)

1. **Mocked-HTTP extraction tests** (highest value, no live sites):
   stub `http_client`/transport to test `fetch_url` + `extract_from_url`
   for 200, 401, 403, 429, 404, 500, redirect chain incl.
   redirect-to-private-IP (must SSRF-block), too-many-redirects,
   robots-disallow → `BlockedError` with fix text, cache hit (no second
   fetch), rate-limit spacing, honest UA header sent. Assert job-level
   outcome (`blocked` status + fix) via API with the fetch layer stubbed.
2. **Blocked-marker matrix**: parametrize all `BLOCKED_MARKERS` +
   login-wall fixture + a legit listing containing e.g. "access denied"
   in description (false-positive guard decision, then test it).
3. **Isolating structured-data fixtures**: JSON-LD-only page (no visible
   price), `__NEXT_DATA__`-only, OG-only, microdata-only, malformed
   JSON-LD, geo assertion; per-adapter fixtures with values present
   *only* in site-specific markup (aria-labels, agency row) so Graana/OLX
   either gain real specifics or are documented as label-only (G6).
4. **Host-matching fix + tests** (G4): exact-or-subdomain match
   (`host == h or host.endswith("." + h)`), tests for `notzameen.com`,
   `zameen.com.evil.example`, `m.zameen.com`, `olx.com.pk` vs `olx.com`.
5. **Missing/conflict/defaults tests** (G5): empty page, no-price page,
   no-photos page → fields absent, warnings present, completeness low;
   decide whether `country`/`price_currency` defaults stay, and pin the
   decision in a test either way; end-to-end conflict fixture
   (structured vs visible price) asserting `conflicts` + warning.
6. **Saved-page & capture round-trips**: `.mhtml` fixture (valid + no-HTML
   part), wrong-extension/oversize/blocked-upload API errors, paste
   `kind:"html"` API test, bookmarklet payload simulated end-to-end
   (captured outerHTML + source_url → property created, adapter chosen
   by source host).
7. **Image-extraction unit tests**: srcset/lazy/data-src, logo/icon/
   placeholder filtering, dedupe, cap, og:image ordering, relative URLs;
   photo-download path with stubbed HTTP (success, 403, oversize,
   redirect-to-private) instead of only `BROCHURE_DOWNLOAD_IMAGES=0`.
8. **Strengthen weak assertions** (G8): parking case asserts value 2;
   templates `== 10` everywhere (or delete the older test); fixture tests
   assert title text, image URLs, description/features, completeness
   range; exact paste field counts (14 EN / 12 Urdu) to match the doc.
9. **PDF/export gaps**: PNG/JPG render, digital-layout PDF, one real PDF
   per template family EN+Urdu with `pdftotext` spot checks (title, price,
   company) — keep runtime sane by parametrizing a subset.
10. **Hygiene**: update TEST_REPORT/LIMITATIONS/PHASE_REPORTS to the
    107+45 baseline and fixed parking gap; remove or wire up
    `sample.html`; fix frontend `act()` warnings; address `on_event`/
    Pillow deprecations when touching those files; add a CI workflow
    running both suites; optionally add coverage (pytest-cov / Vitest
    coverage) — noting it needs new dev dependencies.
11. **Live extraction**: keep the honest blocked/policy stance; if
    re-run, commit the harness script + dated raw outcome log (field
    names/counts only) so `LIVE_EXTRACTION_TESTS.md` is reproducible,
    and add Ilaan-style permitted-site fixture from a page the project
    is entitled to use.

## 8. Baseline summary for the next phase

**152 tests, all passing** (backend 107 in 27.34 s; frontend 45 in 9.19 s),
run with the existing venv/node_modules, nothing installed, no app code
changed. Strong: paste parsing EN/Urdu, branding replacement + PDF scan,
profile placement across 10 templates, tenant isolation, SSRF literals,
setup wizard/link validation. Weak/absent: everything on the live-URL
fetch path (401/403/429, robots, redirects, cache, rate limit,
Playwright), structured-data isolation, mhtml/bookmarklet round-trips,
image-extraction details, and any CI/coverage. Docs lag the suite
(TEST_REPORT still says 88+17 and lists a fixed parking gap).
