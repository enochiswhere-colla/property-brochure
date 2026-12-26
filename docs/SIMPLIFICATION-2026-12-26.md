# Simplification + preinstalled AI models — 2026-12-26

Owner order: watermark AI must already be installed inside the
software, remove watermark automatically, no separate download;
remove other complexities found in testing before GitHub push.

## Done in this change
- LaMa (208 MB, Apache-2.0) + MI-GAN (28 MB, MIT) fetched and
  SHA-256-verified at CI build time (`packaging/fetch_models.py`,
  cached in Actions), bundled as Tauri `models` resource and in the
  frozen sidecar `resources/models`. Never committed to git.
- App resolves bundled models first; data-dir copy is only a repair
  fallback. Corrupt/missing bundled model falls back honestly,
  never labelled clean.
- AI download card hidden entirely when models ready (normal
  installed case); setup endpoint is a no-op when ready.
- Plain words: Bookmarklet -> "Send open page", Paste listing URL
  -> "Paste property link", Upload HTML file -> "Upload saved
  page", Enter manually -> "Enter by hand", Templates/Styles ->
  "Designs", offline message plain. All `pip install` /
  `start-windows.bat` / server wording removed from user messages
  (EN + Urdu): now "close and reopen; if it still fails, reinstall".

## Audit findings kept for next round (not removed, with reason)
Full 28-item audit: biggest remaining are Step-2 giant scroll
(details+photos+company), 11 duplicate entry buttons, per-photo
control stack, 19 field cards with confidence %, design-step
overload, phone IP typing, settings advanced AI provider.
Kept untouched this round because each touches job/rights/draft
flow and needs its own tested change; rights gate and
Needs-review honesty must never be simplified away.
