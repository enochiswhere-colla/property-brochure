# Phase 1 Audit — Backend Extraction (read-only audit, 2026-12-18)

Scope: backend structure, extraction adapters (Zameen/Graana/OLX/Ilaan/generic),
URL validation, HTTP client, Playwright, HTML/JSON-LD/OG/embedded parsing,
images, normalization, saved-HTML import, pasted-text import, SSRF/security,
error handling/statuses, extraction/capture/bookmarklet API endpoints.
No code was changed. Findings are from code inspection plus small local probes
(run against the app's own parser/extraction functions, no network fetching of
listing sites). Live context taken as given from `docs/LIVE_EXTRACTION_TESTS.md`
(Zameen 401, Graana 403, OLX/PropertyOnline terms prohibit scraping, Ilaan
works 11–15 fields ×5) and `docs/SITE_FEASIBILITY.md` / `docs/TEST_REPORT.md`.

**Hard rule for every repair below:** never bypass CAPTCHA, auth, paywalls,
anti-bot protection, robots.txt, or site terms. Blocked = stop + offer
Paste/Upload/bookmarklet/manual. No stealth, no alternate UA, no retry tricks.

---

## 1. Architecture map

```
backend/
  requirements.txt          fastapi, httpx, beautifulsoup4+lxml, extruct, playwright, Pillow
  app/
    main.py        (1402)   ALL API routes + job runner + save_extracted + image download
    extraction.py  (398)    SSRF guard, robots, rate-limit/cache, fetch, Playwright render,
                            structured data, generic_parse, adapters, extract_from_*
    parser.py      (357)    deterministic EN/Urdu rule parser (price/area/rooms/features/
                            branding/title/description/completeness/conflicts)
    models.py      (170)    Property.fields = JSON provenance dict; features/amenities/nearby
                            JSON lists; Job (queued|running|done|failed|blocked|cancelled)
    utils.py       (53)     field() provenance shape, Urdu/Arabic digit normalization,
                            PKR formatting, area conversions
    config.py      (26)     honest USER_AGENT, size caps (image 15MB, upload 10MB)
    browser.py     (21)     Playwright Chromium launch + fallback to cached revision
    images.py      (83)     Pillow validation, EXIF strip, thumb/optimized, phash, blur warn
    brochure.py    (741)    brochure HTML (specs/stats field lists) + Playwright PDF render
    ai.py, security.py, db.py
tests/backend/
  test_api.py               SSRF (9 cases), 4 extraction fixtures, blocked fixture, paste/upload
  test_parser.py            EN/Urdu parser cases
  test_update_backend.py    paste field-count EN/UR, paste endpoint, http_client proxy-env
  fixtures/                 generic/zameen/graana/olx/blocked/sample .html (0.15–8.8 KB, synthetic)
frontend/src/lib/setup.ts:16  validatePropertyLink() — client-side URL normalization
frontend/src/pages/Create.tsx manual form fields (line 14, 123), review screen (149)
```

### Extraction pipeline (URL path)

`POST /api/extract/url` (main.py:529) → `validate_url` pre-check → Job queued →
single-thread runner `_run_job` (main.py:1327) → `extract_from_url`
(extraction.py:348): `validate_url` (29) → `robots_allowed` (56) →
`fetch_url` (83; cache 1h, per-domain 2s rate limit, manual redirect loop
re-validating each hop, `detect_blocked` 74) → `adapter_for(final)` (343) →
`adapter.parse` → if completeness <0.3 and raw_text <500 chars, one
`render_with_playwright` (110) attempt → `save_extracted` (main.py:468) →
downloads up to 12 images (main.py:484–506) → Property row (status `review`).

### Other entry points

| Endpoint | Where | Path |
|---|---|---|
| `POST /api/extract/paste` kind=text | main.py:553 | `parser.parse_text` + `title_from_paste`/`description_from_paste` |
| `POST /api/extract/paste` kind=html | main.py:558 | `extract_from_html` (extraction.py:377) |
| `POST /api/extract/upload-html` (.html/.mhtml) | main.py:579 | `extract_from_mhtml` (389) or utf-8 decode → `extract_from_html` |
| `POST /api/extract/manual` | main.py:604 | fields verbatim, verified |
| `GET /api/bookmarklet` | main.py:1309 | JS that POSTs `document.documentElement.outerHTML` to `/api/extract/paste` kind=html |
| `GET /api/jobs/{id}`, `POST /api/jobs/{id}/cancel` | main.py:541/545 | job status/progress |
| `POST /api/properties/{id}/attest` | main.py:658 | authorization attestation (audit log only) |

