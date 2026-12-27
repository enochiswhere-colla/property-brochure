# Dean + Seth merge — 2026-12-27

Base: `82abbfd` (Dean Agent A v2 zip). Dean side: `5266224`
(Agent A per-site extension permissions + Dean Agent B `f4d07c2`).
Seth side: `brochure-project-agent-b-v3.4.0.zip` imported as
`seth-agent-b-import` (`5d62599`), then a real 3-way merge — no blind
overwrite. The zip's `backend/data/.app-secret` was excluded and never
copied/committed; `frontend/dist` was rebuilt + stamped here instead
of taking Seth's build.

## Kept from Dean
- Extension per-site permissions (localhost host permissions +
  optional per-site request, activeTab); only version/name taken from
  Seth (3.4.0, "Send page to Brochures").
- `source_merge` shared format incl. `room_label`; merge wiring.
- Screenshot OCR-tab flow with review grid (keep/reject/adjust crop)
  — Seth's auto-add `ScreenshotPhotosPanel` is NOT rendered (duplicate
  entry point, no review); his backend `/api/screenshots/photos`
  endpoint + detector remain available.
- Photo grid (caption/crop/clean/checker) + arrange button; Seth's
  `PhotoArrangePanel` is NOT rendered (would duplicate
  label/cover/order/delete 2–3×); his pure arrange logic/tests remain.
- Brochure within-section pagination (all 15 templates A4/digital/Urdu
  overflow-proven) + render hash export=preview; caption shrink
  instead of ellipsis clamp; title-xlong.
- Speed jobs/queue/cancel, properties page, settings/backups.

## Kept from Seth
- Version 3.4.0 everywhere, stale-dist stamp + rebuild-or-stop
  starters, plain name "Brochures" user-facing (internal app-data
  folder `PropertyBrochure/data` kept so installs are not orphaned).
- Cover invariant in PATCH/reorder (exactly one included main;
  excluding/unsetting promotes next), photo label vocabulary expanded
  to 12 (Seth 11 + Dean `floor_plan`) synced across `label` and
  `room_label` columns/API/source_merge/frontend.
- Rights-ack checkbox gating clean actions, brush mask editor →
  `/clean-mask` (versioned, undo, stale-version 409) as the one brush
  UI; Dean undo-both-ways + before/after + poll timeout/cancel kept.
  Dean `/manual-clean` endpoint remains for compatibility.
- Preview-shell HTML (`build_preview_html` = export + shell),
  template preview endpoint, render progress/cancel wiring,
  export progress/cancel UI, live style preview.
- Screenshot-photo detector endpoint, honest manual completeness.

## Merge fixes found by tests
- Duplicate `applyAutoCleanAll`, duplicate clean imports/pollRef,
  duplicate i18n `resources` (all blocks now spread; Seth screenshot
  keys renamed `screenshotPanel*` to avoid overwriting Dean review
  strings), duplicate image_json label keys (canonical room label).
- `cover_score` -inf for excluded photos broke JSON: clamped finite.
- Expanded labels broke cover-score lookup + label vocabulary tests:
  unified taxonomy everywhere.

## Evidence (dev VM, nothing proven on owner's PC/phone)
- Backend relevant suites: 124 passed (Seth B backend/integration/
  templates + Dean B photos/watermark + pagination/hash + source
  merge + speed/buttons).
- Frontend: 342 passed / 28 files; `npm run build` passes;
  dist stamp check passes (3.4.0).
- Extension: 32 passed; manifest per-site permissions, version 3.4.0.
- No duplicate API routes; app title "Brochures API", version 3.4.0.

## Gaps / not tested
- Owner PC/phone: installer upgrade with new productName, Edge
  extension on real Zameen, screenshot crop quality, watermark AI
  quality/seconds, template look judgement, touch drag.
- In-app visible browser still not built.
- Brush sidecar files (`-brush-v*.jpg`, `-brush.json`) not unlinked
  on transform/delete (orphans only).
- Full backend suite not rerun this merge (relevant suites above).
