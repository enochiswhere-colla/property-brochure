#!/usr/bin/env python3
"""Build the installable extension zip.

Usage: python3 tools/build_zip.py [output.zip]

Default output: dist/brochure-capture-extension-<version>.zip with a
single top folder `brochure-capture-extension/` inside, so the user
unzips it and points Edge/Chrome "Load unpacked" at that folder.
Only runtime files ship (manifest, src, icons, README) — no tests,
no tools. Timestamps are fixed so rebuilds are byte-identical.
"""
import hashlib
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOP = "brochure-capture-extension"
FIXED_DATE = (2026, 12, 27, 0, 0, 0)


def runtime_files() -> list[Path]:
    files = [ROOT / "manifest.json", ROOT / "README.md"]
    for folder in ("src", "icons"):
        files += sorted(p for p in (ROOT / folder).rglob("*") if p.is_file())
    return files


def main() -> int:
    manifest = json.loads((ROOT / "manifest.json").read_text())
    assert manifest["manifest_version"] == 3, "manifest must be V3"
    version = manifest["version"]
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else (
        ROOT / "dist" / f"brochure-capture-extension-{version}.zip")
    out.parent.mkdir(parents=True, exist_ok=True)
    files = runtime_files()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            arcname = f"{TOP}/{path.relative_to(ROOT).as_posix()}"
            info = zipfile.ZipInfo(arcname, date_time=FIXED_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, path.read_bytes())
    data = out.read_bytes()
    print(f"Extension zip: {out}")
    print(f"Version:  {version}")
    print(f"Files:    {len(files)}")
    for path in files:
        print(f"  {TOP}/{path.relative_to(ROOT).as_posix()}")
    print(f"Size:     {len(data)} bytes")
    print(f"SHA-256:  {hashlib.sha256(data).hexdigest()}")
    print("Install: unzip, then Edge edge://extensions or Chrome "
          "chrome://extensions -> Developer mode -> Load unpacked -> "
          f"choose the {TOP} folder.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
