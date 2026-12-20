"""The macOS front end: a menu-bar icon, the passphrase dialogs and the Keychain, in
plain PyObjC. No pystray, no tkinter.

Why not the tray: pystray runs a Cocoa loop of its own on the main thread and offers no
way to host a modal dialog next to it, and tkinter would be a second GUI toolkit
fighting AppKit for that same thread. This module owns the one main thread and gives
everything else (the Supervisor, the keystore, the wizard's text) to it unchanged.

THE RULE: AppKit is touched from the main thread only. The only other thread here, the
watcher, never calls AppKit -- it posts a function to the main thread and returns.

Everything that can be tested without a screen is outside the classes that draw:
`first_run`, `unlock` and `Watcher` take the dialog object as an argument, so
tests/test_mac.py drives them with a fake. `Cocoa` and `MenuBar` take the AppKit module
as an argument for the same reason.
"""
from __future__ import annotations

import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from ai_memory import cli
from ai_memory.core import keystore, launchagent, paths
from ai_memory.desktop import updater, wizard
from ai_memory.desktop.tray import Supervisor

NAME = "Ailurus Memory"
MENUBAR_DIR = Path(__file__).resolve().parents[1] / "assets" / "menubar"
MENUBAR_SIZE = (21, 18)         # points; the @2x files are twice that in pixels
# Menu-bar picture by state, told apart by shape: rest = running, locked = padlock
# (not up yet), error = triangle.
STATE_ICON = {"Running": "rest", "Stopped": "error"}
WRONG_TRIES = 3
NSTerminateNow, NSTerminateLater = 1, 2     # NSApplicationTerminateReply


# ------------------------------------------------------------------------- logic

def first_run(ui, db: Path, url: str) -> str | None:
    """No database yet: ask for the passphrase twice and for the agent's name, create
    the store, show the text that connects the clients. Returns the passphrase, or None
    if the person gave up (nothing is created in that case)."""
    from ai_memory.core.store import SecureStore

    intro = ("This passphrase encrypts everything and is NEVER stored -- not here, not "
             "in any backup. Lose it and every copy of the memory is scrap. Put it in "
             "a password manager first.")
    agent = wizard.DEFAULT_AGENT
    while True:
        got = ui.form(f"{NAME} - first run", intro,
                      [("Passphrase", True, ""), ("Repeat it", True, ""),
                       ("Agent name", False, agent)], ok="Create")
        if got is None:
            return None
        first, again, agent = got[0], got[1], got[2].strip() or wizard.DEFAULT_AGENT
        if not first:
            ui.message(NAME, "An empty passphrase is not allowed.")
        elif first != again:
            ui.message(NAME, "The two passphrases do not match. Try again.")
        else:
            break

    paths.ensure(db.parent)
    store = SecureStore(str(db), first)
    try:
        key = store.add_agent(agent)
    finally:
        store.close()
    ui.text_window(
        f"{NAME} - connect your clients",
        f"The memory is ready.\n\nDatabase: {db}\n\n"
        "The key below is shown ONCE -- it cannot be read back out of the store.\n"
        + wizard.snippets(url, agent, key))
    return first


def unlock(ui, db: Path, remembered: str | None) -> str | None:
    """The passphrase of an existing database, verified before anything is started.
    A remembered one is tried first; if the Keychain hands back something wrong (the
    passphrase was changed) it falls through to asking."""
    from ai_memory.core.store import SecureStore, WrongPassphrase

    def good(pw: str) -> bool:
        try:
            SecureStore(str(db), pw).close()
            return True
        except WrongPassphrase:
            return False

    if remembered and good(remembered):
        return remembered
    for left in range(WRONG_TRIES, 0, -1):
        got = ui.form(NAME, "Enter the master passphrase to unlock the memory.",
                      [("Passphrase", True, "")], ok="Unlock")
        if got is None or not got[0]:
            return None
        if good(got[0]):
            return got[0]
        ui.message(NAME, f"Wrong passphrase ({left - 1} tries left).")
    return None


