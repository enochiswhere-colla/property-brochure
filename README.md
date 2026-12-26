# Real Estate Brochure Generator

Turn a property listing into a professional PDF brochure: paste a listing URL
(or paste text/source, upload a saved page, use the bookmarklet, or enter
details manually) → review the extracted data with sources → confirm branding
changes → pick a template → preview/edit → download PDF/PNG/JPG.

One codebase for Windows, macOS, Linux, Android and iOS browsers. Honest
limits: the phone is a window into the computer running the software —
property data, link reading and PDF making happen there, so the computer
must be on and on the same Wi-Fi. A full installable PWA (offline app
shell) needs HTTPS or localhost; on a plain `http://` home-network address
phones get a Home Screen shortcut, not offline use. See
`docs/MOBILE_INSTALL.md` and `docs/LIMITATIONS.md`.

## Installers (no Python/Node for the receiver)

Release installers are built by GitHub Actions
(`.github/workflows/build-installers.yml`, manual run or `v*` tag) and are
**not** inside this source zip: `PropertyBrochure-windows-setup.exe`,
`PropertyBrochure-macos-intel.dmg`,
`PropertyBrochure-macos-apple-silicon.dmg`,
`PropertyBrochure-linux.AppImage` / `PropertyBrochure-linux.deb`, and
`PropertyBrochure-android.apk`. They are unsigned (Windows SmartScreen /
macOS Gatekeeper will warn), and the Android APK is test-signed because
the original release key is missing, so it will not install over an older
copy — uninstall first. Download page: `download-page/index.html`;
steps: `docs/INSTALLABLE_APP.md`.

## Run it from source (one command)

Windows (no Docker): double-click `start-windows.bat`, then open
http://localhost:8000 (it opens for you). First run needs Python 3.11+
(3.12 recommended). Node is **not** needed when the ready-made screens
(`frontend/dist`) are included, as in the release package; Node 20+ is
only needed to rebuild the screens if that folder is missing. The file
tells you in plain words if something is missing. Stop it with Ctrl+C in
its window or `stop-windows.bat` (which only stops this app, never
another program using port 8000).

Docker:
```bash
docker compose up --build
# open http://localhost:8000
```

No Docker (Python 3.11+; Node 20+ only if `frontend/dist` is missing or
older than the frontend source):
```bash
./scripts/run-local.sh
# open http://localhost:8000
```
Phones: install the Android app — `PropertyBrochure-android.apk` from a
release, or `mobile/brochure-generator.apk` if one is included in this
package (same test-signed build; uninstall any older copy first) — or
open `http://<this-computer-IP>:8000` in the phone browser and Add to
Home Screen. Exact steps and honest offline limits:
`docs/MOBILE_INSTALL.md`.

First run: create your account + organization, set up your company profile,
then Create Brochure.

## Docs
- `docs/INSTALLABLE_APP.md` — installers + download page (simple words)
- `docs/INSTALL.md` — installation from source (local + hosted)
- `docs/MOBILE_INSTALL.md` — Android app (APK) + phone browser install
- `docs/USER_GUIDE.md` / `docs/USER_GUIDE_UR.md` — staff guide (English/Urdu)
- `docs/TROUBLESHOOTING.md`, `docs/BACKUP.md`, `docs/HOSTING.md`
- `docs/TEST_REPORT.md`, `docs/COMPATIBILITY.md`, `docs/LIMITATIONS.md`
- `docs/MASTER_PROMPT.md` — the product specification

Free and open-source stack. No paid API or key is required for any essential
feature; optional AI (Ollama / Hugging Face) is off by default.
