# Real Estate Brochure Generator — Native Wrapper Feasibility

Phase 7 feasibility record (researched 2026-12-18). Question: after the
installable PWA (v1), is it worth wrapping the same frontend in Tauri
(desktop) and/or Capacitor (mobile)? Short answer: **not for v1; revisit
for Release 1.1 only if store presence or a fully-offline desktop app is a
proven user need.** Details below.

## What a wrapper would and would not change

The product is client + server: extraction, PDF rendering (Chromium),
multi-org data and backups live on the backend. A wrapper around the
frontend alone still needs a reachable server (local LAN or hosted) for
those features — exactly like the PWA. A wrapper only becomes a different
product if the Python backend is bundled on-device (sidecar), which is the
expensive part.

## Option 1 — Tauri (Windows/macOS/Linux; also mobile in Tauri 2)

- Tauri 2 uses the OS webview (WebView2 / WKWebView / WebKitGTK); minimal
  installers can be under 600 KB, framework is free (MIT/Apache-2.0), and
  the existing React/Vite build drops in unchanged.
- **Sidecar route**: bundle the FastAPI backend as an external binary
  (PyInstaller-style) so the desktop app works fully offline with local
  SQLite. Costs: installer grows by the Python runtime + dependencies
  (tens of MB), and PDF rendering still needs a Chromium — bundling
  Playwright's Chromium adds ~150–300 MB per platform or forces a
  first-run download; WeasyPrint fallback avoids Chromium but changes PDF
  fidelity (preview ≠ output risk). Per-OS builds and testing (3 webview
  engines render slightly differently), auto-update signing, and sidecar
  lifecycle/port management are ongoing work.
- **Thin-shell route**: Tauri window pointed at the user's server. Small
  effort (days), but adds little over an installed PWA except a taskbar
  icon and store presence.
- Signing/distribution costs: Apple Developer Program **US$99/year**
  (required for macOS signing/notarization and App Store); Windows
  code-signing certificate or Microsoft Store (individual developer
  account reported free since May 2026; Artifact Signing from ~US$9.99/mo,
  region-limited); Linux distribution is free (AppImage/deb/rpm) but
  fragmented.

## Option 2 — Capacitor (Android/iOS)

- Bundles the web build into a native shell (system WebView), native
  plugins for camera/share/filesystem; Android builds need Android Studio
  toolchain, iOS builds need a Mac with Xcode.
- Benefits over PWA: Play Store / App Store presence, reliable home-screen
  presence on iOS, native share/camera behaviour, push notifications.
- Costs: Google Play developer account **US$25 one-time** (AAB required;
  new personal accounts face closed-testing requirements before production
  release); Apple Developer **US$99/year**; store review cycles, privacy
  declarations, target-API-level upkeep (e.g. Android 16/API 36 from
  Aug 2026), and a second release pipeline to maintain. The app still
  needs the server for extraction/rendering unless heavy logic moves
  on-device, which is out of scope.
- Apple review risk: a thin wrapper around a website can be rejected under
  minimum-functionality guidelines; the offline brochure library, camera
  capture and share features mitigate but do not eliminate this.

## Effort summary (estimates, one developer)

| Route | Initial effort | Ongoing | Cash cost/year |
|---|---|---|---|
| PWA only (v1 plan) | already in scope | one pipeline | $0 |
| Tauri thin shell (desktop) | ~2–5 days + signing setup | per-OS release checks | $99 (Apple) + Windows signing |
| Tauri + Python sidecar (offline desktop) | ~2–4 weeks incl. Chromium/PDF decision | 3-OS build/test matrix, updater | as above |
| Capacitor Android+iOS | ~1–2 weeks + store setup | store policy/API-level upkeep, reviews | $99/yr Apple + $25 once Google |

## Recommendation — go / no-go

- **No-go for v1.** The PWA already installs on all five platforms from one
  codebase, updates instantly, and avoids store fees/review. Wrapper work
  now would steal time from extraction quality and brochure polish, which
  are the product.
- **Revisit in Release 1.1** if either trigger appears: (a) users ask for
  Play/App Store presence or iOS install friction measurably hurts
  adoption → Capacitor; (b) agencies want a single-PC fully-offline
  desktop app with no server to run → Tauri + sidecar, accepting the
  installer size and PDF-engine decision.
- Either way, keep the frontend wrapper-ready: no browser-only APIs without
  feature detection, server URL configurable, offline store abstracted.
