"""Stale-screens guard shared by start-windows.bat and scripts/run-local.sh.

The launchers must never silently run an old frontend/dist after the
frontend source (or the app version) has moved on, and must never need
Node.js when the shipped dist is present and fresh.

Stamp: frontend/dist/version.txt, two lines:
  line 1: app version (from frontend/package.json)
  line 2: sha256 of the frontend inputs that decide what dist contains
          (src/, public/, index.html and the build config files;
          test files excluded -- they do not change the screens)

Usage (run from the project root, or pass --root):
  python packaging/frontend_dist_stamp.py check [--root DIR]
  python packaging/frontend_dist_stamp.py write [--root DIR]

check exit codes (launchers branch on these):
  0  fresh: dist present, stamp version+hash match the source.
  3  legacy: dist present and no source file is newer than
     dist/index.html, but there is no version stamp to verify
     (package built before stamps existed). Rebuild if Node is
     available; without Node the launcher may run it with a warning.
  2  stale or missing: rebuild required. Without Node the launcher
     must stop with a plain message, not run stale screens.
write: (re)create dist/version.txt after a successful frontend build.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

STAMP_NAME = "version.txt"
# Files outside src/public that change what a build produces.
INPUT_FILES = [
    "frontend/index.html",
    "frontend/package.json",
    "frontend/package-lock.json",
    "frontend/vite.config.ts",
    "frontend/tailwind.config.js",
    "frontend/postcss.config.js",
    "frontend/tsconfig.json",
]
INPUT_DIRS = ["frontend/src", "frontend/public"]


def _is_test_file(path: Path) -> bool:
    name = path.name
    return (".test." in name or name == "test-setup.ts"
            or name.endswith(".test.tsx"))


def input_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for rel in INPUT_FILES:
        p = root / rel
        if p.is_file():
            files.append(p)
    for rel in INPUT_DIRS:
        base = root / rel
        if base.is_dir():
            files.extend(p for p in base.rglob("*")
                         if p.is_file() and not _is_test_file(p))
    return sorted(files, key=lambda p: p.relative_to(root).as_posix())


def app_version(root: Path) -> str:
    try:
        return str(json.loads(
            (root / "frontend" / "package.json").read_text())["version"])
    except Exception:
        return ""


def source_hash(root: Path) -> str:
    h = hashlib.sha256()
    for p in input_files(root):
        h.update(p.relative_to(root).as_posix().encode())
        h.update(b"\0")
        h.update(p.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def stamp_path(root: Path) -> Path:
    return root / "frontend" / "dist" / STAMP_NAME


def write_stamp(root: Path) -> Path:
    dist = root / "frontend" / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    path = stamp_path(root)
    path.write_text(f"{app_version(root)}\n{source_hash(root)}\n")
    return path


def check(root: Path) -> tuple[int, str]:
    dist_index = root / "frontend" / "dist" / "index.html"
    if not dist_index.is_file():
        return 2, "the ready-made screens folder (frontend/dist) is missing"
    version = app_version(root)
    stamp = stamp_path(root)
    if stamp.is_file():
        lines = stamp.read_text(errors="replace").splitlines()
        stamp_version = lines[0].strip() if lines else ""
        stamp_hash = lines[1].strip() if len(lines) > 1 else ""
        if stamp_version != version:
            return 2, (f"the screens are from version "
                       f"{stamp_version or 'unknown'}, but this copy is "
                       f"version {version}")
        if stamp_hash != source_hash(root):
            return 2, ("the screens were built from older source than "
                       "the copy in this folder")
        return 0, f"screens are up to date (version {version})"
    # No stamp: fall back to timestamps (legacy package).
    dist_mtime = dist_index.stat().st_mtime
    newer = [p for p in input_files(root)
             if p.stat().st_mtime > dist_mtime]
    if newer:
        return 2, ("the screens are older than the source in this "
                   "folder and have no version stamp")
    return 3, ("the screens have no version stamp (older package), "
               "but none of the source is newer than them")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["check", "write"])
    ap.add_argument("--root", default="",
                    help="project root (default: parent of packaging/)")
    args = ap.parse_args()
    root = (Path(args.root).resolve() if args.root
            else Path(__file__).resolve().parent.parent)
    if args.command == "write":
        path = write_stamp(root)
        print(f"Wrote {path} (version {app_version(root)})")
        return 0
    code, reason = check(root)
    print(reason)
    return code


if __name__ == "__main__":
    sys.exit(main())
