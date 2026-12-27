# Property Brochure — desktop app (Tauri shell)

This folder turns Property Brochure into a normal installable app:
double-click the icon, a window opens, no terminal, no browser tab to
manage. It is a thin [Tauri 2](https://v2.tauri.app) shell around the
existing application — no backend, frontend or template code lives here.

## How it works

```
Property Brochure.exe / .app / AppImage
├── desktop shell (this folder, Rust)
│     shows a splash window, starts the engine, then points the
│     window at http://127.0.0.1:<port>
├── brochure-server  (sidecar: backend frozen with PyInstaller,
│     built by packaging/build_sidecar.py)
│     serves the frontend + API, binds 0.0.0.0 preferring port 8000
│     (loopback for this window; LAN so a phone can connect to the PC)
└── resources/
      sidecar/    brochure-server + its PyInstaller _internal/ folder
      frontend/dist/  built web UI
      templates/  brochure templates
      browsers/   Playwright headless Chromium for PDF/link rendering
      models/     preinstalled watermark AI models (LaMa + MI-GAN,
                  fetched + SHA-256 verified at build time by
                  packaging/fetch_models.py; the user never
                  downloads anything)
```

On launch the shell runs:

```
brochure-server --port 0 --data-dir <data> --resource-dir <resources> \
                --ready-file <base>/run/ready.json
```

and waits (up to 120 s) for the ready file
`{"port": N, "url": "http://127.0.0.1:N"}` plus a healthy
`GET /api/health`, then navigates the window to that loopback URL.
The sidecar is frozen with PyInstaller `--onedir`, so it must keep its
`_internal/` folder next to the executable; that is why the whole
`sidecar/` folder is bundled as a resource and spawned from there,
rather than relying only on Tauri's single-file `externalBin` copy
(which is still staged as a fallback). Closing the window kills the
sidecar. Launching the app a second time
focuses the existing window instead of starting a second engine.
Sidecar output and shell events go to `<base>/logs/desktop.log`;
if startup fails, the splash screen says so and names that log file.

## Where user data lives

Everything the user owns (database, uploaded images, generated PDFs,
settings) stays in one per-user folder, never inside the install
directory, so upgrades and uninstalls do not touch it:

| OS      | Data folder |
|---------|-------------|
| Windows | `%APPDATA%\PropertyBrochure\data` |
| macOS   | `~/Library/Application Support/PropertyBrochure/data` |
| Linux   | `~/.local/share/PropertyBrochure/data` |

`logs/` and `run/` sit next to `data/` under the same
`PropertyBrochure` folder.

**Migrating from the old zip install:** if a legacy `./data` or
`backend/data` folder from the previous (start-windows.bat) install
exists, the sidecar is responsible for detecting and migrating/reusing
it into the data folder above on first run — the shell only passes
`--data-dir`. Nothing here deletes the old folder.

## Installers

Built by `.github/workflows/build-installers.yml` (manual dispatch, or
push a `v*` tag to also publish a GitHub Release):

| Platform | File | Notes |
|----------|------|-------|
| Windows x64 | NSIS `.exe` setup | Per-user install (no admin prompt), desktop + Start-menu shortcuts, uninstaller in Settings |
| macOS Apple Silicon | `.dmg` | macos-14 runner |
| Linux x64 | `.AppImage` + `.deb` | deb depends on `libwebkit2gtk-4.1-0`, `libgtk-3-0` |

First release is **unsigned** ($0): Windows SmartScreen will say
"Windows protected your PC" (More info → Run anyway) and macOS
Gatekeeper will block the first open (right-click app → Open). macOS
builds are ad-hoc signed, which Apple Silicon requires to run at all.
Real code signing/notarization can be added later without changing
this layout. On Windows the first launch may also ask to allow the
app through the firewall — that is the LAN listener used for
phone connect-to-PC; allowing it on private networks is enough.

## Building locally (development)

Prerequisites: Rust stable, Node 20, Python 3.12, and the
[Tauri system dependencies](https://v2.tauri.app/start/prerequisites/)
for your OS (Linux: `libwebkit2gtk-4.1-dev` etc. — see the workflow).

```bash
# 1. Frontend (Tauri bundles frontend/dist as a resource)
cd frontend && npm ci && npm run build && cd ..

# 2. Chromium resource (headless shell is enough; backend is headless)
PLAYWRIGHT_BROWSERS_PATH="$PWD/desktop/src-tauri/resources/chromium" \
  python -m playwright install --only-shell chromium

# 3. Watermark AI models (preinstalled in the installer; Tauri
#    bundles desktop/src-tauri/resources/models, so stage them there
#    too or `tauri build` fails on the missing resource folder)
python packaging/fetch_models.py
mkdir -p desktop/src-tauri/resources/models
cp packaging/models/lama_fp32.onnx packaging/models/migan_pipeline_v2.onnx \
   desktop/src-tauri/resources/models/

# 4. Freeze the sidecar and stage it with the target-triple suffix
#    Tauri requires, e.g. binaries/brochure-server-x86_64-pc-windows-msvc.exe,
#    plus the whole onedir folder as resources/sidecar (see the
#    workflow "Stage sidecar" step for the exact commands)
python packaging/build_sidecar.py --skip-browsers --require-models

# 5. Shell
cd desktop && npm install && npx tauri build   # or: npx tauri dev
```

`desktop/scripts/smoke_sidecar.py --sidecar <path>` runs the frozen
sidecar exactly as the shell does and checks `/api/health` and `/`;
CI runs it after every build.

## Layout

- `src/index.html` — splash screen shown until the sidecar is ready
  (the real UI is served by the sidecar; there is no second frontend).
- `src-tauri/src/main.rs` — spawn/wait/navigate/kill, single instance.
- `src-tauri/tauri.conf.json` — product name, identifier
  `app.brochures.desktop`, bundle targets (NSIS/dmg/AppImage/deb),
  `externalBin` sidecar, resource mapping
  (`../../frontend/dist` → `frontend/dist`, `../../templates` →
  `templates`, `resources/chromium` → `browsers`,
  `resources/sidecar` → `sidecar`, `resources/models` → `models`).
- `src-tauri/capabilities/default.json` — core defaults only; the
  webview needs no IPC permissions (spawning happens in Rust, the UI
  talks HTTP to loopback).
- `src-tauri/icons/` — generated from `frontend/public/icons/icon-512.png`.
- `src-tauri/binaries/`, `src-tauri/resources/chromium/`,
  `src-tauri/resources/sidecar/`, `src-tauri/resources/models/` —
  staged at build time, git-ignored.

Note: `app.security.csp` is `null` because the window navigates to the
sidecar's loopback origin, which serves its own headers; the shell
only ever navigates to `http://127.0.0.1:<port>` built from the ready
file, never to a URL taken from it verbatim.
