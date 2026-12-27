# Browser extension capture (Edge / Chrome)

Status: built and unit-tested here; **not yet proven on a real Windows PC**
(no real Edge/Zameen run yet — that test closes the claim).
Extension version 3.4.0 (same version as the app), Manifest V3, in `extension/`.
User install/use guide: `extension/README.md` and in the app itself
(Create Brochure → capture tab → “Best photos: add the browser
extension”). This file is the developer/maintainer record.

## Why it exists

On a real Zameen test the bookmarklet delivered details but
**0 photos saved, 3 `canvas_blocked`**: the photo CDN sends no CORS
headers, so page-context `fetch` fails and the canvas is tainted.
An extension with host permissions fetches the gallery photo bytes
from its background worker, where page CORS rules do not apply.

## How it works

```
listing tab (user opened it, clicked the extension)
  content.js: banner -> open app tab -> expand Read-More -> scroll
              (lazy photos) -> pick real gallery photos
  background.js: fetch photo bytes (host permissions, no cookies)
  content.js: window.postMessage({type:'brochure-capture', id, payload},
                                 'http://127.0.0.1:8000')
app tab (existing receiver, frontend/src/lib/repair.ts)
  acks {type:'brochure-capture-ack', id}, queues the payload
  (survives sign-in), opens Create, imports via POST /api/extract/capture
  with the user's own session, lands on Check details (step 1)
```

- **Existing handshake/payload, unchanged.** Same message types, same
  payload shape as the bookmarklet (`source_url, title, html, text,
  image_urls, image_data, photo_failures, captured_at, capture_id`),
  same backend `CaptureIn`. No backend change was needed.
- **No token anywhere.** The extension never reads, stores or sends
  the app password/token; the signed-in app tab imports. This keeps
  the bookmarklet's security rule.
- **Popup-blocker handling.** The click happens in the extension
  popup, not on the page, so `window.open` from the content script
  may be blocked. Flow: try direct `window.open(appUrl,
  'brochureCapture')`; if null, the background worker opens the app
  tab (`chrome.tabs.create`, never popup-blocked, `openerTabId` =
  listing tab) and sets `window.name='brochureCapture'` so the
  content script can find it again with `window.open('',
  'brochureCapture')` for the handshake. Re-posts every 500 ms for
  20 s until ack — success is claimed only on ack from the app
  origin. **This named-window/opener handoff is the main thing the
  real-PC test must prove.** If no ack arrives, a
  `listing-capture.json` file downloads (photos inside it) with a red
  banner + clickable download link — the bookmarklet's fallback, so
  a capture is never silently lost.
- **App address** defaults to `http://127.0.0.1:8000` (the packaged
  server's preferred port), editable in the popup, stored in
  extension storage. Popup pings `GET /api/health` and says plainly
  if the app is not answering.

## Photo selection and caps

Ported from the bookmarklet's proven rules (`extension/src/select.js`,
pure + unit-tested): real photos only — rendered ≥400px wide (or a
large box, or file ≥400px), gallery/main-photo context ranked first,
largest srcset/`data-full` variant per photo, size variants collapsed.
Skipped: icons, logos, sprites, avatars, agent photos, maps, QR
codes, ads, header/footer/sidebar, similar/related-listing cards,
wide-short banners, `.svg`/`.ico`.

Caps (same as bookmarklet): ≤20 photos, ≤5 MB per photo, ≤40 M chars
of data URLs total, ≥400px real width (header-sniffed in
`fetch-photos.js`; backend re-checks dimensions and dedupes on
save), 8 s per photo, batches of 4, HTML ≤1.8 M chars, text ≤300 k.

Honest per-photo failures in `photo_failures` (`{url, reason}`),
shown in the banner count and by the app's existing photo-failure
summary: `http_<status>`, `not_image`, `too_small`, `too_large`,
`timeout`, `fetch_failed`, `total_limit`. `too_small`/`not_image`
links are dropped; other failures keep their link so the app can
still try, with `''` bytes aligned. `image_data[i]` always belongs
to `image_urls[i]`.

## Permissions (honest list)

- `activeTab` + `scripting` — inject the capture script into the tab
  the user clicked on. No always-on content scripts: nothing runs on
  any page until the user clicks.
