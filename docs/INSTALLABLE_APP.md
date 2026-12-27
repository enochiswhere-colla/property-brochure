# Installable app — install & share instructions (Stage 1)

Brochures now installs like a normal app. No Python, no Node.js,
no terminal, no manual setup for the person receiving it. All features
are the same as in the source version (3.4.0).

## Which file for which device

| Device | File |
|---|---|
| Windows PC | `Brochures-windows-setup.exe` |
| Mac (Intel) | `Brochures-macos-intel.dmg` |
| Mac (Apple Silicon M1/M2/M3/M4) | `Brochures-macos-apple-silicon.dmg` |
| Linux | `Brochures-linux.AppImage` or `Brochures-linux.deb` |
| Android phone | `Brochures-android.apk` (connects to the PC app) |
| iPhone | No file — Add to Home Screen from Safari (steps below) |

The download page (`download-page/index.html`) detects the visitor's
device and offers the right file automatically, with all choices listed.

## Install steps (simple words)

**Windows:** double-click the setup file → Next → Install → Finish.
A desktop shortcut and Start-menu entry are created; uninstall from
Windows Settings → Apps. Because this first release is unsigned, Windows
SmartScreen may say "Windows protected your PC" → click **More info** →
**Run anyway**. Allow the firewall prompt so the phone can connect.

**Mac:** open the .dmg, drag Brochures to Applications. First
open: right-click the app → **Open** → **Open** (unsigned first release;
Apple's paid notarization was not used, keeping cost $0).

**Linux AppImage:** right-click → Properties → Allow executing, then
double-click. **Linux .deb:** double-click, or
`sudo apt install ./Brochures-linux.deb`.

**Android:** copy the .apk to the phone and tap it (allow "install from
this source" if asked). **Important:** the original signing key is
missing, so if an old Brochure app is on the phone, uninstall it first —
this loses only the saved PC address/sign-in on the phone; brochures on
the PC are safe. Then open the app, type the address shown by the PC app
(e.g. `192.168.1.5:8000`), phone and PC on the same Wi-Fi.

**iPhone:** PC app running, iPhone on same Wi-Fi → Safari → open
`http://<PC-address>:8000` → Share button → **Add to Home Screen**.
It then opens like an app. Honest limit: over home Wi-Fi it needs the
PC on; full offline behaviour would need paid HTTPS hosting.

## Your data

Accounts, company profile, photos and brochures live in the OS app-data
folder (`PropertyBrochure/data` — that folder name is kept from
older versions so updates never lose existing data), separate from
the app itself.
Updating or reinstalling the app never deletes them. If an old
zip-version `data` folder is found on first run, it is copied in
(original kept). No secret keys are inside the installer; each install
generates its own secret in the data folder.

## Sharing

Send the download page link (or the single correct installer file).
Installers are large (the browser engine for link-reading/PDF is
inside), so share by link/USB rather than chat attachment where possible.

## Building (developer)

- Sidecar (frozen Python): `python packaging/build_sidecar.py`
- Linux AppImage/deb: `python packaging/build_linux.py`
- Windows/macOS/Linux/Android installers: GitHub Actions
  `.github/workflows/build-installers.yml` (manual run, or tag `v*`
  builds a release with only the `Brochures-*` installer files).
  The Android job builds the same test-signed APK described above.
  PyInstaller cannot cross-compile, so each OS builds its own sidecar
  on GitHub's free machines. One-time setup: push this repo to GitHub
  and enable Actions; no secrets needed for unsigned builds.
- Smoke test a packaged build: `python packaging/smoke_packaged.py <url>`
