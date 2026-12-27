# Merging sources + "Extract this page" — design and contract

Agent A (data-extraction track), 2026-12-27. Built: the merge module,
its tests, **and the wiring** — every import route accepts
`merge_into_property_id` ("Add more details to this property" in
Check details; URL job, paste text/HTML, saved-page upload,
screenshots, capture/extension, manual), merges via `save_extracted`,
dedupes photos against the property, and returns a plain EN/Urdu
merge report (added/kept/conflicts/photos/still missing). Designed,
**not built**: the visible in-app browser window (reasons and exact
build steps below). Nothing here is proven on the user's Windows PC
yet.

## 1. The problem this solves

Today every import route creates a **new** property
(`save_extracted` in `backend/app/main.py`): link, capture,
screenshots and manual entry cannot be combined. If the link read
misses the bathrooms and a screenshot has them, the user starts over
or retypes. Merging must be safe enough to trust: adding a second
source can fill gaps and flag disagreements, but must never silently
overwrite what is already there — especially values the user typed or
confirmed.

## 2. Shared format (one shape for every source)

Implemented in `backend/app/source_merge.py`; TypeScript mirror in
`frontend/src/lib/source-merge.ts` (types only — the merge runs once,
in the backend, so rules cannot drift between UI and server).

Methods: `url` (link), `capture` (bookmarklet/extension),
`screenshot` (OCR), `paste`, `upload`, `in_app_browser` (section 5),
`manual`. Aliases already used in the codebase
(`bookmarklet_capture`, `screenshot_ocr`, `paste_html`, …) normalize
to these.

```jsonc
// field — first seven keys are the existing utils.field() shape that
// the Property JSON columns and PATCH endpoint already store;
// "method" and "conflicts" are additive.
{ "value": 27500000, "unit": null, "source": "dom",
  "source_ref": "https://…/listing", "method": "capture",
  "confidence": 0.9, "verified_by_user": false,
  "original_text": "PKR 2.75 Crore",
  "conflicts": [ /* alternative field records that disagree,
                    each with its own source/method/confidence */ ] }

// bundle — one source's whole contribution, normalized
{ "method": "capture", "methods": ["url", "capture"],
  "source_url": "…", "captured_at": "…",
  "fields": { "price_amount": {…field…} },
  "features": [field], "amenities": [field], "nearby": [field],
  "extra_specs": [], "warnings": [],
  "conflicts": [ { "field": "price_amount",
                   "values": ["27500000", "47000000"],
                   "blocking": true, "message": "…" } ],  // existing PDF-gate shape
  "images": [ /* image records, below */ ],
  "previous_branding": {},
  "merge_report": { "added_fields": [], "kept_fields": [],
                    "conflict_fields": [], "added_list_items": 0,
                    "added_images": 0, "duplicate_images": 0,
                    "warnings": [] } }

// image — file/source/type/order/rights survive every merge
{ "id": null, "file_path": null, "original_path": null,
  "thumb_path": null, "source": "capture", "source_url": "https://…",
  "source_site": "zameen.com",          // listing site, not CDN host
  "type": "photo",                      // photo|floor_plan|map|logo|unknown
  "order": 0, "is_main": true, "included": true, "caption": "",
  "width": 0, "height": 0, "bytes": 0,
  "content_hash": "", "phash": "",
  "rights_status": "unknown",           // own|partner|permission|licensed|unknown
  "rights_confirmed_at": null, "rights_confirmed_by": null }
```

A URL-only image honestly has `file_path: null` and
`rights_status: "unknown"` until the photo is saved and the user
confirms rights. Nothing is invented to fill the record.

## 3. Merge rules (`merge_bundles` / `merge_many`)

1. **Never erase.** An incoming empty value is ignored. An incoming
   differing value does not replace the existing primary; it is kept
   in that field's `conflicts` with its provenance, and the field
   appears in the top-level `conflicts`. Blocking fields (price,
   bedrooms, bathrooms, kitchens, floors, parking, lounges, drawing
   rooms, servant rooms, area, covered area, listing ID) keep the
   existing brochure/PDF 409 gate until the user picks in Check
   details. A different `listing_id` also warns in the merge report:
   the sources may be two different listings.
2. **The user outranks extraction.** An incoming verified/manual
   value replaces an *unverified* primary (replaced value preserved
   as an alternative). A verified primary is never replaced; a second
   differing verified value becomes a conflict to pick from.
3. **Agreement is quiet.** Equal values (numeric tolerance: price/
   area within 1%, room counts exact; text case/punctuation-
   insensitive) merge with no conflict; a verified confirmation
   upgrades trust in place and resolves a legacy conflict.
