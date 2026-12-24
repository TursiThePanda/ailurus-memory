"""Namespace permissions are compared in the form records are stored under.

Until 1.9.2 the check used the name as the agent typed it, while the store slugified it:
"Work" missed the "none" on "work", fell through to "*" and opened the same record.
"""

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import os
import tempfile

from ai_memory.core.store import SecureStore, normalize_permissions

VARIANTS = ["work", "Work", "WORK", " work ", "work!", "*work"]


def denied(call, *args, **kw):
    try:
        call(*args, **kw)
    except ValueError as e:
        return "access denied" in str(e)
    return False


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    s = SecureStore(os.path.join(tmp, "memory.db"), "test-passphrase")
    s.write(content="secret", description="d", agent="user", namespace="work", name="rec")
    s.write(content="odd", description="d", agent="user", namespace="memory", name="rec")
    s.add_agent("Bot - X", {"*": "rw", "Work": "none", "memory": "none"})

    # --- the store ---
    for ns in VARIANTS:
        assert not s.can("Bot - X", ns, "r") and not s.can("Bot - X", ns, "w"), ns
    assert s.can("Bot - X", "other", "w"), "the wildcard must still apply elsewhere"
    # a name with nothing left after slugifying is stored as "memory": same rule
    for ns in ("*", "", "!!"):
        assert not s.can("Bot - X", ns, "r"), repr(ns)

    s.set_permission("Bot - X", "Žlutý Kůň", "none")
    stored = s.list_agents()[0]["permissions"]
    assert set(stored) == {"*", "work", "memory", "lut-k"}, stored

    # an agent's own namespace works under the name its records get
    s.add_agent("Claude - MAC")
    assert s.can("Claude - MAC", "claude-mac", "w")
    print("store: one form of the name OK")

    # --- permissions written before the fix, read as they are ---
    rec = s._agent_rec("Bot - X")
    rec["permissions"] = {"*": "r", "Work": "none", "work": "rw", "Notes": "rw"}
    s.db.execute("UPDATE agents SET nonce=?, ct=? WHERE name=?",
                 (*s.cipher.encrypt(rec), "Bot - X"))
    s.db.commit()
    assert not s.can("Bot - X", "work", "r"), "the stricter of two spellings must win"
    assert s.can("Bot - X", "notes", "w")
    assert normalize_permissions({"a": "bogus", "*": "rw"}) == {"a": "none", "*": "rw"}
    print("old stored permissions OK")

    # --- the MCP tools, the way an agent reaches them ---
    from ai_memory.server import server
    server.STORE = s
    server.MODE_HTTP = True
    token = server.current_agent.set("Bot - X")
    try:
        for ns in VARIANTS:
            assert denied(server.memory_read, ns, "rec"), ns
            assert denied(server.memory_history, ns, "rec"), ns
            assert denied(server.memory_update, ns, "rec", content="x"), ns
            assert denied(server.memory_delete, ns, "rec"), ns
            assert denied(server.memory_move, ns, "rec", "notes"), ns
            assert denied(server.memory_write, "x", "d", namespace=ns, name="rec"), ns
            assert server.memory_list(ns) == [], ns
            assert server.memory_search("secret", namespaces=[ns]) == [], ns
    finally:
        server.current_agent.reset(token)
        server.MODE_HTTP = False
    assert s.read("work", "rec")["content"] == "secret"
    print("MCP tools OK")
    s.close()

print("ALL OK")
