# What's new in v3.3

v3.3 supersedes v3.2. Do not install v3.2 — its sample clean still showed
the watermark outline.

## Watermark cleaning fixes

- **Centre logo detection restored.** A v3.2 change treated ordinary
  "logo" regions as solid plates and skipped the large-logo pass, so the
  centre logo on the owner's sample photo was missed. Only true solid
  plates (corner badges / banners) count as plates again.
- **AI model download is now one obvious step.** The Photos step shows a
  "Photo cleaning — AI model" card. One click downloads both free models
  (LaMa + MI-GAN, about 225 MB total) with a progress bar; after that,
  cleaning works offline. Before, setup downloaded only one model and
  the card was hidden in Settings.
- **Hard logos use the strong engine first.** LaMa / wide-mask LaMa (the
  owner-approved v7 standard) now run before MI-GAN, and large masks no
  longer lose the wide-mask engine.
- **No false "cleaned".** A photo is only auto-accepted when the mark
  area actually changed and the alpha-overlay remnant is gone. Detector
  silence alone never verifies a clean. Without the AI model, a hard
  white-on-white logo that still shows a faint outline is flagged
  "Needs review" — never presented as cleaned.
- **Deblend no longer copies watermark pixels back.** Excluded pixels
  are filled, the fit is seeded from mask refinement, and a gate-failing
  deblend never pre-empts the AI engines.

## Honest limits (tested on Dean's machine only, not yet on your PC)

- On the owner's sample photo with the AI model downloaded, the logo is
  totally removed in the automated route (handle/fixtures preserved,
  ghost-stretch check clean). The safety gate still flags it for review
  (ghost metric 0.058 vs 0.05 limit), so press "Use cleaned" after
  looking at it. Your judgement closes this claim.
- Without the AI model the sample outline remains and is flagged.
  Download the model once, then press Clean again on flagged photos.
- Five extra hard cases (white-on-white centre, logo over detail,
  diagonal tiled text, faint badge, dark-on-dark) are all honestly
  flagged Needs-review; none is false-cleaned. Removal improved on the
  white-on-white centre case; the other four still need work.
- Cleaning took tens of seconds per photo on Dean's throttled machine.
  The "some seconds" speed rule is not yet proven on your PC.
- Windows/Mac installers still need the one-time GitHub step. The
  Android test app is the previous shell (uninstall the old app first);
  it connects to the PC software as before.
