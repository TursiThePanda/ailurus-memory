#!/usr/bin/env bash
# Make the disk image of a built "Ailurus Memory.app".
#
#   ./packaging/make_dmg_macos.sh <path to Ailurus Memory.app> <output .dmg>
#
# The image holds the app, a link to /Applications and a short first-launch note (the
# release certificate is self-made, so macOS asks for confirmation the first time). Next to
# the image goes <output>.sha256, one line, the file name only.
set -euo pipefail

APP="${1:?usage: make_dmg_macos.sh <Ailurus Memory.app> <output.dmg>}"
DMG="${2:?usage: make_dmg_macos.sh <Ailurus Memory.app> <output.dmg>}"
# Both paths are relative to the caller's directory: make them absolute BEFORE the cd.
case "$DMG" in /*) ;; *) DMG="$PWD/$DMG" ;; esac
case "$APP" in /*) ;; *) APP="$PWD/$APP" ;; esac
[ -d "$APP/Contents/MacOS" ] || { echo "not an app bundle: $APP"; exit 1; }

cd "$(dirname "${BASH_SOURCE[0]}")/.."   # this script lives in packaging/
ROOT="$PWD"
. "$ROOT/packaging/hdiutil_retry_macos.sh"

STAGE="$(mktemp -d "${TMPDIR:-/tmp}/ailurus-dmg.XXXXXX")"
trap 'rm -rf "$STAGE"' EXIT
# ditto, not cp -R: it keeps the symlinks inside Sparkle.framework and the signature.
ditto "$APP" "$STAGE/$(basename "$APP")"
ln -s /Applications "$STAGE/Applications"
cp "$ROOT/packaging/macos-first-launch.txt" "$STAGE/First launch.txt"

mkdir -p "$(dirname "$DMG")"
# a failed attempt can leave a half-written image behind: every attempt starts without one
create_dmg() {
    rm -f "$DMG"
    hdiutil create -volname "Ailurus Memory" -srcfolder "$STAGE" -format UDZO -ov "$DMG"
}
hdiutil_retry create_dmg || { echo "hdiutil create failed: $DMG"; rm -f "$DMG"; exit 1; }
(cd "$(dirname "$DMG")" && shasum -a 256 "$(basename "$DMG")" | tee "$(basename "$DMG").sha256")
echo "built: $DMG"
