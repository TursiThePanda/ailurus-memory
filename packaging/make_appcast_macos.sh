#!/usr/bin/env bash
# Make Sparkle's update feed for a signed DMG and check its signature.
#
#   <private key on stdin> ./packaging/make_appcast_macos.sh <signed DMG> <appcast.xml out> <public key file>
#
# The release job and the trial job both call this. The release one passes the secret
# SPARKLE_ED_PRIVATE_KEY and packaging/sparkle-public-key.txt; the trial one a throw-away
# pair. The private key is read from stdin only: never an argument, never a file here.
#
# Environment: V (version), RELEASE_TAG (the tag the DMG will be attached to), REPO
# (owner/name), RUNNER_TEMP, GH_TOKEN (optional: with it the release notes are rendered by
# GitHub's markdown API, without it they are shown as plain text).
set -euo pipefail

DMG="${1:?usage: make_appcast_macos.sh <DMG> <appcast.xml out> <public key file>}"
OUT="${2:?usage: make_appcast_macos.sh <DMG> <appcast.xml out> <public key file>}"
PUB="${3:?usage: make_appcast_macos.sh <DMG> <appcast.xml out> <public key file>}"
: "${V:?}" "${RELEASE_TAG:?}" "${REPO:?}"
absolute() { case "$1" in /*) printf '%s' "$1" ;; *) printf '%s' "$PWD/$1" ;; esac; }
DMG="$(absolute "$DMG")"; OUT="$(absolute "$OUT")"; PUB="$(absolute "$PUB")"
cd "$(dirname "${BASH_SOURCE[0]}")/.."   # this script lives in packaging/
TMP="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"

# Sparkle's tools, fetched again and checked against the pinned SHA-256.
ver="$(sed -n 's/^SPARKLE_VERSION="\(.*\)"/\1/p' packaging/build_macos.sh)"
sum="$(sed -n 's/^SPARKLE_SHA256="\(.*\)"/\1/p' packaging/build_macos.sh)"
[ -n "$ver" ] && [ -n "$sum" ] || { echo "::error::no pinned Sparkle in build_macos.sh"; exit 1; }
txz="$TMP/Sparkle-$ver.tar.xz"
curl -fsSL -o "$txz" "https://github.com/sparkle-project/Sparkle/releases/download/$ver/Sparkle-$ver.tar.xz"
[ "$(shasum -a 256 "$txz" | cut -d' ' -f1)" = "$sum" ] || { echo "::error::Sparkle checksum mismatch"; exit 1; }
rm -rf "$TMP/sparkle"; mkdir -p "$TMP/sparkle"
tar -xJf "$txz" -C "$TMP/sparkle"

work="$(mktemp -d "$TMP/ailurus-feed.XXXXXX")"
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/feed"
cp "$DMG" "$work/feed/ailurus-memory-$V-macos.dmg"
# Release notes: this version's section of CHANGELOG.md, shown in Sparkle's window.
awk -v v="$V" '
  /^## / { if (on) exit; if (index($0, "[" v "]")) { on = 1; next } }
  on' CHANGELOG.md > "$work/notes.md"
[ -s "$work/notes.md" ] || echo "Ailurus Memory $V" > "$work/notes.md"
if [ -n "${GH_TOKEN:-}" ]; then
    gh api markdown -f mode=gfm -f text="$(cat "$work/notes.md")" > "$work/feed/ailurus-memory-$V-macos.html"
else
    { echo "<pre>"; sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' "$work/notes.md"; echo "</pre>"; } > "$work/feed/ailurus-memory-$V-macos.html"
fi
# Its output is kept: when the app carries another public key than the one that signs, it
# only warns and leaves the signature out -- that warning is what to look for.
if ! "$TMP/sparkle/bin/generate_appcast" \
    --ed-key-file - --embed-release-notes \
    --download-url-prefix "https://github.com/$REPO/releases/download/$RELEASE_TAG/" \
    --link "https://github.com/$REPO" \
    -o "$work/appcast.xml" "$work/feed" > "$work/generate_appcast.log" 2>&1; then
    cat "$work/generate_appcast.log"; echo "::error::generate_appcast failed"; exit 1
fi
cat "$work/generate_appcast.log"
grep -q 'sparkle:edSignature=' "$work/appcast.xml" \
    || { echo "::error::the appcast has no signature (generate_appcast said the above)"; exit 1; }
grep -q "releases/download/$RELEASE_TAG/ailurus-memory-$V-macos.dmg" "$work/appcast.xml" \
    || { echo "::error::the appcast does not point at this release's DMG"; exit 1; }
grep -q "<sparkle:version>$V</sparkle:version>" "$work/appcast.xml" \
    || { echo "::error::the appcast does not name version $V"; exit 1; }
# The feed's signature must verify, over this DMG, for the public key given -- in a release
# the one in the repository, the one inside the app. A secret holding any other key would
# still produce a signature, and every installed app would refuse the update.
python3 packaging/verify_update_signature.py "$work/appcast.xml" "$DMG" "$PUB"
mkdir -p "$(dirname "$OUT")"
cp "$work/appcast.xml" "$OUT"
