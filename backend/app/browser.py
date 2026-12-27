"""Launch Chromium via Playwright, falling back to any Chromium already in
~/.cache/ms-playwright when the exact bundled revision is not installed.

Speed (first-PDF investigation, 2026-12-27): measured on the dev VM with
a 6-page/8-photo brochure, one render cost ~11s of which starting the
Playwright driver + launching Chromium was ~3-4.5s (driver spawn alone
2.3-4.0s), goto(networkidle)+400ms ~2s, and page.pdf ~4s. Reusing one
warm driver+browser cut the total to ~4.1-5.0s with byte-identical
PDFs. On the user's Windows laptop the cold driver/Chromium start
(first-run profile creation, antivirus scanning the driver and
Chromium binaries) is the most plausible bulk of the ~50s first PDF;
later PDFs in the same session reuse OS caches.

So: launch with the background features a print renderer never needs
switched off, offer a thread-local warm browser for callers that
render repeatedly (brochure.render), and a background warm-up that
pays the cold-start cost once at app start instead of on the first
PDF. Playwright sync objects are thread-affine, hence thread-local.
"""
import glob, os, threading
from contextlib import contextmanager
from pathlib import Path

# Background services a headless print/fetch browser never needs.
# --disable-dev-shm-usage also avoids crashes/slowdowns where /dev/shm
# is tiny (containers). Deliberately NOT --font-render-hinting: it
# changed the rendered PDF bytes in testing.
LAUNCH_ARGS = [
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    "--disable-background-networking",
    "--disable-sync",
    "--mute-audio",
    "--disable-features=Translate,OptimizationHints,MediaRouter",
]


def _fallback_executables():
    roots = [os.environ.get("PLAYWRIGHT_BROWSERS_PATH", ""),
             str(Path.home() / ".cache" / "ms-playwright")]
    candidates = []
    for root in roots:
        if not root:
            continue
        candidates += glob.glob(f"{root}/chromium-*/chrome-linux/chrome")
        candidates += glob.glob(f"{root}/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell")
        candidates += glob.glob(f"{root}/chromium-*/chrome-linux64/chrome")
        candidates += glob.glob(f"{root}/chromium-*/chrome-win/chrome.exe")
        candidates += glob.glob(f"{root}/chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe")
    return [exe for exe in sorted(candidates, reverse=True) if os.path.exists(exe)]


def launch_chromium(pw):
    try:
        return pw.chromium.launch(headless=True, args=LAUNCH_ARGS)
    except Exception:
        for exe in _fallback_executables():
            return pw.chromium.launch(headless=True, args=LAUNCH_ARGS,
                                      executable_path=exe)
        raise


# --- Warm browser pool (one driver + browser per thread) -------------------
# For repeated local renders (brochure preview/PDF/PNG). NOT for fetching
# untrusted web pages: extraction keeps its fresh-browser-per-fetch
# isolation. A crashed warm browser is discarded and relaunched once.

_local = threading.local()


def _warm_entry():
    entry = getattr(_local, "entry", None)
    if entry is not None:
        browser = entry[1]
        try:
            if browser.is_connected():
                return entry
        except Exception:
            pass
        _discard_warm()
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().__enter__()
    try:
        browser = launch_chromium(pw)
    except Exception:
        try:
            pw.__exit__(None, None, None)
        except Exception:
            pass
        raise
    _local.entry = (pw, browser)
    return _local.entry


def _discard_warm():
    entry = getattr(_local, "entry", None)
    _local.entry = None
    if not entry:
        return
    pw, browser = entry
    for close in (lambda: browser.close(),
                  lambda: pw.__exit__(None, None, None)):
        try:
            close()
        except Exception:
            pass


@contextmanager
def warm_browser():
    """Yield this thread's warm Chromium, launching it on first use.

    The browser stays alive after the block (that is the point); only
    pages/contexts the caller opens should be closed by the caller.
    If the warm browser died between renders it is relaunched once.
    """
    try:
        yield _warm_entry()[1]
    except Exception:
        # A dead browser surfaces as a Playwright error on first use;
        # drop it so the next call relaunches instead of failing again.
        entry = getattr(_local, "entry", None)
        if entry is not None:
            try:
                if not entry[1].is_connected():
                    _discard_warm()
            except Exception:
                _discard_warm()
        raise


def close_warm_browser():
    """Close this thread's warm browser/driver, if any (app shutdown/tests)."""
    _discard_warm()


def warm_up_chromium():
    """Pay the cold-start cost in a background thread.

    Starts the Playwright driver and Chromium once and renders a blank
    page, so OS file caches, font caches and (on Windows) antivirus
    first-scan happen at app start rather than inside the user's first
    PDF. Best-effort: any failure is swallowed, the first real render
    simply pays the cold cost as before. Returns the thread (or None
    if a warm-up is already running/finished in this process).
    """
    global _warmup_thread
    with _warmup_lock:
        if _warmup_thread is not None:
            return None
        _warmup_thread = threading.Thread(
            target=_warm_up_once, name="chromium-warmup", daemon=True)
        _warmup_thread.start()
        return _warmup_thread


_warmup_lock = threading.Lock()
_warmup_thread = None


def _warm_up_once():
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = launch_chromium(pw)
            try:
                page = browser.new_page()
                page.goto("about:blank")
                page.pdf()  # warm the print pipeline too
                page.close()
            finally:
                browser.close()
    except Exception:
        pass
