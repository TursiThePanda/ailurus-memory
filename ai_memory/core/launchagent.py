"""Starting the macOS app at login: one LaunchAgent plist in ~/Library/LaunchAgents.

Pure Python (plistlib), no AppKit, so the admin web -- which runs in the server process of
the same bundle -- and the command line use it too, and the tests run anywhere.

Three rules, each one a lesson:

* OFF by default. Nothing here is called unless the person asks.
* Written only when the app runs from /Applications (or ~/Applications). A copy in
  Downloads, on a disk image or in a translocated read-only location would be written
  into a login item that points at a place that goes away; the next login would then
  fail silently, or start a stale copy.
* A file, never `launchctl`. Bootstrapping the agent would start the app a second time
  right now (RunAtLoad). launchd reads ~/Library/LaunchAgents by itself at the next
  login; removing the file stops that. The agent runs `open -a`, so the app is started
  the way Finder starts it (LaunchServices, no Terminal environment).
"""
from __future__ import annotations

import os
import plistlib
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

LABEL = "io.github.tursithepanda.ailurus-memory"


def agents_dir() -> Path:
    return Path.home() / "Library" / "LaunchAgents"


def plist_path() -> Path:
    return agents_dir() / f"{LABEL}.plist"


def current_bundle(executable: str | None = None) -> Path | None:
    """The .app this process runs from (frozen builds only), or None: the program is
    <bundle>.app/Contents/MacOS/<name>."""
    if executable is None:
        if not getattr(sys, "frozen", False):
            return None
        executable = sys.executable
    exe = Path(os.path.abspath(executable))
    if exe.parent.name != "MacOS" or exe.parent.parent.name != "Contents":
        return None
    bundle = exe.parent.parent.parent
    return bundle if bundle.suffix == ".app" else None


def application_dirs() -> tuple[Path, ...]:
    return Path("/Applications"), Path.home() / "Applications"


def in_applications(bundle: Path | None) -> bool:
    """Directly inside /Applications or ~/Applications, and not an AppTranslocation copy."""
    if bundle is None or "AppTranslocation" in bundle.parts:
        return False
    return bundle.parent in application_dirs()


def wanted(bundle: Path) -> dict:
    return {"Label": LABEL,
            "ProgramArguments": ["/usr/bin/open", "-a", str(bundle)],
            "RunAtLoad": True,
            "LimitLoadToSessionType": "Aqua"}


def read() -> dict | None:
    """The plist on disk, or None if it is absent or unreadable."""
    try:
        with open(plist_path(), "rb") as f:
            data = plistlib.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, plistlib.InvalidFileException, ValueError):
        return None


@dataclass
class Status:
    available: bool     # this copy may switch it on (a bundle in Applications)
    enabled: bool       # the plist is there and would run at login
    bundle: Path | None


def status(bundle: Path | None = None) -> Status:
    bundle = bundle if bundle is not None else current_bundle()
    data = read()
    return Status(available=in_applications(bundle),
                  enabled=bool(data and data.get("RunAtLoad")),
                  bundle=bundle)


def enable(bundle: Path | None = None) -> str:
    """Write the plist. Refuses (returns the reason) outside Applications."""
    bundle = bundle if bundle is not None else current_bundle()
    if not in_applications(bundle):
        return "not in Applications"
    agents_dir().mkdir(parents=True, exist_ok=True)
    # Written next to the target and renamed: launchd must never see half a file.
    fd, tmp = tempfile.mkstemp(dir=agents_dir(), prefix=".ailurus-memory-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            plistlib.dump(wanted(bundle), f)
        os.chmod(tmp, 0o644)        # launchd refuses a group- or world-writable plist
        os.replace(tmp, plist_path())
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return ""


def disable() -> None:
    plist_path().unlink(missing_ok=True)


def refresh(bundle: Path | None = None) -> bool:
    """If it is on and this copy is in Applications but the plist names another path
    (the app was moved, or replaced by an update that landed elsewhere), point it here.
    Never switches it on. Returns True if it rewrote the file."""
    bundle = bundle if bundle is not None else current_bundle()
    data = read()
    if not data or not data.get("RunAtLoad") or not in_applications(bundle):
        return False
    if data.get("ProgramArguments") == wanted(bundle)["ProgramArguments"]:
        return False
    return enable(bundle) == ""
