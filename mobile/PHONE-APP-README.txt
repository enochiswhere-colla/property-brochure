PHONE APP — PLEASE READ (simple words)

The phone app is a window into the computer running Brochure Generator.
Keep the computer on, phone and computer on the same Wi-Fi, and type the
address the computer shows (like 192.168.1.10:8000) when the app asks.
The small "PC" button in the corner reopens the address screen any time.

Which file: from a release it is PropertyBrochure-android.apk; inside a
source package it may be mobile/brochure-generator.apk. Same app.

IMPORTANT — installing over an old copy: the current APK is signed with a
test key because the original release key file (release.keystore) is
still missing. Android only installs an update over your current app if
both use the same key, so this APK will NOT install over an older copy.
Uninstall the old app first, then install this one; you will type the PC
address and sign in again. Brochures on the PC are safe.

What is needed for install-over updates (one time): the original
release.keystore file + its password, provided through secure entry
(never in chat). The original developer will have it. As soon as it is
provided, the app can be signed with it and will install over the
current app, keeping your saved address and sign-in.

There is no iPhone download: on iPhone, open the computer's address in
Safari on the same Wi-Fi, tap Share, then Add to Home Screen. It needs
the computer on; there is no offline use on a home-network address.

The phone app source code is in mobile/android/. Build steps are in
docs/MOBILE_INSTALL.md.