4. **Pairs are atomic.** `area_value`+`area_unit`,
   `covered_area`+unit, latitude+longitude and
   price+currency/period move together and
   compare unit-aware: 5 marla vs 1,361 sq ft is the same area, not
   a conflict, and a merge never leaves a value from one source with
   a unit from another.
5. **Lists union** (features/amenities/nearby by normalized value,
   first provenance kept; extra_specs, warnings, previous_branding
   likewise). Differing descriptions are kept as alternatives without
   a conflict flag (longer/shorter versions of the same text).
6. **Legacy conflicts survive** a merge that does not resolve them;
   only a verified value for that field clears one.
7. **Images** dedupe by content hash → source URL → file path → id.
   Existing images keep file/source/type/order/main/rights exactly;
   new images append after the existing order in incoming order. A
   duplicate may only *complete* a missing file path or *upgrade*
   unconfirmed rights (unknown → permission/own); rights are never
   downgraded and a confirmed rights record is never touched.
8. Inputs are never mutated. `merge_many([link, capture, screenshot,
   manual])` applies sources in order.

Tests: `tests/backend/test_source_merge.py` (20 tests, written first
and seen failing on the missing module, then passing).

## 4. Integration (done 2026-12-27)

`source_merge` is pure (no DB/network/extraction imports), so wiring
it in is small and does not touch extraction/OCR/extension code:

```python
from . import source_merge as sm

# "Add more details to this property" from any route: parse the new
# source exactly as today, then merge instead of creating a property.
existing = sm.normalize_bundle(property_json(db, prop),
                               method="manual")  # stored provenance wins
incoming = sm.normalize_bundle(result, method=method,
                               source_url=source_url)
merged = sm.merge_bundles(existing, incoming)
for key, value in sm.to_property_update(merged).items():
    if key != "source_url" or not prop.source_url:
        setattr(prop, key, value)
# merged["images"]: records with id=None are new photos to save via
# the existing add_image_bytes path (respecting order/type/rights);
# records with an id already exist and must not be re-saved.
db.commit()
return {**property_json(db, prop), "merge_report": merged["merge_report"]}
```

Two one-line follow-ups for the same owner:

- Add `"method"` and `"conflicts"` to the provenance keys kept by
  `PATCH /api/properties/{id}` (today it strips unknown keys, which
  conveniently clears a field's conflicts when the user picks a
  value, but also drops `method` on any edited field).
