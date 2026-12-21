"""packaging/make_dmg_macos.sh with a stand-in `hdiutil` that fails the way the GitHub runners do.

Checked: two "Resource busy" and then success builds the image; permanent "Resource busy" stops
after five attempts with a non-zero exit and no half-written image; any other error is not
retried; every failure is printed with the text of the error.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(os.path.abspath(__file__)).parent.parent
SCRIPT = HERE / "packaging" / "make_dmg_macos.sh"

checks = []


def check(label, ok, detail=""):
    checks.append((label, bool(ok)))
    print(("  ok   " if ok else "  FAIL ") + label + (f"  -- {detail}" if detail and not ok else ""))


# STUB_MODE: busy<N> = N busy failures, then success; always_busy; other
HDIUTIL = r'''#!/bin/bash
[ "$1" = create ] || exit 0
n=$(cat "$STUB_STATE/count" 2>/dev/null || echo 0); n=$((n + 1)); echo "$n" > "$STUB_STATE/count"
out="${@: -1}"
case "$STUB_MODE" in
  busy2) [ "$n" -gt 2 ] || { echo partial > "$out"; echo "hdiutil: create failed - Resource busy" >&2; exit 16; } ;;
  always_busy) echo partial > "$out"; echo "hdiutil: create failed - Resource busy" >&2; exit 16 ;;
  other) echo "hdiutil: create failed - No space left on device" >&2; exit 1 ;;
esac
: > "$out"
exit 0
'''


def run(mode):
    root = Path(tempfile.mkdtemp(prefix="hdiutil-retry-test-", dir=os.environ.get("TMPDIR")))
    try:
        state = root / "state"; state.mkdir()
        bin_ = root / "bin"; bin_.mkdir()
        (bin_ / "hdiutil").write_text(HDIUTIL); (bin_ / "hdiutil").chmod(0o755)
        (bin_ / "ditto").write_text('#!/bin/bash\ncp -R "$1" "$2"\n'); (bin_ / "ditto").chmod(0o755)
        # a Mac has shasum, a Linux machine may not; what it prints does not matter here
        (bin_ / "shasum").write_text('#!/bin/bash\necho "0  $3"\n'); (bin_ / "shasum").chmod(0o755)
        app = root / "Ailurus Memory.app"
        (app / "Contents" / "MacOS").mkdir(parents=True)
        dmg = root / "out" / "x.dmg"
        env = dict(os.environ, PATH=f"{bin_}:{os.environ['PATH']}", STUB_STATE=str(state),
                   STUB_MODE=mode, AILURUS_HDIUTIL_PAUSES="0 0 0 0", TMPDIR=str(root))
        r = subprocess.run(["bash", str(SCRIPT), str(app), str(dmg)], env=env,
                           capture_output=True, text=True, timeout=60)
        cnt = state / "count"
        return r, int(cnt.read_text()) if cnt.exists() else 0, dmg.exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


if sys.platform == "win32":
    print("  note a macOS script; skipped on Windows")
    raise SystemExit(0)

r, n, exists = run("busy2")
check("two busy then success: exit 0", r.returncode == 0, r.stderr + r.stdout)
check("two busy then success: three attempts", n == 3, str(n))
check("two busy then success: image there", exists)
check("a failure is printed with the error text", "Resource busy" in r.stderr, r.stderr)

r, n, exists = run("always_busy")
check("always busy: non-zero exit", r.returncode != 0)
check("always busy: five attempts", n == 5, str(n))
check("always busy: no half-written image", not exists)
check("always busy: every failure printed", r.stderr.count("hdiutil failed") == 5, r.stderr)

r, n, exists = run("other")
check("other error: non-zero exit", r.returncode != 0)
check("other error: one attempt", n == 1, str(n))
check("other error: its text printed", "No space left" in r.stderr, r.stderr)

bad = [label for label, ok in checks if not ok]
print(f"{len(checks) - len(bad)}/{len(checks)} checks passed")
raise SystemExit(1 if bad else 0)