class Watcher(threading.Thread):
    """Starts the server and then watches it. Never touches AppKit: every report goes
    through `call_main`, which hands the function to the main thread."""

    def __init__(self, sup, passphrase: str, call_main, on_state, interval: float = 1.0):
        super().__init__(daemon=True, name="watcher")
        self.sup, self.passphrase = sup, passphrase
        self.call_main, self.on_state, self.interval = call_main, on_state, interval
        self.stopping = threading.Event()

    def run(self) -> None:
        self.call_main(lambda: self.on_state("Starting", None))
        try:
            ok = self.sup.start(self.passphrase)
        except Exception as exc:        # a spawn failure must reach the person, too
            self.sup.error = f"{type(exc).__name__}: {exc}"
            ok = False
        if not ok:
            err = self.sup.error or "did not come up"
            self.call_main(lambda: self.on_state("Stopped", f"The server failed to start: {err}"))
            return
        self.call_main(lambda: self.on_state("Running", None))
        while not self.stopping.is_set():
            if not self.sup.running:
                if not self.stopping.is_set():
                    self.call_main(lambda: self.on_state(
                        "Stopped", f"The server stopped. The logs are in {cli.LOG_DIR} (menu: Open log folder)."))
                return
            time.sleep(self.interval)


# ------------------------------------------------------------------------ AppKit

class Cocoa:
    """AppKit and Foundation behind one name. A class, not a bare import, so a test can
    hand in something else."""

    def __getattr__(self, name):
        import AppKit
        import Foundation
        for mod in (AppKit, Foundation):
            if hasattr(mod, name):
                return getattr(mod, name)
        raise AttributeError(name)


def call_on_main(fn) -> None:
    from PyObjCTools import AppHelper
    AppHelper.callAfter(fn)


class Dialogs:
    """Modal windows, as NSAlert with an accessory view. Main thread only."""

    def __init__(self, ak) -> None:
        self.ak = ak

    def _alert(self, title: str, text: str, buttons: list[str]):
        ak = self.ak
        alert = ak.NSAlert.alloc().init()
        alert.setMessageText_(title)
        alert.setInformativeText_(text)
        for b in buttons:
            alert.addButtonWithTitle_(b)
        # An accessory app is never frontmost by itself, and a dialog behind another
        # window with the keyboard elsewhere looks like a hang.
        ak.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        return alert

    def message(self, title: str, text: str) -> None:
        self._alert(title, text, ["OK"]).runModal()

    def form(self, title: str, text: str, fields, ok: str = "OK") -> list[str] | None:
        """fields: (label, secret, initial). A secret field is an NSSecureTextField, so
        what is typed is neither shown nor offered to the clipboard."""
        ak = self.ak
        alert = self._alert(title, text, [ok, "Cancel"])
        row, width = 28, 340
        view = ak.NSView.alloc().initWithFrame_(((0, 0), (width, row * len(fields))))
        controls = []
        for i, (label, secret, initial) in enumerate(fields):
            y = row * (len(fields) - 1 - i)
            lab = ak.NSTextField.labelWithString_(label)
            lab.setFrame_(((0, y), (100, 22)))
            field = (ak.NSSecureTextField if secret else ak.NSTextField).alloc().initWithFrame_(
                ((105, y), (width - 105, 22)))
            field.setStringValue_(initial)
            view.addSubview_(lab)
            view.addSubview_(field)
            controls.append(field)
        for a, b in zip(controls, controls[1:] + controls[:1]):
            a.setNextKeyView_(b)
        alert.setAccessoryView_(view)
        alert.window().setInitialFirstResponder_(controls[0])
        if alert.runModal() != ak.NSAlertFirstButtonReturn:
            return None
        return [str(c.stringValue()) for c in controls]

    def text_window(self, title: str, text: str) -> None:
        """Text that can be selected and copied: a read-only NSTextView in a scroll
        view, plus a button that copies all of it."""
        ak = self.ak
        alert = self._alert(title, "Select what you need, or copy everything.",
                            ["Copy everything", "Close"])
        scroll = ak.NSScrollView.alloc().initWithFrame_(((0, 0), (620, 360)))
        scroll.setHasVerticalScroller_(True)
        scroll.setHasHorizontalScroller_(True)
        view = ak.NSTextView.alloc().initWithFrame_(((0, 0), (620, 360)))
        view.setEditable_(False)
        view.setSelectable_(True)
        view.setFont_(ak.NSFont.userFixedPitchFontOfSize_(11))
        view.setString_(text)
        scroll.setDocumentView_(view)
        alert.setAccessoryView_(scroll)
        if alert.runModal() == ak.NSAlertFirstButtonReturn:
            pb = ak.NSPasteboard.generalPasteboard()
            pb.clearContents()
            pb.setString_forType_(text, ak.NSPasteboardTypeString)


