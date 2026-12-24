"""The Linux install: generated unit and desktop entry, and install.sh's guard rails.

The bug this guards against is not a crash. Both files were committed with the author's
own paths inside them -- `%h/projects/ai-memory-mcp` in the unit, the author's home directory in
the .desktop -- so they installed cleanly for anybody and then pointed at a directory
that did not exist on their machine. Nothing fails loudly; the service just never comes
up. So the checks here are about WHERE the paths come from: this checkout and this
interpreter, never a constant.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from ai_memory import cli
checks = []


def check(label, ok, detail=""):
    checks.append((label, bool(ok)))
    print(("  ok   " if ok else "  FAIL ") + label + (f"  -- {detail}" if detail and not ok else ""))


def _usable_bash() -> bool:
    """Windows ships C:\\Windows\\System32\\bash.exe as the WSL launcher, so `which`
    finds a bash that exits with an error when no distribution is installed. Ask it to
    do something and see, rather than trusting the name (found on the Windows VM,
    2026-08-30)."""
    if not shutil.which("bash"):
        return False
    try:
        r = subprocess.run(["bash", "-c", "echo ok"], capture_output=True, text=True,
                           timeout=20)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0 and r.stdout.strip() == "ok"


def quoting_checks():
    """A checkout in a directory with a space: systemd split ExecStart= and Environment=
    at it, and the desktop files could not be loaded at all."""
    if sys.platform != "linux":
        print("  SKIPPED  unit and desktop quoting is Linux-only")
        return
    with tempfile.TemporaryDirectory() as tmp:
        # (a % as well is escaped, but GLib then cannot find the program: its limit)
        root = Path(tmp) / "my projects $x (1)"
        python = root / "bin" / "python"
        (root / "ai_memory" / "desktop").mkdir(parents=True)
        python.parent.mkdir()
        # stands in for both interpreters and records what it was started with
        python.write_text('#!/bin/sh\nprintf "%s|" "$@" > "$(dirname "$0")/args"\n')
        python.chmod(0o755)
        real = cli.ROOT, sys.executable, os.environ.get("AI_MEMORY_DB"), cli._system_python
        try:
            cli.ROOT, sys.executable = root, str(python)
            cli._system_python = lambda: str(python)
            os.environ["AI_MEMORY_DB"] = str(root / "memory.db")
            unit, desktop, autostart = cli._texts()
        finally:
            cli.ROOT, sys.executable, cli._system_python = real[0], real[1], real[3]
            if real[2] is None:
                os.environ.pop("AI_MEMORY_DB", None)
            else:
                os.environ["AI_MEMORY_DB"] = real[2]
        lines = dict(l.split("=", 1) for l in unit.splitlines() if "=" in l and l[0] != "#")
        check("the unit quotes the interpreter",
              lines["ExecStart"].startswith('"') and '" -m ai_memory.cli run' in lines["ExecStart"],
              lines["ExecStart"])
        check("...and the whole database assignment",
              lines["Environment"].startswith('"AI_MEMORY_DB='), lines["Environment"])
        check("...but not WorkingDirectory, where quotes would be part of the path",
              lines["WorkingDirectory"] == str(root))
        check("% is doubled, so neither format reads it as a code",
              cli._unit_word("/a%h") == "/a%%h" and cli._desktop_word("/a%h") == "/a%%h")
        check("desktop entries quote what they run",
              'Exec="' in desktop and 'indicator.py"' in autostart)

        if shutil.which("systemd-analyze"):
            file = Path(tmp) / "ai-memory-quoting.service"
            file.write_text(unit)
            r = subprocess.run(["systemd-analyze", "verify", str(file)],
                               capture_output=True, text=True)
            bad = [l for l in r.stderr.splitlines() if "ai-memory-quoting" in l]
            check("systemd accepts the unit", not bad, "; ".join(bad))
        else:
            print("  SKIPPED  no systemd-analyze")

        # GLib is what a desktop uses to start these; launch them for real
        launcher = ("import sys; from gi.repository import Gio, GLib; "
                    "Gio.DesktopAppInfo.new_from_filename(sys.argv[1]).launch([], None); "
                    "loop = GLib.MainLoop(); GLib.timeout_add(1000, loop.quit); loop.run()")
        if cli._has_gi():
            args = python.parent / "args"
            for name, text, want in (
                    ("start", desktop, "-m|ai_memory.cli|start|"),
                    ("indicator", autostart, f"{root}/ai_memory/desktop/indicator.py|")):
                file = Path(tmp) / f"{name}.desktop"
                file.write_text(text)
                args.unlink(missing_ok=True)
                r = subprocess.run([cli._system_python(), "-c", launcher, str(file)],
                                   capture_output=True, text=True, timeout=30)
                got = args.read_text() if args.exists() else ""
                check(f"the {name} entry starts the right program with the right arguments",
                      got == want, got or r.stderr[-200:])
        else:
            print("  SKIPPED  no system python with gi")


def run_install_and_uninstall(sh: Path):
    """install.sh on a throw-away checkout and HOME, with stand-ins for the venv."""
    with tempfile.TemporaryDirectory() as tmp:
        repo, home, other = (Path(tmp) / n for n in ("repo", "home", "other"))
        log = Path(tmp) / "calls"
        for folder in (repo / "packaging", repo / ".venv" / "bin", home, other / "ai_memory",
                       Path(tmp) / "bin"):
            folder.mkdir(parents=True)
        shutil.copy(sh, repo / "packaging" / "install.sh")
        stubs = {repo / ".venv/bin/python": "python", repo / ".venv/bin/ai-memory": "ai-memory",
                 Path(tmp) / "bin/systemctl": "systemctl"}     # never the real one
        for path, name in stubs.items():
            path.write_text(f'#!/bin/sh\necho "{name} $*" >> "{log}"\n')
            path.chmod(0o755)
        env = dict(os.environ, HOME=str(home), PATH=f"{tmp}/bin{os.pathsep}{os.environ['PATH']}")

        def install(*args):
            return subprocess.run(["bash", str(repo / "packaging/install.sh"), *args],
                                  cwd=other, env=env, capture_output=True, text=True,
                                  stdin=subprocess.DEVNULL, timeout=60)

        r = install("--no-autostart")
        calls = log.read_text()
        check("install.sh runs from another checkout's directory", r.returncode == 0,
              r.stderr[-200:])
        check("...and calls the venv's ai-memory, not a module found in that directory",
              "ai-memory install-service" in calls and "ai-memory autostart off" in calls
              and "-m ai_memory" not in calls, calls)

        real_home = os.environ.get("HOME")
        try:
            os.environ["HOME"] = str(home)
            written = cli.install_icons()
        finally:
            os.environ["HOME"] = real_home or ""
        written += [home / ".config/autostart/ai-memory-indicator.desktop",
                    home / ".config/systemd/user/ai-memory.service",
                    home / ".local/share/applications/ai-memory.desktop"]
        for path in written[-3:]:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x")
        db = home / ".local/share/ai-memory/memory.db"
        db.parent.mkdir(parents=True)
        db.write_text("x")
        r = install("--uninstall")
        left = [str(p) for p in written if p.exists()]
        check("--uninstall succeeds", r.returncode == 0, r.stderr[-200:])
        check("...removes the unit, both desktop entries and the icons",
              len(written) == 5 and not left, str(left))
        check("...and leaves the database", db.exists())


def main():
    unit, desktop, autostart = cli._texts()

    check("unit runs the package from THIS checkout",
          f"ExecStart={sys.executable} -m ai_memory.cli run" in unit
          and f"WorkingDirectory={cli.ROOT}" in unit)
    check("unit points the database at the resolved path",
          # quoted when it has a space, as macOS's "Application Support" does
          "Environment=" + cli._unit_word(f"AI_MEMORY_DB={cli.paths.db_path()}") in unit)
    check("unit is installable (has [Install] and a WantedBy target)",
          "[Install]" in unit and "WantedBy=" in unit)
    # The comment in the unit says the passphrase must not be here; what matters is
    # that no Environment= line actually carries one.
    env_lines = [l for l in unit.splitlines() if l.startswith("Environment=")]
    check("no Environment= line carries a passphrase",
          not any("PASS" in l.upper() for l in env_lines), str(env_lines))
    check("desktop entry starts and stops through the package",
          "-m ai_memory.cli start" in desktop and "-m ai_memory.cli stop" in desktop
          and f"Path={cli.ROOT}" in desktop)

    # The real test of "generated, not hardcoded": move the checkout and the paths move.
    real_here, real_exe = cli.ROOT, sys.executable
    try:
        cli.ROOT = Path("/opt/ai-memory")
        sys.executable = str(Path("/opt/ai-memory/.venv/bin/python"))
        moved_unit, moved_desktop, moved_autostart = cli._texts()
    finally:
        cli.ROOT, sys.executable = real_here, real_exe
    elsewhere = Path("/opt/ai-memory")   # str() of this is \opt\ai-memory on Windows
    check("a checkout somewhere else generates paths there",
          f"WorkingDirectory={elsewhere}" in moved_unit
          and f"Path={elsewhere}" in moved_desktop)
    check("...and keeps none of the original checkout's path",
          str(real_here) not in moved_unit and str(real_here) not in moved_desktop
          and str(real_here) not in moved_autostart)
    # The DATABASE path is still under the user's home and should be -- that is where
    # their memory lives. What must not survive a move is the CHECKOUT path.
    check("no checkout path from this machine is baked in".replace("/", os.sep),
          "/projects/ai-memory-mcp" not in moved_unit
          and "/projects/ai-memory-mcp" not in moved_desktop
          and "/projects/ai-memory-mcp" not in moved_autostart)

    # The indicator is the one thing that must NOT run on the venv interpreter: it needs
    # gi, which the venv does not have. Getting this wrong produces an autostart entry
    # that fails silently at every login. Linux-only: there is no indicator elsewhere,
    # and _system_python() has nothing to find.
    if sys.platform == "linux":
        check("the indicator autostart runs indicator.py on the SYSTEM python",
              f"{cli._system_python()} {cli.ROOT}/ai_memory/desktop/indicator.py" in autostart)
        check("...which is not the venv interpreter",
              cli._system_python() != sys.executable
              or not Path(sys.executable).is_relative_to(cli.ROOT))
    else:
        print("  SKIPPED  the tray indicator is Linux-only")

    # --print must be exactly that: printing, not writing.
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, HOME=tmp, XDG_CONFIG_HOME=f"{tmp}/.config",
                   XDG_DATA_HOME=f"{tmp}/.local/share")
        r = subprocess.run([sys.executable, "-m", "ai_memory.cli", "install-service", "--print"],
                           capture_output=True, text=True, env=env, cwd=HERE)
        check("install-service --print succeeds", r.returncode == 0, r.stderr[-200:])
        check("...prints all three files", "[Unit]" in r.stdout
              and r.stdout.count("[Desktop Entry]") == 2)
        wrote = list(Path(tmp).rglob("ai-memory.*"))
        check("...and writes nothing", not wrote, str(wrote))

    quoting_checks()

    sh = Path(HERE) / "packaging" / "install.sh"
    body = sh.read_text()
    # The generated-unit checks above are platform-independent and worth running
    # everywhere. Actually EXECUTING install.sh needs a shell, so those checks are
    # skipped where there is none rather than failing there.
    if _usable_bash():
        check("install.sh is executable", os.access(sh, os.X_OK))
        r = subprocess.run(["bash", "-n", str(sh)], capture_output=True, text=True)
        check("install.sh parses", r.returncode == 0, r.stderr[-200:])
        r = subprocess.run(["bash", str(sh), "--help"], capture_output=True, text=True)
        check("install.sh --help works without touching anything", r.returncode == 0)
        r = subprocess.run(["bash", str(sh), "--nonsense"], capture_output=True, text=True)
        check("install.sh rejects an unknown option instead of guessing", r.returncode == 2)
        if sys.platform == "linux":
            run_install_and_uninstall(sh)
    else:
        print("  SKIPPED  running install.sh -- no bash on this platform")

    check("install.sh sets -euo pipefail", "set -euo pipefail" in body)
    # The one thing it must never do, stated as a test so a later edit has to argue
    # with it: no deletion of the store, in any branch.
    check("install.sh never removes the database",
          not any("memory.db" in line and ("rm " in line or "rm -" in line)
                  for line in body.splitlines()))

    bad = [l for l, o in checks if not o]
    print(f"\n{len(checks) - len(bad)}/{len(checks)} passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
