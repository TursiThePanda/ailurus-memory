#!/bin/sh
# Builds the app icon: AiMemory.icon (Icon Composer document) -> Assets.car + AiMemory.icns.
#
#   packaging/icon/build_icon.sh [--regen-icon] [--previews]
#
# Needs Xcode (actool; ictool for --previews) and the real system temp folder, so it does
# not run inside the agent sandbox. Output: packaging/icon/build/
#   Assets.car     the icon for macOS 26 and later (Liquid Glass: light, dark, tinted, clear);
#                  Info.plist names it with CFBundleIconName=AiMemory
#   AiMemory.icns  the same artwork flattened, for macOS 13-15 (CFBundleIconFile)
#   prev/          with --previews: ictool renders of every appearance, to look at
# Assets.car and AiMemory.icns are COMMITTED (exception in .gitignore): build_macos.sh only
# calls this when actool can compile .icon (Xcode 26), otherwise it uses the committed files.
# After changing AiMemory.icon (or mkicon.py with --regen-icon) run this on a Mac and commit build/.
set -eu
cd "$(dirname "$0")"
OUT=build
rm -rf "$OUT/prev" "$OUT/partial.plist"; mkdir -p "$OUT"
if [ "${1:-}" = "--regen-icon" ]; then      # only on request: rewrites the committed AiMemory.icon
    shift; python3 -I mkicon.py AiMemory.icon
fi

xcrun actool AiMemory.icon --compile "$OUT" --platform macosx --minimum-deployment-target 13.0 \
    --app-icon AiMemory --include-all-app-icons \
    --output-partial-info-plist "$OUT/partial.plist" --output-format human-readable-text
[ -f "$OUT/Assets.car" ] || { echo "actool made no Assets.car"; exit 1; }
[ -f "$OUT/AiMemory.icns" ] || { echo "actool made no AiMemory.icns"; exit 1; }

if [ "${1:-}" = "--previews" ]; then
    IC="/Applications/Xcode.app/Contents/Applications/Icon Composer.app/Contents/Executables/ictool"
    mkdir -p "$OUT/prev"
    for gen in 26 27; do
        for r in Default Dark TintedLight TintedDark ClearLight ClearDark; do
            "$IC" AiMemory.icon --export-image --output-file "$OUT/prev/$r-$gen.png" \
                --platform macOS --rendition "$r" --width 1024 --height 1024 --scale 1 \
                --design-generation "$gen" --tint-color 0.08 --tint-strength 0.75 \
                || echo "preview $r $gen failed"
        done
    done
fi
ls -l "$OUT"
