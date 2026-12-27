# Extension capture evidence (2026-12-27, built here — not Waleed's PC)

- `guide-en.png` — in-app install guide rendered from the real
  `extGuide*` strings in `frontend/src/lib/i18n.ts` with the app's
  built CSS (`frontend/dist`), details element open. Static harness,
  not a live app session.
- `popup-en.png` — extension popup (`extension/src/popup.html/css/js`)
  rendered in headless Chromium with a `chrome.*` stub (active tab =
  a Zameen listing URL, app health ping = ok). Static harness, not a
  real Edge/Chrome extension session.

Real proof still needed on Waleed's PC: load unpacked in Edge, open
the Education Town Zameen listing, one click, photos saved at Check
details. See `docs/EXTENSION-CAPTURE.md` gaps.
