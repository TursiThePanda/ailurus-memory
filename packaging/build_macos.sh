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
#
# Signing: every Mach-O file inside the bundle is signed on its own, deepest first, and the
# bundle last. `codesign --deep` is deliberately not used: it signs in an order of its own
# and Apple documents it as unsuitable for producing a signature.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."   # this script lives in packaging/

V="${1:-$(sed -n 's/^__version__ = "\(.*\)"/\1/p' ai_memory/core/version.py)}"
PY="${PYTHON:-.venv/bin/python}"
IDENTITY="${AILURUS_SIGN_IDENTITY:--}"
BUNDLE_ID="io.github.tursithepanda.ailurus-memory.trial"
OUT="dist/macos/$V"
APP="$OUT/Ailurus Memory Trial.app"

[ "$(uname -s)" = Darwin ] || { echo "this builds the macOS app; run it on a Mac"; exit 1; }
[ "$(uname -m)" = arm64 ] || { echo "arm64 only; this is $(uname -m)"; exit 1; }

rm -rf "$OUT" "build/macos-$V"
AILURUS_APP_VERSION="$V" "$PY" -m PyInstaller --noconfirm --clean \
    --distpath "$OUT" --workpath "build/macos-$V" packaging/ailurus-memory-mac.spec
[ -d "$APP" ] || { echo "PyInstaller produced no $APP"; exit 1; }
rm -rf "$OUT/ailurus-memory-trial"      # the plain folder COLLECT leaves next to the .app

SIGN=(codesign --force --sign "$IDENTITY")
[ -z "${AILURUS_SIGN_KEYCHAIN:-}" ] || SIGN+=(--keychain "$AILURUS_SIGN_KEYCHAIN")
# A self-made certificate cannot be time-stamped by Apple's server.
SIGN+=(--timestamp=none)

# Mach-O files, deepest path first. Symlinks are skipped: they are signed through their target.
n=0
while IFS= read -r f; do
    "${SIGN[@]}" "$f"
    n=$((n + 1))
done < <(find "$APP" -type f -print0 | xargs -0 file | grep 'Mach-O' | cut -d: -f1 \
         | awk '{ print gsub("/", "/") "\t" $0 }' | sort -rn | cut -f2-)
"${SIGN[@]}" --identifier "$BUNDLE_ID" "$APP"
echo "signed $n files + the bundle with identity '$IDENTITY'"

codesign --verify --deep --strict --verbose=2 "$APP"
echo "built: $APP"
