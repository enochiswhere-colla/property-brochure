# Use it on your phone (Android and iPhone)

There are real ways for both. All need the software running on a computer
(or a server) on the same Wi-Fi as the phone, because property data,
link reading and PDF making happen there. The phone app itself is not a
standalone copy of the whole system — please read "What works offline"
below so there are no surprises.

## Option A — Install the Android app (APK) — recommended to check it

File: `PropertyBrochure-android.apk` from a release, or
`mobile/brochure-generator.apk` if included in a source package
(about 1.3 MB, Android 7 or newer,
only permission: Internet, to reach your computer).

1. Start the software on the PC first (see below) and note the PC's
   address, for example `http://192.168.1.10:8000`.
2. Copy `brochure-generator.apk` to the phone (USB cable, WhatsApp to
   yourself, Bluetooth — any way).
3. Tap the file on the phone. Android will warn about installing apps
   from this source ("unknown sources") — this is normal for any app
   installed outside the Play Store. Allow it for that one source
   (Files/Chrome/WhatsApp), then tap **Install**, then **Open**.
4. The logo opening plays, then the sign-in screen. Open
   **"Server address (phone app only)"** and type the PC address from
   step 1, for example `192.168.1.10:8000`. It is remembered after that.
5. Create your account (or sign in), do the short company setup, and
   make a brochure. Downloaded PDFs are saved into the phone's
   **Downloads** folder.

Updating — read this first: the current APK is signed with a test key
because the original `release.keystore` is missing. Android only installs
an update over an old app when both are signed with the same key, so this
APK will **not** install over an older copy. Uninstall the old app first,
then install this one; you will enter the server address and sign in
again. Install-over updates (keeping address and sign-in) only become
possible again if the original keystore and its password are provided
through secure entry, never in chat, and a build is signed with it.

## Option B — Add to Home Screen from the phone browser (PWA)

1. Start the software on the PC (below).
2. On the phone, open Chrome and go to the PC address, for example
   `http://192.168.1.10:8000`.
3. Chrome menu (⋮) → **Add to Home screen** → **Add**. An icon with the
   logo appears and opens full-screen like an app.

Honest limits on plain `http://` home-network addresses: Chrome may only
offer a shortcut (not a full install), and offline caching/service
worker features need HTTPS or `localhost`. Everything still works while
the PC is on and the phone is on the same Wi-Fi. For a full PWA install
with offline behaviour, the software must be hosted over HTTPS
(see `HOSTING.md`).

## Option C — iPhone / iPad: Add to Home Screen from Safari

There is no iPhone app download. This is the iPhone way, and it works
well while the computer is on:

1. Start the software on the computer (below) and note its address, for
   example `http://192.168.1.10:8000`.
2. Connect the iPhone to the **same Wi-Fi** as the computer (not mobile
   data, not a guest network).
3. Open **Safari** (it must be Safari — other iPhone browsers cannot add
   to the Home Screen) and go to the computer's address.
4. Sign in there first, so you know the connection works.
5. Tap the **Share** button (square with an arrow pointing up, at the
   bottom of Safari).
6. Scroll down and tap **Add to Home Screen**. If you do not see it, tap
   **Edit Actions…** and add it, then try again.
7. Keep the name (or change it) and tap **Add** (top right). An icon
   appears on the Home Screen and opens full-screen like an app.

Honest limits: on a plain `http://` home-network address this is a Home
Screen shortcut, not a full installed app. It needs the computer on and
the same Wi-Fi every time; there is no offline use, and iOS may clear
saved sign-in data if the shortcut is unused for a long time. Full
install behaviour (offline caching, reliable saved data) needs the
software hosted over **HTTPS** with a real certificate (see
`HOSTING.md`) — then the same Safari steps give a fuller install. PDFs
download through Safari's download handling (Files app → Downloads).

## Start it on the PC and find its address

- Windows: double-click `start-windows.bat` in the project folder.
- Mac/Linux: `./scripts/run-local.sh`
- Then find the PC's Wi-Fi address: Windows — open Command Prompt, type
  `ipconfig`, look for "IPv4 Address" (like `192.168.1.10`); the phone
  address is `http://192.168.1.10:8000`. Mac/Linux: `ifconfig` / `ip a`.
- If the phone cannot connect, allow Python/port 8000 through the PC
  firewall when Windows asks, and make sure phone and PC are on the
  same Wi-Fi (not mobile data, not a guest network).

## What works offline vs what needs the PC/server

Works with no server (Android APK): the logo opening and the app screens
open; your saved server address and sign-in token stay on the phone.
iPhone Home Screen shortcut: nothing useful works with the computer off
or on a different network — it is a window into the computer, not a copy.

Needs the PC/server running and reachable: signing in, company profile,
property import (link/paste/upload), photos, brochure preview, PDF
download, saved brochures list. That is where your data lives — the
phone is a window into it, which also means PC and phone always see the
same brochures.

## Troubleshooting

- "Cannot reach the server": PC off/asleep, wrong address, different
  Wi-Fi, or firewall blocking. Re-check the address on the sign-in
  screen ("Server address") and try the same address in the phone
  browser first.
- Sign-in works but a PDF does not download: check the phone's
  Downloads folder and the "Saved to Downloads" message.
- Photo/logo upload does nothing: allow the app to access files/photos
  when Android asks, then try again.

## Rebuilding the APK (developers)

`mobile/android/build-apk.sh` — needs JDK 17, Android SDK build-tools 34
and platform android-34; it bundles `frontend/dist` into the APK.
