"""Start at login on macOS: the LaunchAgent file, and its place in the autostart API.

Pure Python, runs on every platform. Nothing here touches the real ~/Library: the agents
folder and the "Applications" folders are redirected into a temporary directory, and
launchctl is never called by the code under test (a mock would say so if it were).

Windows and Linux: their autostart_status/set_autostart branches are covered by
test_autostart.py; here only that the macOS branch is not taken for them.
"""
import os
import plistlib
import stat
import sys
import tempfile
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from ai_memory import cli  # noqa: E402
from ai_memory.core import launchagent as la  # noqa: E402

checks = []


def check(label, ok, detail=""):
    checks.append((label, bool(ok)))
    print(("  ok   " if ok else "  FAIL ") + label + ("" if ok else f"   {detail}"))


def main():
    tmp = Path(tempfile.mkdtemp())
    apps, agents = tmp / "Applications", tmp / "LaunchAgents"
    apps.mkdir()
    app = apps / "Ailurus Memory.app"
    (app / "Contents" / "MacOS").mkdir(parents=True)
    downloads = tmp / "Downloads" / "Ailurus Memory.app"
    translocated = tmp / "AppTranslocation" / "ABC" / "d" / "Ailurus Memory.app"

    with mock.patch.object(la, "agents_dir", lambda: agents), \
         mock.patch.object(la, "application_dirs", lambda: (apps,)), \
         mock.patch("subprocess.run", side_effect=AssertionError("launchctl must not run")), \
         mock.patch("subprocess.Popen", side_effect=AssertionError("nothing may be started")):

        # ---- which bundle, and whether it counts as installed
        exe = str(app / "Contents" / "MacOS" / "ailurus-memory")
        check("the bundle is found from the executable", la.current_bundle(exe) == app)
        check("a plain script is no bundle", la.current_bundle("/usr/bin/python3") is None)
        check("not frozen (source checkout): no bundle", la.current_bundle() is None)
        check("in Applications counts", la.in_applications(app))
        check("in Downloads does not", not la.in_applications(downloads))
        check("a translocated copy does not", not la.in_applications(translocated))
        check("no bundle does not", not la.in_applications(None))
        check("a subfolder of Applications does not",
              not la.in_applications(apps / "Tools" / "Ailurus Memory.app"))

        # ---- off by default, and refused outside Applications
        st = la.status(app)
        check("default: available from Applications, and off",
              st.available and not st.enabled and not la.plist_path().exists())
        check("enabling from Downloads is refused and writes nothing",
              la.enable(downloads) != "" and not agents.exists())
        check("status of a copy in Downloads: not available",
              not la.status(downloads).available)

        # ---- on
        check("enable from Applications succeeds", la.enable(app) == "")
        data = plistlib.loads(la.plist_path().read_bytes())
        check("the plist runs the app with open -a at load, in the GUI session only",
              data == {"Label": la.LABEL,
                       "ProgramArguments": ["/usr/bin/open", "-a", str(app)],
                       "RunAtLoad": True, "LimitLoadToSessionType": "Aqua"}, str(data))
        if sys.platform == "win32":
            print("  note the group/world writable check is skipped on Windows (no POSIX permissions)")
        else:
            check("the file is not group/world writable (launchd refuses such a plist)",
                  not (la.plist_path().stat().st_mode & (stat.S_IWGRP | stat.S_IWOTH)))
        check("no temporary file is left behind",
              [p.name for p in agents.iterdir()] == [f"{la.LABEL}.plist"])
        check("status now says enabled", la.status(app).enabled)
        check("...also for a copy elsewhere (so it can be switched off from anywhere)",
              la.status(downloads).enabled and not la.status(downloads).available)

        # ---- the API shared with the web and the command line
        with mock.patch.object(cli.sys, "platform", "darwin"), \
             mock.patch.object(la, "current_bundle", lambda executable=None: app):
            check("autostart_status on macOS: one switch, marked as macOS",
                  cli.autostart_status() == {"service": True, "indicator": None, "mac": True},
                  str(cli.autostart_status()))
            check("autostart off removes the file", cli.set_autostart("service", False)
                  == "autostart: off" and not la.plist_path().exists())
            check("autostart_status after that: off", cli.autostart_status()["service"] is False)
            check("autostart on writes it again", cli.set_autostart("service", True)
                  == "autostart: on" and la.plist_path().exists())
        with mock.patch.object(cli.sys, "platform", "darwin"), \
             mock.patch.object(la, "current_bundle", lambda executable=None: downloads):
            check("from Downloads an existing entry is shown (and can be switched off)",
                  cli.autostart_status()["service"] is True)
            cli.set_autostart("service", False)
            check("from Downloads, with no entry, autostart is 'not applicable'",
                  cli.autostart_status()["service"] is None)
            msg = cli.set_autostart("service", True)
            check("from Downloads switching on is refused with a reason, writes nothing",
                  "not switched on" in msg and "Applications" in msg
                  and not la.plist_path().exists(), msg)
        for plat in ("linux", "win32"):
            with mock.patch.object(cli.sys, "platform", plat), \
                 mock.patch.object(cli.shutil, "which", lambda n: None):
                check(f"{plat} does not take the macOS branch",
                      "mac" not in cli.autostart_status())

        # ---- refresh: follows a moved app, never switches anything on
        la.disable()
        check("refresh does not switch it on", la.refresh(app) is False
              and not la.plist_path().exists())
        la.enable(app)
        check("refresh leaves a correct entry alone", la.refresh(app) is False)
        other = apps / "Ailurus Memory 2.app"
        other.mkdir()
        check("refresh repoints an entry that names another copy", la.refresh(other) is True
              and la.read()["ProgramArguments"][-1] == str(other))
        check("refresh does nothing from Downloads", la.refresh(downloads) is False
              and la.read()["ProgramArguments"][-1] == str(other))
        la.plist_path().write_bytes(b"not a plist")
        check("a damaged file reads as off, not as a crash",
              la.read() is None and not la.status(app).enabled)

    bad = [label for label, ok in checks if not ok]
    print(f"\n{len(checks) - len(bad)}/{len(checks)} passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