- `storage` — remember popup language + app address only.
- `host_permissions: http://127.0.0.1/*, http://localhost/*` — the
  local app only (health ping, naming the app tab).
- `optional_host_permissions: http://*/*, https://*/*` — declared but
  NOT granted at install. When the user clicks capture, the popup
  asks for that listing site only (the site + its subdomains, where
  gallery photos usually live, e.g. `https://*.zameen.com/*`), plus
  a non-loopback app origin if configured. The background worker
  fetches photo bytes only from granted origins; a photo on an
  unrelated CDN keeps its link with reason
  `permission_not_granted`. Denying the prompt stops the capture
  with a plain EN/Urdu message. Fetches send no cookies
  (`credentials:'omit'`, `referrerPolicy:'no-referrer'`).

Rules kept: user-open page only; never bypasses logins, CAPTCHAs,
paywalls or site rules (Read-More expansion uses the bookmarklet's
safe list — never form/submit/link buttons); rights gate untouched
(the app's authorization attestation still gates brochure creation;
popup + guide repeat “only capture listings you are allowed to use”).

## Files

```
extension/
  manifest.json          MV3, popup + service worker, permissions above
  README.md              user install/use guide (EN + Urdu summary)
  icons/                 app mark at 16/48/128
  src/select.js          pure photo selection (UMD: content + Node)
  src/payload.js         pure payload/handshake/address validation
  src/fetch-photos.js    background photo fetch + header sniffing
  src/content.js         banner, collect, handshake, fallback file
  src/background.js      inject, open app tab, fetch batches, health ping
  src/popup.html/css/js  one-button popup, EN/Urdu, app address
  test/*.test.js         Node stdlib tests (no dependencies)
  tools/build_zip.py     deterministic installable zip
frontend/src/components/extensionguide.tsx   in-app install guide
frontend/src/lib/i18n.ts                     extGuide* keys (EN + Urdu)
frontend/src/extension-guide.test.tsx        guide tests
```

## Build / package

```bash
cd extension
node --test test/*.test.js        # unit tests
python3 tools/build_zip.py        # dist/brochure-capture-extension-3.4.0.zip
```

The zip contains one top folder `brochure-capture-extension/`
(runtime files only, fixed timestamps → byte-identical rebuilds).
The user unzips it and Load-unpacked that folder (README steps).

Packaging state:

- `scripts/package-release.sh` copies the whole tree, so `extension/`
  ships in the release zip automatically.
- **Windows installer: included** as a Tauri bundle resource
  (`"../../extension": "extension"` in
  `desktop/src-tauri/tauri.conf.json`), matching the in-app guide's
  “the extension folder that came with the app”. Not yet proven in a
  built installer on a real PC.
- **Desktop installer: included.** `desktop/src-tauri/tauri.conf.json`
  bundle resources already ship `"../../extension": "extension"` next
  to `templates` (including `test/` and `tools/`; ~90 KB total). The
  built zip can also be attached to a release for source-zip users.
  The in-app guide says
  “the extension folder that came with the app”, so whichever route
  ships must actually include the folder/zip.

## Gaps / not done

- **Not in the Edge Add-ons or Chrome Web Store** — install is
  Developer mode + Load unpacked, and Developer mode must stay on.
  Store publishing (accounts, review, privacy declarations) is future work. Host access is now
  per-site optional (see Permissions), which store review prefers.
- **Not proven on a real PC/browser yet**: named-window handoff after
  popup-block, Zameen CDN fetch from the worker, banner/popup look in
  Edge, and the full path to Check details with photos saved. Unit
  tests + a jsdom simulation of the content flow pass here; a real
  PC test (same Education Town listing) is the proof.
- Photo CDNs that check the `Referer` header may still refuse
  (`http_403` recorded honestly, link sent). Fix if seen in the wild:
  `declarativeNetRequest` header rule — deliberately not added yet.
- App must be running on this computer (default `127.0.0.1:8000`);
  if the packaged server fell back to another port, set the address
  in the popup. Phone browsers cannot run extensions — phone flow
  unchanged.
- After updating the extension, reload it on the extensions page and
  reload the listing tab (already-injected content script is the old
  code until then).
