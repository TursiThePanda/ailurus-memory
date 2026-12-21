"""packaging/sign_release_macos.sh, run with a stand-in `security`, `codesign`, `hdiutil`...

The script changes the user's keychain search list, so it is never run for real outside a CI
runner. Here it runs against stubs that keep the search list in a file and behave like the
real tools where it matters: `codesign --keychain K` fails ("The specified item could not be
found in the keychain") unless K is in the search list -- the failure of release 1.9.0.

What is checked: the temporary keychain is first in the list while signing; however the
script ends the list is exactly what it was and the keychain is gone; a failure names its step.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(os.path.abspath(__file__)).parent.parent
SCRIPT = HERE / "packaging" / "sign_release_macos.sh"

checks = []


def check(label, ok, detail=""):
    checks.append((label, bool(ok)))
    print(("  ok   " if ok else "  FAIL ") + label + (f"  -- {detail}" if detail and not ok else ""))


HASH = "A1B2C3D4E5F60718293A4B5C6D7E8F9012345678"
START_LIST = '    "/Users/x/Library/Keychains/login.keychain-db"\n    "/Library/Keychains/My Keys.keychain-db"\n'

STUBS = {
    "security": r'''#!/bin/bash
S="$STUB_STATE"
echo "security $*" >> "$S/log"
case "$1" in
  list-keychains)
    if [ "${4:-}" = "-s" ]; then
      shift 4; : > "$S/list"
      for k in "$@"; do printf '    "%s"\n' "$k" >> "$S/list"; done
    else cat "$S/list"; fi ;;
  create-keychain) touch "${@: -1}" ;;
  delete-keychain) rm -f "${@: -1}"; echo deleted >> "$S/events" ;;
  import) [ "${STUB_FAIL:-}" = import ] && { echo "MAC verification failed"; exit 1; }; exit 0 ;;
  find-identity)
    n="${STUB_NAME:-Ailurus Memory Signing}"
    printf '  1) %s "%s"\n     1 valid identities found\n' "$STUB_HASH" "$n" ;;
  *) exit 0 ;;
esac
''',
    "codesign": r'''#!/bin/bash
S="$STUB_STATE"
echo "codesign $*" >> "$S/log"
case " $* " in
  *" -d -r- "*) echo "designated => identifier x and certificate root = H\"$(printf %s "$STUB_HASH" | tr A-F a-f)\""; exit 0 ;;
  *" --sign "*)
    kc=""; prev=""
    for a in "$@"; do [ "$prev" = --keychain ] && kc="$a"; prev="$a"; done
    if [ -n "$kc" ] && ! grep -qF "\"$kc\"" "$S/list"; then
      echo "error: The specified item could not be found in the keychain."; exit 1
    fi
    [ -z "$kc" ] || [ "$(head -1 "$S/list")" = "    \"$kc\"" ] || echo "not first" >> "$S/events"
    [ "${STUB_FAIL:-}" = sign ] && { echo "boom"; exit 1; }
    exit 0 ;;
  *) exit 0 ;;
esac
''',
    "hdiutil": r'''#!/bin/bash
case "$1" in
  attach) prev=""; for a in "$@"; do [ "$prev" = -mountpoint ] && mp="$a"; prev="$a"; done
          mkdir -p "$mp/Ailurus Memory.app/Contents/MacOS"; echo "mounted $mp" >> "$STUB_STATE/events" ;;
  create) : > "${@: -1}" ;;
  detach) echo detached >> "$STUB_STATE/events" ;;
esac
exit 0
''',
    "ditto": '#!/bin/bash\ncp -R "$1" "$2"\n',
    "plutil": '#!/bin/bash\ncat "$STUB_PUBKEY"\n',
}


def run(extra_env=None, name="ok"):
    root = Path(tempfile.mkdtemp(prefix="sign-release-test-", dir=os.environ.get("TMPDIR")))
    try:
        state = root / "state"; state.mkdir()
        (state / "list").write_text(START_LIST)
        (state / "log").write_text("")
        (state / "events").write_text("")
        bin_ = root / "bin"; bin_.mkdir()
        for n, body in STUBS.items():
            (bin_ / n).write_text(body)
            (bin_ / n).chmod(0o755)
        (root / "in.dmg").write_text("dmg")
        (root / "sign.p12").write_text("p12")
        pubkey = root / "pub.txt"
        pubkey.write_text("PUBKEY\n")
        tmp = root / "tmp"; tmp.mkdir()
        env = dict(os.environ, PATH=f"{bin_}:{os.environ['PATH']}", STUB_STATE=str(state),
                   STUB_HASH=HASH, STUB_PUBKEY=str(pubkey), P12_PASSWORD="pw",
                   AILURUS_PUBLIC_KEY_FILE=str(pubkey), RUNNER_TEMP=str(tmp), **(extra_env or {}))
        r = subprocess.run(["bash", str(SCRIPT), str(root / "sign.p12"), str(root / "in.dmg"),
                            str(root / "out" / "out.dmg")], env=env, capture_output=True, text=True)
        return {
            "rc": r.returncode, "out": r.stdout + r.stderr,
            "list": (state / "list").read_text(), "log": (state / "log").read_text(),
            "events": (state / "events").read_text(), "dmg": (root / "out" / "out.dmg").exists(),
            "left": sorted(p.name for p in tmp.iterdir()),
        }
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main():
    if sys.platform == "win32":
        print("  note a macOS script; skipped on Windows")
        return
    for t in ("bash", "file", "shasum", "uuidgen", "find", "xargs"):
        if not shutil.which(t):
            print(f"  note no {t} here; skipped")
            return

    r = run()
    check("a normal run succeeds and makes the DMG", r["rc"] == 0 and r["dmg"], r["out"])
    check("the user's search list is exactly what it was", r["list"] == START_LIST, r["list"])
    check("the temporary keychain was put in the list first (codesign found it there)",
          "specified item" not in r["out"] and "not first" not in r["events"], r["out"] + r["events"])
    check("the temporary keychain is deleted", "deleted" in r["events"])
    check("the working folder is gone", r["left"] == [], str(r["left"]))
    check("the search list was set before the certificate was imported",
          r["log"].index("list-keychains -d user -s") < r["log"].index("security import"))

    r = run({"STUB_FAIL": "sign"})
    check("a failed signature fails the script and names the step", r["rc"] != 0 and "step 'sign'" in r["out"], r["out"])
    check("... the list is restored", r["list"] == START_LIST, r["list"])
    check("... the keychain is deleted and nothing is left behind", "deleted" in r["events"] and r["left"] == [])
    check("... no DMG is made", not r["dmg"])

    r = run({"STUB_FAIL": "import"})
    check("a bad .p12 names the import step", r["rc"] != 0 and "step 'import'" in r["out"], r["out"])
    check("... the list is restored and the keychain deleted", r["list"] == START_LIST and "deleted" in r["events"])

    r = run({"STUB_NAME": "Somebody Else"})
    check("another identity name is refused at the identity step", r["rc"] != 0 and "step 'identity'" in r["out"], r["out"])
    check("... the list is restored", r["list"] == START_LIST)

    failed = [l for l, ok in checks if not ok]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} passed")
    sys.exit(1 if failed else 0)


main()
