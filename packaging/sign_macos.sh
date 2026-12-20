#!/usr/bin/env bash
# Sign a built "Ailurus Memory.app" in place.
#
#   ./packaging/sign_macos.sh <path to Ailurus Memory.app>
#
# build_macos.sh runs this at the end of a build; the release workflow runs it again, in a
# separate job that holds the release certificate, on the app it takes out of the DMG the
# build job made (that job runs third-party code and signs ad hoc only).
#
# Environment:
#   AILURUS_SIGN_IDENTITY   codesign identity (name or SHA-1). Unset: ad-hoc ("-").
#   AILURUS_SIGN_KEYCHAIN   keychain file holding that identity. Unset: the default search list.
#
# Every Mach-O file inside the bundle is signed on its own, deepest first, and the bundle
# last. `codesign --deep` is deliberately not used: it signs in an order of its own and
# Apple documents it as unsuitable for producing a signature. Sparkle.framework holds
# bundles of its own (two XPC services, Updater.app): those are signed AS bundles, from the
# inside out -- XPC services and Updater.app, then Autoupdate, then the framework -- because
# signing only their executables leaves a bundle whose seal does not cover its resources.
set -euo pipefail

APP="${1:?usage: sign_macos.sh <Ailurus Memory.app>}"
IDENTITY="${AILURUS_SIGN_IDENTITY:--}"
BUNDLE_ID="io.github.tursithepanda.ailurus-memory"

[ -d "$APP/Contents/MacOS" ] || { echo "not an app bundle: $APP"; exit 1; }

SIGN=(codesign --force --sign "$IDENTITY")
[ -z "${AILURUS_SIGN_KEYCHAIN:-}" ] || SIGN+=(--keychain "$AILURUS_SIGN_KEYCHAIN")
# A self-made certificate cannot be time-stamped by Apple's server.
SIGN+=(--timestamp=none)

FW="$APP/Contents/Frameworks/Sparkle.framework"

# Mach-O files, deepest path first. Symlinks are skipped: they are signed through their target.
# Sparkle.framework is left for the next step; its executables are signed with their bundles.
n=0
while IFS= read -r f; do
    "${SIGN[@]}" "$f"
    n=$((n + 1))
done < <(find "$APP" -type f -print0 | xargs -0 file | grep 'Mach-O' | cut -d: -f1 \
         | grep -v '/Sparkle\.framework/' \
         | awk '{ print gsub("/", "/") "\t" $0 }' | sort -rn | cut -f2-)

if [ -d "$FW" ]; then
    SPK="$FW/Versions/B"
    [ -d "$SPK/Updater.app" ] || { echo "unexpected Sparkle layout: no $SPK/Updater.app"; exit 1; }
    # Nested bundles first, then the bare helper, then the framework that holds them.
    # --preserve-metadata keeps the entitlements Sparkle ships on its XPC services.
    for b in "$SPK"/XPCServices/*.xpc "$SPK/Updater.app"; do
        "${SIGN[@]}" --preserve-metadata=entitlements "$b"
        codesign --verify --strict "$b"
        n=$((n + 1))
    done
    "${SIGN[@]}" "$SPK/Autoupdate"
    "${SIGN[@]}" "$FW"
    codesign --verify --deep --strict "$FW"
    n=$((n + 2))
fi
"${SIGN[@]}" --identifier "$BUNDLE_ID" "$APP"
echo "signed $n files + the bundle with identity '$IDENTITY'"

codesign --verify --deep --strict --verbose=2 "$APP"
