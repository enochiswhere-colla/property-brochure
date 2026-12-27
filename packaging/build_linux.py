"""Build Linux .AppImage + .deb from packaging/dist-sidecar/.

The Linux package is the frozen sidecar + resources with a launcher
that starts the server and opens the browser (same UI/features; the
Tauri shell is used on Windows/macOS builds from CI, and can wrap this
same sidecar on Linux too). Data lives in
~/.local/share/PropertyBrochure/data (folder name kept from older
versions so updates keep existing data and never touch user data).

Usage: python packaging/build_linux.py [--out DIR]
Requires: appimagetool on PATH or APPIMAGETOOL env (AppImage only),
dpkg-deb (deb only). Missing tool = that format skipped with a warning.
"""
import argparse
import json
import os
import platform
import shutil
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SIDECAR = ROOT / "packaging" / "dist-sidecar"
# Single source of truth for the version: the Tauri bundle config.
VERSION = json.loads(
    (ROOT / "desktop" / "src-tauri" / "tauri.conf.json").read_text()
)["version"]
_ARCH = {"x86_64": ("amd64", "x86_64"), "amd64": ("amd64", "x86_64"),
         "aarch64": ("arm64", "aarch64"), "arm64": ("arm64", "aarch64")}
DEB_ARCH, APPIMAGE_ARCH = _ARCH.get(platform.machine().lower(),
                                    (platform.machine().lower(),) * 2)

# Internal Linux identifiers (package name, Exec/Icon, lib path,
# .desktop file name) keep the old "property-brochure" spelling on
# purpose: renaming the .deb package would break upgrades from
# existing installs. Only user-facing labels (Name=, output file
# names) use the plain "Brochures" label.
DESKTOP = """[Desktop Entry]
Type=Application
Name=Brochures
Comment=Turn a property listing into a professional PDF brochure
Exec=property-brochure
Icon=property-brochure
Categories=Office;Graphics;
Terminal=false
"""

LAUNCHER = """#!/bin/sh
# Brochures launcher: starts the bundled server, opens browser.
DIR="$(cd "$(dirname "$0")/.." && pwd)"
exec "$DIR/lib/property-brochure/brochure-server" --open-browser "$@"
"""

APPRUN = """#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/lib/property-brochure/brochure-server" --open-browser "$@"
"""


def find_icon() -> Path | None:
    for cand in [ROOT / "frontend" / "dist" / "icons" / "icon-512.png",
                 ROOT / "frontend" / "public" / "icons" / "icon-512.png"]:
        if cand.exists():
            return cand
    icons = sorted((ROOT / "frontend" / "public" / "icons").glob("*.png"))
    return icons[-1] if icons else None


def fix_perms(tree: Path) -> None:
    # Explicit modes: never ship group/world-writable files (the
    # deb installs root-owned), never setuid/setgid.
    for p in [tree, *tree.rglob("*")]:
        try:
            if p.is_dir():
                p.chmod(0o755)
            elif p.stat().st_mode & 0o111:
                p.chmod(0o755)
            else:
                p.chmod(0o644)
        except Exception:
            pass


def stage_app_tree(dest: Path) -> None:
    """dest = usr/ tree containing lib/property-brochure + share files."""
    lib = dest / "lib" / "property-brochure"
    lib.mkdir(parents=True)
    for item in SIDECAR.iterdir():
        if item.is_dir():
            shutil.copytree(item, lib / item.name)
        else:
            shutil.copy2(item, lib / item.name)
    (dest / "bin").mkdir(parents=True, exist_ok=True)
    launcher = dest / "bin" / "property-brochure"
    launcher.write_text(LAUNCHER)
    launcher.chmod(launcher.stat().st_mode | stat.S_IEXEC)
    apps = dest / "share" / "applications"
    apps.mkdir(parents=True, exist_ok=True)
    (apps / "property-brochure.desktop").write_text(DESKTOP)
    icon = find_icon()
    if icon:
        pix = dest / "share" / "pixmaps"
        pix.mkdir(parents=True, exist_ok=True)
        shutil.copy2(icon, pix / "property-brochure.png")
        hicolor = dest / "share" / "icons" / "hicolor" / "512x512" / "apps"
        hicolor.mkdir(parents=True, exist_ok=True)
        shutil.copy2(icon, hicolor / "property-brochure.png")


