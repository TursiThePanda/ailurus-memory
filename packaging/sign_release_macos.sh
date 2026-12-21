#!/usr/bin/env bash
# Sign the app inside a DMG with the release certificate and make the DMG again.
#
#   P12_PASSWORD=... ./packaging/sign_release_macos.sh <the .p12> <DMG in> <DMG out>
#
# The release job (macos-sign, a tag) and the trial job (macos-trial, a manual run) both
# call this very script; they differ only in the .p12 they hand it: the real one from the
# secrets, or a throw-away one with the same name made in the trial job. So a failure in
# the way the app is signed shows up in the trial and not first on a release.
#
# What it does, in this order (a failure names the step it happened in):
#   keychain      a temporary keychain, put FIRST in the user's search list
#   import        the .p12 into it (import_signing_cert.sh)
#   partition     the key may be used by codesign without a prompt
#   identity      the one code-signing identity in it, which must be "Ailurus Memory Signing"
#   unpack        the app out of the DMG
#   sign          sign_macos.sh
#   requirement   the app's designated requirement is pinned to that certificate
#   update key    the app carries packaging/sparkle-public-key.txt
#   dmg           the signed app into a new DMG
# On the way out, however it ends, the user's keychain search list is put back exactly as it
# was, the temporary keychain is deleted and the working folder is removed.
#
# Why the search list: `codesign --keychain` only NARROWS the search, it does not add the
# keychain to it. A keychain that is not in the list gives "The specified item could not be
# found in the keychain" when the identity is looked up (Apple's developer forums, thread
# 728073) -- which is how release 1.9.0 failed on the runner.
#
# Environment:
#   P12_PASSWORD                  the .p12's password (required)
#   AILURUS_SIGN_NAME             expected identity name (default: Ailurus Memory Signing)
#   AILURUS_PUBLIC_KEY_FILE       the update key the app must carry (default: the repository's)
#   RUNNER_TEMP / TMPDIR          where the working folder goes
set -euo pipefail

P12="${1:?usage: sign_release_macos.sh <p12 file> <DMG in> <DMG out>}"
DMG_IN="${2:?usage: sign_release_macos.sh <p12 file> <DMG in> <DMG out>}"
DMG_OUT="${3:?usage: sign_release_macos.sh <p12 file> <DMG in> <DMG out>}"
: "${P12_PASSWORD:?P12_PASSWORD is not set}"

absolute() { case "$1" in /*) printf '%s' "$1" ;; *) printf '%s' "$PWD/$1" ;; esac; }
P12="$(absolute "$P12")"; DMG_IN="$(absolute "$DMG_IN")"; DMG_OUT="$(absolute "$DMG_OUT")"
cd "$(dirname "${BASH_SOURCE[0]}")/.."   # this script lives in packaging/
ROOT="$PWD"
. "$ROOT/packaging/hdiutil_retry_macos.sh"
NAME="${AILURUS_SIGN_NAME:-Ailurus Memory Signing}"
PUBKEY="${AILURUS_PUBLIC_KEY_FILE:-$ROOT/packaging/sparkle-public-key.txt}"

STEP="start"
WORK=""
KC=""
MNT=""
SAVED=()
LIST_CHANGED=0

cleanup() {
    rc=$?
    trap - EXIT
    set +e
    if [ "$rc" -ne 0 ]; then
        echo "::error::signing failed in the step '$STEP'"
        if [ "$STEP" = sign ] || [ "$STEP" = requirement ]; then
            # no secret in either, and it is what one needs to see to understand the failure
            echo "search list now:"; security list-keychains -d user
            [ -z "$KC" ] || security find-identity -p codesigning "$KC"
        fi
    fi
    [ -z "$MNT" ] || hdiutil detach "$MNT" >/dev/null 2>&1
    if [ "$LIST_CHANGED" -eq 1 ]; then
        security list-keychains -d user -s ${SAVED[@]+"${SAVED[@]}"} \
            || echo "::error::the keychain search list could NOT be restored"
    fi
    [ -z "$KC" ] || security delete-keychain "$KC" >/dev/null 2>&1
    [ -z "$WORK" ] || rm -rf "$WORK"
    exit "$rc"
}
trap cleanup EXIT

STEP=keychain
WORK="$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/ailurus-sign.XXXXXX")"
KC="$WORK/ailurus-sign.keychain-db"
KCPW="$(uuidgen)"
# the list as it is: one quoted path per line
while IFS= read -r line; do
    line="${line#"${line%%[![:space:]]*}"}"; line="${line%"${line##*[![:space:]]}"}"
    line="${line#\"}"; line="${line%\"}"
    [ -z "$line" ] || SAVED+=("$line")
done < <(security list-keychains -d user)
security create-keychain -p "$KCPW" "$KC"
security set-keychain-settings -lut 3600 "$KC"
security unlock-keychain -p "$KCPW" "$KC"
LIST_CHANGED=1
security list-keychains -d user -s "$KC" ${SAVED[@]+"${SAVED[@]}"}

STEP=import
# says which secret is wrong (password or file) instead of leaving security's own error
P12_PASSWORD="$P12_PASSWORD" "$ROOT/packaging/import_signing_cert.sh" "$KC" "$P12"

STEP=partition
security set-key-partition-list -S apple-tool:,apple: -s -k "$KCPW" "$KC" >/dev/null

STEP=identity
# the one identity in the throwaway keychain, by its SHA-1 fingerprint
found="$(security find-identity -p codesigning "$KC")"
ident="$(printf '%s\n' "$found" | sed -n 's/^ *1) \([0-9A-F]\{40\}\) .*/\1/p')"
[ -n "$ident" ] || { echo "::error::no code signing identity in the .p12"; exit 1; }
printf '%s\n' "$found" | grep -q "\"$NAME\"" \
    || { echo "::error::the identity is not \"$NAME\""; exit 1; }

STEP=unpack
MNT="$WORK/dmg"
mkdir -p "$WORK/app"
hdiutil attach -readonly -nobrowse -mountpoint "$MNT" "$DMG_IN" >/dev/null
ditto "$MNT/Ailurus Memory.app" "$WORK/app/Ailurus Memory.app"
hdiutil_retry hdiutil detach "$MNT"
MNT=""
APP="$WORK/app/Ailurus Memory.app"

STEP=sign
AILURUS_SIGN_IDENTITY="$ident" AILURUS_SIGN_KEYCHAIN="$KC" "$ROOT/packaging/sign_macos.sh" "$APP"

STEP=requirement
# self-signed: codesign writes the certificate as "root" (the leaf is its own root)
want="$(printf '%s' "$ident" | tr 'A-F' 'a-f')"
codesign -d -r- "$APP" 2>&1 | grep -Eq "certificate (leaf|root) = H\"$want\"" \
    || { echo "::error::the app's requirement is not pinned to the release certificate"; exit 1; }

STEP="update key"
# the key inside the app is the one in the repository, the one the feed is signed for
[ "$(plutil -extract SUPublicEDKey raw "$APP/Contents/Info.plist")" = "$(tr -d '[:space:]' < "$PUBKEY")" ] \
    || { echo "::error::the app carries another update key than $PUBKEY"; exit 1; }

STEP=dmg
rm -f "$DMG_OUT" "$DMG_OUT.sha256"
"$ROOT/packaging/make_dmg_macos.sh" "$APP" "$DMG_OUT"
STEP=done
