# SPEED+BUTTONS — 2026-12-27 (branch agent-b-speed)

Audit sections 5–6. Nothing proven on Waleed's PC/phone.

## Done
- Event loop: every async upload endpoint now only reads bytes, then
  runs heavy sync work in the threadpool (`_offload`): logo, photos,
  screenshot OCR, saved-page upload, old-logo upload/extract,
  replace-original, taught marks, restore. Polling/Cancel stay live.
- Background jobs with real progress + cancel: paste, capture,
  screenshots-parse, saved-page upload, screenshot, preview
  (`background: true`; sync response kept for old clients). Inputs are
  stored as files under the org data dir and deleted when the job ends.
  Cancel mid-save removes a half-saved new property; merge targets are
  never deleted.
- Two job lanes (interactive: preview/extract/input/render; heavy:
  clean/AI download), priority inside a lane, `queue_position` on jobs,
  clean-status and AI status. Preview no longer waits behind cleaning.
- Cancel: queued/running clean resets the photo to `none` (no pending
  forever); AI download cancel reports `cancelled`, not `failed`;
  extract/input/preview/render/searching-attempt/OCR all cancellable.
  OCR also has a 3-minute per-screenshot timeout; clean polling stops
  after ~10 minutes with Check again.
- Honest progress: fake 45%/35% bars removed (indeterminate pulse when
  no real number); per-photo save progress replaces stuck 95%;
  XHR upload byte progress for photos and saved-page upload.
- Searching-first link attempt: result reused (no double extraction),
  merge target passed, real progress + Cancel while searching.
- Buttons: Properties card links to a new Properties page (open/delete);
  Images card clearly non-clickable; Add company profile always shown;
  discard/tabs/dropzones/photo actions/steps/back/next guarded while
  busy + generation guard so discard-then-finish cannot resurrect;
  preview/download race guards (sequence + busy); WhatsApp gated on
  attestation like Share; bookmarklet anchor keyboard-focusable.
- Settings quick wins: watermark auto-clean + method preference,
  saved-backups list.

## Honest gaps (not done)
- Settings backend without UI remains: AI provider (deliberately hidden,
  free-only/no provider configured), brand presets, audit log,
  brochure revisions/restore, restore-from-listed-backup (restore by
  file upload exists).
- Render/preview Chromium phase itself has stage progress only
  (20/50/95), no per-page progress; cancel takes effect between phases,
  not mid-Chromium.
- Clean/AI cancel takes effect at the next progress report inside the
  engine, not instantly mid-inference.
- Photo downloads in save_extracted are still sequential and
  rate-limited by design (robots/terms); progress is real per photo.
- One worker per lane: two previews still queue (position shown).
- Upload progress is bytes sent; server processing after upload is the
  job progress. Logo/profile/restore uploads have no progress bar.
