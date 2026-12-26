# Known Limitations & Next Improvements

## Limitations (installable app stage, current)

- **Installers are unsigned and CI-built, not in the source zip.**
  `PropertyBrochure-windows-setup.exe`, the two macOS `.dmg` files, the
  Linux AppImage/.deb and `PropertyBrochure-android.apk` are built by
  GitHub Actions (`.github/workflows/build-installers.yml`) on a manual
  run or `v*` tag. Windows SmartScreen and macOS Gatekeeper warn on
  first launch because no paid signing certificate / Apple notarization
  is used ($0 rule). The macOS Intel leg uses the `macos-13` runner,
  which GitHub is retiring; if that leg stops being picked up it is the
  runner image, not the code.
- **Android APK is test-signed.** The original `release.keystore` is
  missing, so the APK cannot install over an older copy: uninstall
  first (saved PC address/sign-in on the phone are lost; PC data is
  safe). Install-over updates need the original keystore + password via
  secure entry, never in chat. The phone app connects to the PC over
  plain http on home Wi-Fi (cleartext by LAN design; no certificate
  exists for a home PC address) — use it only on a network you trust.
- **PWA offline is limited.** Full PWA install + offline app shell need
  HTTPS or localhost. On a plain `http://` LAN address the phone gets a
  Home Screen shortcut and needs the PC on, same Wi-Fi; saved brochures
  and PDF making always need the server. There is no iOS app download.
- **From-source Windows run** needs Python 3.11+; Node is only needed
  to rebuild `frontend/dist` if it is missing/stale.

## Limitations (repair release, 2026-12-18)

- **Direct listing-link reading is site-dependent and policy-gated.**
  Zameen (live HTTP 401) and Graana (live HTTP 403) block automated
  access; OLX and PropertyOnline terms prohibit automated scraping.
  The app now refuses direct fetch for all four **before any request**
  and returns `access_restricted` with alternatives — it never bypasses
  logins, CAPTCHAs, paywalls, robots rules or site terms. For those
  sites the reliable paths are browser capture (bookmarklet JSON),
  paste text/HTML, upload a saved page (.html/.mhtml/capture .json),
  or manual entry; see `docs/BLOCKED_SITE_IMPORT.md` (EN + Urdu summary).
  Ilaan is the permitted generic case (robots `Allow: /`, no terms
  prohibition found; 11–15 fields per listing in the 2026-12-18 live
  test, not re-fetched in the repair smoke). Other public sites work
  only where robots/terms allow; adapters are defensive heuristics and
  may break when layouts change ("adapter may be outdated").
- **Bookmarklet needs a desktop browser** (bookmarks bar). On phones/
  tablets use paste-text or upload. Some listing sites' CSP can block
  the optional direct-send; the downloaded `listing-capture.json` file
  is the reliable route and always works. Dragging the bookmarklet and
  capturing a real blocked page still need a human browser check —
  generated code, token-free design and the import path are tested,
  the real-browser drag is UNTESTED here.
- Parser is rule-based: unusual phrasing can miss fields. The result
  screen shows status/site/method/counts/missing/conflicts and Review
  lets staff add/fix anything; nothing is invented (no default
  currency/country, missing stays missing).
- PDF rendering needs Chromium (~1 GB RAM headroom); small free hosting
  tiers are mostly insufficient (HOSTING.md).
- iOS PWA: manual install, restricted storage/background (Apple limits).
- Frontend ships as a small number of JS chunks; code-splitting is
  a recommended optimization if it grows. Some long Urdu helper sentences remain
  English.
- Map block shows styled address (+ coordinates if reliable); no live map
  tiles (avoids tile-policy/attribution issues offline).
- Postgres, Docker build, SMTP, AI providers: implemented, UNTESTED here.
  Physical Windows/macOS/Android/iOS devices UNTESTED (headless
  Chromium on Linux only).

## Limitations (v2.3, 2026-12-20)

- **Screenshot reading is on-device only.** Screenshots are read by OCR
  inside the browser/phone app (English + Urdu). There is no server-side
  OCR in the shipped setup; if a screenshot cannot be read, paste the
  listing text or upload a saved page instead.
- **Photo cleaning can leave faint traces** where a logo or diagonal
  watermark crosses busy detail (people, railings, patterned walls).
  The optional AI clean (Settings, one-time ~198 MB download) is
  stronger; the original photo is always kept and low-confidence cleans
  are flagged with before/after instead of being used silently.
- **Cleaning needs its packages installed.** If they are missing, the
  photo card says so with the exact fix (re-run the start file with the
  internet on) instead of a bare "not available".
- **Urdu brochures translate the labels**, but property values copied
  from an English ad (for example a location name) stay as written.
- **One-page brochures** show the company name/logo on the page and in
  the footer; this is cosmetic.
- **Windows first run is tested by simulation, not on a real Windows
  PC yet.** The start file checks its own packages and reports problems
  in plain words; the first real-PC run is the final proof.

## Recommended next improvements

Human bookmarklet check on a real Zameen/Graana listing in desktop
Chrome/Edge/Firefox; physical-device pass (Android/iOS/Windows);
code-splitting + Lighthouse pass; multiple-profile/preset polish; bulk
URL generation for permitted sites; duplicate-property UI; custom font
upload; optional AI providers enabled with a real Ollama/HF setup;
browser extension; signed/notarized installers if a budget ever
allows (currently $0 unsigned, see above).
