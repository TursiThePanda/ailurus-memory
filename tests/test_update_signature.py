"""The release's two gates: the update signature against the repository's public key, and the
signing certificate's password.

Keys here are made for the test only. The signer below is the RFC 8032 algorithm written
from the same helpers the verifier uses, so it is itself checked against the RFC's test
vectors (and against openssl, when this machine's openssl can do Ed25519) before it is
trusted to produce the signatures the verifier is judged on.
"""
import base64
import hashlib
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(os.path.abspath(__file__)).parent.parent
PKG = HERE / "packaging"

spec = importlib.util.spec_from_file_location("vus", PKG / "verify_update_signature.py")
vus = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vus)

checks = []


def check(label, ok, detail=""):
    checks.append((label, bool(ok)))
    print(("  ok   " if ok else "  FAIL ") + label + (f"  -- {detail}" if detail and not ok else ""))


def _encode(p):
    zi = vus._inv(p[2])
    x, y = p[0] * zi % vus._P, p[1] * zi % vus._P
    return (y | ((x & 1) << 255)).to_bytes(32, "little")


def _expand(seed):
    h = hashlib.sha512(seed).digest()
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, h[32:]


def public_of(seed):
    return _encode(vus._mul(_expand(seed)[0], vus._B))


def sign(seed, msg):
    a, prefix = _expand(seed)
    pub = public_of(seed)
    r = int.from_bytes(hashlib.sha512(prefix + msg).digest(), "little") % vus._L
    big_r = _encode(vus._mul(r, vus._B))
    h = int.from_bytes(hashlib.sha512(big_r + pub + msg).digest(), "little") % vus._L
    return big_r + ((r + h * a) % vus._L).to_bytes(32, "little")


def appcast(dmg_name, signature=None, length=None, url_name=None):
    attrs = f'url="https://example.invalid/releases/download/v1/{url_name or dmg_name}" type="application/octet-stream"'
    if length is not None:
        attrs += f' length="{length}"'
    if signature is not None:
        attrs += f' sparkle:edSignature="{base64.b64encode(signature).decode()}"'
    return ('<?xml version="1.0"?><rss version="2.0" xmlns:sparkle="http://www.andymatuschak.org/'
            f'xml-namespaces/sparkle"><channel><item><enclosure {attrs}/></item></channel></rss>')


def run(tmp, feed_text, dmg_bytes, pub):
    (tmp / "app.dmg").write_bytes(dmg_bytes)
    (tmp / "appcast.xml").write_text(feed_text, encoding="utf-8")
    (tmp / "key.txt").write_text(base64.b64encode(pub).decode() + "\n", encoding="utf-8")
    return subprocess.run([sys.executable, "-I", str(PKG / "verify_update_signature.py"),
                           str(tmp / "appcast.xml"), str(tmp / "app.dmg"), str(tmp / "key.txt")],
                          capture_output=True, text=True)


