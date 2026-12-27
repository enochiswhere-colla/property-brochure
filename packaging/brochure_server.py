"""Frozen sidecar entrypoint for the installable desktop app.

Runs the existing FastAPI backend unchanged. The desktop shell (Tauri)
spawns this executable, waits for the ready-file, then opens its webview
at the reported URL. It can also run standalone (Linux AppImage/deb
launcher, or `--open-browser`).

Contract:
  brochure-server [--port N] [--host H] [--data-dir PATH]
                  [--resource-dir PATH] [--ready-file PATH]
                  [--open-browser]

- Port: prefers 8000 (phone bookmarklet/app expectations), falls back to
  a free port; --port 0 means "8000 if free, else any free port".
- Data dir default: OS app-data folder /PropertyBrochure/data (folder
  name kept from older versions so updates keep existing data), separate
  from the app so updates never touch user data. If that folder is new
  and a legacy data folder (./data, <exe>/data, backend/data) containing
  a database exists, it is copied (never moved/deleted) on first run.
- Resource dir default: <exe dir>/resources when frozen, else repo root.
  Expected layout: frontend/dist, templates, browsers/ (Playwright
  Chromium). Missing pieces degrade honestly via existing app behaviour.
- Ready file: JSON {"port": N, "url": "http://127.0.0.1:N", "lan_url": ...}
  written once /api/health answers.
- No secrets are bundled: the per-install secret is generated in the
  data folder by existing config code.
"""
import argparse
import json
import os
import shutil
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path


def default_data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    # Folder name kept from older versions on purpose: changing it
    # would orphan existing installs' data on update. It is an
    # internal path, not a user-facing product name. The desktop
    # shell (desktop/src-tauri/src/main.rs) uses the same folder.
    return base / "PropertyBrochure" / "data"


def default_resource_dir() -> Path:
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        for cand in (exe_dir / "resources", exe_dir.parent / "resources", exe_dir):
            if (cand / "templates").exists() or (cand / "frontend").exists():
                return cand
        return exe_dir / "resources"
    return Path(__file__).resolve().parent.parent


def migrate_legacy_data(data_dir: Path) -> None:
    """Copy a pre-installer data folder into the app-data folder once."""
    if (data_dir / "brochure.db").exists() or any(data_dir.glob("*.db")):
        return
    exe_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path.cwd()
    candidates = [Path.cwd() / "data", exe_dir / "data", exe_dir.parent / "data",
                  Path(__file__).resolve().parent.parent / "backend" / "data",
                  Path(__file__).resolve().parent.parent / "data"]
    for cand in candidates:
        try:
            if cand.resolve() == data_dir.resolve():
                continue
        except Exception:
            continue
        if cand.is_dir() and any(cand.glob("*.db")):
            data_dir.mkdir(parents=True, exist_ok=True)
            for item in cand.iterdir():
                dest = data_dir / item.name
                if dest.exists():
                    continue
                if item.is_dir():
                    shutil.copytree(item, dest)
                else:
                    shutil.copy2(item, dest)
            print(f"Migrated existing data from {cand} to {data_dir} (copy; original kept)")
            return


def pick_port(requested: int, host: str) -> int:
    candidates = [requested] if requested else [8000, 0]
    for port in candidates:
        with socket.socket() as s:
            try:
                s.bind((host, port))
                return s.getsockname()[1]
            except OSError:
                continue
    with socket.socket() as s:
        s.bind((host, 0))
        return s.getsockname()[1]


def lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def announce_ready(port: int, ready_file: str, open_browser: bool) -> None:
    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 120
    healthy = False
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url + "/api/health", timeout=2) as r:
                if r.status == 200:
                    healthy = True
                    break
        except Exception:
            time.sleep(0.4)
    if not healthy:
        # Never write a ready file (or open a browser) for a server
        # that did not answer: the desktop shell and smoke scripts
        # treat the ready file as proof the engine is up.
        print(f"Brochures did not become healthy at {url} "
              "within 120s; not signalling ready.", flush=True)
        return
    info = {"port": port, "url": url, "lan_url": f"http://{lan_ip()}:{port}"}
    print(f"Brochures running at {url}  (phone: {info['lan_url']})", flush=True)
    if ready_file:
        p = Path(ready_file)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(info))
        tmp.replace(p)  # atomic: readers never see partial JSON
    if open_browser:
        webbrowser.open(url)


def main() -> int:
    ap = argparse.ArgumentParser(prog="brochure-server")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--data-dir", default="")
    ap.add_argument("--resource-dir", default="")
    ap.add_argument("--ready-file", default="")
    ap.add_argument("--open-browser", action="store_true")
    args = ap.parse_args()

    data_dir = Path(args.data_dir).expanduser() if args.data_dir else default_data_dir()
    resource_dir = Path(args.resource_dir).expanduser() if args.resource_dir else default_resource_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    migrate_legacy_data(data_dir)

    os.environ["BROCHURE_DATA_DIR"] = str(data_dir)
    templates = resource_dir / "templates"
    if templates.exists():
        os.environ["BROCHURE_TEMPLATES_DIR"] = str(templates)
    dist = resource_dir / "frontend" / "dist"
    if (dist / "index.html").exists():
        os.environ["BROCHURE_FRONTEND_DIST"] = str(dist)
    os.environ["BROCHURE_RESOURCE_DIR"] = str(resource_dir)
    models = resource_dir / "models"
    if models.exists():
        os.environ["BROCHURE_BUNDLED_MODEL_DIR"] = str(models)
    browsers = resource_dir / "browsers"
    if browsers.exists():
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers)
    os.environ.setdefault("BROCHURE_ENV", "prod")

    # Make backend importable when running from source (frozen builds
    # bundle the package, so this is a no-op there).
    backend = Path(__file__).resolve().parent.parent / "backend"
    if backend.exists() and str(backend) not in sys.path:
        sys.path.insert(0, str(backend))

    port = pick_port(args.port, args.host)
    threading.Thread(target=announce_ready,
                     args=(port, args.ready_file, args.open_browser),
                     daemon=True).start()

    import uvicorn
    from app.main import app
    uvicorn.run(app, host=args.host, port=port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
