#!/usr/bin/env python3
"""Restore binary build assets (fonts, icons, thumbnails, OCR data).

The GitHub snapshot push used to publish this repository only carries
UTF-8 text, so the exact binary assets are stored base64-encoded under
assets/parts/ with a SHA-256 manifest (assets/binary-assets.json).
CI runs this script right after checkout, before any build step, to
reconstruct the original files byte-for-byte. Safe to re-run: files
that already match their checksum are left untouched.
"""
import base64
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "assets" / "binary-assets.json"


def main() -> int:
    if not MANIFEST.exists():
        print("No assets/binary-assets.json; nothing to restore.")
        return 0
    entries = json.loads(MANIFEST.read_text(encoding="utf-8"))["files"]
    restored = skipped = 0
    for entry in entries:
        # Manifest paths must stay inside the repo: a corrupted or
        # tampered manifest must not write outside the checkout.
        dest = (ROOT / entry["path"]).resolve()
        if ROOT.resolve() not in dest.parents:
            print(f"::error::asset path escapes repo: {entry['path']}")
            return 1
        for part in entry["parts"]:
            if ROOT.resolve() not in (ROOT / part).resolve().parents:
                print(f"::error::asset part escapes repo: {part}")
                return 1
        if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest() == entry["sha256"]:
            skipped += 1
            continue
        encoded = "".join(
            (ROOT / part).read_text(encoding="utf-8") for part in entry["parts"]
        )
        data = base64.b64decode(encoded)
        digest = hashlib.sha256(data).hexdigest()
        if digest != entry["sha256"]:
            print(f"::error::checksum mismatch restoring {entry['path']}")
            return 1
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(dest)
        restored += 1
    print(f"Binary assets: {restored} restored, {skipped} already present.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
