# Troubleshooting

- **"This site blocked automated access"** — the listing site refused the
  request (login wall/CAPTCHA/bot protection). The app will not bypass it.
  Use Paste text/source, Upload saved page, the bookmarklet on a page you are
  viewing, or manual entry.
- **Extraction found very little / "adapter may be outdated"** — the site
  changed its layout. Paste the listing text instead; fields will be parsed
  from text. Review screen shows exactly what was found.
- **PDF/preview fails** — usually Chromium missing or out of memory. Run
  `backend/.venv/bin/python -m playwright install chromium`; give the server
  ~1 GB RAM headroom; reduce very large photos and retry.
- **Install app button missing on phone** — PWA install needs HTTPS or
  localhost. On plain LAN HTTP, use the browser, or serve via HTTPS
  (HOSTING.md). iPhone: Share → Add to Home Screen (manual, Apple limitation).
- **Offline banner** — extraction, saved brochures, drafts and PDF making
  need the server/computer running. On a plain `http://` home-network
  address there is no offline use (full PWA offline needs HTTPS or
  localhost). Reconnect to the same Wi-Fi, make sure the PC app is
  running, and retry.
- **Password reset email not arriving** — if SMTP is not configured, no
  email is sent: in local mode the reset code is written to
  `data/password-reset.log` on the server. Open **Forgot password** in the
  app, request a code, then paste the code from that log (or from the
  email, when SMTP is set) into the reset form. To send real email, set
  the `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` and
  `SMTP_FROM` environment variables before starting the server.
- **Logo looks wrong on dark template** — logo sits on a white chip so dark
  logos stay visible. Use a PNG with transparency for best results; the app
  warns if the logo has no transparency.
- **Company details missing on brochure** — complete Company Profile (name,
  phone, WhatsApp, logo). Check per-brochure show/hide toggles in
  Preview/Edit. A brochure keeps the profile details from when it was
  created; use "Regenerate with updated profile" to apply new details.
- **Urdu text shaping** — PDFs use the bundled Noto Nastaliq Urdu font,
  loaded by the renderer; if Urdu looks broken, ensure `templates/fonts/`
  is present and re-render.
- **"Cannot start: the screens are ..." / screens look old** — the
  launcher found `frontend/dist` missing or stale (its
  `version.txt` stamp does not match this copy's version/source) and
  Node.js is not installed to rebuild it, so it stopped instead of
  showing old screens. Install Node 20+ from https://nodejs.org/ and
  start again, or use a fresh full package that includes
  `frontend/dist`. A fresh included `frontend/dist` needs no Node.
- **Port already in use** — another program is on port 8000.
  `stop-windows.bat` only stops Brochures itself (it checks the
  process identity and reports a foreign program instead of killing it).
  Close the other program, or on Mac/Linux set
  `PORT=8001 ./scripts/run-local.sh`, or change the Docker port mapping.

## Installer problems

- **Windows SmartScreen / macOS Gatekeeper warning** — the installers are
  unsigned (no paid certificate). If you got the file from a source you
  trust: Windows **More info → Run anyway**; Mac right-click the app →
  **Open** → **Open**. Steps: `docs/INSTALLABLE_APP.md`.
- **Android APK will not install / "app not installed" over an old copy**
  — the APK is test-signed (original release key missing), so Android
  refuses to install it over an older copy. Uninstall the old app first,
  then install; you will type the PC address and sign in again.
- **Download page link does nothing / file missing** — installer files
  (`Brochures-*`) come from a GitHub Release built by CI; they are
  not inside the source zip. Use the exact file for your device from the
  release/download page, not a similarly named file.
- **Phone app cannot reach the PC** — PC on and awake, app running on it,
  phone and PC on the same Wi-Fi (not mobile data/guest network), address
  typed exactly as shown (like `192.168.1.10:8000`), firewall allowed.

## Extraction problems

- **"Access restricted" / "This website's terms do not allow automated
  reading"** — expected for Zameen, Graana, OLX and PropertyOnline:
  the app refuses to fetch them directly (sites block automated access
  and/or their terms prohibit scraping) and will not bypass logins,
  CAPTCHAs, paywalls, robots rules or terms. Open the listing yourself
  and use browser capture (bookmarklet), Paste text, Upload saved page,
  or Enter manually — step by step in `docs/BLOCKED_SITE_IMPORT.md`.
- **Bookmarklet does nothing when clicked** — it must be dragged onto
  the bookmarks bar (or copied into a new bookmark's address), then
  clicked while viewing the listing page. Clicking it inside the app
  only shows a hint. On a phone/tablet there is no bookmarks bar: use
  Paste text or Upload instead.
- **Capture file downloaded but import fails** — import the exact
  `listing-capture.json` file (Create Brochure → Bookmarklet tab, or the
  Upload tab), or paste its full contents. If it says the capture is
  empty, the listing page had not finished loading — reload it, wait,
  and click the bookmark again.
- **Result says "Partly successful" / missing details** — that is
  honest, not an error: check the missing list on the result screen,
  add the details in Review, and continue. Nothing is invented for you.
- **Wrong price/rooms extracted** — correct them in Review before
  attesting; the brochure uses the reviewed values. If a whole site
  layout changed, paste the listing text instead and tell your admin
  the adapter may be outdated.
- **Photos missing after capture/paste** — paste-text carries no photos;
  capture carries photo links, which are downloaded only where the
  photo host allows it. Add your own photos in the Images step.

## Photo cleaning problems

- **"Cleaning is not available" with a reason** — read the reason on the
  photo card; it names the exact fix. The common one is missing
  photo-cleaning packages: close the app, run `start-windows.bat` again
  with the internet on (it installs and checks them), then reopen.
- **Photo says "Needs your confirmation"** — cleaning only runs on photos
  you own or have permission to reuse. Confirm the photo rights in the
  Images step; until then the app only detects logos and changes nothing.
- **"No logo or watermark found"** — the detector found nothing to clean;
  the photo is used as-is. Very faint or transparent marks can be missed;
  the manual clean tool on the photo card is the backup.
- **Cleaned photo looks smudged where the logo was** — hard marks over
  busy detail can leave a faint trace. Turn on **AI clean** in Settings
  (one-time ~198 MB download) for stronger cleaning, or use the original
  photo — the app always keeps it.
- **AI clean download fails** — check the internet connection and retry in
  Settings; normal (Fast) cleaning keeps working without the AI model.
- **Screenshot reading does nothing** — screenshot text is read on your
  device (phone or browser). Very large screenshots over 15 MB are
  refused; use a smaller screenshot or paste the listing text instead.
