#!/usr/bin/env bash
# Try an update of "Ailurus Memory.app" end to end, on a Mac only, with a throw-away update
# source and key (the real release is not made here). It takes the same road as release.yml:
# the app goes into a DMG (make_dmg_macos.sh), the newer DMG is what the update source
# offers, and the appcast is written and signed by Sparkle's generate_appcast with the key
# read from stdin.
#
#   ./packaging/try_update_macos.sh build     builds 0.0.1 and 0.0.2, makes both DMGs and
#                                              the signed update source, then the package
#   ./packaging/try_update_macos.sh serve     serves the update source on 127.0.0.1:18081
#                                              (Ctrl-C ends it)
#
# `build` does everything that needs the signing identity, hdiutil and the network; `serve`
# needs none of them and opens nothing but one listening socket on 127.0.0.1.
#
# The result, in $AILURUS_TRY_DIR/package/ (default dist/try-update/package/), is what a
# second Mac needs to repeat the try: the OLD version's DMG, the update source with the NEW
# one, serve.sh and README.txt. Both apps are signed with the same identity, which is what
# makes the update acceptable to Sparkle (the same designated requirement) -- `build`
# checks that. On the Mac: open the old DMG, copy the app to /Applications, run serve.sh,
# start the app (the server runs), choose "Check for Updates..." and install 0.0.2. The app
# must stop its server, let go of port 8080, be replaced and come up again as 0.0.2 -- by
# itself when the passphrase is in the Keychain ("Remember passphrase in Keychain"; macOS asks
# once whether the new version may use it), after asking for it otherwise.
#
# Environment:
#   AILURUS_SIGN_IDENTITY, AILURUS_SIGN_KEYCHAIN   as for build_macos.sh (unset: ad hoc)
#   PYTHON                       as for build_macos.sh (also needs `cryptography`)
#   AILURUS_TRY_DIR            key, update source, package (default: dist/try-update)
#   AILURUS_TRY_FEED_PORT      default 18081; the address and port are local to this try and
#                              are built into the old app (it asks http://127.0.0.1:<port>/)
#
# The Sparkle key made here is a THROW-AWAY one: a file in $AILURUS_TRY_DIR (mode 600),
# never the Keychain, never git. It is handed to generate_appcast on stdin, as in
# release.yml. Only its public half goes into the app, through the AILURUS_SPARKLE_PUBLIC_KEY
# build variable. Delete the folder and the throw-away key is gone.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."   # this script lives in packaging/

DIR="${AILURUS_TRY_DIR:-dist/try-update}"
PORT="${AILURUS_TRY_FEED_PORT:-18081}"
PY="${PYTHON:-.venv/bin/python}"
FEED="$DIR/feed"
PKG="$DIR/package"
KEY="$DIR/sparkle_private_key"
OLD=0.0.1
NEW=0.0.2
APPNAME="Ailurus Memory.app"
export AILURUS_SPARKLE_CACHE="${AILURUS_SPARKLE_CACHE:-dist/sparkle}"
SPARKLE_BIN="$AILURUS_SPARKLE_CACHE/2.10.1/bin"      # keep in step with build_macos.sh

dmg_name() { echo "ailurus-memory-$1-macos.dmg"; }

make_key() {
    # 32 random bytes, base64: the file format generate_appcast reads with --ed-key-file.
    "$PY" - "$KEY" <<'PYEOF'
import base64, os, sys
from cryptography.hazmat.primitives import serialization as S
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
k = Ed25519PrivateKey.generate()
seed = k.private_bytes(S.Encoding.Raw, S.PrivateFormat.Raw, S.NoEncryption())
fd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as f:
    f.write(base64.b64encode(seed).decode())
PYEOF
}

public_key() {
    "$PY" - "$KEY" <<'PYEOF'
import base64, sys
from cryptography.hazmat.primitives import serialization as S
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
seed = base64.b64decode(open(sys.argv[1]).read())
k = Ed25519PrivateKey.from_private_bytes(seed)
print(base64.b64encode(k.public_key().public_bytes(S.Encoding.Raw, S.PublicFormat.Raw)).decode())
PYEOF
}

requirement() {
    # the designated requirement of an app, without the identifier line's noise
    codesign -d -r- "$1" 2>&1 | sed -n 's/^designated => //p'
}

