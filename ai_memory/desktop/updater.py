"""Updates of the macOS trial app through Sparkle 2, loaded with PyObjC.

Sparkle.framework is not linked into anything: build_macos.sh copies it into
Contents/Frameworks and this module loads it at run time with `objc.loadBundle`. The
update source (SUFeedURL) and the public EdDSA key (SUPublicEDKey) are in the app's
Info.plist, written by the build from AILURUS_SPARKLE_FEED_URL / AILURUS_SPARKLE_PUBLIC_KEY.
A build without them has no updater and no menu item: there would be nothing to ask.

The check is never automatic (SUEnableAutomaticChecks is false in the plist and the
updater is told so again here); only the menu item "Check for Updates..." starts one.

What Sparkle does not know is that this app owns a server on a port. Before the app is
replaced the server has to be gone and the port free, or the new copy stops at "port in
use". That part is `stop_and_wait`, called from the application's termination, which
Sparkle triggers when the person clicks "Install and Relaunch".
"""
from __future__ import annotations

import subprocess
import time
from pathlib import Path

from ai_memory import cli

QUARANTINE = "com.apple.quarantine"


def framework_path(ak) -> Path | None:
    """Sparkle.framework inside the running bundle, or None (running from source, or a
    build made without it)."""
    try:
        base = ak.NSBundle.mainBundle().privateFrameworksPath()
    except Exception:
        return None
    if not base:
        return None
    path = Path(str(base)) / "Sparkle.framework"
    return path if path.is_dir() else None


def configured(ak) -> bool:
    """The Info.plist names an update source and a key."""
    try:
        b = ak.NSBundle.mainBundle()
        return bool(b.objectForInfoDictionaryKey_("SUFeedURL")
                    and b.objectForInfoDictionaryKey_("SUPublicEDKey"))
    except Exception:
        return False


def load(ak):
    """The SPUStandardUpdaterController, started, with automatic checks off. None if
    Sparkle is absent, unconfigured, or refuses to load (the app works without it)."""
    path = framework_path(ak)
    if path is None or not configured(ak):
        return None
    try:
        import objc
        objc.loadBundle("Sparkle", {}, bundle_path=str(path), scan_classes=False)
        cls = objc.lookUpClass("SPUStandardUpdaterController")
        ctl = cls.alloc().initWithStartingUpdater_updaterDelegate_userDriverDelegate_(
            False, None, None)
        ctl.updater().setAutomaticallyChecksForUpdates_(False)
        ctl.updater().setAutomaticallyDownloadsUpdates_(False)
        ctl.startUpdater()
        return ctl
    except Exception as exc:
        cli.trace(f"updater: Sparkle did not load: {type(exc).__name__}: {exc}")
        return None


def check_for_updates(controller) -> None:
    controller.checkForUpdates_(None)


def wait_port_free(port: int, timeout: float = 20.0, poll: float = 0.1) -> bool:
    """True once `port` on 127.0.0.1 accepts no connection, False after `timeout`."""
    end = time.monotonic() + timeout
    while cli.port_up(port):
        if time.monotonic() >= end:
            return False
        time.sleep(poll)
    return True


def stop_and_wait(sup, port: int, timeout: float = 20.0) -> bool:
    """Stop the server (both halves), then wait for the port. True if it is free.
    Runs on a worker thread: stopping can take seconds."""
    sup.stop()
    return wait_port_free(port, timeout)


def clear_own_quarantine(bundle: Path) -> bool:
    """A copy downloaded in a browser carries com.apple.quarantine, and Gatekeeper then
    kills Sparkle's Autoupdate helper ("An error occurred while running the updater" --
    found in Bamboo, fixed there in 0.5.4). By the time this runs the person has already
    allowed the app. Not for a translocated copy (read-only, and not the one that gets
    replaced). Returns True if the mark was there and has been removed."""
    if "/AppTranslocation/" in str(bundle) or not bundle.is_dir():
        return False
    had = subprocess.run(["xattr", "-p", QUARANTINE, str(bundle)],
                         capture_output=True).returncode == 0
    if had:
        subprocess.run(["xattr", "-dr", QUARANTINE, str(bundle)], capture_output=True)
    return had
