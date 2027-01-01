"""What the server tells an agent in the reply to a call it makes anyway, the merged tools,
the paged list and the counter of calls."""
import asyncio
import os
import sys
import tempfile

# The container sets these, and they decide whether an agent here may name files by path
os.environ.pop("AI_MEMORY_HOST", None)

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ai_memory.core.store import SecureStore
from ai_memory.features import links, usage
from ai_memory.server import server

fails = 0


def check(label, cond, info=""):
    global fails
    fails += not cond
    print(f"  {'OK  ' if cond else 'FAIL'} {label} {'' if cond else info}")


def refused(fn, *a, **kw):
    try:
        fn(*a, **kw)
    except (ValueError, LookupError, FileNotFoundError):
        return True
    return False


names = [("shared", "home-router"), ("shared", "guitar"), ("work", "home-router"),
         ("work", "only-work")]
find = lambda text: links.unlinked(text, names, "shared", "me-self")
check("a named record is found", find("The home-router restarts.") == ["shared/home-router"])
check("also in backticks and with its namespace",
      find("See `work/only-work`.") == ["work/only-work"])
check("a linked one is not", find("[[home-router]] and home-router again") == [])
check("an ordinary word is not", find("my guitar") == [])
check("part of a longer name is not", find("home-router-old, old-home-router") == [])
check("a code block is not", find("```\nssh home-router\n```") == [])

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    s = SecureStore(os.path.join(tmp, "m.db"), "agent-hints-passphrase")
    server.STORE = s
    s.write(content="secret", description="d", agent="user", namespace="private",
            name="hidden-plan", _trusted=True)
    s.write(content="secret", description="d", agent="user", namespace="shared",
            name="locked-plan", _share=["someone"], _trusted=True)
    s.add_agent("Bot")
    s.set_permission("Bot", "private", "none")
    server.MODE_HTTP = True
    token = server.current_agent.set("Bot")
    try:
        server.memory_write("The router.", "router", namespace="shared", name="home-router")
        out = server.memory_write("Behind home-router, see hidden-plan and locked-plan.",
                                  "x" * 301, namespace="shared", name="home-server")
        check("write: names the missing link, and no hidden record",
              out.get("unlinked") == ["shared/home-router"], out)
        check("write: says the description is long", "301" in out.get("description_too_long", ""))
        out = server.memory_update("shared", "home-server", content="More.", append=True)
        check("update: does not repeat what was there before", "unlinked" not in out, out)
        out = server.memory_edit("shared", "home-server", "home-router", "[[home-router]]")
        check("edit: quiet once it is linked", "unlinked" not in out, out)

        # --- verified ---
        out = server.memory_update("shared", "home-server", verified=True)
        check("verified alone stamps", out["verified"] and out["verified_by"] == "Bot", out)
        before = len(server.memory_history("shared", "home-server"))
        server.memory_update("shared", "home-server", verified=True)
        check("and writes no version",
              len(server.memory_history("shared", "home-server")) == before)
        out = server.memory_edit("shared", "home-server", "More.", "Less.", verified=True)
        check("edit with verified keeps the stamp",
              out["verified"] and server.memory_read("shared", "home-server")["verified"])
        out = server.memory_edit("shared", "home-server", "Less.", "None.")
        check("edit without it clears the stamp",
              not server.memory_read("shared", "home-server")["verified"])
        out = server.memory_edit("shared", "home-server", "absent", "x", verified=True)
        check("an edit that changed nothing does not stamp",
              not out["changed"] and not server.memory_read("shared", "home-server")["verified"])
        check("a record out of reach cannot be stamped",
              refused(server.memory_update, "private", "hidden-plan", verified=True)
              and refused(server.memory_update, "shared", "locked-plan", verified=True))

        # --- unconfirmed ---
        check("a fresh record says nothing",
              "unconfirmed" not in server.memory_read("shared", "home-server"))
        old = {"type": "note", "updated": "2020-01-01T00:00:00+00:00", "verified": None}
        check("an old one asks to be confirmed", "verified=true" in server._confirm_hint(old))
        check("a rule does not", server._confirm_hint({**old, "type": "feedback"}) is None)
        check("a stamp counts", server._confirm_hint(
            {**old, "verified": s.read("shared", "home-server")["updated"]}) is None)

        # --- merged tools ---
        path = os.path.join(tmp, "a.txt")
        with open(path, "w") as fh:
            fh.write("hello")
        server.ATTACHMENT_OUT = os.path.join(tmp, "att")
        here = server.from_this_machine.set(True)
        ref = ("shared", "home-server")
        made = server.memory_attachments(*ref, add=path, description="a file")
        check("attachments: add and list",
              [a["id"] for a in server.memory_attachments(*ref)] == [made[0]["id"]])
        got = server.memory_attachments(*ref, get=made[0]["id"])[0]["path"]
        with open(got) as fh:
            check("attachments: get", fh.read() == "hello")
        check("attachments: one thing at a time",
              refused(server.memory_attachments, *ref, get="x", remove="y"))
        server.memory_attachments(*ref, remove=made[0]["id"])
        check("attachments: remove", server.memory_attachments(*ref) == [])
        server.from_this_machine.reset(here)
        s.set_permission("Bot", "shared", "r")
        check("attachments: adding needs the right to write",
              refused(server.memory_attachments, *ref, add=path))
        s.set_permission("Bot", "shared", "rw")
        check("search: query or like, one of them",
              refused(server.memory_search) and refused(server.memory_search, "a", like="b/c")
              and refused(server.memory_search, like="no-namespace"))
        check("search: like respects the rights",
              refused(server.memory_search, like="private/hidden-plan"))
        check("lint: overlaps on request", "overlaps" in server.memory_lint(overlaps=True)
              and "overlaps" not in server.memory_lint())

        offered = {t.name for t in asyncio.run(server.mcp.list_tools())}
        gone = {"memory_verify", "memory_semantic_search", "memory_similar", "memory_overlaps",
                "memory_attach", "memory_attachment_get", "memory_detach"}
        check("16 tools, and the merged ones are gone", len(offered) == 16 and not offered & gone,
              offered)

        # --- list ---
        check("a short list has descriptions", "description" in server.memory_list()[0])
        for i in range(server.LIST_PAGE + 5):
            s.write(content="c", description="d", agent="user", namespace="many",
                    name=f"r-{i:03}", _trusted=True)
        s.set_permission("Bot", "many", "r")
        short = {g["namespace"]: g for g in server.memory_list()}
        check("a long list is names per namespace",
              short["many"]["records"] == server.LIST_PAGE + 5
              and "r-000" in short["many"]["names"] and "private" not in short
              and "locked-plan" not in short["shared"]["names"])
        one = server.memory_list("many", details=True)
        two = server.memory_list("many", details=True, offset=one[-1]["next_offset"])
        seen = [m["name"] for m in one[:-1] + two]
        check("details come in pages, each record once",
              len(seen) == len(set(seen)) == server.LIST_PAGE + 5)

        # --- counter ---
        usage._pending.clear()
        state = s.change_token()
        call = lambda tool, **kw: asyncio.run(server.mcp._tool_manager.call_tool(tool, kw, None))
        call("memory_search", query="very private question", limit=3)
        call("memory_search", query="another", limit=10)
        try:
            call("memory_read", namespace="private", name="hidden-plan")
        except Exception:
            pass
        got = usage.report(s)
        check("calls, options and refusals are counted",
              got["tools"].get("memory_search") == {"calls": 2, "refused": 0, "params": {"limit": 1}}
              and got["tools"]["memory_read"]["refused"] == 1 and got["agents"] == ["Bot"], got)
        kept = str(s.get_settings(usage.SETTINGS_KEY))
        check("no question and no record name is kept",
              not any(w in kept for w in ("private", "question", "hidden", "another")), kept)
        check("counting is not a change of the memory", s.change_token() == state)
        s.set_settings(usage.SETTINGS_KEY, {"weeks": {"2001-W01": {"Bot": {"x": [1, 0, {}]}}}})
        usage.note(s, "Bot", "memory_tags")
        usage.flush(s)
        check("old weeks are dropped",
              "2001-W01" not in s.get_settings(usage.SETTINGS_KEY)["weeks"])
        usage.note(None, "Bot", "memory_tags")
        check("counting never raises", True)
    finally:
        server.current_agent.reset(token)
        server.MODE_HTTP = False
        usage._pending.clear()
        s.close()
print("failed:", fails)
sys.exit(1 if fails else 0)
