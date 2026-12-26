# Repair Audit — Phase 1 (2026-12-18)

Consolidated from three read-only audits (no code changed during audit):
- `repair-audit-backend.md` — backend extraction, adapters, security (28 problems P1–P28)
- `repair-audit-frontend.md` — frontend, bookmarklet, result UI
- `repair-audit-tests.md` — test inventory + baseline run

**Baseline:** backend 107 passed, frontend 45 passed, 0 failed (152 total).

## Exact reasons extraction was failing

1. **Zameen / Graana direct fetch is blocked by the sites** (live 2026-12-18:
   Zameen HTTP 401, Graana HTTP 403 ×5). This is an access restriction, not a
   parser bug. Correct behaviour: stop, explain, offer browser-assisted /
   saved-HTML / paste / manual. Never bypass.
2. **OLX / PropertyOnline terms prohibit automated scraping** — direct fetch
   must not be attempted; yet the code had no site-policy gate and would fetch
   terms-prohibited sites whenever they did not block (P1).
3. **Bookmarklet was 100% broken**: React rewrites the `javascript:` href, so
   the dragged bookmark does nothing. Even fixed, cross-origin CORS,
   mixed-content, listing-site CSP, and a token prompt the app never shows
   would stop it; it also stored the access token in the listing site's
   localStorage. No JSON-download fallback existed.
4. **Structured data was parsed then discarded** (P8): JSON-LD beds/baths/
   kitchens/floors/parking/currency/address/floorSize/image were found and
   thrown away — the biggest field-loss bug on permitted sites.
5. **Graana/OLX adapters are empty subclasses of Zameen; Ilaan has no adapter**
   and works via the generic parser. Adapter existence ≠ site support.
6. **Parser context errors** (verified): area/city/category/purpose chosen by
   list order, not context; invented PKR/Pakistan defaults; substring host
   matching (`notzameen.com` → Zameen adapter).
7. **Missing field support**: lounges/drawing rooms/servant rooms had no count
   fields; amenities/nearby always empty from extraction; extra specs dropped.
8. **No extraction result screen**: site/method/status/counts/missing/
   conflicts/restrictions mostly absent; blocked vs failed collapsed into one
   toast; failure alternatives never surfaced.
9. **Photo/logo previews returned 401** (plain `<img>` to Bearer-protected
   endpoints).
10. **Live-URL fetch path had zero tests** (401/403/429, robots, redirects,
    cache, rate limit, Playwright fallback) despite being the compliance core.

## Working features that must not be damaged

Blocked-stop behaviour, Ilaan generic extraction field count, EN/Urdu paste
parser, SSRF basics, provenance contract, fixture extraction, image
EXIF/phash pipeline, attestation/branding safety, honest-UA politeness, job
lifecycle, paste-link box + validation, paste-text summary, setup wizard,
no-demo-by-default, 10-template picker with real thumbnails, company
auto-placement, branding diff, PWA shell, EN/Urdu parity, dashboard, company
profile, editor, PDF export, history, auth, settings, responsive layout.

## Repair plan (phases 2–8)

Backend: site-policy gate, safe host matching, structured-data use, no
invented defaults, parser context fixes, adapter merge/conflicts, bounded
bodies, image discovery, mhtml photos, empty-paste error, Playwright SSRF
guard, new room fields + amenities/nearby/extra_specs, extraction metadata
contract, capture-import endpoint, fixture/mocked-HTTP tests.
Frontend: reliable bookmarklet capture (JSON download primary, no token on
third-party origin), capture import, result screen with clear statuses and
failure alternatives, authenticated image previews, attestation/state fixes,
brand colour initialisation, review add-field, i18n.
Then: full regression, docs (install, troubleshooting, blocked-site import
guide), test report, package zip.

Hard rule throughout: never bypass CAPTCHA, authentication, paywalls,
anti-bot protection, robots.txt, or site terms. Never claim live
Zameen/Graana/OLX extraction works without an authorized-method test.
