#!/usr/bin/env python3
"""Smoke-test the frozen brochure-server sidecar exactly as the desktop
shell launches it: temp data dir, assembled resource dir, ready file,
then GET /api/health and GET / must both answer 200.

Usage:
    python desktop/scripts/smoke_sidecar.py \
        --sidecar desktop/src-tauri/binaries/brochure-server-<triple>[.exe]

Run from the repository root after building the frontend, staging
Chromium into desktop/src-tauri/resources/chromium and freezing the
sidecar. Exits non-zero (with the sidecar's output) on any failure.
Standard library only.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
READY_TIMEOUT_S = 120


def link_or_copy(src: str, dst: str) -> str:
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)
    return dst


def assemble_resource_dir(dest: Path) -> None:
    """Mirror the bundled layout: frontend/dist, templates/, browsers/."""
    frontend = REPO / "frontend" / "dist"
    if not (frontend / "index.html").exists():
        sys.exit(f"frontend build missing: {frontend}/index.html (run npm run build in frontend/)")
    (dest / "frontend").mkdir()
    shutil.copytree(frontend, dest / "frontend" / "dist", copy_function=link_or_copy)
    shutil.copytree(
        REPO / "templates",
        dest / "templates",
        copy_function=link_or_copy,
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    chromium = REPO / "desktop" / "src-tauri" / "resources" / "chromium"
    if chromium.is_dir() and any(chromium.iterdir()):
        shutil.copytree(chromium, dest / "browsers", copy_function=link_or_copy)
    else:
        (dest / "browsers").mkdir(parents=True)
        print("WARNING: no staged Chromium; PDF/link rendering not exercised")
    # Preinstalled watermark AI models, staged exactly as the
    # installer bundles them (Tauri resource "models"). Without
    # this the smoke run never exercises the bundled-model path.
    for cand in (REPO / "desktop" / "src-tauri" / "resources" / "models",
                 REPO / "packaging" / "models"):
        if cand.is_dir() and (cand / "lama_fp32.onnx").exists() \
                and (cand / "migan_pipeline_v2.onnx").exists():
            shutil.copytree(cand, dest / "models",
                            copy_function=link_or_copy)
            print(f"Bundled AI models staged from {cand}")
            break
    else:
        print("WARNING: no staged AI models; bundled-model path "
              "not exercised (run packaging/fetch_models.py)")


def get(url: str) -> int:
    with urllib.request.urlopen(url, timeout=10) as resp:
        resp.read(512)
        return resp.status


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sidecar", required=True, help="path to the frozen brochure-server")
    args = parser.parse_args()
    sidecar = Path(args.sidecar).resolve()
    if not sidecar.is_file():
        sys.exit(f"sidecar not found: {sidecar}")
    if not (sidecar.parent / "_internal").is_dir():
        print("WARNING: no _internal/ next to the sidecar; a PyInstaller "
              "--onedir build will not start from a lone copied executable")

    with tempfile.TemporaryDirectory(prefix="brochure-smoke-") as tmp:
        tmp_path = Path(tmp)
        data_dir = tmp_path / "data"
        resource_dir = tmp_path / "resources"
        ready_file = tmp_path / "ready.json"
        data_dir.mkdir()
        resource_dir.mkdir()
        assemble_resource_dir(resource_dir)

        cmd = [
            str(sidecar),
            "--port", "0",
            "--data-dir", str(data_dir),
            "--resource-dir", str(resource_dir),
            "--ready-file", str(ready_file),
        ]
        print("launching:", " ".join(cmd), flush=True)
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        try:
            deadline = time.time() + READY_TIMEOUT_S
            port = None
            while time.time() < deadline:
                if proc.poll() is not None:
                    out = proc.stdout.read() if proc.stdout else ""
                    sys.exit(f"sidecar exited early (code {proc.returncode}):\n{out}")
                if ready_file.exists():
                    try:
                        port = int(json.loads(ready_file.read_text())["port"])
                        break
                    except (ValueError, KeyError, json.JSONDecodeError):
                        pass  # partially written; keep polling
                time.sleep(0.5)
            if not port:
                sys.exit(f"sidecar did not write {ready_file} within {READY_TIMEOUT_S}s")

            base = f"http://127.0.0.1:{port}"
            for path in ("/api/health", "/"):
                status = get(base + path)
                print(f"GET {path} -> {status}")
                if status != 200:
                    sys.exit(f"unexpected status {status} for {path}")
            print(f"SMOKE OK: brochure-server healthy at {base}")
            return 0
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)


if __name__ == "__main__":
    raise SystemExit(main())
