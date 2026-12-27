# Friend prompt relayed 2026-12-26 — Repair and finish Brochures v3.3 (historical record; current version is 3.4.0)

Direction given with it: after finishing current software fixes, check this prompt, find what is missing, fix it, test again.

Complaints: link incomplete; paste HTML incomplete/no images; conflicts; no input method complete; poor UI/UX.

Confirmed problems:
A. Photos from zameen/graana/olx/propertyonline never downloaded — SITE_TABLE + save_extracted block incl CDN subdomains media.zameen.com.
B. Link fetching refused deliberately — do not bypass robots/logins/CAPTCHA; tell user immediately on entering such link, offer working methods one tap; capture/saved-page/rich-paste must deliver full data + photo bytes from user's browser.
C. False conflicts from Similar homes/sidebars/recommendations; similar listing caused price/bedroom conflicts, its 4 baths silently saved, "Similar Properties" saved as agency. Isolate main listing (JSON-LD, main content), drop related/header/footer/ads; rank sources structured > spec table > title > description > loose text; conflict only two strong same-property sources, show both + source, one-tap pick.
D. Wrong room totals: per-floor 2+3 bedrooms/baths with Bedrooms:5 gave baths=2 not 5.
E. Relative image links dropped when HTML pasted without source link; ask link or read canonical/og:url.
F. Tests miss photo problem: conftest BROCHURE_DOWNLOAD_IMAGES=0; add tests downloading on, local test server.

Likely: bookmarklet window.open after delay popup-blocked (already fixed banner+early open — verify); fetch CORS silent fail, cap 30 photos, HTML 1.8MB cut; consider Chrome/Edge extension, bookmarklet fallback; uploads 10MB too small for mhtml, raise ≥60MB saved pages; Ctrl+V text only, read text/html clipboard; "3.5 Crore" no currency, default PKR mark check.

Test/repair every feature: auth, company/logo, six input methods, review/edit, photo upload/reorder/crop/rotate/main, cleaning+AI, branding, templates, preview/edit, PDF/PNG/JPG/share, QR/contacts, EN/Urdu RTL, dashboard/saved/settings, phone layout, Windows start/stop. Keep photo-rights check.

UI/UX: one Add property screen, single large box link/text/HTML/dropped file auto-detect, manual+capture secondary; import summary found/missing/photos saved/failed reasons; only real problems grouped one fix button; plain language; consistent design, large targets, phone, progress, helpful errors.

How: feature status list first; fix order data/photos, conflicts, other features, UI/UX; test each bug, realistic saved pages each site incl similar blocks, Urdu, per-floor rooms; rebuild dist, check start-windows.bat.

Done: saved page/capture all visible details + gallery photos or exact missing+why; no conflict from another property; every feature tried end to end. Final: fixed/tested/how/still broken; never claim unrun; never invent data.
