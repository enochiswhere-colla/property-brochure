"""Launch Chromium via Playwright, falling back to any Chromium already in
~/.cache/ms-playwright when the exact bundled revision is not installed."""
import glob, os
from pathlib import Path

def launch_chromium(pw):
    try:
        return pw.chromium.launch(headless=True, args=["--no-sandbox"])
    except Exception:
        roots = [os.environ.get("PLAYWRIGHT_BROWSERS_PATH", ""),
                 str(Path.home() / ".cache" / "ms-playwright")]
        candidates = []
        for root in roots:
            if not root: continue
            candidates += glob.glob(f"{root}/chromium-*/chrome-linux/chrome")
            candidates += glob.glob(f"{root}/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell")
            candidates += glob.glob(f"{root}/chromium-*/chrome-linux64/chrome")
            candidates += glob.glob(f"{root}/chromium-*/chrome-win/chrome.exe")
            candidates += glob.glob(f"{root}/chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe")
        for exe in sorted(candidates, reverse=True):
            if os.path.exists(exe):
                return pw.chromium.launch(headless=True, args=["--no-sandbox"], executable_path=exe)
        raise
