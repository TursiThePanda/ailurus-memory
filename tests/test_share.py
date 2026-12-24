"""Test of per-record permissions (the `share` field).

The point: `share` is the USER's control. A record with share=None inherits the
namespace ACL (that is almost everything). A record with a list is visible only to
the agents on it — and no agent may set or change that list, otherwise a model could
grant itself access to something the user deliberately restricted.

Restricted records must also stay out of list/search/history/audit, not just read —
a name and description leaking through a listing defeats the point.
"""

import os as _os
import sys as _sys

# The project modules live one directory up; tests moved into tests/ in 2026-08. Without
# this, running a test file directly puts tests/ on sys.path instead of the project.
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import os
import sys
import tempfile

from ai_memory.core.store import SecureStore

PW = "share-test-passphrase"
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
    s = SecureStore(os.path.join(tmp, "memory.db"), PW)

    s.write(content="open content", description="open record", agent="claude",
            namespace="shared", name="open")
    s.write(content="secret content", description="secret record", agent="claude",
            namespace="shared", name="restricted")

    # default: nothing is restricted
    check("a fresh record inherits the namespace ACL",
          s.read("shared", "open")["share"] is None)
    check("every agent sees it", len(s.list(agent="lmstudio-local")) == 2)

    # the user restricts one record to a single agent
    s.update(namespace="shared", name="restricted", agent="user",
             share=["claude"], _set_share=True, _trusted=True)

    check("the allowed agent still reads it",
          s.read("shared", "restricted", agent="claude")["content"] == "secret content")
    try:
        s.read("shared", "restricted", agent="lmstudio-local")
        check("a foreign agent is refused", False)
    except FileNotFoundError as e:
        check("a foreign agent is refused", True)
        check("the refusal does not admit the record exists", "does not exist" in str(e))

    # it must disappear from every listing path, not just read
    check("list hides it", [m["name"] for m in s.list(agent="lmstudio-local")] == ["open"])
    check("list still shows it to the allowed agent",
          {m["name"] for m in s.list(agent="claude")} == {"open", "restricted"})
    check("search hides it", s.search("secret", agent="lmstudio-local") == [])
    check("search finds it for the allowed agent",
          [h["name"] for h in s.search("secret", agent="claude")] == ["restricted"])
    try:
        s.history("shared", "restricted", agent="lmstudio-local")
        check("history hides it", False)
    except FileNotFoundError:
        check("history hides it", True)
    audit_names = {r["name"] for r in s.audit(viewer="lmstudio-local")}
    check("audit hides it", "restricted" not in audit_names)
    check("audit shows it to the allowed agent",
          "restricted" in {r["name"] for r in s.audit(viewer="claude")})

    # the user (viewer=None) is never subject to the restriction — they set it
    check("the user sees everything", len(s.list()) == 2)
    check("the user reads it", s.read("shared", "restricted")["content"] == "secret content")

    # an agent must not be able to set or widen `share`
    try:
        s.update(namespace="shared", name="restricted", agent="lmstudio-local",
                 share=["lmstudio-local"], _set_share=True)
        check("an agent cannot set share", False)
    except PermissionError:
        check("an agent cannot set share", True)
    check("share is unchanged", s.read("shared", "restricted")["share"] == ["claude"])

    # a foreign agent must not be able to write over or delete a record it cannot see
    try:
        s.update(namespace="shared", name="restricted", agent="lmstudio-local",
                 content="overwritten")
        check("a foreign agent cannot update it", False)
    except FileNotFoundError:
        check("a foreign agent cannot update it", True)
    try:
        s.write(content="clobbered", description="clobbered", agent="lmstudio-local",
                namespace="shared", name="restricted")
        check("a foreign agent cannot overwrite it with write()", False)
    except FileNotFoundError:
        check("a foreign agent cannot overwrite it with write()", True)
    try:
        s.delete("shared", "restricted", agent="lmstudio-local")
        check("a foreign agent cannot delete it", False)
    except FileNotFoundError:
        check("a foreign agent cannot delete it", True)
    check("the content survived all of that",
          s.read("shared", "restricted")["content"] == "secret content")

    # an agent overwriting an OPEN record must not silently clear the user's setting
    s.update(namespace="shared", name="open", agent="user",
             share=["claude"], _set_share=True, _trusted=True)
    s.write(content="rewritten", description="open record", agent="claude",
            namespace="shared", name="open")
    check("write() carries `share` over instead of dropping it",
          s.read("shared", "open")["share"] == ["claude"])

    # lifting the restriction
    s.update(namespace="shared", name="restricted", agent="user",
             share=None, _set_share=True, _trusted=True)
    check("the user can lift the restriction",
          len(s.list(agent="lmstudio-local")) == 1  # 'open' is still restricted
          and s.read("shared", "restricted", agent="lmstudio-local") is not None)

    # deleting a restricted record must not be what opens it
    s.write(content="hush", description="hush hush", agent="claude", namespace="shared",
            name="gone", _share=["claude"], _trusted=True)
    s.delete("shared", "gone", agent="claude")

    def refused(call):
        try:
            call()
        except FileNotFoundError:
            return True
        return False

    check("history of a deleted restricted record stays closed",
          refused(lambda: s.history("shared", "gone", agent="lmstudio-local")))
    check("audit does not describe it",
          "hush hush" not in {r["description"] for r in s.audit(viewer="lmstudio-local")}
          and "gone" not in {r["name"] for r in s.audit(viewer="lmstudio-local")})
    check("a foreign agent cannot bring it back",
          refused(lambda: s.revert("shared", "gone", -1, agent="lmstudio-local")))
    s.revert("shared", "gone", -1, agent="claude")
    check("brought back, it is still restricted",
          s.read("shared", "gone")["share"] == ["claude"])
    s.delete("shared", "gone", agent="claude")
    s.write(content="mine", description="new", agent="lmstudio-local",
            namespace="shared", name="gone")
    check("reusing its name does not open the old versions",
          {h["content"] for h in s.history("shared", "gone", agent="lmstudio-local")}
          == {"mine"})
    check("the user sees all of it",
          "hush" in {h["content"] for h in s.history("shared", "gone")})

    # ... also when another agent used the name, and deleted its own record again
    s.delete("shared", "gone", agent="lmstudio-local")
    s.attach("shared", "open", data=b"x", filename="open.txt", agent="claude")
    s.revert("shared", "gone", 0, agent="claude")
    check("a version from an earlier life comes back with that life's restriction",
          s.read("shared", "gone")["share"] == ["claude"])
    s.attach("shared", "gone", data=b"x", filename="payroll.xlsx", agent="claude")
    s.delete("shared", "gone", agent="claude")
    s.write(content="mine", description="new", agent="lmstudio-local",
            namespace="shared", name="gone")
    rows = [r for r in s.audit(viewer="lmstudio-local", limit=500) if r["name"] == "gone"]
    check("audit shows only the lives the agent may see",
          {r["agent"] for r in rows} == {"lmstudio-local"} and len(rows) == 3)

    def raises_value(call):
        try:
            call()
        except ValueError:
            return True
        return False
    check("a restricted version is not poured into an open record",
          raises_value(lambda: s.revert("shared", "gone", 0, agent="claude")))

    # --- names of what an agent may not see ---
    def refusal(call):
        try:
            return ("ok", call())
        except Exception as e:
            return (type(e), str(e).replace("gone2", "N").replace("never", "N"))
    s.write(content="x", description="x", agent="claude", namespace="shared", name="gone2",
            _share=["claude"])
    s.delete("shared", "gone2", agent="claude")
    for what in (lambda n: s.history("shared", n, agent="lmstudio-local"),
                 lambda n: s.revert("shared", n, 0, agent="lmstudio-local")):
        check("a hidden name answers like one never used",
              refusal(lambda: what("gone2")) == refusal(lambda: what("never")))
    s.write(content="r", description="r", agent="claude", namespace="shared", name="rem",
            type="reminder", _share=["claude"])
    s.purge("shared", "rem")
    check("a purge does not name a restricted record",
          not any(r["name"] == "rem" for r in s.audit(viewer="lmstudio-local", limit=500))
          and any(r["name"] == "rem" for r in s.audit(viewer="claude", limit=500)))
    check("and is not offered as deleted", not [m for m in s.deleted() if m["name"] == "rem"])

    # --- deleted(): every record under a name, no moved ones ---
    for who, text in (("claude", "first"), ("lmstudio-local", "second")):
        s.write(content=text, description=text, agent=who, namespace="shared", name="twice",
                _share=["claude"] if who == "claude" else None)
        s.delete("shared", "twice", agent=who)
    both = [m for m in s.deleted() if m["name"] == "twice"]
    check("two records deleted under one name are both offered",
          [m["content"] for m in both] == ["second", "first"])
    s.restore_deleted(both[1]["id"])
    check("the older one comes back, restricted as it was",
          (s.read("shared", "twice")["content"], s.read("shared", "twice")["share"])
          == ("first", ["claude"]))
    check("the other cannot replace it", raises_value(lambda: s.restore_deleted(both[0]["id"])))
    s.write(content="mv", description="mv", agent="claude", namespace="shared", name="old-move")
    src = s.read("shared", "old-move")
    s.write(content="mv", description="mv", agent="claude", namespace="shared", name="new-name",
            _author=src["author"], _created=src["created"])  # a move as 1.9.1 did it
    s.delete("shared", "old-move", agent="claude")
    check("a record moved by an older version is not listed as deleted",
          "old-move" not in [m["name"] for m in s.deleted()])

print("\n" + ("SHARE OK " if ok else "SHARE FAILED"))
sys.exit(0 if ok else 1)
