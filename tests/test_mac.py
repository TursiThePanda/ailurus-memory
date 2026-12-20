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

    check("keystore keeps the real service name when nothing overrides it",
          subprocess.run([sys.executable, "-c",
                          "from ai_memory.core import keystore; print(keystore.SERVICE)"],
                         cwd=HERE, capture_output=True, text=True,
                         env={k: v for k, v in os.environ.items()
                              if k != "AI_MEMORY_KEYCHAIN_SERVICE"}).stdout.strip() == "ai-memory")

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
    check("menu: state, admin web, log folder, test items and quit are all there",
          any(t.startswith("Ailurus Memory Trial") for t in titles) and "Starting" in titles
          and "Open admin web" in titles and "Open log folder" in titles
          and "Remember passphrase (test)" in titles and any(t.startswith("Quit") for t in titles))
    app.on_state("Stopped", "The server stopped.")
    check("a stopped server is shown in the menu and said out loud",
          app.state == "Stopped" and app.ui.messages == ["The server stopped."]
          and app.bar.items["state"].setTitle_.call_args.args == ("Stopped",))
    with mock.patch.object(keystore, "save", return_value=(True, "Keyring")) as sv:
        app.remember()
    check("Remember passphrase goes through keystore.save", sv.call_args.args == ("pw",))
    app.quit()
    check("Quit stops the server and terminates the app",
          app.sup.stopped and ak.NSApplication.sharedApplication.return_value.terminate_.called)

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
    check("the delegate method is a real selector",
          mac._target_class(real).applicationWillTerminate_.selector == b"applicationWillTerminate:")

    # ---- the trial must not be mistaken for the real thing
    home = tempfile.mkdtemp()
    r = subprocess.run([sys.executable, os.path.join(HERE, "packaging", "entry_mac.py"), "status"],
                       cwd=HERE, capture_output=True, text=True,
                       env={"HOME": home, "PYTHONPATH": HERE, "PATH": os.environ["PATH"]})
    check("the trial entry point uses its own directory and port 18080",
          "Ailurus Memory Trial" in r.stdout and ":18080" in r.stdout)

    bad = [label for label, ok in checks if not ok]
    print(f"\n{len(checks) - len(bad)}/{len(checks)} passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
