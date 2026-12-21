#!/usr/bin/env python3
"""Check that the update feed's signature belongs to the public key in the repository.

    verify_update_signature.py <appcast.xml> <the .dmg> <sparkle-public-key.txt>

generate_appcast signs with whatever private key it is given. If that is not the private
half of the key built into the app (SUPublicEDKey), the release goes out, every installed
app rejects the update, and the next release cannot repair it. This script takes the
sparkle:edSignature from the feed and verifies it over the DMG's bytes with the PUBLIC key
from the repository, so it fails exactly in that case.

It does not use `sign_update --verify`: that command takes the private key and derives the
public one from it, so it would agree with whatever key signed the feed.

No private key is read, passed or printed here. Pure Python (Ed25519, RFC 8032, hashlib
only): the runner's Python needs no package, and nothing is installed in the job that holds
the secrets. Exit 0 = the signature is valid for that key; 1 = it is not, with the reason.
"""
import base64
import hashlib
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

SPARKLE_NS = "http://www.andymatuschak.org/xml-namespaces/sparkle"

# ---- Ed25519 verification (RFC 8032, section 5.1), the reference algorithm
_P = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _P - 2, _P) % _P
_I = pow(2, (_P - 1) // 4, _P)


def _inv(x):
    return pow(x, _P - 2, _P)


def _x_from_y(y, sign):
    xx = (y * y - 1) * _inv(_D * y * y + 1) % _P
    x = pow(xx, (_P + 3) // 8, _P)
    if (x * x - xx) % _P:
        x = x * _I % _P
    if (x * x - xx) % _P:
        return None
    if x & 1 != sign:
        x = _P - x
    return x


_BY = 4 * _inv(5) % _P
_BX = _x_from_y(_BY, 0)
_B = (_BX, _BY, 1, _BX * _BY % _P)


def _add(p, q):
    a = (p[1] - p[0]) * (q[1] - q[0]) % _P
    b = (p[1] + p[0]) * (q[1] + q[0]) % _P
    c = 2 * p[3] * q[3] * _D % _P
    d = 2 * p[2] * q[2] % _P
    e, f, g, h = b - a, d - c, d + c, b + a
    return (e * f % _P, g * h % _P, f * g % _P, e * h % _P)


def _mul(s, p):
    q = (0, 1, 1, 0)
    while s:
        if s & 1:
            q = _add(q, p)
        p = _add(p, p)
        s >>= 1
    return q


def _decode(b):
    n = int.from_bytes(b, "little")
    y, sign = n & ((1 << 255) - 1), n >> 255
    if y >= _P:
        return None
    x = _x_from_y(y, sign)
    if x is None or (x == 0 and sign):
        return None
    return (x, y, 1, x * y % _P)


def _same(p, q):
    return (p[0] * q[2] - q[0] * p[2]) % _P == 0 and (p[1] * q[2] - q[1] * p[2]) % _P == 0


def ed25519_verify(public: bytes, message: bytes, signature: bytes) -> bool:
    if len(public) != 32 or len(signature) != 64:
        return False
    a, r = _decode(public), _decode(signature[:32])
    s = int.from_bytes(signature[32:], "little")
    if a is None or r is None or s >= _L:
        return False
    h = int.from_bytes(hashlib.sha512(signature[:32] + public + message).digest(), "little") % _L
    return _same(_mul(s, _B), _add(r, _mul(h, a)))


def _b64(text: str, what: str, size: int) -> bytes:
    try:
        raw = base64.b64decode(text.strip(), validate=True)
    except Exception:
        raise SystemExit(f"{what} is not base64")
    if len(raw) != size:
        raise SystemExit(f"{what} is {len(raw)} bytes, not {size}")
    return raw


def check(appcast: Path, dmg: Path, keyfile: Path) -> str:
    """Returns a message on success; raises SystemExit(message) on any failure."""
    try:
        key_text = keyfile.read_text(encoding="utf-8")
        data = dmg.read_bytes()
        root = ET.parse(appcast).getroot()
    except (ET.ParseError, OSError) as e:
        raise SystemExit(f"cannot read an input: {e}")
    public = _b64(key_text, f"the public key in {keyfile.name}", 32)
    encl = list(root.iter("enclosure"))
    if len(encl) != 1:
        raise SystemExit(f"the feed has {len(encl)} enclosures, expected exactly one")
    e = encl[0]
    url = e.get("url", "")
    if url.rsplit("/", 1)[-1] != dmg.name:
        raise SystemExit(f"the feed's enclosure is {url!r}, not {dmg.name}")
    sig_text = e.get(f"{{{SPARKLE_NS}}}edSignature")
    if not sig_text:
        raise SystemExit("the feed's enclosure carries no sparkle:edSignature")
    signature = _b64(sig_text, "sparkle:edSignature", 64)
    if e.get("length") not in (None, str(len(data))):
        raise SystemExit(f"the feed says the DMG is {e.get('length')} bytes, it is {len(data)}")
    if not ed25519_verify(public, data, signature):
        raise SystemExit(
            "the update signature does NOT verify for the public key in the repository "
            f"({keyfile.name}): SPARKLE_ED_PRIVATE_KEY is not the private half of it, or the "
            "DMG is not the one that was signed. Installed apps would reject this update.")
    return f"update signature verifies for {keyfile.name} over {dmg.name}"


def main(argv):
    if len(argv) != 4:
        print("usage: verify_update_signature.py <appcast.xml> <dmg> <public-key-file>", file=sys.stderr)
        return 2
    try:
        print(check(Path(argv[1]), Path(argv[2]), Path(argv[3])))
    except SystemExit as e:
        print(f"::error::{e.code}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
