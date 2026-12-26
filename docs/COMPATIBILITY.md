# Real Estate Brochure Generator — Compatibility Matrix

| Platform | Browser | Install | Offline | PDF download | Status |
|---|---|---|---|---|---|
| Linux (this machine) | Chromium headless | n/a | SW logic tested by unit/smoke only | Tested (API + render) | Tested (partial) |
| Windows | Chrome/Edge | PWA prompt implemented | Implemented | Implemented | UNTESTED |
| macOS | Chrome/Safari | PWA/Add to Dock implemented | Implemented | Implemented | UNTESTED |
| Linux desktop | Chrome/Firefox | Implemented | Implemented | Implemented | UNTESTED |
| Android | Chrome | Install prompt + share target implemented | Implemented | Implemented | UNTESTED |
| iOS | Safari | Manual Add to Home Screen instructions (Apple limitation: no install prompt, restricted storage/background) | Implemented within iOS limits | Implemented | UNTESTED |

Honest note: only headless Chromium on Linux was available during the build.
No physical-device compatibility is claimed. PWA install/service-worker
features require HTTPS or localhost; plain LAN HTTP limits install.
