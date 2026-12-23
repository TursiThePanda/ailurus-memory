"""Test of backup.py.

The failure mode a backup script has to be built against is not "it crashed" — that
one announces itself. It is the copy that exists, looks the right size, and does not
open when you finally need it. So most of this checks that a bad copy is never left
behind and never counted as success.
"""

import os as _os
import sys as _sys

# The project modules live one directory up; tests moved into tests/ in 2026-08. Without
# this, running a test file directly puts tests/ on sys.path instead of the project.
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from ai_memory.features import backup
from ai_memory.core.store import SecureStore

PW = "backup-test-passphrase"
ok = True


def check(label: str, cond: bool) -> None:
    global ok
    ok = ok and cond
    print(f"  {'OK  ' if cond else 'FAIL'} {label}")


# ignore_cleanup_errors: on Windows an OPEN file cannot be deleted, so a store a
# test left open makes this cleanup raise WinError 32 and fails an otherwise green
# test. POSIX deletes it regardless, which is why it never showed up until the
# project first ran on Windows. SecureStore.close() is the real fix where a test
# owns the store; this keeps the temp dir from failing the run when it does not.
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    tmp = Path(tmp)
    db = tmp / "memory.db"
    s = SecureStore(str(db), PW)
    s.write(content="Something worth keeping.", description="a record", agent="claude",
            namespace="shared", name="keeper", tags=["network"], new_tags=["network"])

    dest = tmp / "nas" / "ai-memory"

    # --- the happy path ------------------------------------------------------
    res = backup.run(str(db), str(dest), keep=3)
    check("a backup succeeds", res["ok"] and res["error"] is None)
    check("the destination is created if missing", dest.is_dir())
    copies = list(dest.glob("memory-*.db"))
    check("exactly one copy is written", len(copies) == 1)
    check("the copy is not empty", copies[0].stat().st_size > 0)
    check("no .part file is left behind", not list(dest.glob(".*.part")))

    # --- the copy is genuinely usable ----------------------------------------
    reopened = SecureStore(str(copies[0]), PW)
    check("the copy opens with the same passphrase",
          reopened.read("shared", "keeper")["content"] == "Something worth keeping.")
    # Close it, and close every store opened on a backup below. On Windows an open file
    # cannot be deleted, so leaving these open made rotate() unable to remove the copies
    # and the rotation checks failed -- against perfectly correct rotation code.
    reopened.close()

    wrong = False
    try:
        SecureStore(str(copies[0]), "not-the-passphrase").close()
    except Exception:
        wrong = True
    check("the copy is still encrypted — a wrong passphrase fails", wrong)

    # --- verification --------------------------------------------------------
    good, detail, count = backup.verify(copies[0])
    check("verify() passes a real copy", good)
    # the count is returned separately from the text, so a caller wanting its own
    # wording does not end up saying "96 records records" — the admin web did
    check("verify() returns the record count as a number", isinstance(count, int) and count > 0)

    junk = tmp / "junk.db"
    junk.write_bytes(b"this is not a database")
    good, detail, count = backup.verify(junk)
    check("verify() rejects a file that is not a database", not good)
    check("...and the count is zero, not a stale number", count == 0)

    # A copy missing the wrapped key is the nastiest case: SQLite says it is fine and
    # the data is there, but nothing can ever decrypt it again.
    keyless = tmp / "keyless.db"
    backup.snapshot(str(db), keyless)
    con = sqlite3.connect(str(keyless))
    con.execute("DELETE FROM meta WHERE k='dek_ct'")
    con.commit()
    con.close()
    good, detail, count = backup.verify(keyless)
    check("verify() rejects a copy whose wrapped key is missing", not good)
    check("...and says why", "unrecoverable" in detail)

    # --- rotation ------------------------------------------------------------
    for _ in range(4):
        backup.run(str(db), str(dest), keep=3)
    names = sorted(p.name for p in dest.glob("memory-*.db"))
    check("rotation keeps exactly `keep` copies", len(names) == 3)
    check("rotation deletes the OLDEST, keeping the newest",
          names == sorted(names)[-3:])

    # --- failure modes -------------------------------------------------------
    # keep below 1 used to delete the copy it had just made (0), or every copy (-1),
    # and report success
    before = sorted(p.name for p in dest.glob("memory-*.db"))
    for bad in (0, -1):
        res = backup.run(str(db), str(dest), keep=bad)
        check(f"keep={bad} is refused and says why",
              not res["ok"] and "at least 1" in (res["error"] or ""))
        check(f"keep={bad} writes and removes nothing",
              sorted(p.name for p in dest.glob("memory-*.db")) == before)
    for args, env in ((["--keep", "0"], {}), ([], {"AI_MEMORY_BACKUP_KEEP": "0"})):
        r = subprocess.run([sys.executable, "-m", "ai_memory.features.backup", "--db", str(db),
                            "--dest", str(dest), *args], capture_output=True, text=True,
                           env=dict(os.environ, **env),
                           cwd=Path(__file__).resolve().parent.parent)
        check(f"the command refuses {args or env} with a non-zero exit",
              r.returncode != 0 and "at least 1" in r.stderr
              and sorted(p.name for p in dest.glob("memory-*.db")) == before)

    for bad in ("abc", ""):
        r = subprocess.run([sys.executable, "-m", "ai_memory.features.backup", "--db", str(db),
                            "--dest", str(dest)], capture_output=True, text=True,
                           env=dict(os.environ, AI_MEMORY_BACKUP_KEEP=bad),
                           cwd=Path(__file__).resolve().parent.parent)
        check(f"AI_MEMORY_BACKUP_KEEP={bad!r} is a clear error, not a traceback",
              r.returncode != 0 and "AI_MEMORY_BACKUP_KEEP must be" in r.stderr
              and "Traceback" not in r.stderr
              and sorted(p.name for p in dest.glob("memory-*.db")) == before)
    r = subprocess.run([sys.executable, "-c", "import ai_memory.features.backup"],
                       capture_output=True, text=True,
                       env=dict(os.environ, AI_MEMORY_BACKUP_KEEP="abc"),
                       cwd=Path(__file__).resolve().parent.parent)
    check("a bad AI_MEMORY_BACKUP_KEEP does not break importing the module",
          r.returncode == 0)

    # --- files the backup did not make ---------------------------------------
    # They used to take part in rotation: any of them sorting after the new copy made
    # `keep=1` delete that copy and report success.
    def folder(name: str, *files: str) -> Path:
        d = tmp / name
        d.mkdir()
        for f in files:
            (d / f).write_text("x")
        return d

    def listing(d: Path) -> set[str]:
        return {p.name for p in d.iterdir()}

    foreign = {"memory-before-upgrade.db", "memory-2020-01-01.db",
               "memory-20200101T000000Z.db", "memory-2020-01-01T000000Z_old.db"}
    for keep in (1, 2):
        d = folder(f"foreign{keep}", *foreign, "memory-2020-01-01T000000Z.db",
                   "memory-2020-01-02T000000Z.db")
        res = backup.run(str(db), str(d), keep=keep)
        made = Path(res["destination"]).name
        old = {"memory-2020-01-02T000000Z.db"} if keep == 2 else set()
        check(f"keep={keep}: foreign files are neither counted nor deleted",
              res["ok"] and listing(d) == foreign | old | {made})

    # --- copies dated in the future ------------------------------------------
    future = {"memory-2999-01-01T000000Z.db", "memory-2999-01-02T000000Z.db"}
    d = folder("future", *future, "memory-2020-01-01T000000Z.db")
    res = backup.run(str(db), str(d), keep=1)
    check("the copy just made survives copies dated in the future, which stay too",
          res["ok"] and listing(d) == future | {Path(res["destination"]).name}
          and res["removed"] == ["memory-2020-01-01T000000Z.db"])

    d = folder("suffix", "memory-2020-01-01T000000Z_99.db",
               "memory-2020-01-01T000000Z_100.db", "memory-2020-01-01T000000Z_101.db")
    removed = backup.rotate(d, 2, d / "memory-2020-01-01T000000Z_101.db")
    check("_100 counts as newer than _99",
          removed == ["memory-2020-01-01T000000Z_99.db"])

    # --- two runs in the same second -----------------------------------------
    # Both copies exist before either run rotates. Comparing the timestamp alone let each
    # delete the other's, and with keep=1 nothing was left.
    first, second = "memory-2020-01-01T000000Z.db", "memory-2020-01-01T000000Z_01.db"
    d = folder("samesecond", first, second)
    removed = backup.rotate(d, 1, d / first)
    check("the earlier run leaves the later copy of its second alone",
          removed == [] and listing(d) == {first, second})
    removed = backup.rotate(d, 1, d / second)
    check("...and the later run removes the earlier one, so one copy is left",
          removed == [first] and listing(d) == {second})

    # Run B starts while run A is halfway through writing, in the same second. With one
    # .part name between them A renamed the file B was still writing into, and B's
    # failure left that truncated file as A's "successful" backup.
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2020, 1, 1, tzinfo=tz)

    real_copyfile, real_replace = shutil.copyfile, os.replace

    def during(d: Path, fail_second: bool) -> tuple[dict, dict]:
        """Run A, with run B started while A is about to rename its finished copy."""
        results: list[dict] = []

        def replace(src, dst):
            os.replace = real_replace
            if fail_second:
                def broken(source, target):
                    Path(target).write_bytes(Path(source).read_bytes()[:100])
                    raise OSError("disk full")
                shutil.copyfile = broken
            results.append(backup.run(str(db), str(d), keep=1))
            shutil.copyfile = real_copyfile
            real_replace(src, dst)

        os.replace = replace
        try:
            first_run = backup.run(str(db), str(d), keep=1)
        finally:
            os.replace, shutil.copyfile = real_replace, real_copyfile
        return first_run, results[0]

    def parts(d: Path) -> list[str]:
        """The .part name each of two overlapping runs writes to."""
        seen: list[str] = []

        def copy(source, target):
            seen.append(Path(target).name)
            if len(seen) == 1:
                backup.run(str(db), str(d), keep=3)
            return real_copyfile(source, target)

        shutil.copyfile = copy
        try:
            backup.run(str(db), str(d), keep=3)
        finally:
            shutil.copyfile = real_copyfile
        return seen

    backup.datetime = Frozen
    try:
        seen = parts(folder("parts"))
        check("two runs of one second write to different temporary files",
              len(seen) == 2 and seen[0] != seen[1])

        d = folder("broken")
        a, b = during(d, fail_second=True)
        check("a run that fails does not damage the other run's copy",
              a["ok"] and not b["ok"] and backup.verify(Path(a["destination"]))[0])
        check("...and leaves nothing of its own behind",
              a["ok"] and listing(d) == {Path(a["destination"]).name})

        d = folder("both")
        a, b = during(d, fail_second=False)
        check("two successful runs do not end up on the same name",
              a["ok"] and b["ok"] and a["destination"] != b["destination"])
        check("...and no lock or .part file stays",
              all(n.startswith("memory-") and n.endswith(".db") for n in listing(d)))

        # Run B does all its work after A has looked for a free number and before A
        # claims it. A has to look again, or it renames onto B's finished copy.
        real_next = getattr(backup, "next_number", None)
        d, others = folder("late"), []

        def stale_look(dest_, stamp):
            number = real_next(dest_, stamp)
            backup.next_number = real_next
            others.append(backup.run(str(db), str(d), keep=3))
            return number

        if real_next:
            backup.next_number = stale_look
            res = backup.run(str(db), str(d), keep=3)
        check("a name taken since it was looked up is not taken again",
              bool(others) and res["ok"] and res["destination"] != others[0]["destination"]
              and len(listing(d)) == 2)

        # somebody else's claim, as a run that was killed would leave it
        held = ".memory-2020-01-01T000000Z.db.lock"
        d = folder("stale", held)
        res = backup.run(str(db), str(d), keep=1)
        check("a claimed name is skipped",
              res["ok"] and listing(d) == {held, "memory-2020-01-01T000000Z_01.db"})
    finally:
        backup.datetime = datetime

    # --- names run() never makes ---------------------------------------------
    by_hand = {f"memory-2020-01-01T000000Z_{n}.db" for n in ("0", "00", "001", "010")}
    own = {f"memory-2020-01-01T000000Z{n}.db" for n in ("", "_01", "_09", "_10", "_100")}
    d = folder("numbers", *by_hand, *own, "memory-2020-01-02T000000Z.db")
    removed = backup.rotate(d, 1, d / "memory-2020-01-02T000000Z.db")
    check("_00, _001 and the like are not counted or deleted; _01 to _100 are",
          set(removed) == own and listing(d) == by_hand | {"memory-2020-01-02T000000Z.db"})

    # --- files next to a removed copy ----------------------------------------
    old = "memory-2020-01-01T000000Z.db"
    mine = {f"{old}-before-upgrade", f"{old}-wal.bak", f"{old}-notes.txt"}
    d = folder("sidefiles", old, f"{old}-wal", f"{old}-shm", f"{old}-journal", *mine,
               "memory-2020-01-02T000000Z.db")
    removed = backup.rotate(d, 1, d / "memory-2020-01-02T000000Z.db")
    check("only SQLite's -wal, -shm and -journal go with a removed copy",
          removed == [old] and listing(d) == mine | {"memory-2020-01-02T000000Z.db"})

    missing = backup.run(str(tmp / "nope.db"), str(dest), keep=3)
    check("a missing source fails loudly", not missing["ok"] and "no database" in missing["error"])
    check("a missing source writes nothing", len(list(dest.glob("memory-*.db"))) == 3)

    # The dangerous one: destination unavailable (NAS not mounted). It must fail,
    # not quietly write to the local disk.
    blocked = tmp / "blocked"
    blocked.write_text("I am a file, not a directory")
    res = backup.run(str(db), str(blocked / "sub"), keep=3)
    check("an unusable destination fails instead of writing somewhere else",
          not res["ok"] and res["error"] is not None)
    check("the failure mentions the mount, since that is the usual cause",
          "mounted" in (res["error"] or ""))

    # --- backing up a live database ------------------------------------------
    # The real case: the server is running and holds the file open in WAL mode.
    s.write(content="Written while the store is open.", description="live write",
            agent="claude", namespace="shared", name="live", tags=["network"])
    res = backup.run(str(db), str(dest), keep=9)
    check("a live, open database can be backed up", res["ok"])
    newest = Path(res["destination"])
    # After a rotation frees the low suffixes, a new backup must not take an old-sorting
    # name: the next rotation would delete it first.
    check("the newest backup sorts last",
          sorted(dest.glob("memory-*.db"))[-1] == newest)
    live_copy = SecureStore(str(newest), PW)
    check("the snapshot contains writes made moments earlier",
          live_copy.read("shared", "live")["content"] == "Written while the store is open.")
    live_copy.close()
    s.close()

print("\n" + ("BACKUP OK " if ok else "BACKUP FAILED"))
sys.exit(0 if ok else 1)
