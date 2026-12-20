#!/usr/bin/env bash
# Build "Ailurus Memory Trial.app" (arm64, menu-bar only) and sign it.
#
#   ./packaging/build_macos.sh [version]      default: the version in ai_memory/core/version.py
#
# Two builds that differ ONLY in the number (for testing an update over an older copy):
#   ./packaging/build_macos.sh 0.0.1 && ./packaging/build_macos.sh 0.0.2
# Each lands in dist/macos/<version>/, so both can exist side by side.
#
# Environment:
#   PYTHON                  interpreter that has the requirements, pyinstaller and
#                           pyobjc-framework-Cocoa installed (default: .venv/bin/python)
#   AILURUS_SIGN_IDENTITY   codesign identity (name or SHA-1). Unset: ad-hoc ("-").
#   AILURUS_SIGN_KEYCHAIN   keychain file holding that identity. Unset: the default search list.
#   AILURUS_SPARKLE_FEED_URL    where the app looks for updates (SUFeedURL). With the key
#   AILURUS_SPARKLE_PUBLIC_KEY  below, Sparkle.framework goes into the app and the menu gets
#                           "Check for Updates...". Without them the build has no updater.
#                           The public key only: base64 EdDSA, never the private one.
#   AILURUS_SPARKLE_CACHE   where Sparkle's release archive is kept (default: dist/sparkle)
#
# Signing: every Mach-O file inside the bundle is signed on its own, deepest first, and the
# bundle last. `codesign --deep` is deliberately not used: it signs in an order of its own
# and Apple documents it as unsuitable for producing a signature. Sparkle.framework holds
# bundles of its own (two XPC services, Updater.app): those are signed AS bundles, from the
# inside out -- XPC services and Updater.app, then Autoupdate, then the framework -- because
# signing only their executables leaves a bundle whose seal does not cover its resources.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."   # this script lives in packaging/

V="${1:-$(sed -n 's/^__version__ = "\(.*\)"/\1/p' ai_memory/core/version.py)}"
PY="${PYTHON:-.venv/bin/python}"
IDENTITY="${AILURUS_SIGN_IDENTITY:--}"
SPARKLE_VERSION="2.10.1"
SPARKLE_SHA256="1a856d2a9edb8e628de88121d7be04cf0e2167f8641650b78fca00b14244cf27"
SPARKLE_URL="https://github.com/sparkle-project/Sparkle/releases/download/$SPARKLE_VERSION/Sparkle-$SPARKLE_VERSION.tar.xz"
SPARKLE_CACHE="${AILURUS_SPARKLE_CACHE:-dist/sparkle}"
BUNDLE_ID="io.github.tursithepanda.ailurus-memory.trial"
OUT="dist/macos/$V"
APP="$OUT/Ailurus Memory Trial.app"

[ "$(uname -s)" = Darwin ] || { echo "this builds the macOS app; run it on a Mac"; exit 1; }
[ "$(uname -m)" = arm64 ] || { echo "arm64 only; this is $(uname -m)"; exit 1; }

WITH_SPARKLE=0
if [ -n "${AILURUS_SPARKLE_FEED_URL:-}" ] || [ -n "${AILURUS_SPARKLE_PUBLIC_KEY:-}" ]; then
    [ -n "${AILURUS_SPARKLE_FEED_URL:-}" ] && [ -n "${AILURUS_SPARKLE_PUBLIC_KEY:-}" ] || {
        echo "AILURUS_SPARKLE_FEED_URL and AILURUS_SPARKLE_PUBLIC_KEY go together"; exit 1; }
    WITH_SPARKLE=1
    export AILURUS_SPARKLE_FEED_URL AILURUS_SPARKLE_PUBLIC_KEY
    # The release archive, fetched once and checked against the pinned SHA-256 every time.
    mkdir -p "$SPARKLE_CACHE"
    TAR="$SPARKLE_CACHE/Sparkle-$SPARKLE_VERSION.tar.xz"
    [ -f "$TAR" ] || curl -fsSL -o "$TAR" "$SPARKLE_URL"
    echo "$SPARKLE_SHA256  $TAR" | shasum -a 256 -c - >/dev/null \
        || { echo "Sparkle archive $TAR does not match the pinned SHA-256"; exit 1; }
    if [ ! -d "$SPARKLE_CACHE/$SPARKLE_VERSION/Sparkle.framework" ]; then
        rm -rf "$SPARKLE_CACHE/$SPARKLE_VERSION"; mkdir -p "$SPARKLE_CACHE/$SPARKLE_VERSION"
        tar -xf "$TAR" -C "$SPARKLE_CACHE/$SPARKLE_VERSION"
    fi
fi

rm -rf "$OUT" "build/macos-$V"
AILURUS_APP_VERSION="$V" "$PY" -m PyInstaller --noconfirm --clean \
    --distpath "$OUT" --workpath "build/macos-$V" packaging/ailurus-memory-mac.spec
[ -d "$APP" ] || { echo "PyInstaller produced no $APP"; exit 1; }
rm -rf "$OUT/ailurus-memory-trial"      # the plain folder COLLECT leaves next to the .app
if [ "$WITH_SPARKLE" = 1 ]; then
    # ditto keeps the framework's symlinks (Versions/Current, ...), which cp -R would not.
    ditto "$SPARKLE_CACHE/$SPARKLE_VERSION/Sparkle.framework" "$APP/Contents/Frameworks/Sparkle.framework"
fi

SIGN=(codesign --force --sign "$IDENTITY")
[ -z "${AILURUS_SIGN_KEYCHAIN:-}" ] || SIGN+=(--keychain "$AILURUS_SIGN_KEYCHAIN")
# A self-made certificate cannot be time-stamped by Apple's server.
SIGN+=(--timestamp=none)

# Mach-O files, deepest path first. Symlinks are skipped: they are signed through their target.
# Sparkle.framework is left for the next step; its executables are signed with their bundles.
n=0
while IFS= read -r f; do
    "${SIGN[@]}" "$f"
    n=$((n + 1))
done < <(find "$APP" -type f -print0 | xargs -0 file | grep 'Mach-O' | cut -d: -f1 \
         | grep -v '/Sparkle\.framework/' \
         | awk '{ print gsub("/", "/") "\t" $0 }' | sort -rn | cut -f2-)

if [ "$WITH_SPARKLE" = 1 ]; then
    SPK="$APP/Contents/Frameworks/Sparkle.framework/Versions/B"
    [ -d "$SPK/Updater.app" ] || { echo "unexpected Sparkle layout: no $SPK/Updater.app"; exit 1; }
    # Nested bundles first, then the bare helper, then the framework that holds them.
    # --preserve-metadata keeps the entitlements Sparkle ships on its XPC services.
    for b in "$SPK"/XPCServices/*.xpc "$SPK/Updater.app"; do
        "${SIGN[@]}" --preserve-metadata=entitlements "$b"
        codesign --verify --strict "$b"
        n=$((n + 1))
    done
    "${SIGN[@]}" "$SPK/Autoupdate"
    "${SIGN[@]}" "$APP/Contents/Frameworks/Sparkle.framework"
    codesign --verify --deep --strict "$APP/Contents/Frameworks/Sparkle.framework"
    n=$((n + 2))
fi
"${SIGN[@]}" --identifier "$BUNDLE_ID" "$APP"
echo "signed $n files + the bundle with identity '$IDENTITY'"

codesign --verify --deep --strict --verbose=2 "$APP"
echo "built: $APP"
