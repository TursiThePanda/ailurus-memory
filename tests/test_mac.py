"""The macOS front end, without a screen.

The logic (first run, unlock, the watcher thread, the menu wiring) is driven through a
fake of the dialogs and of AppKit; nothing here opens a window or a menu-bar icon, and
nothing touches the Keychain. One check uses the REAL objc and NSMenuItem (no window
server needed) because the selector wiring is exactly what a fake cannot prove.

SKIPS anywhere but macOS with PyObjC installed.
"""
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

if sys.platform != "darwin":
    print("SKIP: macOS only.")
    sys.exit(0)
try:
    import objc  # noqa: F401
    import AppKit
except ImportError as e:
    print(f"SKIP: PyObjC is not installed ({e.name}):  pip install pyobjc-framework-Cocoa")
    sys.exit(0)

checks = []


def check(label, ok):
    checks.append((label, bool(ok)))
    print(("  ok   " if ok else "  FAIL ") + label)


class FakeUI:
    """Answers form() from a queue; remembers everything shown."""

    def __init__(self, answers):
        self.answers, self.forms, self.messages, self.texts = list(answers), [], [], []

    def form(self, title, text, fields, ok="OK"):
        self.forms.append((title, [f[0] for f in fields]))
        return self.answers.pop(0)

    def message(self, title, text):
        self.messages.append(text)

    def text_window(self, title, text):
        self.texts.append(text)


class FakeSup:
    def __init__(self, start_ok=True):
        self.start_ok, self.error, self.is_running, self.stopped = start_ok, None, False, False

    @property
    def running(self):
        return self.is_running

    def start(self, passphrase):
        self.is_running = self.start_ok
        if not self.start_ok:
            self.error = "did not come up"
        return self.start_ok

    def stop(self):
        self.stopped, self.is_running = True, False


def watch(sup, **kw):
    """Run a Watcher whose 'main thread' is this one: calls are queued and drained here."""
    queue, seen = [], []
    from ai_memory.desktop import mac
    w = mac.Watcher(sup, "pw", queue.append, lambda s, p: seen.append((s, p)), interval=0.01)
    w.start()
    return w, queue, seen