def build_deb(out: Path, stage: Path) -> Path | None:
    if not shutil.which("dpkg-deb"):
        print("WARN: dpkg-deb missing, skipping .deb")
        return None
    root = stage / "deb-root"
    if root.exists():
        shutil.rmtree(root)
    stage_app_tree(root / "usr")
    control = root / "DEBIAN"
    control.mkdir(parents=True)
    size_kb = sum(p.stat().st_size for p in root.rglob("*") if p.is_file()) // 1024
    (control / "control").write_text(
        "Package: property-brochure\n"
        f"Version: {VERSION}\nSection: office\nPriority: optional\n"
        f"Architecture: {DEB_ARCH}\nMaintainer: Brochures\n"
        # Bundled Chromium + frozen Python runtime libraries; without
        # Depends a clean machine installs a .deb that cannot start.
        "Depends: libc6, libstdc++6, libnss3, libnspr4, libatk1.0-0, "
        "libatk-bridge2.0-0, libcups2, libdrm2, libxkbcommon0, "
        "libxcomposite1, libxdamage1, libxfixes3, libxrandr2, "
        "libgbm1, libasound2, libpango-1.0-0, libcairo2\n"
        f"Installed-Size: {size_kb}\n"
        "Description: Turn a property listing into a professional PDF brochure\n"
        " Paste a listing link or text, clean watermarked photos, pick one of\n"
        " 15 templates and download a print-ready PDF. Runs locally; your\n"
        " phone connects to this computer on the same Wi-Fi.\n")
    fix_perms(root)
    for d in [root, control]:
        d.chmod(0o755)
    deb = out / "Brochures-linux.deb"
    subprocess.run(["dpkg-deb", "--build", "--root-owner-group",
                    "-Zxz", str(root), str(deb)], check=True)
    return deb


def build_appimage(out: Path, stage: Path) -> Path | None:
    tool = os.environ.get("APPIMAGETOOL") or shutil.which("appimagetool")
    if not tool:
        print("WARN: appimagetool missing, skipping .AppImage")
        return None
    appdir = stage / "Brochures.AppDir"
    if appdir.exists():
        shutil.rmtree(appdir)
    stage_app_tree(appdir / "usr")
    apprun = appdir / "AppRun"
    apprun.write_text(APPRUN)
    apprun.chmod(apprun.stat().st_mode | stat.S_IEXEC)
    (appdir / "property-brochure.desktop").write_text(DESKTOP)
    icon = find_icon()
    if icon:
        shutil.copy2(icon, appdir / "property-brochure.png")
    fix_perms(appdir)
    img = out / "Brochures-linux.AppImage"
    env = dict(os.environ, ARCH=APPIMAGE_ARCH)
    subprocess.run([tool, "--no-appstream", str(appdir), str(img)],
                   check=True, env=env)
    img.chmod(img.stat().st_mode | stat.S_IEXEC)
    return img


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT.parent / "brochure-installers"))
    ap.add_argument("--only", choices=["deb", "appimage"], default="")
    args = ap.parse_args()
    if not (SIDECAR / "brochure-server").exists():
        raise SystemExit("Run packaging/build_sidecar.py first")
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    stage = ROOT / "packaging" / ".linux-stage"
    builders = {"deb": (build_deb,), "appimage": (build_appimage,),
                "": (build_deb, build_appimage)}[args.only]
    for builder in builders:
        built = builder(out, stage)
        if built:
            print(f"Built {built} ({built.stat().st_size/1e6:.0f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
