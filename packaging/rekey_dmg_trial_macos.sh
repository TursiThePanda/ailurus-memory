#!/usr/bin/env bash
# Trial run only: put another public update key into the app of a DMG and make a new DMG.
#
#   ./packaging/rekey_dmg_trial_macos.sh <DMG in> <public key file> <DMG out>
#
# generate_appcast signs a feed only for an app that carries the public half of the signing
# key; the app from the build carries the release one, and the trial signs with a
# throw-away key. So the trial changes the key in the app and nothing else, then calls the
# release scripts unchanged. Never part of a release.
set -euo pipefail

DMG_IN="${1:?usage: rekey_dmg_trial_macos.sh <DMG in> <public key file> <DMG out>}"
PUB="${2:?usage: rekey_dmg_trial_macos.sh <DMG in> <public key file> <DMG out>}"
DMG_OUT="${3:?usage: rekey_dmg_trial_macos.sh <DMG in> <public key file> <DMG out>}"
absolute() { case "$1" in /*) printf '%s' "$1" ;; *) printf '%s' "$PWD/$1" ;; esac; }
DMG_IN="$(absolute "$DMG_IN")"; PUB="$(absolute "$PUB")"; DMG_OUT="$(absolute "$DMG_OUT")"
cd "$(dirname "${BASH_SOURCE[0]}")/.."   # this script lives in packaging/
ROOT="$PWD"
. "$ROOT/packaging/hdiutil_retry_macos.sh"

WORK="$(mktemp -d "${TMPDIR:-/tmp}/ailurus-rekey.XXXXXX")"
MNT=""
trap '[ -z "$MNT" ] || hdiutil detach "$MNT" >/dev/null 2>&1; rm -rf "$WORK"' EXIT
mkdir -p "$WORK/mnt" "$WORK/app"
MNT="$WORK/mnt"
hdiutil attach -readonly -nobrowse -mountpoint "$MNT" "$DMG_IN" >/dev/null
ditto "$MNT/Ailurus Memory.app" "$WORK/app/Ailurus Memory.app"
hdiutil_retry hdiutil detach "$MNT"
MNT=""
# The swap would hide a build that carries a wrong key until the release itself, so the key
# from the build is checked first, against the repository's.
[ "$(plutil -extract SUPublicEDKey raw "$WORK/app/Ailurus Memory.app/Contents/Info.plist")" \
    = "$(tr -d '[:space:]' < "$ROOT/packaging/sparkle-public-key.txt")" ] \
    || { echo "::error::the built app carries another update key than packaging/sparkle-public-key.txt"; exit 1; }
plutil -replace SUPublicEDKey -string "$(tr -d '[:space:]' < "$PUB")" \
    "$WORK/app/Ailurus Memory.app/Contents/Info.plist"
"$ROOT/packaging/make_dmg_macos.sh" "$WORK/app/Ailurus Memory.app" "$DMG_OUT"
