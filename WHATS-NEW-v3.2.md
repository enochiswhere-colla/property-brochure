# What's new in v3.2

Fix round before owner testing. Everything below was tested on the
development machine only; it is **not yet proven on the owner's PC or
phone**. No literal completeness claim is made.

## Watermark auto-clean restored

Root causes found and fixed (the v3.1 verified-clean/damage gate itself
was not weakened — genuinely damaging cleans were fixed at the
detection/mask/route level):

- Scene shapes (sun disc, cloud) were verified as corner badges and
  repainted. Opaque badge detection now requires lettering/marks, and
  a solid shape with no glyphs is scene, not a plate.
- Opaque plate/strip bodies (corner badge, bottom banner) were shrunk
  away by alpha-evidence mask refinement, leaving the plate behind.
  Confirmed plates now survive refinement, dark-detail protection and
  recomposite, and the damage gate judges reconstruction inside an
  opaque plate as reconstruction, not invented detail.
- A diagonal-band region could evict the verified banner strip region
  during region merging; fill-box plates/strips are now protected, and
  band masks are pixel-trimmed to the plate when a plate is confirmed.
- Suspect whiteness far from any confirmed detection (a white cloud
  opposite a corner badge) was repainted; suspect pixels may now only
  extend a confirmed detection.
- Weak-probe scene-architecture regions (sun, whole house at
  downscale) blocked a clean verdict forever; sub-threshold
  architecture verdicts no longer do. Strong weak hits still force
  manual review — never a false clean.
- A confident detection whose regions cannot be verified as overlay
  (diagonal text) now produces a cleaned candidate for human review
  when rights allow, instead of a bare flag with nothing to accept.
  The verified-clean + damage gate still decides auto-accept.
- Without the AI model, translucent diagonal text and compact logos
  now try an alpha-deblend candidate (scene the model cannot explain
  stays untouched) instead of only Telea smearing. The best attempt is
  kept; a worse retry never replaces it.
- Strong diagonal bands skip the large-logo pass (tighter stroke mask,
  much faster detection); a missed second mark is caught by the
  remnant/outside gate and flagged.
- Compact centre logo plus false scene components (the owner's sample
  photo) no longer counts as "scattered tiled text", so alpha
  shrink/refine trims the scene components; far minor components are
  dropped when one dominant mark component exists.

Measured on the development VM (throttled, slower than a typical PC),
detect + clean total: corner badge ~11s, banner ~21s, diagonal ~22s,
sample photo ~7s without AI. Seconds per photo on the owner's PC
still need owner proof.

Sample photo (white-on-white centre logo): with AI models present the
cleaned candidate is visually clean (logo gone, door handle and plate
preserved) but the ghost metric still holds it for human review
(confidence 0.596, flagged, not auto-accepted). Without AI the
deblend candidate leaves a faint outline and is also flagged. Neither
is silently used. This is honest flagging, not a false clean, but
auto-accept for this photo is not yet achieved.

## Bookmarklet capture handoff

The one-click capture bookmarklet no longer assumes the first
`postMessage` landed. It re-posts until the app tab acknowledges
(up to ~20 seconds), and only then falls back to downloading
`listing-capture.json`. The app validates the sender origin against
the capture's source URL origin, acknowledges, and de-duplicates
re-posts so a capture imports once. While the app is busy it does not
acknowledge, so the bookmarklet keeps retrying and eventually falls
back to the file instead of losing the capture with a false success.

## Extraction and parser

- Description text in a plain labelled div (no `<p>`) is now found,
  verbatim only, with guards against similar-listings blocks, spec
  grids, navigation and agent/contact chrome. No text is invented.
- Category "Plots" normalises to "plot" (bedrooms no longer reported
  missing for plots).
- Roman Urdu: `baraye farokht` = sale, `baraye kiraya` = rent,
  `Manzil` floors, `rupay` currency.

## Versions

All components aligned to 3.2.0 (backend, frontend, desktop/Tauri,
Linux packaging, Android shell 3.2). The Linux installers and APK in
the installers folder are still v3.0-era builds and were **not**
rebuilt in this round; the phone shell connects to the PC, so the
v3.2 interface is served by the PC software in this zip.
