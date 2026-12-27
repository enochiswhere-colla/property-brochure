# Agent B gap audit — 2026-12-27, commit 82abbfd (read-only)

Nothing proven on Waleed's PC/phone. Seth proposed Agent B; no code edited.

## Headline
Screenshot-photo extraction does not exist (OCR text only). Arranging is
manual-only (no labels/cover scoring/sharpest dedupe). Watermark rights/
original pass; brush absent, undo/before-after partial. Templates distinct
and preview changes, but long text provably clips and export can differ
from preview. Heavy work is not consistently background+progress+cancel;
event-loop blocking is the worst frozen-screen risk. Buttons: no fake/
empty buttons found, but several unguarded/missing-UI gaps.

## 1. Photos from screenshots — FAIL (absent)
- Detect/crop: Fail. Frontend sends OCR texts only (`ocr.tsx:34,300`,
  `Create.tsx:100`); `ScreenshotsIn` has no image field (`main.py:552`);
  extractors hard-code `"images": []` (`extraction.py:3875,3909`);
  screenshot files discarded after OCR.
- Drop buttons/maps/ads/avatars/text: Fail for screenshots (junk filters
  exist only for URL/DOM photos, `extraction.py:1740-1805`; gallery
  screenshot treated "honestly empty", photos thrown away).
- Adjust crop: Fail in screenshot flow; Pass generically (Cropper
  `Create.tsx:487` → transform `main.py:3017`). Crop state not reset
  between photos (`Create.tsx:64,398`); no re-crop from original UI.
Fix: send screenshot files/crops; new detector (contours, reject OCR
boxes/UI/maps/avatars/ads, confidence→review); save via add_image_bytes
source=screenshot rights=unknown with bbox; review grid reusing Cropper.

## 2. Arranging — mostly FAIL
- Dedupe keep sharpest: Fail. Embedded keeps larger-area (`main.py:1144`),
  URL first-wins (`main.py:1503`), manual duplicates kept+warned
  (`main.py:1597`), merge exact-only (`source_merge.py:281`).
  `blur_score` (`images.py:23`) never used for selection.
- Room labels: Fail absent. No label column (`models.py:82`), no
  classifier; only floor-plan caption (`main.py:1508`).
- Cover: auto Fail (first/largest becomes main `main.py:1608,1159`);
  manual Main button Pass (`Create.tsx:396`).
- Auto order: Fail (insertion; embedded largest-first destroys gallery
  sequence `main.py:1159`).
- Drag reorder: Pass code (`Create.tsx:386,214`, `main.py:3000`);
  real gesture Not tested; filtered-list index caveat.
- Relabel: Fail structured; free-text caption only (`Create.tsx:394`).
Fix: label enum+confidence schema/migration; classifier default other;
phash-cluster dedupe scoring blur+area transferring main/caption/label;
cover score front+sharp+area+aspect; label-rank order + manual-order
flag; label dropdown EN/Urdu separate from caption.

## 3. Watermark — mixed
- Rights: Pass (selector, unknown=detection-only, 409 re-check,
  revoke un-accepts; caveat un-tick attestation doesn't revoke server).
- Before/after: Fail stale after re-clean (constant cleaned URL +
  AuthImg forever cache, no cacheKey); before uncropped vs after cropped.
- Undo: Fail partial (Use original only when flagged, not when cleaned;
  no Use cleaned from kept_original). Endpoint exists, UI hides it.
- Manual brush: Fail absent ("fully automatic" `watermark_service.py:3`).
- Original kept: Pass.
- Reliability: Fail races (rights read once at job start, mid-job revoke/
  keep overwritten; cancel leaves cleaning→poll forever; duplicate
  enqueue stale). Gates themselves strong (confidence+verified+damage,
  damaged unusable, print warnings).
- Quality/seconds bundled AI: Not tested here/PC.
Fix: versioned URLs, working-file compare, undo both states, brush
canvas+rights-gated manual clean endpoint, re-check rights/choice before
commit, cancel resets status, poll timeout.

## 4. Brochure — mixed
- 15 distinct: Pass checks (7 structures, 15 page-2, 9 light/6 dark);
  owner look judgement Not tested.
- Preview changes: Pass (`Create.tsx:243`).
- Export=preview: Fail guarantee (download re-renders; stale key uses
  JSON length+ids only `Create.tsx:281`; PDF vs PNG different paths).
- All slides: Pass.
- Long text overflow: Fail proven Chromium probe 4 templates: 4500-char
  description clipped 630-1080px, 60 features 789-1607px, long specs/
  address worse; pagination splits between sections only
  (`brochure.py:1182`), pages overflow:hidden.
Fix: render hash stored with preview, reuse/warn on change; paginate
within sections, cap/shrink title/address, rendered-overflow tests all
15 templates A4/digital/Urdu.

## 5. Speed — FAIL
- URL job progress/cancel Partial (photo phase stuck 95%, sequential
  downloads rate-limited).
- Blocked-link searching attempt Fail: full extraction no progress/cancel
  then Create re-submits; merge mode omits merge_into (separate property).
- Watermark clean Fail cancel/queue (job_id discarded, per-photo polls).
- Preview Fail: synchronous Chromium, fake 45%, 1-thread unbounded queue.
- OCR Partial: progress yes, cancel/timeout no, preprocess main thread.
- Paste/capture/upload/screenshots-parse Fail synchronous, fake progress.
- Uploads Fail no progress. Event-loop blocking Fail worst: heavy sync
  in async endpoints (upload_logo, server OCR, extract_upload,
  upload_images, replace, restore…) blocks polling/cancel.
- Job queue Fail: one FIFO thread, no priority/position; queued-clean
  cancel leaves pending forever.
Fix priority: threadpool/jobs for async heavy bodies; preview+paste+
capture as jobs; queue position+priority; cancel clean/AI/OCR/download;
per-photo save progress; XHR upload progress; remove fake bars.

## 6. Every button — PASS wiring, gaps remain
145 buttons inventoried across Shell/Auth/Dashboard/Templates/Brochures/
Profile/Settings/Setup/Create; no empty onClick/href="#" fake buttons.
Gaps: stat cards look clickable aren't; no properties list/delete;
Add-profile only when >1 profile (`Pages.tsx:148`); settings backend
without UI (watermark prefs, AI provider, backups list/restore, presets,
audit, revisions); bookmarklet keyboard-dead; WhatsApp always enabled;
unguarded buttons during busy (tabs, dropzone, photo actions, discard —
discard-then-finish resurrects property); preview/download races.
Coverage: 270 frontend its, zero cancel tests, no queue/upload-progress/
OCR-cancel/event-loop/double-extraction tests.

## Tests run this audit
Frontend targeted 12 + 29 + 38 passed; backend screenshots 23 pass/1
skip, template/watermark selected 18 pass, progress/blocked 10 pass.
Not tested: PC/phone, real Zameen capture/photos, bundled-AI quality/
seconds, template judgement, drag gesture, Urdu/digital overflow.
