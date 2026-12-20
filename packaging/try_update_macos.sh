#!/usr/bin/env bash
# Try an update of "Ailurus Memory.app" end to end, on this Mac only, with a throw-away
# update source and key (the real release is not made here).
#
#   ./packaging/try_update_macos.sh build     builds 0.0.1 and 0.0.2, signs the update source
#   ./packaging/try_update_macos.sh serve     serves it on http://127.0.0.1:18081 (Ctrl-C ends it)
#
# `build` does everything that needs the signing identity and the network; `serve` needs
# neither and opens nothing but one listening socket on 127.0.0.1.
#
# Then: copy dist/macos/0.0.1/"Ailurus Memory.app" to /Applications, start it (the
# server runs), choose "Check for Updates..." in its menu and install 0.0.2. The app must
# stop its server, let go of port 8080, be replaced and come up again as 0.0.2 -- by
# itself when the passphrase is in the Keychain ("Remember passphrase in Keychain"), after
# asking for it otherwise.
#
# Environment:
#   AILURUS_SIGN_IDENTITY, AILURUS_SIGN_KEYCHAIN   as for build_macos.sh (unset: ad-hoc)
#   PYTHON                       as for build_macos.sh (also needs `cryptography`)
#   AILURUS_TRY_DIR            key, update source (default: dist/try-update)
#   AILURUS_TRY_FEED_PORT      default 18081
#
# The Sparkle key made here is a THROW-AWAY one: a file in $AILURUS_TRY_DIR (mode 600),
# never the Keychain, never git. Only its public half goes into the app, through the
# AILURUS_SPARKLE_PUBLIC_KEY build variable. Delete the folder and the throw-away key is gone.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."   # this script lives in packaging/

DIR="${AILURUS_TRY_DIR:-dist/try-update}"
PORT="${AILURUS_TRY_FEED_PORT:-18081}"
PY="${PYTHON:-.venv/bin/python}"
FEED="$DIR/feed"
KEY="$DIR/sparkle_private_key"
OLD=0.0.1
NEW=0.0.2
APPNAME="Ailurus Memory.app"
export AILURUS_SPARKLE_CACHE="${AILURUS_SPARKLE_CACHE:-dist/sparkle}"
SPARKLE_BIN="$AILURUS_SPARKLE_CACHE/2.10.1/bin"      # keep in step with build_macos.sh

make_key() {
    # 32 random bytes, base64: the file format sign_update / generate_appcast read with
    # --ed-key-file. Printed: the public half, base64.
    "$PY" - "$KEY" <<'PYEOF'
import base64, os, sys
from cryptography.hazmat.primitives import serialization as S
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
k = Ed25519PrivateKey.generate()
seed = k.private_bytes(S.Encoding.Raw, S.PrivateFormat.Raw, S.NoEncryption())
fd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as f:
    f.write(base64.b64encode(seed).decode())
print(base64.b64encode(k.public_key().public_bytes(S.Encoding.Raw, S.PublicFormat.Raw)).decode())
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

cmd_build() {
    [ "$(uname -s)" = Darwin ] || { echo "run this on a Mac"; exit 1; }
    mkdir -p "$DIR"
    [ -f "$KEY" ] || { make_key >/dev/null; echo "made the throw-away key $KEY"; }
    PUB="$(public_key)"

    export AILURUS_SPARKLE_FEED_URL="http://127.0.0.1:$PORT/appcast.xml"
    export AILURUS_SPARKLE_PUBLIC_KEY="$PUB"
    for v in "$OLD" "$NEW"; do
        ./packaging/build_macos.sh "$v"
    done

    # The update source holds the NEW version only; the old one is what gets installed.
    rm -rf "$FEED"; mkdir -p "$FEED"
    ZIP="Ailurus-Memory-$NEW.zip"
    ditto -c -k --sequesterRsrc --keepParent "dist/macos/$NEW/$APPNAME" "$FEED/$ZIP"
    # The appcast is written here, not by generate_appcast: that tool unpacks every archive
    # into ~/Library/Caches, which is one more thing to go wrong for a one-item feed.
    SIG="$("$SPARKLE_BIN/sign_update" -p --ed-key-file "$KEY" "$FEED/$ZIP")"
    [ -n "$SIG" ] || { echo "sign_update gave no signature"; exit 1; }
    LEN="$(stat -f%z "$FEED/$ZIP")"
    cat > "$FEED/appcast.xml" <<XML
<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:sparkle="http://www.andymatuschak.org/xml-namespaces/sparkle">
  <channel>
    <title>Ailurus Memory (local update source)</title>
    <item>
      <title>Version $NEW</title>
      <pubDate>$(LC_ALL=C date -u +"%a, %d %b %Y %H:%M:%S +0000")</pubDate>
      <sparkle:version>$NEW</sparkle:version>
      <sparkle:shortVersionString>$NEW</sparkle:shortVersionString>
      <sparkle:minimumSystemVersion>13.0</sparkle:minimumSystemVersion>
      <enclosure url="http://127.0.0.1:$PORT/$ZIP" length="$LEN" type="application/octet-stream"
                 sparkle:edSignature="$SIG"/>
    </item>
  </channel>
</rss>
XML
    # The archive's signature as the appcast states it, checked once more with Sparkle's own tool.
    GOT="$(sed -n 's/.*sparkle:edSignature="\([^"]*\)".*/\1/p' "$FEED/appcast.xml")"
    "$SPARKLE_BIN/sign_update" --verify --ed-key-file "$KEY" "$FEED/$ZIP" "$GOT"
    echo "appcast: $FEED/appcast.xml  (archive signature verified)"
    echo
    echo "built:  dist/macos/$OLD/$APPNAME   <- install this one"
    echo "        dist/macos/$NEW/$APPNAME   <- what the update source offers"
    echo "next:   ./packaging/try_update_macos.sh serve"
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
