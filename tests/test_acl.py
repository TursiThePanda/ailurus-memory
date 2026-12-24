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

        # a record the agent may not see is not a target to write over
        s.write(content="keep", description="k", agent="user", namespace="shared",
                name="locked", _share=["someone"], _trusted=True)
        s.set_permission("Bot - X", "shared", "rw")
        s.write(content="junk", description="j", agent="Bot - X", namespace="notes", name="j")
        for args, exc in ((("notes", "j", "shared", "locked"), FileNotFoundError),
                          (("notes", "j", "Notes"), ValueError)):
            try:
                server.memory_move(*args)
                raise SystemExit(f"move allowed: {args}")
            except exc:
                pass
        assert s.read("shared", "locked")["content"] == "keep" and s.read("notes", "j")

        # look-alikes stay within what the agent may read
        from ai_memory.features import embed
        import numpy as np
        real, embed.is_ready = embed.is_ready, lambda: True
        try:
            for ns, name in (("notes", "j"), ("work", "rec")):
                s.set_vector(ns, name, np.array([1.0, 0.0], dtype="float32"), "fp",
                             model=embed.MODEL_ID)
            for out in (server.memory_similar("notes", "j"), server.memory_overlaps()):
                assert "work" not in str(out) and not out.get("error"), out
        finally:
            embed.is_ready = real
    finally:
        server.current_agent.reset(token)
        server.MODE_HTTP = False
    assert s.read("work", "rec")["content"] == "secret"
    print("MCP tools OK")
    s.close()

print("ALL OK")
