"""Renaming and deleting a whole namespace: nothing may be lost or opened on the way."""

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import os
import tempfile

_tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ["AI_MEMORY_DATA_DIR"] = _tmp.name

from ai_memory.core.store import SecureStore
from ai_memory.features import instructions, namespaces, restore, upkeep

PW = "test-passphrase"


def raises(exc, call, *args, **kw):
    try:
        call(*args, **kw)
    except exc:
        return True
    return False


def dump_tables(s):
    return {t: s.db.execute(f"SELECT * FROM {t} ORDER BY 1, 2, 3").fetchall()
            for t in ("memories", "history", "vectors", "attachments", "reads", "agents")}


s = SecureStore(os.path.join(_tmp.name, "memory.db"), PW)
s.write(content="v1", description="first", agent="a", namespace="work", name="rec",
        tags=["t"], new_tags=["t"], _share=["a", "Bot"])
s.update(namespace="work", name="rec", agent="a", content="v2, see [[work/other]]")
s.write(content="other", description="o", agent="a", namespace="work", name="other")
s.write(content="old", description="gone", agent="a", namespace="work", name="gone")
s.delete("work", "gone", agent="a")
s.write(content="see [[ work/rec]] and [[rec]], the workshop [[workshop/x]]",
        description="outside", agent="a", namespace="shared", name="outside")
s.write(content="r", description="remind", agent="a", namespace="shared", name="rem",
        type="reminder", reminder={"status": "open", "about": ["work/rec", "shared/outside"]})
s.mark_verified("work", "other", agent="a")
s.attach("work", "rec", data=b"file bytes", filename="f.txt", agent="Bot")
s.set_vector("work", "rec", [0.1, 0.2], "fp")
s.read("work", "rec", agent="Bot")
s.add_agent("Bot", {"*": "r", "work": "rw"})
s.add_agent("Guest", {"*": "r", "work": "none"})
s.add_agent("Boss", {"*": "rw"})
s.add_agent("Own Space", {"*": "none", "own-space": "rw", "acme": "rw"})
instructions.save_onboarding(s, "work/rec")

# --- refused, and nothing touched ---
before = dump_tables(s)
for old, new in (("shared", "x"), ("work", "shared"), ("work", "Work"), ("nope", "x"),
                 ("work", "own-space"), ("work", "???"), ("work", "Büro"), ("work", "a/b")):
    assert raises((ValueError, FileNotFoundError), s.rename_namespace, old, new), (old, new)
s.write(content="x", description="x", agent="a", namespace="taken", name="x")
s.delete("taken", "x", agent="a")
assert raises(ValueError, s.rename_namespace, "work", "taken"), \
    "a namespace whose deleted records can be restored must not be written over"
print("refusals OK")

# --- one unreadable row stops everything ---
s.db.execute("UPDATE history SET ct=? WHERE id=1", (b"broken",))
s.db.commit()
before = dump_tables(s)
assert raises(Exception, namespaces.rename, s, "work", "acme")
assert dump_tables(s) == before, "a failed rename must change nothing"
assert not list(restore.snapshot_dir().glob("before-namespace-*")), "leftover safety copy"
s.db.execute("DELETE FROM history WHERE id=1")
s.db.commit()
print("all or nothing OK")

# --- upkeep decisions follow their records ---
s.write(content="", description="empty one", agent="a", namespace="work", name="empty",
        tags=["t"])
f = next(x for x in upkeep.all_findings(s) if x["name"] == "empty" and x["check"] == "empty")
upkeep.resolve(s, [{"id": f["id"], "outcome": "not_a_problem"}], "a")
assert f["id"] not in {x["id"] for x in upkeep.open_findings(s)[0]}

hist = s.history("work", "rec")
reads = sum(v["reads"] for v in s.read_stats().values())
updated = s.read("work", "other")["updated"]
token = s.change_token()
done = namespaces.rename(s, "work", "ACME")
assert done["to"] == "acme" and done["records"] == 3, done
assert s.change_token() != token, "a scheduled export must notice the rename"

assert raises(FileNotFoundError, s.read, "work", "rec")
rec = s.read("acme", "rec")
assert rec["content"] == "v2, see [[acme/other]]" and rec["share"] == ["a", "Bot"], rec
assert s.read("acme", "other")["updated"] == updated
assert s.read("acme", "other")["verified"], "a rename does not undo a verification"
new_hist = s.history("acme", "rec")
assert [h["content"] for h in new_hist[:len(hist)]] == [h["content"] for h in hist]
assert {h["action"] for h in new_hist[len(hist):]} == {"update", "rename"}
assert "work" not in s.history_namespaces()
assert s.attachment("acme", "rec", s.attachments("acme", "rec")[0]["id"])[1] == b"file bytes"
assert ("acme", "rec") in s.vectors()
assert sum(v["reads"] for v in s.read_stats().values()) >= reads
assert {h["name"] for h in s.search("v2", namespaces=["acme"])} == {"rec"}
s.revert("acme", "gone", 0, agent="a")
assert s.read("acme", "gone")["content"] == "old", "a deleted record must stay restorable"
s.revert("acme", "rec", 0, agent="Bot")
print("records, history, files, vectors, counters OK")

out = s.read("shared", "outside")["content"]
assert out == "see [[acme/rec]] and [[rec]], the workshop [[workshop/x]]", out
rem = next(m for m in s.list("shared") if m["name"] == "rem")
assert rem["reminder"]["about"] == ["acme/rec", "shared/outside"], rem
assert instructions.onboarding(s) == "acme/rec"
assert "empty" not in {x["name"] for x in upkeep.open_findings(s)[0] if x["check"] == "empty"}
print("references OK")

# --- permissions: nobody gains or loses access ---
assert s.can("Bot", "acme", "w") and not s.can("Guest", "acme", "r") and s.can("Boss", "acme", "w")
assert not s.can("Own Space", "acme", "r"), "an old grant on the new name must not apply"
assert not s.can("Guest", "work", "r"), "the old name must not become more open"
assert not s.can("Bot", "work", "w") and s.can("Bot", "work", "r")
print("permissions OK")

# --- the safety copy is a usable backup ---
with SecureStore(done["snapshot"], PW) as old:
    assert old.read("work", "rec")["content"].startswith("v2")
print("safety copy OK")

# --- delete ---
assert raises(ValueError, namespaces.delete, s, "shared")
s.attach("acme", "rec", data=b"x", filename="g.txt", agent="Bot")
gone = namespaces.delete(s, "acme")
assert gone["records"] == 4 and gone["attachments"] == 2, gone
assert not s.list("acme") and s.list("shared")
assert not s.can("Guest", "acme", "r"), "the history is still there and still guarded"
s.revert("acme", "other", 0, agent="a")
assert s.read("acme", "other")["content"] == "other"

s.set_permission("Guest", "Leftover", "none")
assert s.namespaces()["leftover"] == {"records": 0, "history": 0, "own": [], "set": ["Guest"]}
namespaces.delete(s, "leftover")
assert "leftover" not in s.namespaces()
for _ in range(namespaces.KEEP_COPIES + 3):
    s.set_permission("Guest", "leftover", "none")
    last = namespaces.delete(s, "leftover")
copies = list(restore.snapshot_dir().glob("before-namespace-*.db"))
assert len(copies) == namespaces.KEEP_COPIES and os.path.exists(last["snapshot"]), copies
print("delete OK")
s.close()
_tmp.cleanup()
print("ALL OK")
