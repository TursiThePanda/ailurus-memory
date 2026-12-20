#!/usr/bin/env bash
# Build "Ailurus Memory.app" (arm64, menu-bar only) and sign it.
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
# Signing is packaging/sign_macos.sh (see there for how and why); the release workflow runs
# the same script again with the release certificate, on a different runner.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."   # this script lives in packaging/

V="${1:-$(sed -n 's/^__version__ = "\(.*\)"/\1/p' ai_memory/core/version.py)}"
PY="${PYTHON:-.venv/bin/python}"
IDENTITY="${AILURUS_SIGN_IDENTITY:--}"
SPARKLE_VERSION="2.10.1"
SPARKLE_SHA256="1a856d2a9edb8e628de88121d7be04cf0e2167f8641650b78fca00b14244cf27"
SPARKLE_URL="https://github.com/sparkle-project/Sparkle/releases/download/$SPARKLE_VERSION/Sparkle-$SPARKLE_VERSION.tar.xz"
SPARKLE_CACHE="${AILURUS_SPARKLE_CACHE:-dist/sparkle}"
OUT="dist/macos/$V"
APP="$OUT/Ailurus Memory.app"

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
        rm -rf "${SPARKLE_CACHE:?}/$SPARKLE_VERSION"; mkdir -p "$SPARKLE_CACHE/$SPARKLE_VERSION"
        tar -xf "$TAR" -C "$SPARKLE_CACHE/$SPARKLE_VERSION"
    fi
fi

# The app icon. Assets.car + AiMemory.icns are committed in packaging/icon/build/; they are
# compiled again only where actool understands .icon (Xcode 26), else the committed ones are used.
ICONDIR=packaging/icon/build
XCODE_VER="$(xcodebuild -version 2>/dev/null | sed -n 's/^Xcode \([0-9]*\).*/\1/p' || true)"   # no Xcode or CLT only: not fatal
if [ "${XCODE_VER:-0}" -ge 26 ]; then
    ./packaging/icon/build_icon.sh
else
    echo "Xcode ${XCODE_VER:-not found} cannot compile .icon (needs 26): using the committed $ICONDIR"
fi
[ -f "$ICONDIR/Assets.car" ] && [ -f "$ICONDIR/AiMemory.icns" ] || {
    echo "$ICONDIR/Assets.car or AiMemory.icns is missing and Xcode 26 is needed to make them:"
    echo "run packaging/icon/build_icon.sh on a Mac with Xcode 26 and commit the result"; exit 1; }

rm -rf "$OUT" "build/macos-$V"
AILURUS_APP_VERSION="$V" "$PY" -m PyInstaller --noconfirm --clean \
    --distpath "$OUT" --workpath "build/macos-$V" packaging/ailurus-memory-mac.spec
[ -d "$APP" ] || { echo "PyInstaller produced no $APP"; exit 1; }
rm -rf "$OUT/ailurus-memory"      # the plain folder COLLECT leaves next to the .app
# Assets.car (the macOS 26 icon with its dark/tinted/clear looks) before signing: the
# seal must cover it. The spec already put AiMemory.icns in Resources.
mkdir -p "$APP/Contents/Resources"
cp packaging/icon/build/Assets.car "$APP/Contents/Resources/Assets.car"
[ -f "$APP/Contents/Resources/AiMemory.icns" ] || { echo "AiMemory.icns missing from the app"; exit 1; }
if [ "$WITH_SPARKLE" = 1 ]; then
    # ditto keeps the framework's symlinks (Versions/Current, ...), which cp -R would not.
    ditto "$SPARKLE_CACHE/$SPARKLE_VERSION/Sparkle.framework" "$APP/Contents/Frameworks/Sparkle.framework"
fi

AILURUS_SIGN_IDENTITY="$IDENTITY" ./packaging/sign_macos.sh "$APP"
echo "built: $APP"
