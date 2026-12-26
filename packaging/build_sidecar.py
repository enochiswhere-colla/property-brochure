"""Freeze the Python backend into a standalone `brochure-server` sidecar.

Used identically on Windows/macOS/Linux (locally and in GitHub Actions):
PyInstaller cannot cross-compile, so each OS builds its own sidecar.

Usage:
  python packaging/build_sidecar.py [--out DIR] [--browsers-dir DIR]

Output layout in --out (default packaging/dist-sidecar/):
  brochure-server[.exe]   frozen executable (onedir contents flattened
                          next to it as _internal/ by PyInstaller)
  resources/frontend/dist, resources/templates, resources/browsers

The desktop shell bundles this whole folder; the Linux AppImage/deb
builders reuse it directly.
"""
import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

HIDDEN = [
    "uvicorn.logging", "uvicorn.loops.auto", "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto", "uvicorn.lifespan.on",
    "app.main", "email_validator", "argon2", "jwt", "segno",
    "imagehash", "extruct", "bs4", "lxml.etree", "PIL.Image",
    "cv2", "numpy", "playwright", "alembic", "sqlalchemy.dialects.sqlite",
]
COLLECT_ALL = ["playwright", "cv2", "imagehash", "segno"]
# AI watermark clean: onnxruntime must ship INSIDE the installer --
# a normal user cannot pip install it. Collect it when installed
# (CI installs backend/requirements-optional.txt); local Fast-only
# builds without it still freeze fine.
try:
    import onnxruntime  # noqa: F401
    COLLECT_ALL.append("onnxruntime")
    HIDDEN.append("onnxruntime")
except ImportError:
    print("WARN: onnxruntime not installed; AI clean will be unavailable "
          "in this build (install backend/requirements-optional.txt)")


def run(cmd, **kw):
    print("+", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run(cmd, check=True, **kw)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "packaging" / "dist-sidecar"))
    ap.add_argument("--browsers-dir", default=os.environ.get("PLAYWRIGHT_BROWSERS_PATH", ""))
    ap.add_argument("--skip-browsers", action="store_true",
                    help="do not copy Playwright Chromium into resources")
    args = ap.parse_args()
    out = Path(args.out).resolve()
    work = ROOT / "packaging" / ".pyinstaller-work"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
           "--onedir", "--name", "brochure-server",
           "--distpath", str(work / "dist"), "--workpath", str(work / "build"),
           "--specpath", str(work),
           "--paths", str(ROOT / "backend"),
           "--exclude-module", "pytest", "--exclude-module", "tkinter",
           "--exclude-module", "scipy", "--exclude-module", "uvloop",
           "--exclude-module", "matplotlib", "--exclude-module", "pandas"]
    for h in HIDDEN:
        cmd += ["--hidden-import", h]
    for c in COLLECT_ALL:
        cmd += ["--collect-all", c]
    # Alembic migrations + watermark assets travel inside the frozen app.
    cmd += ["--add-data", f"{ROOT / 'backend' / 'alembic'}{os.pathsep}alembic"]
    cmd += [str(ROOT / "packaging" / "brochure_server.py")]
    run(cmd)

    frozen = work / "dist" / "brochure-server"
    for item in frozen.iterdir():
        dest = out / item.name
        if item.is_dir():
            shutil.copytree(item, dest)
        else:
            shutil.copy2(item, dest)

    resources = out / "resources"
    (resources / "frontend").mkdir(parents=True)
    shutil.copytree(ROOT / "frontend" / "dist", resources / "frontend" / "dist")
    shutil.copytree(ROOT / "templates", resources / "templates",
                    ignore=shutil.ignore_patterns("__pycache__", "*.py"))
    if not args.skip_browsers:
        src = Path(args.browsers_dir) if args.browsers_dir else None
        if src and src.exists():
            # Copy only Chromium (headless shell preferred) to save size.
            dest = resources / "browsers"
            dest.mkdir()
            copied = []
            items = sorted(src.iterdir())
            headless = [i for i in items if i.name.startswith("chromium_headless_shell")]
            for item in (headless or [i for i in items if i.name.startswith("chromium-")]):
                shutil.copytree(item, dest / item.name)
                copied.append(item.name)
            print("Bundled browsers:", copied or "NONE FOUND")
        else:
            print("WARN: no Playwright browsers dir; PDF/link-reading will "
                  "need a browser download on first use.")
    exe = out / ("brochure-server.exe" if sys.platform == "win32" else "brochure-server")
    print(f"Sidecar ready: {exe} ({exe.stat().st_size/1e6:.1f} MB launcher)")
    total = sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
    print(f"Total sidecar folder: {total/1e6:.0f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