### Adapters

- `BaseAdapter`/`generic_parse` (extraction.py:195/200) — the real engine:
  OG/meta/h1 title, extruct JSON-LD/OG/microdata (134), embedded
  `__NEXT_DATA__`/`__INITIAL_STATE__`/`__data` (152–159), `_walk` key search
  (162), visible-text rule parser (234), labelled spec rows (256–288),
  images (179), conflicts (289), branding detection (294).
- `ZameenAdapter` (300) — generic + aria-label/labelled-row overwrite pass
  (`_spec`, 314) for price/area/beds/baths/location/agency only.
- `GraanaAdapter` (337) and `OLXAdapter` (339) — **empty subclasses of
  ZameenAdapter**; no site-specific logic at all.
- **Ilaan: no adapter** — served by generic (and it is the one site that
  works live, 11–15 fields). PropertyOnline: no adapter (generic).

---

## 2. Actual problems

Severity: **H** = wrong data / security / policy risk in normal use,
**M** = lost fields or confusing failure, **L** = robustness/polish.
"Verified" = reproduced with a local probe; "code" = direct code reading.

### A. Policy / security

**P1 (H, code) — Terms-prohibited sites are fetched anyway.**
`extract_from_url` (extraction.py:348–355) fetches any robots-allowed URL;
there is no site-policy gate. OLX terms expressly prohibit automated
scraping and PropertyOnline prohibits scraping/copying without authorization
(`docs/LIVE_EXTRACTION_TESTS.md`), and Zameen group terms prohibit scraping
(`docs/SITE_FEASIBILITY.md`) — yet an OLX adapter exists (339) and the URL
path will happily fetch OLX/Zameen/Graana whenever the block lifts (e.g. from
a user's home IP). Failure: product behaviour contradicts its own documented
policy; user is never told. Repair: per-host policy table
(`blocked_by_policy`: olx.com.pk, propertyonline.pk; `warn_own_listing_only`:
zameen.com, graana.com) checked in `extract_from_url` before fetch, returning
`BlockedError` with Paste/Upload/bookmarklet fix for prohibited hosts, and a
warning + attestation requirement for own-listing-only hosts. Keep adapters
for user-supplied HTML (paste/upload/bookmarklet), which is the lawful path.

**P2 (H, code) — Bookmarklet stores the access token in the listing site's
localStorage.** main.py:1311–1313: `localStorage.setItem('brochure_token',tok)`
runs on the third-party origin, so any script on that site (now or later) can
read a live bearer token. Also CORS (main.py:19) only allows localhost/LAN
origins, so the bookmarklet fetch from a public site origin will normally be
CORS-blocked anyway — the feature is both unsafe and likely broken in
production hosting. Repair: never persist token on third-party origin; use a
short-lived, single-purpose capture token (scoped to `extract/paste`, minutes
TTL, revocable) passed per-click and not stored, or a same-origin capture
page that the bookmarklet opens with the HTML via `postMessage`. Add explicit
CORS handling for the capture endpoint only if the scoped-token design needs
it. Test: token not present in third-party localStorage; expired/reused
capture token rejected.

**P3 (H, code) — Playwright render is an SSRF hole for subresources/redirects.**
`render_with_playwright` (extraction.py:110–129) validates only the initial
URL; `page.route` (119) aborts only media/font. A public page can make the
browser request `http://169.254.169.254/…`, localhost admin pages, etc., and
JS redirects to private hosts are followed; the final URL is never
re-validated or robots-checked, and the HTTP status of `page.goto` is ignored
(a plain 403 error page with no marker words gets parsed as a listing).
Repair: route handler that validates every request URL with the same SSRF
rules (abort private/local/metadata), capture main-frame response status and
treat 401/403/429 as blocked, re-validate + robots-check `page.url` after
navigation, block downloads/popups. No stealth changes.

**P4 (M, verified+code) — `validate_url` gaps.**
extraction.py:29–48: (a) invalid port raises raw `ValueError`
(`https://example.com:99999/` → "Port out of range", verified) which escapes
as a 500/job-failed instead of `bad_url` 400; (b) credentials in URL
(`https://user:pass@host/`) are accepted, then stored in `source_url`,
audit log (main.py:537) and returned to the client — credential leakage;
(c) non-standard ports to public hosts are allowed (server-side port probing);
(d) no stripping/normalization server-side (leading space / missing scheme →
400; frontend `validatePropertyLink` normalizes, but API/bookmarklet/other
clients don't); (e) DNS is resolved for validation and again by httpx/browser
— classic TOCTOU/rebinding window (validate-then-connect to a different
address); (f) `100.64.0.0/10` CGNAT and other shared ranges rely solely on
`ip.is_private` semantics. Repair: parse defensively (catch `ValueError` from
`.port`), reject username/password, allow only 80/443 (or scheme-default),
strip + prepend `https://` when scheme missing, cap URL length, and document
the rebinding residual risk (full pinning is a bigger change; at minimum
re-resolve-and-compare is not reliable — note as accepted risk for self-hosted
single-user use, or implement connect-to-validated-IP with Host/SNI for httpx
path). Keep the existing 9 SSRF tests passing; add port/credential cases.

**P5 (M, code) — Unbounded response bodies (memory DoS).**
`fetch_url` (93–105) does `r.text` with no size cap and no content-type check;
image download (main.py:499) checks `len(r.content)` only **after** the whole
body is in memory. A hostile/huge URL (or image URL in pasted HTML) can OOM
the single-process server. Repair: stream with `httpx` `iter_bytes`, abort
past caps (e.g. HTML 5 MB, image `MAX_IMAGE_BYTES`), require
`text/html`-ish content type for pages and `image/*` for photos.

**P6 (M, code) — Image/photo fetching ignores robots, rate limit, and policy.**
main.py:484–506 downloads up to 12 image URLs from any extraction source
(including arbitrary URLs embedded in pasted/uploaded HTML) with SSRF
validation per hop (good) but no robots check, no per-domain rate limit, no
site-policy check (P1), and silent `except: continue` — partial failures are
invisible; only total failure warns (504). Repair: reuse `_rate_limit`, apply
P1 policy to image hosts, collect per-image failure reasons into warnings,
stream with cap (P5).

**P7 (L, code) — Robots handling is weaker than documented.**
`robots_allowed` (56–69): no caching (robots fetched on every extraction —
extra load, and contradicts SITE_FEASIBILITY "cache it"), crawl-delay ignored,
redirects not followed (302 → treated as allowed), any non-200/error →
allowed, `can_fetch` is given the full UA string
`Mozilla/5.0 (compatible; BrochureGenerator/1.0; +self-hosted)` instead of the
product token `BrochureGenerator`, so named-bot rules may not match as
intended. Repair: cache per host (1h), follow ≤3 redirects with SSRF
re-validation, honour crawl-delay via the rate limiter, pass product token.

### B. Structured-data / HTML parsing (lost fields)

**P8 (H, verified) — Most structured-data values found are thrown away.**
`generic_parse` walks JSON-LD/embedded/microdata for 21 keys
(extraction.py:219–222) but only uses price, description, addressLocality,
latitude/longitude (223–231). Verified probe: JSON-LD with
`numberOfBedrooms:7, numberOfBathrooms:6, kitchens:3, floors:4, parking:5,
priceCurrency:"USD", streetAddress, image, floorSize` produced **none** of
beds/baths/kitchens/floors/parking/address/image, and currency came out
"PKR" (see P14). This is likely the single biggest field-loss bug for
JS/structured sites (incl. improving Ilaan further). Repair: map walked keys
to fields (bedrooms/bathrooms/kitchens/floors/parking, price_currency,
address, area from floorSize value+unitText, name→title candidate,
image→images), with provenance/confidence, feeding `candidates` so conflicts
still surface. Also handle `@graph`, `offers.price`, `geo`, `address` dicts
explicitly instead of only flat `_walk` first-match.

**P9 (M, verified+code) — Labelled Type/Purpose rows are matched then ignored.**
Spec-row regex (extraction.py:259–260) captures `Type|Purpose` but the
branch chain (263–288) has no type/purpose handling. Verified: page with
`<div>Type: Apartment</div><div>Purpose: For Rent</div>` got category/purpose
only from free-text heuristics. Same in Zameen `_spec` (314–335): regex
(311) captures Type/Purpose/Added, `_spec` ignores them, and
kitchens/floors/parking aren't even in the Zameen row regex. Repair: add
branches (normalize via parser CATEGORIES / sale-rent), extend Zameen row
labels; this also gives Graana/OLX (inheriting) the same fix for
user-supplied HTML.

**P10 (M, code) — Adapter overwrite pass breaks provenance/conflicts/completeness.**
Zameen `_spec` overwrites fields unconditionally (318–332), last row wins,
with no candidate recording; `conflicts` and `completeness` computed in
`generic_parse` (289–298) are never recomputed after the adapter pass, and
`save_extracted` may add a generated description without recomputing
completeness either (main.py:470–481). Result: stale completeness % and
missing conflict warnings exactly where two sources disagree. Repair:
adapter writes through a `put`-style helper that records candidates; recompute
conflicts + completeness at end of `extract_from_html`/`extract_from_url`
and in `save_extracted`.

**P11 (M, code) — First-value-wins ordering lets weak sources beat strong ones.**
In `generic_parse`, `put` keeps the first value (204–208): title = h1 if
>8 chars else OG (210–213, h1 can be a site slogan), rule-parser values from
20k chars of page text (234–237) are inserted **before** labelled spec rows
(256+), so a stray "4 bedrooms" in a related-listing card beats the spec
table. Repair: order by source strength (labelled rows / structured data >
title/OG > free text) or keep candidates and pick highest confidence;
record the rest as conflicts. Do not change the review-screen contract.

**P12 (M, verified) — Blocked-marker false positives.**
`detect_blocked` (71–81) substring-matches `captcha`, `access denied`, etc. in
the first 20k chars. Verified: a normal page merely loading reCAPTCHA script
is rejected as a bot-check — including user-saved HTML of a real listing
(`extract_from_html`, 378), which is the recommended fallback path. Conversely
markers after 20k chars are missed. Repair: require stronger signals
(challenge title/heading, known challenge paths/DOM ids, very little listing
text) and never reject saved HTML solely for a captcha script tag; keep
401/403/429 as hard blocked.

**P13 (M, code) — Embedded-JSON and OG coverage is narrow.**
structured_data (152–159): only `__NEXT_DATA__`, `window.__INITIAL_STATE__`,
`window.__data`; greedy `(\{.*\})` regex breaks on trailing JS; no
`__NUXT__`, Apollo, `application/json` script blocks, or JSON in
`data-*` attributes. OG: repeated `og:image` overwritten (142–143), no
`og:image:secure_url`, no Twitter cards, microdata collected but unused
(beyond `_walk`). extruct failure fallback (145–151) loses microdata.
Repair: parse script bodies as JSON directly when type/id indicates JSON,
add common state markers with balanced-brace extraction, collect all
og:image values into images, map microdata properties.

### C. Rule parser (wrong values)

**P14 (H, verified+code) — Invented currency/country; non-PKR prices unsupported.**
extraction.py:247–249 defaults `price_currency="PKR"` (conf 0.6) and
`country="Pakistan"` (0.5) when absent — invented facts, against the
never-invent rule; parser `parse_price` (parser.py:61–82) always returns PKR
and doesn't parse USD/AED/$/£. Verified in P8 probe (USD JSON-LD → PKR).
Repair: only set currency when seen (symbol/code/priceCurrency); if amount
seen without currency, leave currency empty + warning. Add USD/AED/GBP
symbol/code parsing; brochure formatting must not assume PKR (brochure.py
price uses `format_pkr`).

**P15 (H, verified) — Area picks by unit-list order, not by position/context.**
`parse_area` (parser.py:84–99) tries kanal before marla etc. Verified:
"5 Marla house … near 1 Kanal park" → area 1 kanal (wrong). Dimension
fallback grabs room sizes: "room size 12x14" → 168 sqft plot area (verified).
Repair: find all area matches, prefer labelled (Area/Plot Area/Covered Area),
then title/first mention; dimensions only with plot/dimension context words;
record other candidates as conflicts.

**P16 (M, verified) — City/category/purpose pick by list order, not context.**
`parse_text` (parser.py:156–162): city = first CITIES entry found anywhere
("house in Karachi, agency office Lahore" → Lahore, verified); category =
first CATEGORIES pattern anywhere ("office" in text → commercial for a house,
verified); purpose checks rent before sale ("for sale, previously for rent"
→ rent, verified). Repair: prefer labelled lines and title/first-sentence
mentions, score by proximity to title/price/area; keep Urdu patterns.

**P17 (M, verified) — Price period/amount contamination.**
`parse_price` searches whole text; period detection is global. Verified:
"Maintenance PKR 5000 monthly. House for sale … PKR 2 Crore" → price_period
"month" attached to the sale price (purpose then risks becoming rent via
parser.py:160). Related-listing prices in page text have the same effect.
Repair: bind period to the matched price's own span/line; prefer labelled
Price/Demand/Rent lines; largest labelled amount over first stray amount.

**P18 (M, verified) — Floors/rooms edge cases.**
`parse_rooms`/`_count` (parser.py:101–128): "1.5 storey" → floors 5
(substring "5 storey", verified); "double storey" (=2) and "ground floor"
not handled; counts capped 100 but no sanity per-field (bedrooms 90 passes);
generic Urdu `کمرے` can grab non-bedroom counts. Repair: word-boundary/
decimal-aware number matching, double/triple-storey words, per-field sane
ranges with warning instead of silent accept.

**P19 (M, code) — Description from HTML keeps old branding/contact lines.**
`generic_parse` description = OG/meta/JSON-LD or first 6 long `<p>` blocks
(214–246), cleaned only for whitespace/dup lines (`clean_description`,
parser.py:253). Unlike paste path (`description_from_paste`, 343), phone/
email/agency lines inside paragraphs survive into `description_clean`, relying
entirely on the later branding-replacement step. Repair: run the same
contact-line stripping used for paste before setting description_clean
(keep description_original untouched for provenance).

### D. Images

**P20 (M, verified) — Image discovery misses common shapes.**
`_images` (extraction.py:179–193): only `<img src/data-src/data-lazy-src>`
+ srcset last candidate. Verified probe: `<picture><source srcset>`,
CSS `background-image`, and `data-original` lazy images all missed; srcset
choice is "last" not largest width descriptor, and comma-splitting breaks
URLs containing commas; JSON-LD `image` and repeated `og:image` ignored
(P8/P13); no width/height filtering (tracking pixels without "1x1" in URL
pass); `logo|icon|…` substring filter can drop real photos whose path
contains those words. Repair: add picture/source, data-original/data-srcset,
background-image in style, structured-data images; pick largest srcset
candidate by descriptor; filter by declared dimensions when present.

**P21 (M, code) — Saved-page images are largely unrecoverable.**
`.mhtml` import discards embedded image parts entirely — only the HTML part
is returned (extraction.py:389–398), so `cid:`/relative images break;
saved `.html` without `source_url` yields relative image URLs that fail
`validate_url` silently in `save_extracted` (main.py:489–503). This hits the
exact fallback recommended for Zameen/Graana/OLX. Repair: extract mhtml
image parts and pass them through as image bytes; when source_url missing,
warn "photos need the original link or manual upload" instead of silent
zero; accept source_url in upload UI flow (backend already accepts it).

### E. Paste / upload / API behaviour

**P22 (M, code) — Empty/garbage input creates a "successful" empty property.**
Paste text with no fields: warnings `[]`, conflicts `[]` hardcoded
(main.py:570–572), property created; same for empty HTML upload. Paste
`kind` values other than html/text silently treated as text (158, 558);
`source_url` on paste/upload is never validated (stored, used for adapter
selection and rendered as a link in review UI — `javascript:`/credential URLs
possible). Repair: validate kind ∈ {text,html}, validate/normalize
source_url if present (http/https, no credentials), return 422 with fix
message when zero fields + zero images extracted, or create with explicit
"nothing found" warning — pick one and test it.

**P23 (L, code) — Upload decoding/extension brittleness.**
main.py:587–593: extension-only check, `.html` decoded as utf-8/replace
(Windows-1256 Urdu pages mojibake), `.mht` accepted by name but content not
sniffed, 10MB cap message hardcodes "10 MB" regardless of config. Repair:
sniff content, honour meta charset / try utf-8 then cp1256, use config value
in message.

**P24 (M, code) — Job runner limits.**
Single thread (main.py:1368–1400): one slow extraction (20s fetch + 30s
Playwright + 12 image downloads) blocks all jobs incl. renders; cancel only
checked at progress callbacks (1332–1336) so fetch/render/download phases are
uncancellable; no per-user/org submission limit or dedupe (same URL queued
10× = 10 fetches, cache aside); HTML cache is global across orgs
(extraction.py:13, 85–87) and unbounded. Repair (small): check cancel
between image downloads, dedupe in-flight same org+URL, bound cache size,
per-org concurrent-job cap. Full queue redesign is **not** justified now.

**P25 (L, code) — Provenance inconsistencies.**
Features get source `url`/`pasted_text` based solely on source_url presence
(main.py:476) even for upload/bookmarklet; amenities/nearby stored as raw
strings while features are field dicts (478, 615–616); manual/patch accept
arbitrary field names with no allowlist (604–617, 633–650) so typos create
invisible fields that never render. Repair: pass real source through
`save_extracted`, normalize list items to field dicts, allowlist field names
(shared constant, see §5) with unknown keys rejected or warned.

**P26 (L, verified) — Adapter host matching is substring-based.**
`can_handle` (extraction.py:197): `fakezameen.com` and `zameen.com.evil.com`
match the Zameen adapter (verified); `olx.com` matches unrelated hosts
containing it. Impact is mislabelling + wrong heuristics, and it would
undermine P1 policy checks if they reuse this matching. Repair: exact host
or dot-suffix match (`host == h or host.endswith("."+h)`); add Ilaan host
entry (even if it initially delegates to generic, so policy/version/warnings
are correct).

**P27 (L, code) — Playwright render quality.**
Fixed 2.5s wait, no network-idle/scroll, so lazy images/specs below the fold
are missed (extraction.py:121–123); trigger condition completeness<0.3 AND
raw_text<500 (360) misses JS pages that render lots of nav text but no specs.
Repair: wait for network idle with timeout cap, gentle scroll, trigger also
when core fields (price/beds/area) are missing. Keep honest UA, no stealth.

**P28 (L, code) — Rate limiter serializes all domains.**
`_rate_limit` sleeps while holding the lock (50–54), so one domain's wait
blocks fetches for every other domain; timestamp set after sleep. Repair:
compute wait under lock, sleep outside, re-check.

### Not problems (checked, working as intended)

- 401/403/429 → `BlockedError` with plain fix message; job status `blocked`
  (extraction.py:76–77, main.py:1356–1357). Matches live Zameen/Graana result.
- Redirect hops re-validated for SSRF in fetch and image download
  (extraction.py:90–97, main.py:494–498). Decimal/hex IP forms
  (`2130706433`, `0x7f000001`) correctly rejected via DNS resolution (verified).
- Honest UA, no stealth anywhere; Playwright uses same UA (118).
- Paste parser EN/UR field counts (14/12 fields) per LIVE_EXTRACTION_TESTS;
  combined crore+lakh, Urdu digits/labels work.
- Image processing: format allowlist, decompression-bomb cap, EXIF/GPS strip,
  duplicate phash warning (images.py:30–70).

---

## 3. Working features that must not be damaged

1. **Blocked behaviour**: 401/403/429/robots-disallow → stop, plain message,
   Paste/Upload fix, job `blocked`. Never add bypass/stealth/retry.
2. **Ilaan generic extraction** (11–15 fields ×5 live) — any generic_parse
   reordering (P11) must be regression-tested against Ilaan-shaped fixtures
   before/after; field count must not drop.
3. **Paste-text parser EN + Urdu** incl. combined prices, labelled lines,
   feature bullets, contact-line stripping, title/description derivation
   (tests: `test_paste_parser_*`, `test_paste_endpoint_end_to_end`).
4. **SSRF guard basics**: scheme allowlist, private/loopback/link-local/
   metadata rejection, per-redirect re-validation, 9 existing SSRF tests.
5. **Provenance shape** `field()` (utils.py:12) and review-screen contract
   (value/source/confidence/original_text/verified_by_user); conflicts list
   shape; completeness 0–1.
6. **Fixture extraction** generic/zameen/graana/olx shapes + blocked fixture
   (`test_extraction_fixtures`) — adapters must keep working on
   user-supplied HTML even after P1 policy gating of live fetch.
7. **Image pipeline**: validation, EXIF strip, thumbs, phash duplicate warn,
   watermark FYI (never removal).
8. **Attestation + branding-replacement safety** (price/area/beds untouched),
   org isolation on properties/jobs/images.
9. **Honest UA + rate limit + cache** politeness posture; `http_client`
   malformed-proxy-env fallback (extraction.py:17–23, tested).
10. **Job lifecycle**: queued→running→done/blocked/failed/cancelled,
    restart re-queue (main.py:1388–1393), progress messages.

---

## 4. Concrete repair plan (per problem, minimal scope)

Order = policy/security first, then field-loss, then correctness, then polish.
Each step: add failing test first (fixture/probe from §2), fix, run full
backend suite. No rewrites; all changes are local to the cited functions
unless noted.

| Step | Problems | Change (files) | Acceptance test |
|---|---|---|---|
| 1 | P1 | Host policy table + gate in `extract_from_url`; warning for own-listing-only hosts (extraction.py) | OLX/PropertyOnline URL → blocked-by-policy, no fetch attempted (mock httpx); paste/upload of same HTML still parses |
| 2 | P2 | Scoped short-lived capture token; bookmarklet stops storing token on third-party origin (main.py bookmarklet + token scope in security.py) | Token absent from listing-origin localStorage; expired/reused capture token → 401 |
| 3 | P3, P27 | Playwright route SSRF validation, status check, final-URL re-validate, network-idle+scroll (extraction.py:110) | Fixture page fetching 127.0.0.1 subresource → aborted; 403 render → BlockedError |
| 4 | P4, P26 | Defensive URL parse: port/credentials/length/normalize; exact host matching; Ilaan adapter entry (extraction.py:29,197,342) | New SSRF cases (bad port → 400 not 500, credentials rejected); fakezameen.com → generic |
| 5 | P5, P6, P28 | Streaming size caps + content-type checks for page/image fetch; image rate-limit/policy/per-image warnings; rate-limiter lock fix (extraction.py, main.py:484) | Oversized body aborted at cap; partial image failure appears in warnings |
| 6 | P7 | Robots cache, redirect follow, crawl-delay, product-token UA (extraction.py:56) | Second extract same host = 1 robots fetch; crawl-delay honoured |
| 7 | P8, P13 | Map structured-data keys to fields incl. currency/address/floorSize/image; better embedded-JSON + og:image collection (extraction.py:134–231) | P8 probe fixture yields beds/baths/kitchens/floors/parking/address/USD/image |
| 8 | P9, P10, P11 | Type/Purpose branches; adapter candidate recording; source-strength ordering; recompute conflicts/completeness (extraction.py:200–346, main.py:468) | Labelled Type/Purpose extracted; adapter-vs-generic disagreement → conflict listed; completeness matches final fields |
| 9 | P12 | Stronger blocked detection; saved HTML not rejected for captcha script alone (extraction.py:71) | reCAPTCHA-script listing fixture parses; real challenge fixture still blocked |
| 10 | P14 | No invented currency/country; USD/AED/GBP parsing; brochure price formatting by currency (extraction.py:247, parser.py:61, brochure.py price) | Amount without currency → currency empty + warning; "$500,000" → USD |
| 11 | P15–P18 | Parser context scoring: area/city/category/purpose/price-period; floors decimal/double-storey (parser.py) | All §2 verified probes now correct; existing 47 parser cases still pass |
| 12 | P19 | Strip contact/branding lines from HTML description_clean (extraction.py:240) | Agency phone in `<p>` absent from description_clean, present in original |
| 13 | P20, P21 | Image discovery shapes; mhtml embedded images; missing-source_url warning (extraction.py:179,389; main.py:484) | picture/background/lazy fixture images found; mhtml with embedded photo → photo saved |
| 14 | P22, P23, P25 | Input validation (kind/source_url/empty), upload charset/sniffing, provenance + field allowlist (main.py:553–650) | Empty paste → clear error/warning; `javascript:` source_url rejected; unknown field name warned |
| 15 | P24 | Cancel checks in download loop, in-flight dedupe, bounded cache (main.py, extraction.py:13) | Duplicate URL submit reuses job; cancel during downloads stops job |
| 16 | §5 fields | Add lounges/drawing_rooms/servant_rooms counts + amenities/nearby split (parser, extraction, brochure specs, manual form) | "2 TV lounges, 1 drawing room, 1 servant room" → three count fields in specs |

Explicitly **not** planned: stealth/anti-bot evasion, CAPTCHA solving,
headless-browser fingerprint spoofing, scraping OLX/PropertyOnline,
site-specific selector scraping of Zameen/Graana live pages (blocked +
terms), queue/worker rewrite, DNS-pinning rewrite (residual risk documented
in P4), new dependencies.

---

## 5. Field support: required vs current

Legend: ✅ extracted (URL/paste) · 🟡 partial/heuristic only · ❌ not supported
as a field · Manual = enterable in manual form (Create.tsx:14/123);
Brochure = rendered in stats/specs (brochure.py:400–432). Note fields are a
free-form JSON dict (models.py:66), so any key *can* be stored via
manual/patch API, but only listed keys are extracted, editable in UI, or
printed.

| Required field | Current key | Extract | Manual UI | Brochure | Notes |
|---|---|---|---|---|---|
| Title | `title` | ✅ h1/OG/paste headline | ✅ | ✅ | h1-over-OG ordering risk (P11) |
| Type | `category` | 🟡 free-text heuristic; labelled Type ignored (P9) | ✅ | ✅ specs | house/apartment/plot/commercial/farmhouse |
| Sale/rent | `purpose` | 🟡 heuristic; labelled Purpose ignored (P9, P16) | ✅ | ✅ specs | |
| Price + currency | `price_amount`, `price_currency`, `price_period` | 🟡 amount ✅; currency invented PKR, non-PKR unsupported (P14) | ✅ | ✅ (PKR format only) | |
| City | `city` | 🟡 list-order heuristic (P16); JSON-LD locality ✅ | ✅ | ✅ specs | 16 cities + 8 Urdu names only |
| Location/address | `area_name`, `address` | 🟡 area_name from labelled Location/known localities; address only from labelled paste line; JSON-LD streetAddress dropped (P8) | ✅ both | ✅ specs | lat/long extracted, not printed as field |
| Area + unit | `area_value`, `area_unit` | 🟡 wrong-pick risks (P15); floorSize dropped (P8) | ✅ | ✅ stats + conversion table | marla/kanal/sqft/sqyd/sqm/acre |
| Bedrooms | `bedrooms` | ✅ text/labelled; JSON-LD dropped (P8) | ✅ | ✅ | |
| Bathrooms | `bathrooms` | ✅ text/labelled; JSON-LD dropped | ✅ | ✅ | |
| Floors | `floors` | 🟡 decimal/double-storey bugs (P18) | ✅ | ✅ | |
| Kitchens | `kitchens` | ✅ text/labelled; not in Zameen rows | ❌ manual form lacks kitchens | ✅ | add to manual form |
| **Lounges** | — | ❌ count not supported; only "TV Lounge" feature tag (parser.py:49) | ❌ | ❌ | **missing — add `lounges`** |
| **Drawing rooms** | — | ❌ count not supported; only "Drawing Room" feature tag (parser.py:48) | ❌ | ❌ | **missing — add `drawing_rooms`** |
| **Servant rooms** | — | ❌ count not supported; only "Servant Quarter" feature tag (parser.py:35) | ❌ | ❌ | **missing — add `servant_rooms`** |
| Parking | `parking` | ✅ labelled/text | ✅ | ✅ | |
| Construction | `construction_status`, `construction_year`, `finish` | 🟡 status/year heuristics; finish only labelled paste | ❌ | ✅ specs | |
| Features | `features[]` | ✅ taxonomy + bullets | 🟡 via review only | ✅ merged with amenities | |
| Amenities | `amenities[]` | ❌ always `[]` from extraction (extraction.py:295); conflated into features | 🟡 API/manual only | ✅ merged into Features & Amenities | split taxonomy: property features vs amenities |
| Nearby | `nearby[]` | ❌ always `[]`; "Near School/Mosque…" land in features (parser.py:40–42) | ❌ (display-only if present) | ❌ never rendered | extract nearby separately + render block |
| Description | `description_original/clean` | ✅ (branding lines leak, P19) | ✅ clean | ✅ | |
| Specs (table) | derived | 🟡 fixed key list only (brochure.py:414–427); no free-form spec rows preserved from source | ❌ | ✅ | source spec rows beyond known keys are lost — consider `extra_specs[]` |
| Photos | PropertyImage rows | 🟡 discovery/download gaps (P20, P21); max 12 downloaded of 30 found | ✅ upload | ✅ gallery | |

Also present but not required: `country` (invented default, P14),
`latitude/longitude` (extracted, unused in brochure specs).

### Missing-field repair (step 16 detail)

Add `lounges`, `drawing_rooms`, `servant_rooms` end-to-end, mirroring
kitchens: parser `parse_rooms` patterns EN/Urdu (lounge/TV lounge/لاؤنج,
drawing room/ڈرائنگ روم, servant room/quarter/ملازم کا کمرہ — count forms
only, presence-only still sets the feature tag), labelled-row branches in
`generic_parse` + Zameen rows, structured-data keys, brochure stats/specs
labels EN/Urdu, manual form + review labels, conflicts/completeness
consideration. Split `amenities`/`nearby` out of the feature taxonomy
(nearby = Near X / distances; amenities = pool/gym/lift/etc. — decide list
once, keep old feature tags for backward compat), populate them in
`generic_parse` instead of hardcoded `[]`, render nearby in brochure.
Add `kitchens`, construction fields to manual form. Optional `extra_specs`
for unrecognized labelled rows (label+value verbatim, reviewable) so source
specs are never silently dropped.

---

## 6. Test gaps to close with the repairs

Existing: SSRF 9 cases, 4 site fixtures (tiny synthetic), blocked fixture,
paste EN/UR counts, parser cases. Missing: policy gate (P1), bookmarklet
token (P2), Playwright SSRF/status (P3), structured-data field mapping (P8),
labelled Type/Purpose (P9), blocked false-positive (P12), parser context
probes (P15–P18), image shapes + mhtml images (P20–P21), empty-input and
source_url validation (P22), host matching (P26), lounges/drawing/servant
counts, amenities/nearby split, Ilaan-shaped regression fixture (field count
must stay ≥ current generic behaviour). Live Zameen/Graana content extraction
remains UNTESTED (blocked) and OLX/PropertyOnline live fetching must remain
untested-by-policy; their adapters are tested only via user-supplied HTML
fixtures.
