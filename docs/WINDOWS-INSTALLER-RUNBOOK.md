# Windows installer — exact runbook (PC first, direct install link)

Goal: the user clicks one link, downloads `Brochures-windows-setup.exe`,
double-clicks it, and gets a normal Windows application: desktop shortcut,
Start-menu entry ("Brochures" folder), uninstaller in Windows
Settings → Apps. No Python, no Node, no terminal, no zip, no black window.
Everything (Python engine, Chromium, AI-clean runtime) is inside the
installer; the AI model itself (~225 MB) downloads once from inside the app.

## One-time GitHub steps (guide the user one step at a time)

1. **Repository access:** the user selects/creates the repository for the
   connected GitHub account and approves the exact repo name.
   Proposed name: `brochures`.
   - **Public repo:** unlimited free Actions minutes; release download
     link works for anyone with the link. Tradeoff: anyone can see the code.
   - **Private repo:** code hidden; free minutes are limited (Windows
     bills 2x, macOS 10x) and release downloads need a GitHub sign-in —
     the direct link will NOT work for a person without access.
   Recommendation for "install directly from link": public, unless the
   user wants the code private.
2. **Push** this branch snapshot (tracked files only — no `.env`, database,
   keystore, AI models, `node_modules`; `.gitignore` already excludes them).
3. **Enable Actions** if GitHub asks (Actions tab → enable workflows).
4. **Build:** either
   - Actions → "Build installers" → Run workflow (artifacts only, sign-in
     needed to download), or preferably
   - tag `v3.4.0` and push the tag → builds all platforms AND publishes a
     GitHub Release with the installers attached.
5. **Direct link for the user:**
   `https://github.com/<owner>/brochures/releases/download/v3.4.0/Brochures-windows-setup.exe`
6. **Install on the PC:** download → double-click. Windows SmartScreen
   (unsigned installer): **More info → Run anyway**. Installer is
   per-user (no admin password), creates desktop shortcut + Start-menu
   entry + uninstaller. First open may take a minute (antivirus scan);
   a splash window shows, then the app. WebView2 bootstrapper is embedded,
   so install works offline.
7. **Proof screenshots:** desktop icon, opened app, one brochure PDF,
   watermark clean after the one-time AI model download in Photos step.

## Android + iPhone (after PC works)

- Android: `Brochures-android.apk` from the same release.
  Test-signed (original keystore missing): uninstall old app first.
  PC app must be on, same Wi-Fi; type the PC address the app shows
  (e.g. `192.168.1.10:8000`) once in the phone app.
- iPhone: no file. PC app on, same Wi-Fi → Safari →
  `http://<PC-address>:8000` → Share → Add to Home Screen.

## If the Windows build fails

Open the failed "windows-x64" job log and note the red step name +
last lines. Do not re-run blindly more than once; fix the named step.