def main():
    # ---- the signer and verifier agree with the RFC
    seed = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    check("RFC 8032 test 1: public key", public_of(seed).hex()
          == "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
    sig = sign(seed, b"")
    check("RFC 8032 test 1: signature", sig.hex() == (
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
        "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"))
    check("the verifier accepts it", vus.ed25519_verify(public_of(seed), b"", sig))
    check("the verifier rejects a changed message", not vus.ed25519_verify(public_of(seed), b"x", sig))
    bad = bytearray(sig); bad[40] ^= 1
    check("the verifier rejects a changed signature", not vus.ed25519_verify(public_of(seed), b"", bytes(bad)))

    openssl = shutil.which("openssl")
    if openssl:
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            pem = d / "k.pem"
            r = subprocess.run([openssl, "genpkey", "-algorithm", "ed25519", "-out", str(pem)],
                               capture_output=True)
            if r.returncode == 0:
                (d / "m").write_bytes(b"hello disk image")
                # -rawin needs OpenSSL 3.0; 1.1.1 makes the key but cannot sign with it
                r = subprocess.run([openssl, "pkeyutl", "-sign", "-inkey", str(pem), "-rawin",
                                    "-in", str(d / "m"), "-out", str(d / "s")], capture_output=True)
                if r.returncode == 0:
                    der = subprocess.run([openssl, "pkey", "-in", str(pem), "-pubout", "-outform", "DER"],
                                         capture_output=True, check=True).stdout
                    check("the verifier accepts a signature made by openssl",
                          vus.ed25519_verify(der[-32:], b"hello disk image", (d / "s").read_bytes()))
                else:
                    print("  note this openssl cannot sign Ed25519 (no -rawin); the RFC vectors stand in")
            else:
                print("  note this openssl has no Ed25519; the RFC vectors stand in")

    # ---- the script, as the workflow runs it
    dmg = os.urandom(5000)
    good, other = os.urandom(32), os.urandom(32)
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        r = run(d, appcast("app.dmg", sign(good, dmg), len(dmg)), dmg, public_of(good))
        check("the right key passes", r.returncode == 0, r.stderr + r.stdout)

        r = run(d, appcast("app.dmg", sign(other, dmg), len(dmg)), dmg, public_of(good))
        check("another key fails, and says so", r.returncode == 1 and "does NOT verify" in r.stderr, r.stderr)

        r = run(d, appcast("app.dmg", sign(good, dmg), len(dmg)), dmg + b"!", public_of(good))
        check("a changed DMG fails", r.returncode == 1, r.stderr)
        changed = bytearray(dmg); changed[7] ^= 1
        r = run(d, appcast("app.dmg", sign(good, dmg), len(dmg)), bytes(changed), public_of(good))
        check("a DMG with one bit changed fails with the signature message",
              r.returncode == 1 and "does NOT verify" in r.stderr, r.stderr)

        r = run(d, appcast("app.dmg", None, len(dmg)), dmg, public_of(good))
        check("a missing signature fails", r.returncode == 1 and "no sparkle:edSignature" in r.stderr, r.stderr)

        r = run(d, appcast("app.dmg", b"short", len(dmg)), dmg, public_of(good))
        check("a signature of the wrong length fails", r.returncode == 1, r.stderr)

        r = run(d, appcast("app.dmg", sign(good, dmg), len(dmg), url_name="other.dmg"), dmg, public_of(good))
        check("a feed that points at another file fails", r.returncode == 1 and "not app.dmg" in r.stderr, r.stderr)

        r = run(d, "<rss", dmg, public_of(good))
        check("an unreadable feed fails", r.returncode == 1, r.stderr)

        (d / "key.txt").write_text("not a key", encoding="utf-8")
        r = subprocess.run([sys.executable, "-I", str(PKG / "verify_update_signature.py"),
                            str(d / "appcast.xml"), str(d / "app.dmg"), str(d / "key.txt")],
                           capture_output=True, text=True)
        check("a malformed public key fails", r.returncode == 1, r.stderr)

        # no private key in the script: it takes none and reads no environment
        src = (PKG / "verify_update_signature.py").read_text(encoding="utf-8")
        check("the script never reads the environment or a private key",
              "environ" not in src and "getenv" not in src)

    # ---- the certificate password. `security` is a stub that answers the way the real one does
    # (wording of `security import` on macOS: "MAC verification failed during PKCS12 import
    if sys.platform == "win32":
        print("  note the .p12 import checks run a bash script made for macOS; skipped on Windows")
    else:
        # (wrong password?)"), so this runs on any machine; the import itself is Apple's.
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "bin").mkdir()
            stub = d / "bin" / "security"
            stub.write_text('#!/bin/bash\n'
                            '[ "$1" = import ] || exit 0\n'
                            'pw=""; while [ $# -gt 0 ]; do [ "$1" = -P ] && pw="$2"; shift; done\n'
                            'if [ "$pw" = right-pass ]; then exit 0; fi\n'
                            'if [ "$pw" = junk ]; then echo "security: SecKeychainItemImport: Unknown format in import." >&2; exit 1; fi\n'
                            'echo "security: SecKeychainItemImport: MAC verification failed during PKCS12 import (wrong password?)" >&2; exit 1\n')
            stub.chmod(0o755)
            (d / "t.p12").write_bytes(b"x")
            (d / "empty.p12").write_bytes(b"")
            script = str(PKG / "import_signing_cert.sh")
            path = f"{d / 'bin'}:{os.environ['PATH']}"

            def imp(pw, f="t.p12"):
                env = {k: v for k, v in os.environ.items() if k != "P12_PASSWORD"}
                env["PATH"] = path
                if pw is not None:
                    env["P12_PASSWORD"] = pw
                return subprocess.run(["bash", script, str(d / "kc"), str(d / f)],
                                      capture_output=True, text=True, env=env)
            r = imp("wrong-pass")
            check("a wrong .p12 password stops the import and names the password secret",
                  r.returncode == 1 and "AILURUS_SIGN_P12_PASSWORD does not open" in r.stdout
                  and "wrong-pass" not in r.stdout + r.stderr, r.stdout + r.stderr)
            r = imp("junk")
            check("a file that is no .p12 stops the import and names the file secret",
                  r.returncode == 1 and "AILURUS_SIGN_P12 is not a readable" in r.stdout, r.stdout + r.stderr)
            r = imp("right-pass", "empty.p12")
            check("an empty file stops the import", r.returncode == 1 and "empty" in r.stdout, r.stdout)
            check("the right password imports", imp("right-pass").returncode == 0)
            if sys.platform == "win32":
                print("  note the no-password case is skipped on Windows")
            else:
                check("no password at all stops the import", imp(None).returncode != 0)

    failed = [l for l, ok in checks if not ok]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} passed")
    sys.exit(1 if failed else 0)


main()
