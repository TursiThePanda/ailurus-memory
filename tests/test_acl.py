"""Namespace permissions are compared in the form records are stored under.

Until 1.9.2 the check used the name as the agent typed it, while the store slugified it:
"Work" missed the "none" on "work", fell through to "*" and opened the same record.
"""

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import os
import tempfile

# The container sets these, and they decide whether an agent here may name files by path
os.environ.pop("AI_MEMORY_HOST", None)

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

        # tags: only from records the agent may read, in the list and in the error
        s.write(content="t", description="t", agent="user", namespace="work", name="t",
                tags=["client-acme"], _trusted=True)
        s.write(content="t", description="t", agent="user", namespace="shared", name="t",
                tags=["hidden-tag"], _share=["someone"], _trusted=True)
        s.write(content="t", description="t", agent="user", namespace="notes", name="t",
                tags=["open-tag"], _trusted=True)
        assert set(server.memory_tags()) == {"open-tag"}, server.memory_tags()
        server.memory_write("x", "x", namespace="notes", name="t2", tags=["open-tag"])
        try:
            server.memory_write("x", "x", namespace="notes", name="t3", tags=["client-acme"])
            raise SystemExit("a tag from a denied namespace was taken as known")
        except ValueError as e:
            assert "open-tag" in str(e) and "hidden-tag" not in str(e)

        # attachments: from another machine no path on this one but the inbox, and no
        # choice of target (the upload link it gets instead: test_transfer.py)
        out = server.ATTACHMENT_OUT = os.path.join(tmp, "att")
        try:
            server._attach("notes", "j", "nothing.txt")
        except ValueError:
            pass
        assert os.path.isdir(server._inbox()), "the folder named in the error must exist"
        key, victim = os.path.join(tmp, "key"), os.path.join(tmp, "victim")
        for path, text in ((key, "private"), (victim, "untouched"),
                           (os.path.join(server._inbox(), "ok.txt"), "fine")):
            with open(path, "w") as fh:
                fh.write(text)
        paths = [key, "../../key", "~/key", "//host/share/key", "\\\\host\\share\\key"]
        try:
            os.symlink(key, os.path.join(server._inbox(), "link"))
            paths.append("link")
        except OSError:
            pass  # Windows without the right to make links
        for path in paths + ["inbox/../../key", "inbox/link", "ok.txt"]:
            try:
                server._attach("notes", "j", path)
                raise SystemExit(f"attached from outside the inbox: {path}")
            except ValueError:
                pass
        meta = server._attach("notes", "j", "inbox/ok.txt")
        try:
            server._attachment_get("notes", "j", meta["id"], save_to=victim)
            raise SystemExit("save_to was accepted from another machine")
        except ValueError:
            pass
        assert open(victim).read() == "untouched"
        got = server._attachment_get("notes", "j", meta["id"])
        assert got["text"] == "fine" and "path" not in got
        here = server.from_this_machine.set(True)
        try:
            server._attach("notes", "j", key)
            server._attachment_get("notes", "j", meta["id"], save_to=victim)
        finally:
            server.from_this_machine.reset(here)
        assert open(victim).read() == "fine", "on the same machine nothing changes"

        # a move leaves no trace of where to, and never writes over a record
        s.write(content="m", description="m", agent="user", namespace="notes", name="m")
        s.write(content="k", description="k", agent="user", namespace="shared", name="k")
        try:
            server.memory_move("notes", "m", "shared", "k")
            raise SystemExit("a move replaced an existing record")
        except ValueError:
            pass
        assert s.read("shared", "k")["content"] == "k" and s.read("notes", "m")
        server.memory_move("notes", "m", "shared", "secret-target")
        assert "secret-target" not in str(s.history("notes", "m"))
        assert "m" not in [d["name"] for d in s.deleted("notes")]

        # look-alikes stay within what the agent may read
        from ai_memory.features import embed
        real, embed.is_ready = embed.is_ready, lambda: True
        try:
            for ns, name in (("notes", "j"), ("work", "rec")):
                s.set_vector(ns, name, [1.0, 0.0], "fp",
                             model=embed.MODEL_ID)
            for out in (server._similar("notes", "j"), server._overlaps()):
                assert "work" not in str(out) and not out.get("error"), out
        finally:
            embed.is_ready = real
    finally:
        server.current_agent.reset(token)
        server.MODE_HTTP = False
    assert s.read("work", "rec")["content"] == "secret"
    print("MCP tools OK")

    # --- who counts as "this machine" ---
    import asyncio
    seen = []

    async def inner(scope, receive, send):
        seen.append(server.from_this_machine.get())

    async def ask(client, *headers, state=None):
        await server.BearerAuthMiddleware(inner, s)(
            {"type": "http", "path": "/mcp", "query_string": b"", "client": (client, 1), "state": state or {},
             "headers": [(b"authorization", b"Bearer " + key_bytes), *headers]}, None, None)

    key_bytes = s.rotate_key("Bot - X").encode()
    asyncio.run(ask("127.0.0.1"))
    asyncio.run(ask("192.168.1.5"))
    asyncio.run(ask("127.0.0.1", (b"X-Forwarded-For", b"192.168.1.5")))
    asyncio.run(ask("127.0.0.1", (b"Via", b"1.1 proxy")))
    asyncio.run(ask("127.0.0.1", state={"proxied": True}))
    assert seen == [True, False, False, False, False], seen

    # --- a refusal reaches the agent in words (the SDK passes on ToolError only) ---
    from mcp.server.mcpserver.exceptions import ToolError
    try:
        asyncio.run(server.mcp.call_tool("memory_read", {"namespace": "x", "name": "y"}))
        raise SystemExit("no error")
    except ToolError as e:
        assert "memory does not exist" in str(e) or "access denied" in str(e), e
    print("this machine or another OK")
    s.close()

print("ALL OK")