cmd_build() {
    [ "$(uname -s)" = Darwin ] || { echo "run this on a Mac"; exit 1; }
    mkdir -p "$DIR"
    [ -f "$KEY" ] || { make_key; echo "made the throw-away key $KEY"; }
    PUB="$(public_key)"

    export AILURUS_SPARKLE_FEED_URL="http://127.0.0.1:$PORT/appcast.xml"
    export AILURUS_SPARKLE_PUBLIC_KEY="$PUB"
    for v in "$OLD" "$NEW"; do
        ./packaging/build_macos.sh "$v"
    done

    # Updates need one signer. With a real identity the designated requirement pins its
    # certificate, so equal requirements mean the same identity.
    if [ "${AILURUS_SIGN_IDENTITY:--}" != "-" ]; then
        [ "$(requirement "dist/macos/$OLD/$APPNAME")" = "$(requirement "dist/macos/$NEW/$APPNAME")" ] \
            || { echo "the two apps do not carry the same designated requirement"; exit 1; }
    fi

    # Both versions go into a DMG the way release.yml does it.
    mkdir -p "$DIR/dmg"
    for v in "$OLD" "$NEW"; do
        ./packaging/make_dmg_macos.sh "dist/macos/$v/$APPNAME" "$DIR/dmg/$(dmg_name "$v")"
    done

    # The update source holds the NEW version only; the old one is what gets installed.
    # generate_appcast reads the private key from stdin, as in release.yml.
    [ -x "$SPARKLE_BIN/generate_appcast" ] || { echo "no $SPARKLE_BIN/generate_appcast"; exit 1; }
    rm -rf "$FEED"; mkdir -p "$FEED"
    cp "$DIR/dmg/$(dmg_name "$NEW")" "$FEED/"
    printf '%s' "$(cat "$KEY")" | "$SPARKLE_BIN/generate_appcast" \
        --ed-key-file - \
        --download-url-prefix "http://127.0.0.1:$PORT/" \
        -o "$FEED/appcast.xml" "$FEED"
    grep -q 'sparkle:edSignature=' "$FEED/appcast.xml" || { echo "the appcast has no signature"; exit 1; }
    grep -q "http://127.0.0.1:$PORT/$(dmg_name "$NEW")" "$FEED/appcast.xml" \
        || { echo "the appcast does not point at the new DMG"; exit 1; }
    grep -q "<sparkle:version>$NEW</sparkle:version>" "$FEED/appcast.xml" \
        || { echo "the appcast does not name version $NEW"; exit 1; }
    # The DMG's signature as the appcast states it, checked once more with Sparkle's own tool.
    GOT="$(sed -n 's/.*sparkle:edSignature="\([^"]*\)".*/\1/p' "$FEED/appcast.xml")"
    "$SPARKLE_BIN/sign_update" --verify --ed-key-file "$KEY" "$FEED/$(dmg_name "$NEW")" "$GOT"
    echo "appcast: $FEED/appcast.xml  (DMG signature verified)"

    make_package
    echo
    echo "old version, to install:  $PKG/$(dmg_name "$OLD")"
    echo "update source (NEW):      $PKG/feed/"
    echo "next, here:               ./packaging/try_update_macos.sh serve"
    echo "next, elsewhere:          the whole folder $PKG (serve.sh, README.txt)"
}

make_package() {
    rm -rf "$PKG"; mkdir -p "$PKG"
    cp "$DIR/dmg/$(dmg_name "$OLD")" "$DIR/dmg/$(dmg_name "$OLD").sha256" "$PKG/"
    cp -R "$FEED" "$PKG/feed"
    cat > "$PKG/serve.sh" <<SH
#!/bin/sh
# Serves the update source on this Mac only (127.0.0.1:$PORT). Ctrl-C ends it.
cd "\$(dirname "\$0")/feed" || exit 1
echo "serving \$PWD on http://127.0.0.1:$PORT/ (this Mac only); Ctrl-C to stop"
exec python3 -m http.server $PORT --bind 127.0.0.1
SH
    chmod +x "$PKG/serve.sh"
    cat > "$PKG/README.txt" <<TXT
Trying an update of Ailurus Memory $OLD -> $NEW (local only, throw-away key).

1. Open $(dmg_name "$OLD") and copy "Ailurus Memory" to /Applications. (The certificate is
   self-made: if macOS refuses the first launch, use System Settings > Privacy & Security >
   "Open Anyway", see "First launch.txt".)
2. In Terminal:  sh serve.sh      (leave it running)
3. Start Ailurus Memory, unlock it so that its server runs, choose "Check for Updates...",
   install $NEW.
4. Expected: the menu shows "Stopping..." for a moment, the app comes back as $NEW (by
   itself when the passphrase is in the Keychain and you answer the macOS question with
   "Always Allow", after asking for it otherwise) and
   http://127.0.0.1:8080 answers again.
5. Ctrl-C the server; delete the app if you do not want $NEW.

The old app asks http://127.0.0.1:$PORT/appcast.xml; nothing else is contacted.
TXT
    (cd "$PKG" && shasum -a 256 -c "$(dmg_name "$OLD").sha256" >/dev/null)
}

cmd_serve() {
    [ -f "$FEED/appcast.xml" ] || { echo "nothing to serve: run '$0 build' first"; exit 1; }
    echo "serving $FEED on http://127.0.0.1:$PORT/ (this Mac only); Ctrl-C to stop"
    exec "$PY" -m http.server "$PORT" --bind 127.0.0.1 --directory "$FEED"
}

case "${1:-}" in
    build) cmd_build ;;
    serve) cmd_serve ;;
    *) echo "usage: $0 build | serve"; exit 2 ;;
esac
