#!/usr/bin/env bash
# Make the disk image of a built "Ailurus Memory.app".
#
#   ./packaging/make_dmg_macos.sh <path to Ailurus Memory.app> <output .dmg>
#
# The image holds the app, a link to /Applications and a short first-launch note (the
# release certificate is self-made, so macOS asks for confirmation the first time). Next to
# the image goes <output>.sha256, one line, the file name only.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."   # this script lives in packaging/
ROOT="$PWD"

APP="${1:?usage: make_dmg_macos.sh <Ailurus Memory.app> <output.dmg>}"
DMG="${2:?usage: make_dmg_macos.sh <Ailurus Memory.app> <output.dmg>}"
[ -d "$APP/Contents/MacOS" ] || { echo "not an app bundle: $APP"; exit 1; }
# The output path may be relative to the caller's directory, which we have just left.
case "$DMG" in /*) ;; *) DMG="$OLDPWD/$DMG" ;; esac
case "$APP" in /*) ;; *) APP="$OLDPWD/$APP" ;; esac

STAGE="$(mktemp -d "${TMPDIR:-/tmp}/ailurus-dmg.XXXXXX")"
trap 'rm -rf "$STAGE"' EXIT
# ditto, not cp -R: it keeps the symlinks inside Sparkle.framework and the signature.
ditto "$APP" "$STAGE/$(basename "$APP")"
ln -s /Applications "$STAGE/Applications"
cp "$ROOT/packaging/macos-first-launch.txt" "$STAGE/First launch.txt"

mkdir -p "$(dirname "$DMG")"
rm -f "$DMG"
hdiutil create -volname "Ailurus Memory" -srcfolder "$STAGE" -format UDZO -ov "$DMG" >/dev/null
(cd "$(dirname "$DMG")" && shasum -a 256 "$(basename "$DMG")" | tee "$(basename "$DMG").sha256")
echo "built: $DMG"