_TARGETS: dict = {}


def _target_class(ak):
    """One NSObject that receives every menu action. NSMenuItem holds its target
    WEAKLY, so the caller has to keep the instance. Built once: the Objective-C runtime
    refuses a second class of the same name."""
    import objc
    if ak.NSObject in _TARGETS:
        return _TARGETS[ak.NSObject]

    class Target(ak.NSObject):
        def perform_(self, sender):
            fn = self.actions.get(int(sender.tag()))
            if fn:
                fn()

        @objc.signature(b"Q@:@")        # NSApplicationTerminateReply is an NSUInteger
        def applicationShouldTerminate_(self, _app):
            if self.on_should_terminate:
                return self.on_should_terminate()
            return NSTerminateNow

        def applicationWillTerminate_(self, _note):
            if self.on_terminate:
                self.on_terminate()
    _TARGETS[ak.NSObject] = Target
    return Target


class MenuBar:
    """The status item and its menu. Main thread only."""

    def __init__(self, ak, version: str) -> None:
        self.ak = ak
        self.actions: dict[int, object] = {}
        self.items: dict[str, object] = {}
        self.icons: dict[str, object] = {}
        self.target = _target_class(ak).alloc().init()
        self.target.actions = self.actions
        self.target.on_terminate = None
        self.target.on_should_terminate = None
        self.menu = ak.NSMenu.alloc().init()
        self.menu.setAutoenablesItems_(False)
        self.add("title", f"{NAME} {version}", None)
        self.add("state", "Starting", None)
        self.menu.addItem_(ak.NSMenuItem.separatorItem())
        self.item = ak.NSStatusBar.systemStatusBar().statusItemWithLength_(
            ak.NSVariableStatusItemLength)
        self.item.setMenu_(self.menu)
        self.set_icon()

    def add(self, key: str, title: str, action) -> object:
        ak = self.ak
        mi = ak.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            title, "perform:" if action else None, "")
        if action:
            mi.setTag_(len(self.actions) + 1)
            mi.setTarget_(self.target)
            self.actions[len(self.actions) + 1] = action
        else:
            mi.setEnabled_(False)
        self.menu.addItem_(mi)
        self.items[key] = mi
        return mi

    def set_icon(self, state: str = "locked") -> None:
        """A template image (black with alpha): macOS recolours it for the light and dark
        bar and for the highlighted item."""
        button = self.item.button()
        try:
            button.setImage_(self.template(state))
            button.setTitle_("")
        except Exception:
            button.setImage_(None)
            button.setTitle_("AM")          # a missing icon is not a reason not to start
        button.setToolTip_(NAME)

    def template(self, state: str):
        img = self.icons.get(state)
        if img is None:
            ak, base = self.ak, str(MENUBAR_DIR / f"menubar-{state}Template")
            img = ak.NSImage.alloc().initWithContentsOfFile_(base + ".png")
            img.setSize_(MENUBAR_SIZE)
            hi = ak.NSImageRep.imageRepWithContentsOfFile_(base + "@2x.png")
            if hi is not None:
                hi.setSize_(MENUBAR_SIZE)
                img.addRepresentation_(hi)
            img.setTemplate_(True)
            self.icons[state] = img
        return img

    def set_checked(self, key: str, on: bool) -> None:
        self.items[key].setState_(1 if on else 0)      # NSControlStateValueOn / Off

    def set_state(self, state: str) -> None:
        self.items["state"].setTitle_(state)
        if state != "Stopping…":     # transient: keep the last icon rather than show the padlock
            self.set_icon(STATE_ICON.get(state, "locked"))
        self.item.button().setToolTip_(f"{NAME}: {state}")


