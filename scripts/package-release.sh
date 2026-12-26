#!/usr/bin/env bash
# Build the release zip Waleed receives: source + Windows launcher + docs +
# templates + prebuilt screens (frontend/dist) + phone APK if present.
#
# Never included: .git, virtualenvs, node_modules, data/, .env* (except the
# allowlisted .env.example templates), .envrc, databases, caches, AI model
# files, keystores/certificates/private keys (incl. *.p12/*.pfx/*.jks,
# id_rsa* and friends, credentials*.json), password files, test APKs,
# packaging build outputs, desktop build target / staged Chromium+sidecar
# resources, and symlinks (rejected by the sweep below, never followed).
#
# Usage: ./scripts/package-release.sh [output.zip]
# Default output: ../brochure-generator-release.zip (next to the project).
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$(pwd)"
OUT="${1:-$ROOT/../brochure-generator-release.zip}"
OUT="$(mkdir -p "$(dirname "$OUT")" && cd "$(dirname "$OUT")" && pwd)/$(basename "$OUT")"
STAGE="$(mktemp -d)"
PKG="$STAGE/brochure-generator"
mkdir -p "$PKG"
trap 'rm -rf "$STAGE"' EXIT

echo "Staging release copy..."
# rsync when available (fast, exact excludes); tar fallback otherwise.
EXCLUDES=(
  --exclude='.git'
  --exclude='.venv' --exclude='venv' --exclude='backend/.venv'
  --exclude='node_modules'
  --exclude='data' --exclude='backend/data'
  --exclude='.env' --exclude='.env.*'
  --exclude='*.db' --exclude='*.db-wal' --exclude='*.db-shm'
  --exclude='*.sqlite' --exclude='*.sqlite3' --exclude='*.sqlite*'
  --exclude='__pycache__' --exclude='.pytest_cache'
  --exclude='test-results' --exclude='playwright-report'
  --exclude='mobile/android/build' --exclude='mobile/android/www'
  --exclude='*.keystore' --exclude='*.p12' --exclude='*.pfx' --exclude='*.jks'
  --exclude='keystore-password.txt' --exclude='.envrc'
  --exclude='id_rsa*' --exclude='id_ed25519*' --exclude='id_ecdsa*' --exclude='id_dsa*'
  --exclude='credentials*.json' --exclude='.app-secret'
  --exclude='*password*.txt' --exclude='*.pem' --exclude='*.key'
  --exclude='packaging/dist' --exclude='packaging/dist-sidecar'
  --exclude='packaging/build' --exclude='packaging/.linux-stage'
  --exclude='packaging/.venv-build' --exclude='packaging/.pyinstaller-work'
  --exclude='*.AppImage' --exclude='*.deb' --exclude='dist-installers'
  --exclude='release-assets' --exclude='release-upload'
  --exclude='desktop/src-tauri/target' --exclude='desktop/src-tauri/binaries'
  --exclude='desktop/src-tauri/gen'
  --exclude='desktop/src-tauri/resources/chromium'
  --exclude='desktop/src-tauri/resources/sidecar'
  --exclude='*.onnx' --exclude='models'
  --exclude='*-TEST.apk*'
  --exclude='.DS_Store' --exclude='*.pyc'
)
if command -v rsync >/dev/null 2>&1; then
  rsync -a "${EXCLUDES[@]}" ./ "$PKG/"
else
  tar -cf - "${EXCLUDES[@]}" . | tar -xf - -C "$PKG"
fi

# .env.example templates are allowlisted (placeholders only, no real
# secrets): the broad .env.* exclude above drops them, so copy them back
# explicitly. The content sweep below also allowlists them by name.
for f in .env.example backend/.env.example frontend/.env.example; do
  if [ -f "$f" ]; then mkdir -p "$PKG/$(dirname "$f")" && cp "$f" "$PKG/$f"; fi
done
# Staged Chromium/sidecar resources are build outputs and never ship, but
# the directories must exist for a later desktop build: keep placeholders.
for d in desktop/src-tauri/resources/chromium desktop/src-tauri/resources/sidecar; do
  mkdir -p "$PKG/$d" && touch "$PKG/$d/.gitkeep"
done

# Screens: ship the prebuilt copy so Windows first-run needs no Node.
# Rebuild when the source is newer than the shipped build, so a stale
# dist can never ship by accident.
if [ -f frontend/dist/index.html ] && [ -n "$(find frontend/src frontend/public frontend/index.html -newer frontend/dist/index.html -print -quit 2>/dev/null)" ]; then
  echo "frontend/dist is older than the source — rebuilding..."
  (cd frontend && npm run build)
  rm -rf "$PKG/frontend/dist" && cp -r frontend/dist "$PKG/frontend/dist"