def drain(queue, until=None, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        while queue:
            queue.pop(0)()
        if until is None or until():
            return
        time.sleep(0.01)


def main():
    data = tempfile.mkdtemp()
    os.environ["AI_MEMORY_DATA_DIR"] = data
    os.environ["AI_MEMORY_PORT"] = "18099"
    from ai_memory.core import keystore, paths
    from ai_memory.core.store import SecureStore
    from ai_memory.desktop import mac

    check("the Keychain entry is the same one as on the other platforms",
          keystore.SERVICE == "ai-memory")

    # ---- first run
    db = paths.db_path()
    ui = FakeUI([["", "", "a1"], ["abc", "abd", "a1"], ["secret-1", "secret-1", "  "]])
    pw = mac.first_run(ui, db, "http://127.0.0.1:18099/mcp")
    check("first run: empty and mismatching passphrases are refused, then it succeeds",
          pw == "secret-1" and len(ui.messages) == 2 and len(ui.forms) == 3)
    check("first run: the database exists and holds one agent, default name for a blank one",
          db.exists() and [a["name"] for a in SecureStore(str(db), "secret-1").list_agents()]
          == ["claude-code"])
    check("first run: the connection text carries the key and the URL",
          len(ui.texts) == 1 and "Bearer aim_" in ui.texts[0]
          and "http://127.0.0.1:18099/mcp" in ui.texts[0])
    db2 = Path(data) / "other" / "memory.db"
    check("first run: cancelling creates nothing",
          mac.first_run(FakeUI([None]), db2, "u") is None and not db2.exists())

    # ---- unlock
    check("unlock: a right remembered passphrase asks nothing",
          mac.unlock(u := FakeUI([]), db, "secret-1") == "secret-1" and not u.forms)
    u = FakeUI([["secret-1"]])
    check("unlock: a stale remembered passphrase falls through to the dialog",
          mac.unlock(u, db, "old") == "secret-1" and len(u.forms) == 1)
    u = FakeUI([["x"], ["y"], ["z"]])
    check("unlock: three wrong tries give up",
          mac.unlock(u, db, None) is None and len(u.messages) == 3)
    check("unlock: cancel gives up", mac.unlock(FakeUI([None]), db, None) is None)

    # ---- the watcher: states, and that a dead server is reported
    sup = FakeSup()
    w, q, seen = watch(sup)
    drain(q, lambda: ("Running", None) in seen)
    check("watcher reports Starting then Running", seen[:2] == [("Starting", None), ("Running", None)])
    sup.is_running = False                       # the server dies on its own
    drain(q, lambda: len(seen) >= 3)
    check("watcher reports Stopped with a reason when the server dies",
          seen[-1][0] == "Stopped" and "stopped" in seen[-1][1])
    w.join(2)
    check("watcher thread ends after reporting", not w.is_alive())

    sup = FakeSup(start_ok=False)
    w, q, seen = watch(sup)
    drain(q, lambda: len(seen) >= 2)
    check("a server that never comes up is reported as Stopped with the error",
          seen[-1][0] == "Stopped" and "did not come up" in seen[-1][1])

    sup = FakeSup()
    w, q, seen = watch(sup)
    drain(q, lambda: ("Running", None) in seen)
    w.stopping.set()
    sup.stop()
    time.sleep(0.2)
    drain(q)
    check("quitting on purpose is not reported as a crash", seen[-1] == ("Running", None))

    called_from = []
    sup = FakeSup()
    w = mac.Watcher(sup, "pw", lambda fn: called_from.append(threading.current_thread().name),
                    lambda s, p: None, interval=0.01)
    w.start()
    time.sleep(0.2)
    w.stopping.set()
    check("the watcher only ever posts to the main thread (it calls nothing else itself)",
          called_from and all(n == "watcher" for n in called_from))

    # ---- App and MenuBar against a fake AppKit
    ak = mock.MagicMock()

    class NSObject:
        @classmethod
        def alloc(cls):
            return cls()

        def init(self):
            return self

    ak.NSObject = NSObject
    posted = []
    app = mac.App(ak=ak, call_main=posted.append)
    app.sup = FakeSup()
    app.ui = FakeUI([])
    app.passphrase = "pw"
    app.build_bar()
    titles = [c.args[0] for c in ak.NSMenuItem.alloc.return_value.initWithTitle_action_keyEquivalent_.call_args_list]
    check("menu: state, admin web, log folder, Keychain items and quit are all there",
          any(t.startswith("Ailurus Memory ") and "Trial" not in t for t in titles)
          and "Starting" in titles
          and "Open admin web" in titles and "Open log folder" in titles
          and "Remember passphrase in Keychain" in titles
          and any(t.startswith("Quit") for t in titles))
    check("no menu text says (test) or trial", not any("(test)" in t or "rial" in t for t in titles))
    app.on_state("Stopped", "The server stopped.")
    check("a stopped server is shown in the menu and said out loud",
          app.state == "Stopped" and app.ui.messages == ["The server stopped."]
          and app.bar.items["state"].setTitle_.call_args.args == ("Stopped",))
    with mock.patch.object(keystore, "save", return_value=(True, "Keyring")) as sv:
        app.remember()
    check("Remember passphrase goes through keystore.save", sv.call_args.args == ("pw",))
    check("...and the dialog names the Keychain, not a library backend",
          "Keychain" in app.ui.messages[-1] and "Keyring" not in app.ui.messages[-1])
    with mock.patch.object(keystore, "forget", return_value=True):
        app.forget()
    check("Forget says the app will ask next time", "ask for it" in app.ui.messages[-1])
    check("no Check for Updates item in a build without Sparkle", "update" not in app.bar.items)

    # ---- the log folder
    with mock.patch.object(mac.subprocess, "Popen") as popen:
        app.open_logs()
    check("Open log folder opens the log directory with `open` (and creates it)",
          popen.call_args.args[0] == ["open", str(mac.cli.LOG_DIR)] and mac.cli.LOG_DIR.is_dir())

    # ---- start at login (redirected: the real ~/Library/LaunchAgents is never touched)
    from ai_memory.core import launchagent
    lroot = Path(tempfile.mkdtemp())
    (lroot / "Applications" / "Ailurus Memory.app").mkdir(parents=True)
    inside = lroot / "Applications" / "Ailurus Memory.app"
    outside = lroot / "Downloads" / "Ailurus Memory.app"
    check("menu: Start at login is there, off by default",
          "Start at login" in titles and "login" in app.bar.items
          and app.bar.items["login"].setState_.call_args.args == (0,))
    with mock.patch.object(launchagent, "agents_dir", lambda: lroot / "LaunchAgents"), \
         mock.patch.object(launchagent, "application_dirs", lambda: (lroot / "Applications",)):
        with mock.patch.object(launchagent, "current_bundle", lambda executable=None: outside):
            app.toggle_login()
            check("from outside Applications: refused with an explanation, nothing written",
                  not launchagent.plist_path().exists() and "Applications" in app.ui.messages[-1]
                  and app.bar.items["login"].setState_.call_args.args == (0,))
        with mock.patch.object(launchagent, "current_bundle", lambda executable=None: inside):
            app.toggle_login()
            check("from Applications: the entry is written and the item gets its check mark",
                  launchagent.plist_path().exists()
                  and app.bar.items["login"].setState_.call_args.args == (1,))
            app.toggle_login()
            check("a second click removes it and clears the mark",
                  not launchagent.plist_path().exists()
                  and app.bar.items["login"].setState_.call_args.args == (0,))
            launchagent.enable(inside)
            moved = lroot / "Applications" / "Other.app"
            moved.mkdir()
            with mock.patch.object(launchagent, "current_bundle", lambda executable=None: moved):
                launchagent.refresh()
            check("an existing entry is repointed when the app runs from another place in Applications",
                  launchagent.read()["ProgramArguments"][-1] == str(moved))
            launchagent.disable()
    app.quit()
    check("Quit asks AppKit to terminate; the stopping happens in should_terminate",
          ak.NSApplication.sharedApplication.return_value.terminate_.called
          and not app.sup.stopped)

    # ---- leaving: stop the server first, the port free, only then "yes" to AppKit
    check("without a running watcher termination is simply allowed",
          app.should_terminate() == mac.NSTerminateNow)
    app.watcher = mac.Watcher(app.sup, "pw", posted.append, lambda s, p: None, interval=0.01)
    check("with a watcher AppKit is told 'later'", app.should_terminate() == mac.NSTerminateLater)
    drain(posted, lambda: app.terminate_ok)
    reply = ak.NSApplication.sharedApplication.return_value.replyToApplicationShouldTerminate_
    check("the server was stopped, then the reply came from the main-thread queue",
          app.sup.stopped and app.terminate_ok and reply.call_args.args == (True,))
    check("a second request after that is allowed at once",
          app.should_terminate() == mac.NSTerminateNow)

    # the port really is free when stop_and_wait returns (a listener standing in for the
    # server process; Supervisor.stop is the real one)
    from ai_memory import cli
    from ai_memory.desktop import updater
    from ai_memory.desktop.tray import Supervisor
    probe = subprocess.Popen([sys.executable, "-c",
        "import socket,sys,time\ns=socket.socket();s.bind(('127.0.0.1',0));s.listen()\n"
        "print(s.getsockname()[1],flush=True)\ntime.sleep(60)"],
        stdout=subprocess.PIPE, text=True)
    port = int(probe.stdout.readline())
    sup = Supervisor()
    sup.procs = [("probe", probe)]
    check("the stand-in server is listening", cli.port_up(port))
    check("stop_and_wait: the port is free when it returns",
          updater.stop_and_wait(sup, port, timeout=10) and not cli.port_up(port)
          and probe.poll() is not None)
    holder = __import__("socket").socket()
    holder.bind(("127.0.0.1", 0))
    holder.listen()
    busy = holder.getsockname()[1]
    check("wait_port_free gives up (False) on a port that stays busy",
          updater.wait_port_free(busy, timeout=0.5) is False)
    holder.close()
    check("...and says True once it is closed", updater.wait_port_free(busy, timeout=2))

    # ---- Sparkle: absent or unconfigured means no updater, never an error
    check("no Sparkle.framework in the bundle: no updater",
          updater.load(mock.MagicMock(**{"NSBundle.mainBundle.return_value."
                                         "privateFrameworksPath.return_value": tempfile.mkdtemp()}))
          is None)
    fw = Path(tempfile.mkdtemp())
    (fw / "Sparkle.framework").mkdir()
    fake = mock.MagicMock()
    fake.NSBundle.mainBundle.return_value.privateFrameworksPath.return_value = str(fw)
    fake.NSBundle.mainBundle.return_value.objectForInfoDictionaryKey_.return_value = None
    check("framework present but no SUFeedURL/SUPublicEDKey: no updater", updater.load(fake) is None)

    # ---- quarantine: removed from a normal copy, left on a translocated one
    qdir = Path(tempfile.mkdtemp()) / "X.app"
    (qdir / "Contents").mkdir(parents=True)
    inner = qdir / "Contents" / "f"
    inner.write_text("x")
    for f in (qdir, inner):
        subprocess.run(["xattr", "-w", updater.QUARANTINE, "0083;00000000;Safari;", str(f)], check=True)
    check("clear_own_quarantine removes the mark from the bundle and what is in it",
          updater.clear_own_quarantine(qdir) is True
          and subprocess.run(["xattr", "-p", updater.QUARANTINE, str(inner)],
                             capture_output=True).returncode != 0)
    check("...and finds nothing to do the second time", updater.clear_own_quarantine(qdir) is False)
    tl = Path(tempfile.mkdtemp()) / "AppTranslocation" / "X.app"
    tl.mkdir(parents=True)
    subprocess.run(["xattr", "-w", updater.QUARANTINE, "0083;00000000;Safari;", str(tl)], check=True)
    check("a translocated copy is left alone", updater.clear_own_quarantine(tl) is False
          and subprocess.run(["xattr", "-p", updater.QUARANTINE, str(tl)],
                             capture_output=True).returncode == 0)

    # ---- the selector wiring, with the real objc
    real = type("Real", (), {"NSObject": AppKit.NSObject})()
    fired = []
    target = mac._target_class(real).alloc().init()
    target.actions = {1: lambda: fired.append("hit")}
    target.on_terminate = lambda: fired.append("bye")
    item = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("x", "perform:", "")
    item.setTag_(1)
    item.setTarget_(target)
    # No NSApplication here, so the click itself (sendAction) cannot be made; what can be
    # proved is that the item holds the right selector and target, and that the method
    # behind that selector finds the action by the item's tag.
    target.perform_(item)
    target.applicationWillTerminate_(None)
    check("a real NSMenuItem has the perform: selector and our target; the actions run",
          item.action() == "perform:" and item.target() is target and fired == ["hit", "bye"])
    target.on_should_terminate = lambda: mac.NSTerminateLater
    check("applicationShouldTerminate: returns the reply AppKit expects",
          target.applicationShouldTerminate_(None) == 2
          and mac._target_class(real).applicationShouldTerminate_.selector
          == b"applicationShouldTerminate:"
          and mac._target_class(real).applicationShouldTerminate_.signature.startswith(b"Q"))
    check("the delegate method is a real selector",
          mac._target_class(real).applicationWillTerminate_.selector == b"applicationWillTerminate:")

    # ---- the entry point presets nothing: the defaults of the other platforms
    home = tempfile.mkdtemp()
    r = subprocess.run([sys.executable, os.path.join(HERE, "packaging", "entry_mac.py"), "status"],
                       cwd=HERE, capture_output=True, text=True,
                       env={"HOME": home, "PYTHONPATH": HERE, "PATH": os.environ["PATH"]})
    check("the entry point uses port 8080 and the ai-memory folder, nothing trial-like",
          ":8080" in r.stdout and "Library/Application Support/ai-memory" in r.stdout
          and "rial" not in r.stdout and ":18080" not in r.stdout)

    bad = [label for label, ok in checks if not ok]
    print(f"\n{len(checks) - len(bad)}/{len(checks)} passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
