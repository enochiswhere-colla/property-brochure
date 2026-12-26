"""Build Linux .AppImage + .deb from packaging/dist-sidecar/.

The Linux package is the frozen sidecar + resources with a launcher
that starts the server and opens the browser (same UI/features; the
Tauri shell is used on Windows/macOS builds from CI, and can wrap this
same sidecar on Linux too). Data lives in ~/.local/share/PropertyBrochure
so updates never touch user data.

Usage: python packaging/build_linux.py [--out DIR]
Requires: appimagetool on PATH or APPIMAGETOOL env (AppImage only),
dpkg-deb (deb only). Missing tool = that format skipped with a warning.
"""
import argparse
import os
import shutil
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SIDECAR = ROOT / "packaging" / "dist-sidecar"
VERSION = "3.3.0"

DESKTOP = """[Desktop Entry]
Type=Application
Name=Property Brochure
Comment=Turn a property listing into a professional PDF brochure
Exec=property-brochure
Icon=property-brochure
Categories=Office;Graphics;
Terminal=false
"""

LAUNCHER = """#!/bin/sh
# Property Brochure launcher: starts the bundled server, opens browser.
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
    for p in [tree, *tree.rglob("*")]:
        try:
            mode = p.stat().st_mode & ~0o6000  # clear setuid/setgid
            p.chmod(mode | 0o444 | (0o111 if p.is_dir() else 0))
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
        "Architecture: amd64\nMaintainer: Property Brochure\n"
        f"Installed-Size: {size_kb}\n"
        "Description: Turn a property listing into a professional PDF brochure\n"
        " Paste a listing link or text, clean watermarked photos, pick one of\n"
        " 15 templates and download a print-ready PDF. Runs locally; your\n"
        " phone connects to this computer on the same Wi-Fi.\n")
    fix_perms(root)
    for d in [root, control]:
        d.chmod(0o755)
    deb = out / "PropertyBrochure-linux.deb"
    subprocess.run(["dpkg-deb", "--build", "--root-owner-group",
                    "-Zxz", str(root), str(deb)], check=True)
    return deb


def build_appimage(out: Path, stage: Path) -> Path | None:
    tool = os.environ.get("APPIMAGETOOL") or shutil.which("appimagetool")
    if not tool:
        print("WARN: appimagetool missing, skipping .AppImage")
        return None
    appdir = stage / "PropertyBrochure.AppDir"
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
    img = out / "PropertyBrochure-linux.AppImage"
    env = dict(os.environ, ARCH="x86_64")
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