def install_edit_menu(ak) -> None:
    """Without a main menu a menu-bar-only app has no Cmd-C and Cmd-V: the key
    equivalents live in the menu, so a passphrase could not be pasted from a password
    manager and the connection text could not be copied by keyboard."""
    main = ak.NSMenu.alloc().init()
    top = ak.NSMenuItem.alloc().init()
    main.addItem_(top)
    edit = ak.NSMenu.alloc().initWithTitle_("Edit")
    for title, sel, key in (("Cut", "cut:", "x"), ("Copy", "copy:", "c"),
                            ("Paste", "paste:", "v"), ("Select All", "selectAll:", "a")):
        edit.addItem_(ak.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, sel, key))
    top.setSubmenu_(edit)
    ak.NSApplication.sharedApplication().setMainMenu_(main)


def bundle_version(ak) -> str:
    from ai_memory.core.version import __version__
    try:
        v = ak.NSBundle.mainBundle().objectForInfoDictionaryKey_("CFBundleShortVersionString")
        return str(v) if v else __version__
    except Exception:
        return __version__


class App:
    def __init__(self, ak=None, call_main=call_on_main) -> None:
        self.ak = ak or Cocoa()
        self.call_main = call_main
        self.ui = Dialogs(self.ak)
        self.sup = Supervisor()
        self.passphrase = ""
        self.state = "Starting"
        self.bar: MenuBar | None = None
        self.watcher: Watcher | None = None
        self.quitting = False
        self.terminate_ok = False
        self.updates = None         # Sparkle's controller, when this build has one

    # menu actions -------------------------------------------------------------
    def open_web(self) -> None:
        webbrowser.open(cli.base_url())

    def open_logs(self) -> None:
        paths.ensure(cli.LOG_DIR)
        subprocess.Popen(["open", str(cli.LOG_DIR)])

    def remember(self) -> None:
        ok, detail = keystore.save(self.passphrase)
        self.ui.message(NAME, "The passphrase is saved in your Keychain. From now on the "
                        "app unlocks the memory by itself when it starts, and anything "
                        "running as your user can read it back. \"Forget passphrase in "
                        "Keychain\" undoes this." if ok
                        else f"Could not save it in the Keychain: {detail}")

    def forget(self) -> None:
        self.ui.message(NAME, "The passphrase is removed from the Keychain. The app "
                        "will ask for it at the next start." if keystore.forget()
                        else "Nothing to remove, or the Keychain refused.")

    def toggle_login(self) -> None:
        """Start at login: a LaunchAgent plist, written only from Applications (see
        core/launchagent.py). The check mark shows what is on disk afterwards, not what
        was asked for."""
        try:
            if launchagent.status().enabled:
                launchagent.disable()
            elif launchagent.enable():
                self.ui.message(NAME, "Starting at login can be set up only when Ailurus "
                                "Memory is in the Applications folder. Move it there, "
                                "open it from there and try again.")
        except OSError as exc:
            self.ui.message(NAME, f"Could not change it: {exc}")
        if self.bar:
            self.bar.set_checked("login", launchagent.status().enabled)

    def check_updates(self) -> None:
        if self.updates is not None:
            updater.check_for_updates(self.updates)

    def quit(self) -> None:
        self.ak.NSApplication.sharedApplication().terminate_(None)

    def should_terminate(self) -> int:
        """Every way out (Quit, and Sparkle's "Install and Relaunch", which ends with
        terminate:) passes here. The server is stopped and the port waited for BEFORE
        the app may exit, so that whatever replaces the app finds the port free. The
        wait is on a worker thread: AppKit is told "later" and answered from the main
        thread when it is done."""
        if self.terminate_ok or self.watcher is None:
            return NSTerminateNow
        if not self.quitting:
            self.quitting = True
            self.watcher.stopping.set()
            if self.bar:
                self.bar.set_state("Stopping…")   # the wait below is silent otherwise
            threading.Thread(target=self._stop_then_reply, daemon=True,
                             name="stopper").start()
        return NSTerminateLater

    def _stop_then_reply(self) -> None:
        try:
            if not updater.stop_and_wait(self.sup, cli.PORT):
                cli.trace(f"mac: port {cli.PORT} still busy after stopping the server")
        finally:
            self.call_main(self._reply_terminate)

    def _reply_terminate(self) -> None:
        self.terminate_ok = True
        self.ak.NSApplication.sharedApplication().replyToApplicationShouldTerminate_(True)

    def stop_all(self) -> None:
        if self.quitting:
            return
        self.quitting = True
        if self.watcher:
            self.watcher.stopping.set()
        self.sup.stop()

    # state, always on the main thread -----------------------------------------
    def on_state(self, state: str, problem: str | None) -> None:
        self.state = state
        if self.bar:
            self.bar.set_state(state)
        if problem and not self.quitting:
            self.ui.message(NAME, problem)

    def build_bar(self) -> None:
        bar = self.bar = MenuBar(self.ak, bundle_version(self.ak))
        bar.add("web", "Open admin web", self.open_web)
        bar.add("logs", "Open log folder", self.open_logs)
        bar.menu.addItem_(self.ak.NSMenuItem.separatorItem())
        if self.updates is not None:
            bar.add("update", "Check for Updates\u2026", self.check_updates)
            bar.menu.addItem_(self.ak.NSMenuItem.separatorItem())
        bar.add("login", "Start at login", self.toggle_login)
        bar.set_checked("login", launchagent.status().enabled)
        bar.menu.addItem_(self.ak.NSMenuItem.separatorItem())
        bar.add("remember", "Remember passphrase in Keychain", self.remember)
        bar.add("forget", "Forget passphrase in Keychain", self.forget)
        bar.menu.addItem_(self.ak.NSMenuItem.separatorItem())
        bar.add("quit", "Quit (stops the memory)", self.quit)
        bar.target.on_terminate = self.stop_all
        bar.target.on_should_terminate = self.should_terminate

    def run(self) -> int:
        ak = self.ak
        app = ak.NSApplication.sharedApplication()
        app.setActivationPolicy_(ak.NSApplicationActivationPolicyAccessory)
        install_edit_menu(ak)
        db = paths.db_path()
        cli.trace("mac: starting")

        bundle = ak.NSBundle.mainBundle().bundlePath()
        if bundle and str(bundle).endswith(".app"):
            updater.clear_own_quarantine(Path(str(bundle)))
        self.updates = updater.load(ak)
        try:
            # moved or updated into another place: keep an existing login item pointing here
            launchagent.refresh()
        except OSError as exc:
            cli.trace(f"mac: could not refresh the login item: {exc}")
        # An update relaunches the app a moment after the old one quit; the port may
        # still be closing. Only a port that stays busy is somebody else's.
        if not updater.wait_port_free(cli.PORT, 10.0):
            self.ui.message(NAME, f"Port {cli.PORT} on 127.0.0.1 is already in use, so "
                            "the server cannot start. Quit whatever uses it first.")
            return 1
        if db.exists():
            self.passphrase = unlock(self.ui, db, keystore.load()) or ""
        else:
            self.passphrase = first_run(self.ui, db, f"{cli.base_url()}/mcp") or ""
        if not self.passphrase:
            return 1

        self.build_bar()
        app.setDelegate_(self.bar.target)
        self.watcher = Watcher(self.sup, self.passphrase, self.call_main, self.on_state)
        self.watcher.start()
        app.run()
        self.stop_all()
        return 0


def run() -> int:
    """Failures end up in a dialog: an accessory app has no console and no Dock icon, so
    an exception otherwise looks like the app never opened -- the same trap as on
    Windows (see tray.run)."""
    try:
        return App().run()
    except Exception:
        import traceback
        text = traceback.format_exc()
        cli.trace("MAC FAILED\n" + text)
        try:
            Dialogs(Cocoa()).message(f"{NAME} failed to start", text[-1500:])
        except Exception:
            print(text, file=sys.stderr)
        return 1
