#!/usr/bin/env bash
# Build the Android APK without Gradle:
# aapt2 (resources+assets) -> javac -> d8 (dex) -> zipalign -> apksigner.
# The web frontend (frontend/dist) is bundled into the APK as assets/www.
# Needs: JDK 17 and the Android SDK (build-tools 34, platform android-34).
# Set JAVA_HOME / ANDROID_SDK if they are not found automatically.
#
# SIGNING — READ THIS:
# An update APK MUST be signed with the SAME keystore as the installed app,
# or Android refuses to install it over the old one. This script therefore
# REFUSES to invent a new keystore. Provide the original release.keystore
# (kept outside shared zips) at mobile/android/release.keystore with its
# password in mobile/android/keystore-password.txt, or point
# BROCHURES_KEYSTORE / BROCHURES_KEYSTORE_PASS_FILE at them.
#
# For a throwaway TEST build only (will NOT install over the real app;
# uninstall-first), set ALLOW_TEST_KEYSTORE=1 and BROCHURES_KEYSTORE to a
# path OUTSIDE this project folder. Test output is named *-TEST.apk.
set -euo pipefail

cd "$(dirname "$0")"
ROOT="$(cd ../.. && pwd)"

if [ -z "${JAVA_HOME:-}" ]; then
  for c in "$HOME"/toolchain/jdk-* "$HOME"/workspace/apex-cockpit/app-packaging/toolchain/jdk-* /usr/lib/jvm/*17*; do
    [ -x "$c/bin/javac" ] && JAVA_HOME="$c" && break
  done
fi
export JAVA_HOME="${JAVA_HOME:?JDK 17 not found - set JAVA_HOME}"
export PATH="$JAVA_HOME/bin:$PATH"

SDK="${ANDROID_SDK:-$HOME/Android/Sdk}"
BT="$SDK/build-tools/34.0.0"
ANDROID_JAR="$SDK/platforms/android-34/android.jar"

KS="${BROCHURES_KEYSTORE:-release.keystore}"
KS_PASS_FILE="${BROCHURES_KEYSTORE_PASS_FILE:-keystore-password.txt}"
TEST_BUILD=0
if [ ! -f "$KS" ]; then
  if [ "${ALLOW_TEST_KEYSTORE:-}" = "1" ]; then
    case "$(readlink -m "$KS")" in
      "$ROOT"/*)
        echo "STOP: test keystore must live OUTSIDE the project folder." >&2
        echo "Set BROCHURES_KEYSTORE to a path outside $ROOT" >&2
        exit 1 ;;
    esac
    TEST_BUILD=1
    echo "== TEST BUILD: generating a throwaway test keystore =="
    echo "   This APK will NOT install over the real app (different key)."
    mkdir -p "$(dirname "$KS")"
    openssl rand -base64 24 > "$KS_PASS_FILE"
    chmod 600 "$KS_PASS_FILE"
    keytool -genkeypair -keystore "$KS" -alias brochures-test \
      -keyalg RSA -keysize 2048 -validity 10000 \
      -storepass "$(cat "$KS_PASS_FILE")" -keypass "$(cat "$KS_PASS_FILE")" \
      -dname "CN=Brochures TEST, C=PK"
  else
    echo "STOP: signing keystore not found: $KS" >&2
    echo "" >&2
    echo "An update APK must use the SAME keystore as the installed app," >&2
    echo "or Android will refuse to install it over the old version." >&2
    echo "This script will not invent a new key for you." >&2
    echo "" >&2
    echo "To build a real update: place the original release.keystore at" >&2
    echo "  mobile/android/release.keystore" >&2
    echo "and its password (one line) at" >&2
    echo "  mobile/android/keystore-password.txt" >&2
    echo "(both are gitignored and must never go into shared zips)," >&2
    echo "or set BROCHURES_KEYSTORE and BROCHURES_KEYSTORE_PASS_FILE." >&2
    echo "" >&2
    echo "For a throwaway test build instead, re-run with:" >&2
    echo "  ALLOW_TEST_KEYSTORE=1 BROCHURES_KEYSTORE=/path/outside/project/test.keystore" >&2
    exit 1
  fi
fi
if [ ! -f "$KS_PASS_FILE" ]; then
  echo "STOP: keystore password file not found: $KS_PASS_FILE" >&2
  echo "Put the keystore password (one line) in that file, or set" >&2
  echo "BROCHURES_KEYSTORE_PASS_FILE. Never commit it." >&2
  exit 1
fi
[ "${ALLOW_TEST_KEYSTORE:-}" = "1" ] && TEST_BUILD=1
KS_ALIAS="${BROCHURES_KEY_ALIAS:-brochures}"
[ "$TEST_BUILD" = "1" ] && KS_ALIAS="brochures-test"

if [ "$TEST_BUILD" = "1" ]; then
  OUT_APK="$ROOT/mobile/brochure-generator-TEST.apk"
else
  OUT_APK="$ROOT/mobile/brochure-generator.apk"
fi

if [ ! -f "$ROOT/frontend/dist/index.html" ]; then
  echo "== building frontend =="
  (cd "$ROOT/frontend" && npm install && npm run build)
fi
rm -rf www && mkdir -p www
cp -r "$ROOT/frontend/dist/." www/
# The service worker is for browsers/PWA; inside the APK assets are local.
rm -f www/sw.js

mkdir -p build/classes
rm -f build/res.zip build/unsigned.apk build/aligned.apk build/classes.dex
rm -rf build/classes && mkdir -p build/classes

echo "== aapt2 compile =="
"$BT/aapt2" compile --dir res -o build/res.zip

echo "== aapt2 link (manifest + resources + web assets) =="
"$BT/aapt2" link -o build/unsigned.apk \
  -I "$ANDROID_JAR" \
  --manifest AndroidManifest.xml \
  -A www \
  build/res.zip

echo "== javac =="
find src -name '*.java' > build/sources.txt
javac -encoding UTF-8 -source 8 -target 8 -bootclasspath "$ANDROID_JAR" \
  -d build/classes @build/sources.txt

echo "== d8 =="
"$BT/d8" --lib "$ANDROID_JAR" --min-api 24 --output build \
  $(find build/classes -name '*.class')

echo "== add classes.dex =="
(cd build && zip -q unsigned.apk classes.dex)

echo "== zipalign =="
"$BT/zipalign" -f -p 4 build/unsigned.apk build/aligned.apk

echo "== apksigner sign =="
KS_PASS="$(cat "$KS_PASS_FILE")"
export KS_PASS
"$BT/apksigner" sign --ks "$KS" --ks-key-alias "$KS_ALIAS" \
  --ks-pass "env:KS_PASS" --key-pass "env:KS_PASS" \
  --out "$OUT_APK" build/aligned.apk
unset KS_PASS

echo "== verify =="
"$BT/apksigner" verify --verbose "$OUT_APK" | head -5
"$BT/apksigner" verify --print-certs "$OUT_APK" | grep -i "SHA-256" || true
"$BT/aapt2" dump badging "$OUT_APK" | head -8
ls -lh "$OUT_APK"
if [ "$TEST_BUILD" = "1" ]; then
  echo "TEST APK built: $OUT_APK"
  echo "WARNING: test key — will NOT install over the real app. Uninstall first."
else
  echo "APK built: $OUT_APK"
fi