- Offer the merge target in the UI ("Add to the property I am
  working on") only where a property is already open; a fresh import
  still creates a property as today.

### Interface for Agent B (images / brochure / quality)

- Consume `bundle["images"]` records as-is: `type` separates photos
  from floor plans/maps, `order`/`is_main` are final display order,
  `rights_status: "unknown"` means *not yet confirmed* — do not
  clean/print-gate differently than today.
- The merge record is the pre-save / cross-source shape. After
  saving, `PropertyImage` rows (via `image_json`, with clean/wm
  status) remain authoritative; merge never writes clean state.
- `bundle["conflicts"]` with `blocking: true` must keep stopping
  brochure/PDF creation exactly as today; per-field
  `fields[name].conflicts` gives Check details the alternatives with
  source/method/confidence to show beside each choice.
- B does not need its own merge: if B receives a bundle, fields are
  already reconciled and images already deduped/ordered.

## 5. In-app visible browser: "Extract this page"

### Feasibility in this stack (all free)

| Route | Verdict |
|---|---|
| **Tauri second webview window** | **Feasible, recommended.** Tauri 2 shell already runs the app in an OS webview (WebView2 on Windows, embed-bootstrapper already configured in `tauri.conf.json`); a second `WebviewWindow` showing a public page costs $0 and adds ~nothing to installer size. |
| Playwright headed | Technically possible, wrong tool. The bundled Chromium is the **headless shell** (`playwright install --only-shell`, desktop/README) — it cannot show a window at all. Full Chromium adds roughly 150 MB+ to the installer, opens a separate automation-flagged browser (more likely to be challenged), and races the user for control of the page. |
| `<iframe>` in the app UI | Infeasible: listing sites send `X-Frame-Options`/CSP `frame-ancestors`, and cross-origin DOM is unreadable anyway. |
| Bookmarklet / extension | Already exists / other track. The in-app browser is the same user-opened-page model without leaving the app. |

### Why it is designed here, not built here

- This VM has **no Rust toolchain** (`cargo`/`rustc` absent) and no
  Windows/WebView2, so Rust shell code written here could not be
  compiled or tested at all. Untested shell code risks the working
  installer — the exact failure mode this project keeps paying for.
- `desktop/src-tauri/src/main.rs`, `main.py` and the Create-page UI
  are being edited by other tracks right now; the button, commands
  and endpoint belong in those files.

Built here instead, as the testable backend side of the contract:
`validate_extract_url()` (public http/https only — never `file:`,
loopback, private LAN, or credentials-in-URL, so the extract window
can never read the app's own loopback API or the home network),
`bundle_from_capture_payload()` (capture payload → `in_app_browser`
bundle that merges with section 3), and the `ExtractPagePayload`
TypeScript type. The payload shape is identical to the existing
bookmarklet/extension capture, so parsing reuses the current capture
import unchanged.

### Design (build steps for the shell/backend/UI owners)

1. **Rust (`desktop/src-tauri/src/main.rs`)**: commands
   `open_extract_browser(url)`, `extract_this_page()`,
   `close_extract_browser()`, callable only from the main window.
   The extract window (label `extract-browser`) gets **no Tauri
   capabilities** — arbitrary web pages must never reach IPC; the
   current capability file already scopes permissions to `main`
   only, keep it that way. Add `@tauri-apps/api` to the frontend
   (free) or use the global `window.__TAURI__` bridge; hide the
   button where neither exists (web/Android/iPhone keep
   capture/screenshot/manual).
2. **Navigation guard**: `on_navigation` allows only URLs passing
   the `validate_extract_url` rules (mirror them in Rust); popups
   open in the same window or are blocked; downloads blocked. The
   user browses normally — if they choose to log in or solve a
   CAPTCHA themselves in the visible window, that is their own
   browsing. The app never types credentials, never solves or
   bypasses CAPTCHAs, never crawls, and extracts **only** the
   current page **only** when the user clicks "Extract this page"
   (a button in the main window / extract-window title flow, with
   simple words: "Open the listing. Scroll so photos load. Then
   press Extract this page.").
3. **Returning the page**: on extract, Rust `eval`s one fixed,
   read-only script (outerHTML capped like the capture import,
   visible text, image URLs, title, final URL, timestamp — the
   `ExtractPagePayload` shape). `eval` does not return a value in
   Tauri 2, so the script POSTs the payload to the loopback sidecar
   with a **one-time token**: the authenticated main window first
   requests `POST /api/extract/browser-token` (JWT; token bound to
   user/org and optional merge-target property, single-use, ~2 min
   TTL), passes it through the Rust command, and the script sends it
   as a header to `POST /api/extract/browser-capture`, which
   consumes it and runs the existing `_save_capture` pipeline with
   `method="in_app_browser"` — or merges into the target property
   via section 4. The token lives only in the eval closure, never in
   the DOM; worst case a hostile page replays it to submit its own
   capture once, which is the data it would have submitted anyway.
   (If the pinned Tauri version turns out to expose an eval-with-
   callback API, prefer it and drop the token — verify at build
   time, do not assume.)
4. **Profile/privacy**: give the extract webview its own
   `data_directory` under the app data dir, separate from the main
   app storage, with a "Clear browser data" action that deletes it.
   Cookies from a user-chosen login persist only there; say so in
   simple words next to the button.
5. **Policy stance** stays the shipped one: sites whose terms block
   automated reading (`policy_blocked`) are still never fetched
   automatically; this is the user opening the page themselves and
   pressing extract, the same model as the one-click capture.
   Photo bytes/URLs from the payload go through the existing
   capture photo rules (junk filtering, rights unknown until
   confirmed).
6. **Proof required before calling it done**: on the user's Windows
   PC — open a real listing in the window, extract, correct details
   + real photos land (merged into the open property if chosen),
   a `file:`/loopback URL is refused, closing the window leaves the
   app healthy, and clear-data removes the profile. None of that is
   claimable from this VM.

## 6. Honest status

- Merge module + TS contract + wiring + tests: built and passing
  here (`tests/backend/test_source_merge_wiring.py` combined-input
  story on listing 55038956; `frontend/src/source-merge-wiring.test.tsx`).
  A URL-job bug found on the way (job finished "done" with
  property_id discarded by a refresh) is fixed. Unproven on the
  user's PC/phone.
- In-app browser: feasible via Tauri, designed above, **not built**.
  Playwright-headed and iframe routes are ruled out with reasons.
- Everything remains unproven on the user's PC/phone until tested
  there, as usual.