fi
if [ -f "$PKG/frontend/dist/index.html" ]; then
  echo "Included prebuilt frontend/dist."
else
  echo "WARNING: frontend/dist is missing — the Windows launcher will need"
  echo "Node.js on first run to build the screens. Build it first:"
  echo "  (cd frontend && npm install && npm run build)"
fi
if [ -f "$PKG/mobile/brochure-generator.apk" ]; then
  echo "Included phone app: mobile/brochure-generator.apk"
else
  echo "NOTE: no mobile/brochure-generator.apk — package ships without the phone app."
fi

# Safety sweep: nothing secret may slip through. Filename sweep first
# (.env.example is the one allowlisted env file), then symlinks (a symlink
# could point outside the package at a secret; reject, never follow),
# then a content sweep for private keys and *_SECRET/_PASSWORD/_TOKEN/
# *_API_KEY assignments with non-placeholder values. The content sweep
# reports file + variable name only -- never the value itself.
LEAKS="$(find "$PKG" \( -name '*.keystore' -o -name '*.p12' -o -name '*.pfx' \
  -o -name '*.jks' -o -name '.env' -o -name '.envrc' \
  -o \( -name '.env.*' ! -name '.env.example' \) \
  -o -name 'id_rsa*' -o -name 'id_ed25519*' -o -name 'id_ecdsa*' -o -name 'id_dsa*' \
  -o -name 'credentials*.json' \
  -o -name '*.db' -o -name '*.db-wal' -o -name '*.db-shm' -o -name '*.sqlite*' \
  -o -name '*password*.txt' -o -name '*.pem' -o -name '*.key' \
  -o -name '.app-secret' -o -name '*-TEST.apk' \) -print)"
SYMLINKS="$(find "$PKG" -type l -print)"
if [ -n "$SYMLINKS" ]; then
  LEAKS="$LEAKS
symlinks-not-allowed:
$SYMLINKS"
fi
if ! PKG="$PKG" python3 - <<'PYEOF'
import os, re, sys
from pathlib import Path
pkg = Path(os.environ["PKG"])
skip_ext = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".woff", ".woff2",
            ".ttf", ".otf", ".pdf", ".zip", ".apk", ".gz", ".wasm", ".onnx",
            ".db", ".sqlite", ".pyc"}
allow_names = {".env.example", "package-release.sh"}
placeholder = ("change", "example", "placeholder", "your", "test", "dummy",
               "sample", "evidence", "xxx", "${", "$(", "environ", "getenv",
               "redacted", "<", ">", "*", "none", "null")
assign = re.compile(
    r"\b([A-Z][A-Z0-9_]*(?:_SECRET|_PASSWORD|_TOKEN|_API_KEY))"
    r"\s*[:=]\s*[\"']?([^\s\"',;]{8,})")
hits = []
for path in sorted(pkg.rglob("*")):
    if not path.is_file() or path.is_symlink():
        continue
    if path.name in allow_names or path.suffix.lower() in skip_ext:
        continue
    try:
        text = path.read_text(errors="strict")
    except (UnicodeDecodeError, OSError):
        continue  # binary file: filename sweep already covered it
    for lineno, line in enumerate(text.splitlines(), 1):
        if "PRIVATE KEY-----" in line and "BEGIN" in line:
            hits.append(f"{path.relative_to(pkg)}:{lineno} PRIVATE-KEY")
        for var, value in assign.findall(line):
            if any(mark in value.lower() for mark in placeholder):
                continue
            hits.append(f"{path.relative_to(pkg)}:{lineno} {var}")
if hits:
    print("content-sweep hits (file:line variable; values not shown):",
          file=sys.stderr)
    print("\n".join(hits), file=sys.stderr)
    sys.exit(1)
PYEOF
then
  LEAKS="$LEAKS
content-sweep-hit"
fi
if [ -n "$LEAKS" ]; then
  echo "STOP: secret/runtime files found in staging:" >&2
  echo "$LEAKS" >&2
  exit 1
fi

rm -f "$OUT"
(cd "$STAGE" && zip -qr "$OUT" brochure-generator)
ENTRIES="$(unzip -l "$OUT" | tail -1 | awk '{print $2}')"
SIZE="$(du -h "$OUT" | cut -f1)"
SHA="$(sha256sum "$OUT" | awk '{print $1}')"
echo ""
echo "Release package: $OUT"
echo "Entries: $ENTRIES"
echo "Size:    $SIZE"
echo "SHA-256: $SHA"
