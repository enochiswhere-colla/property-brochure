# What's new in v3.1 — full self-audit, fixes and UI/UX polish

Built and tested on Dean's side; not yet proven on Waleed's PC/phone.

## Look and ease of use
- The whole app now matches the dark professional templates: warm cream background, charcoal-brown text, bronze/brown buttons, gold accents, warm dark mode, matching logo/splash/manifest colours. Forms stay light and readable.
- Language switch (English / اردو) is now on the sign-in screen and the phone header — no need to reach Settings first.
- On phones, the template preview stays visible at the top while choosing a style, and the Next button stays reachable with the reason shown if the permission box is not ticked.
- Dashboard recent brochures open correctly; loading, empty and error states now say the truth; progress bars no longer invent percentages.

## Mistakes found and fixed (audit of every area)
- Password reset could never submit on its two main paths — fixed, with tests.
- Settings could be used to point watermark paths outside the company folder (file deletion risk) — closed.
- AI polish could send the server's API key to a company-chosen address — closed; local addresses blocked except the local provider.
- Known/default secrets are refused and replaced by a generated per-install secret; production cookie flag fixed.
- Withdrawing photo rights now really withdraws them; a replacement "clean original" is checked clean before acceptance; damaged cleans are flagged instead of auto-used.
- Changing photos/profile/branding now invalidates the old PDF instead of serving a stale file.
- Brochures never print the original description with the old agency's contact details.
- Blocked sites are no longer retried with the deep browser; "Read more" clicking only touches safe disclosure controls (app and one-click button).
- Deep-read network data must be same-site with real listing signals and a size cap.
- Price reading anchors to the labelled amount (rent vs maintenance); map coordinates validated.
- Two templates had near-invisible prices — fixed with contrast-tested dark-on-light pills; gallery captions no longer clipped; PDFs embed only the fonts used.
- Installer download names now match what the download page promises, Android build added to the automatic build, release uploads filtered to installers only.
- Release packaging secret sweep broadened and tested with a planted dummy secret; stop script no longer kills other apps on the same port.
- Docs corrected where they overclaimed (offline/PWA, APK names, installer limits).

## Honest limits
- Windows/Mac installers still build through the free GitHub automatic build (one-time connection); not built here.
- Android signed update still needs the original release keystore; test-signed APK needs uninstall-first.
- Real screenshot OCR quality, watermark speed and template look on Waleed's PC/phone remain to be proven by his screenshots.
- Some deep audit items were deferred with reasons in the audit report (hosted multi-user management, backup completeness, measured template pagination).
