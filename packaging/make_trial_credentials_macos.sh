#!/usr/bin/env bash
# Throw-away credentials for the trial run of the release workflow (never for a release).
#
#   ./packaging/make_trial_credentials_macos.sh <empty folder>
#
# Makes, in that folder:
#   trial.p12                  a self-signed code-signing certificate named like the release
#                              one ("Ailurus Memory Signing"), its key inside; password in
#                              trial.p12.password
#   sparkle_private_key        a fresh EdDSA key, the file format generate_appcast reads
#   sparkle_public_key.txt     its public half, base64
# Nothing here is a secret and nothing outlives the runner. The certificate is made with the
# system's own openssl (LibreSSL): its .p12 uses the older ciphers every macOS reads, which
# a Homebrew OpenSSL 3 one does not. The EdDSA key needs Python's `cryptography`.
set -euo pipefail

DIR="${1:?usage: make_trial_credentials_macos.sh <empty folder>}"
mkdir -p "$DIR"
[ -z "$(ls -A "$DIR")" ] || { echo "$DIR is not empty"; exit 1; }
SSL=/usr/bin/openssl
[ -x "$SSL" ] || SSL=openssl
NAME="Ailurus Memory Signing"

printf '%s\n' \
    '[req]' 'distinguished_name = dn' 'x509_extensions = ext' 'prompt = no' \
    '[dn]' "CN = $NAME" \
    '[ext]' 'basicConstraints = critical,CA:false' 'keyUsage = critical,digitalSignature' \
    'extendedKeyUsage = critical,codeSigning' > "$DIR/cert.cnf"
"$SSL" req -x509 -newkey rsa:2048 -nodes -days 2 -config "$DIR/cert.cnf" \
    -keyout "$DIR/key.pem" -out "$DIR/cert.pem" 2>/dev/null
pw="$(uuidgen)"
printf '%s' "$pw" > "$DIR/trial.p12.password"
"$SSL" pkcs12 -export -inkey "$DIR/key.pem" -in "$DIR/cert.pem" -name "$NAME" \
    -passout "pass:$pw" -out "$DIR/trial.p12"
rm -f "$DIR/key.pem" "$DIR/cert.pem" "$DIR/cert.cnf"

python3 -c '
import base64, os, sys
from cryptography.hazmat.primitives import serialization as S
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
d = sys.argv[1]
k = Ed25519PrivateKey.generate()
seed = k.private_bytes(S.Encoding.Raw, S.PrivateFormat.Raw, S.NoEncryption())
fd = os.open(os.path.join(d, "sparkle_private_key"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as f:
    f.write(base64.b64encode(seed).decode())
pub = k.public_key().public_bytes(S.Encoding.Raw, S.PublicFormat.Raw)
with open(os.path.join(d, "sparkle_public_key.txt"), "w") as f:
    f.write(base64.b64encode(pub).decode() + "\n")
' "$DIR"
echo "trial credentials made in $DIR"
