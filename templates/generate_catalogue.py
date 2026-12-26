#!/usr/bin/env python3
"""Generate templates/meta.json and templates/fonts/manifest.json from the
code catalogue (backend/app/brochure.py) — the single source of truth.
Run after changing BUILTIN_TEMPLATES or FONT_MANIFEST:
    python3 templates/generate_catalogue.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app import brochure as B  # noqa: E402


def main() -> int:
    meta = [B.template_meta(t) for t in B.BUILTIN_TEMPLATES]
    (ROOT / "templates" / "meta.json").write_text(
        json.dumps(meta, indent=1, ensure_ascii=False) + "\n")
    (ROOT / "templates" / "fonts" / "manifest.json").write_text(
        json.dumps(B.FONT_MANIFEST, indent=1, ensure_ascii=False) + "\n")
    print(f"meta.json: {len(meta)} templates; "
          f"fonts/manifest.json: {len(B.FONT_MANIFEST)} faces")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
