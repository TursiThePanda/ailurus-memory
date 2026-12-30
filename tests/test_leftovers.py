"""Nothing readable is left behind: attachment copies, the old link table, and names from
namespaces an agent has lost access to. Exits non-zero on failure."""
import os
import sqlite3
import stat
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ai_memory.core.store import SecureStore
from ai_memory.features import upkeep
from ai_memory.server import server

failed = []


def check(label, ok):
    print("  ok  " if ok else "  FAIL", label)
    if not ok:
        failed.append(label)


def put(s, ns, name, content):
    s.write(content=content, description="d", agent="user", namespace=ns, name=name,
            tags=["t"], new_tags=["t"], _trusted=True)


def attachment_copies(tmp):
    s = SecureStore(os.path.join(tmp, "a.db"), "test-pass")
    out = server.ATTACHMENT_OUT = os.path.join(tmp, "att")
    server.STORE = s
    try:
        put(s, "shared", "r", "text")
        ids = [s.attach("shared", "r", data=b"secret " + n, filename="f.txt", agent="user",
                        mime="text/plain", description="")["id"] for n in (b"1", b"2")]
        copy = server.memory_attachment_get("shared", "r", ids[0])["path"]
        check("the copy has the content", Path(copy).read_bytes() == b"secret 1")
        if os.name == "posix":
            mode = lambda p: stat.S_IMODE(os.stat(p).st_mode)
            check("only this account can read the copy", mode(copy) == 0o600)
            check("...and list the folder", mode(out) == 0o700)
            os.chmod(copy, 0o644)
            server.memory_attachment_get("shared", "r", ids[0])
            check("a copy from an older version loses its open permissions",
                  mode(copy) == 0o600)

        own = os.path.join(out, "my notes.txt")
        inbox = os.path.join(out, "inbox", f"{'a' * 16}-waiting.txt")
        os.makedirs(os.path.dirname(inbox))
        for path in (own, inbox):
            Path(path).write_text("keep")
        old = time.time() - server.ATTACHMENT_COPY_SECONDS - 60
        for path in (copy, own, inbox):
            os.utime(path, (old, old))
        fresh = server.memory_attachment_get("shared", "r", ids[1])["path"]
        check("a copy older than a day is removed", not os.path.exists(copy))
        check("files that are not copies stay", os.path.exists(own) and os.path.exists(inbox))
        server.clean_attachment_copies()
        check("a fresh copy stays", os.path.exists(fresh))

        chosen = os.path.join(tmp, "chosen", "f.txt")
        server.memory_attachment_get("shared", "r", ids[1], save_to=chosen)
        check("save_to still writes where the agent asked",
              Path(chosen).read_bytes() == b"secret 2")
        server.ATTACHMENT_OUT = os.path.join(tmp, "missing")
        check("a missing folder is not an error", server.clean_attachment_copies() == 0)
    finally:
        s.close()


def old_link_table(tmp):
    path = os.path.join(tmp, "b.db")
    s = SecureStore(path, "test-pass")
    put(s, "shared", "r", "text")
    s.close()
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE memory_links (source_namespace TEXT, target_namespace TEXT)")
    db.executemany("INSERT INTO memory_links VALUES (?,?)", [("plainmarker", "x")] * 500)
    db.commit()
    db.close()
    check("the marker is in the file before", b"plainmarker" in Path(path).read_bytes())
    s = SecureStore(path, "test-pass")
    try:
        check("the old link table is gone", not s.db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='memory_links'").fetchone())
        check("the records are still there", s.read("shared", "r")["content"] == "text")
    finally:
        s.close()
    left = b"".join(p.read_bytes() for p in Path(tmp).glob("b.db*"))
    check("its rows cannot be read from the file", b"plainmarker" not in left)


def lost_access(tmp):
    s = SecureStore(os.path.join(tmp, "c.db"), "test-pass")
    try:
        put(s, "a", "src", "[[foo]] [[quarterly-reprot]]")
        for ns, name in (("b", "foo"), ("c", "foo"), ("c", "quarterly-report")):
            put(s, ns, name, "x")
        told = lambda readable: " ".join(
            f["detail"] for f in upkeep.all_findings(s, "bot", lambda ns: ns in readable))
        before = told({"a", "b", "c"})
        check("a reader of all three gets both hints",
              "c/foo" in before and "quarterly-report" in before)
        after = told({"a"})
        check("names from a lost namespace are gone at once",
              "c/foo" not in after and "quarterly-report" not in after)
        check("access given back shows them again", "c/foo" in told({"a", "b", "c"}))
    finally:
        s.close()


with tempfile.TemporaryDirectory() as tmp:
    attachment_copies(tmp)
    old_link_table(tmp)
    lost_access(tmp)

print("FAILED" if failed else "ALL OK")
sys.exit(bool(failed))
