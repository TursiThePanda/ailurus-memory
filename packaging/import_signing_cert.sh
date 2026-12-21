#!/usr/bin/env bash
# Import the release certificate (.p12) into a keychain, or stop and say what is wrong.
#
#   P12_PASSWORD=... ./packaging/import_signing_cert.sh <keychain file> <the .p12>
#
# The release workflow runs this in the job that holds AILURUS_SIGN_P12_PASSWORD. A wrong
# password (or a file that is not a .p12 -- a secret pasted with a line break, say) used to
# end the job with `security`'s own error and nothing to say which secret to fix.
# The password comes from the environment, never from a file; it is not printed.
set -uo pipefail

KC="${1:?usage: import_signing_cert.sh <keychain file> <p12 file>}"
P12="${2:?usage: import_signing_cert.sh <keychain file> <p12 file>}"
: "${P12_PASSWORD:?P12_PASSWORD is not set}"

[ -s "$P12" ] || { echo "::error::the certificate file is empty: secret AILURUS_SIGN_P12 holds nothing usable"; exit 1; }

if ! out="$(security import "$P12" -k "$KC" -P "$P12_PASSWORD" -T /usr/bin/codesign 2>&1)"; then
    if printf '%s' "$out" | grep -qiE 'MAC verification failed|wrong password|passphrase'; then
        echo "::error::the password in AILURUS_SIGN_P12_PASSWORD does not open the .p12 in AILURUS_SIGN_P12"
    else
        echo "::error::AILURUS_SIGN_P12 is not a readable .p12 (it should be the file's base64, on one line): $out"
    fi
    exit 1
fi
