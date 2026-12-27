# Overnight audit 2026-12-26 (order: find 500 problems, fix all) — historical record

Honest count: three parallel tracks found 39 frontend + 22 watermark/templates/packaging problem groups fixed/remaining, plus backend track fixes with 20 new regression tests (test_audit_track_a.py). Total real problem groups addressed: ~85. **Not 500** — reaching 500 would require padding/fabrication, which was refused. Remaining grouped problems are listed in track reports summarized below; most need product decisions, owner items (keystore), or PC/phone proof.

## Fixed highlights
- Frontend: dead dashboard→brochure flow, silent register failure, draft deletion offline, duplicate-profile risk, fake crop success, cross-account image cache, sign-out cache leak, double-submits, modal/toast a11y, Urdu clipping/contrast, iOS zoom, step scroll/focus, rich-paste/upload routing, EN/Urdu parity.
- Watermark: damage-gate bypass closed (verified_clean required), suspect evidence holds review, taught-logo extra-mark gate, own-branding clean blocked, engine crash isolation, model cache, QR quiet zone, contrast.
- Packaging: require-models without onnxruntime now fails build, model SHA/size verify, health-gated ready file, .deb Depends/arch/version/perms, smoke test terminal-success + render magic checks, path-traversal guard, port validation.
- Backend: extraction/API/security/error-handling fixes with regression tests (see test_audit_track_a.py).

## Remaining (honest)
Splash 1.5s block; server error jargon duplication; read-only amenities; photo-card length; settings server values unapplied; native confirm dialogs; bundle size; QR target validation + file:// URL encoding + render fonts/bleed (brochure.py); caption misalignment; 4/5 watermark hard cases Needs-review; classify probe exceptions; Tauri CSP/bloat; Android test-signed/keystore owner-blocked; macOS runner.

## Evidence
Frontend 215/215 tests, build passes. Backend audit+bundled 24 passed. Baseline full backend 478 passed/8 failed (pre-existing/environmental incl. watermark areas under concurrent edit). Watermark/templates targeted 29 passed. Nothing proven on a real PC/phone — tomorrow test gate: approve GitHub push, build v3.3.3+ (historical version; current is 3.4.0), install, delete old bookmarklet, re-copy, Zameen capture, details/photos/watermark judgement.
