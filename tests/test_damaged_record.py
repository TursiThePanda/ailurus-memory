"""One record that cannot be decrypted must not take the rest of the memory down.

A byte of its row is changed in the file, as a failing disk would do it. Everything else
goes on working, the log and memory_lint name the record, and it can be brought back from
the history. Who may not see the record learns nothing about it.

    python tests/test_damaged_record.py
"""
import asyncio
import contextlib
import io
import json
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from starlette.testclient import TestClient  # noqa: E402

from ai_memory.core.store import SecureStore  # noqa: E402
from ai_memory.features import upkeep  # noqa: E402
from ai_memory.server import server  # noqa: E402
from ai_memory.web import webapp  # noqa: E402

PW = "damaged-record-passphrase"
ok = True


def check(label: str, cond) -> None:
    global ok
    ok = ok and bool(cond)
    print(f"  {'OK  ' if cond else 'FAIL'} {label}")


def damage(store, name: str, table: str = "memories", ns: str = "shared") -> None:
    """Change one byte in the newest row of a record."""
    rowid, ct = store.db.execute(
        f"SELECT rowid, ct FROM {table} WHERE namespace=? AND name_idx=? ORDER BY rowid DESC",
        (ns, store._idx(ns, name))).fetchone()
    bad = bytearray(ct)
    bad[len(bad) // 2] ^= 0xFF
    store.db.execute(f"UPDATE {table} SET ct=? WHERE rowid=?", (bytes(bad), rowid))
    store.db.commit()


def call(tool: str, **kw):
    """What a client gets: (answer, "") or (None, the error it can read)."""
    try:
        return asyncio.run(server.mcp._tool_manager.call_tool(tool, kw, None)), ""
    except Exception as e:
        return None, str(e).removeprefix(f"Error executing tool {tool}: ")


def text_of(answer) -> str:
    return json.dumps(answer, ensure_ascii=False, default=str)


@contextlib.contextmanager
def as_agent(name: str):
    server.MODE_HTTP = True
    token = server.current_agent.set(name)
    try:
        yield
    finally:
        server.current_agent.reset(token)
        server.MODE_HTTP = False


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    path = os.path.join(tmp, "memory.db")
    s = SecureStore(path, PW)

    def put(name, content, **kw):
        s.write(content=content, description=f"about {name}", agent="claude", namespace="shared",
                name=name, tags=["network"], _trusted=True, **kw)

    put("router", "The router is in the hall, next to the kettle.")
    put("switch", "See [[printer]] for the kettle.")
    put("printer", "first text, kettle")
    s.attach("shared", "printer", data=b"x", filename="a.txt", agent="claude")
    s.update(namespace="shared", name="printer", agent="claude", content="second text, kettle",
             _trusted=True)
    created = s.read("shared", "printer")["created"]
    put("payroll", "kettle budget")
    s.update(namespace="shared", name="payroll", agent="user", share=["boss"], _set_share=True,
             _trusted=True)
    for who in ("boss", "guest"):
        s.add_agent(who, {"shared": "rw", "*": "none"})
    s.close()

    # a new process: nothing is in RAM from before the damage
    s = server.STORE = webapp.STORE = SecureStore(path, PW)
    damage(s, "printer")
    damage(s, "payroll")
    log, out = io.StringIO(), io.StringIO()
    with contextlib.redirect_stderr(log), contextlib.redirect_stdout(out):
        for _ in range(2):
            listed, e1 = call("memory_list")
            found, e2 = call("memory_search", query="kettle")
            lint, e3 = call("memory_lint")
            tags, e4 = call("memory_tags")
    names = lambda rows: sorted(r["name"] for r in rows or [])  # noqa: E731
    print("the rest of the memory")
    check("memory_list has the other records", names(listed) == ["router", "switch"])
    check("memory_search finds in the other records", names(found) == ["router", "switch"])
    check("memory_lint and memory_tags answer", lint and tags and not (e1 or e2 or e3 or e4))
    made, err = call("memory_write", content="x", description="a new one", namespace="shared",
                     name="new", tags=["network"])
    check("a record with a tag can be written", made and not err)
    check("the graph and the sizes leave it out",
          "shared/printer" not in {n["id"] for n in s.graph()["nodes"]}
          and ("shared", "printer") not in s.sizes())

    print("the record is reported")
    lines = log.getvalue().splitlines()
    check("the log has one line for each, on stderr", len(lines) == 2 and not out.getvalue())
    check("...which says which row", s._idx("shared", "printer") in log.getvalue())
    check("...and not the name, which the file does not show either",
          "printer" not in log.getvalue() and "payroll" not in log.getvalue())
    hits = {f["name"]: f for f in lint["findings"] if f["check"] == "damaged"}
    check("memory_lint names both", set(hits) == {"printer", "payroll"})
    check("...as broken, with the way back", hits["printer"]["severity"] == "broken"
          and "memory_revert" in hits["printer"]["detail"])
    check("a link to it is not called broken",
          not [f for f in lint["findings"] if f["check"] == "link"])
    check("upkeep has it too, for the user to decide",
          [f["fix"] for f in upkeep.all_findings(s) if f["name"] == "printer"] == ["ask_user"])
    _, err = call("memory_read", namespace="shared", name="printer")
    check("memory_read says what is wrong", "cannot be decrypted" in err and "memory_revert" in err)

    print("nothing replaces it by mistake")
    for tool, more in (("memory_write", {"content": "y", "description": "about printer"}),
                       ("memory_update", {"content": "y"}),
                       ("memory_edit", {"find": "second", "replace": "third"})):
        _, err = call(tool, namespace="shared", name="printer", **more)
        check(f"{tool} refuses and says why", "cannot be decrypted" in err)
    _, err = call("memory_move", namespace="shared", name="router", to_namespace="shared",
                  to_name="printer")
    check("memory_move onto it refuses", "cannot be decrypted" in err)

    print("who may not see it")
    with as_agent("guest"):
        answers = [call("memory_list"), call("memory_search", query="kettle"), call("memory_lint"),
                   call("memory_audit")]
        check("lists, searches and findings do not name it", "payroll" not in text_of(answers)
              and "printer" in text_of(answers[2]))
        missing = call("memory_read", namespace="shared", name="no-such")[1]
        for tool, more in (("memory_read", {}), ("memory_history", {}), ("memory_delete", {}),
                           ("memory_revert", {"version": -1}), ("memory_update", {"content": "y"}),
                           ("memory_write", {"content": "y", "description": "z"})):
            _, err = call(tool, namespace="shared", name="payroll", **more)
            check(f"{tool} answers as if there were none", err
                  and err == missing.replace("no-such", "payroll"))
        _, err = call("memory_move", namespace="shared", name="router", to_namespace="shared",
                      to_name="payroll")
        check("memory_move does too", err == missing.replace("no-such", "payroll"))
    with as_agent("boss"):
        check("who may see it is told",
              "cannot be decrypted" in call("memory_read", namespace="shared", name="payroll")[1])

    print("the admin web")
    c = TestClient(webapp.app)
    token = re.search(r'name=csrf value="([0-9a-f]+)"', c.get("/login").text).group(1)
    c.post("/login", data={"password": PW, "csrf": token})
    for url in ("/", "/memories", "/memory?ns=shared&name=router", "/search?q=kettle", "/upkeep",
                "/tags", "/reminders", "/usage", "/memories?ns=shared", "/namespace?ns=shared",
                "/deleted", "/namespaces", "/graph"):
        check(f"{url} works", c.get(url).status_code == 200)
    check("/upkeep shows it", "shared/printer" in c.get("/upkeep").text)
    check("its own page says what is wrong",
          "cannot be decrypted" in c.get("/memory?ns=shared&name=printer").text)

    print("the way back")
    back, err = call("memory_revert", namespace="shared", name="printer", version=-1)
    now = s.read("shared", "printer")
    check("memory_revert brings the last version back",
          not err and now["content"] == "second text, kettle" and now["created"] == created)
    check("...with its attachment", len(s.attachments("shared", "printer")) == 1)
    with as_agent("boss"):
        call("memory_revert", namespace="shared", name="payroll", version=-1)
    check("a restricted record stays restricted", s.read("shared", "payroll")["share"] == ["boss"])
    check("nothing is reported any more", s.damaged() == [])
    damage(s, "printer")
    check("it can be deleted", call("memory_delete", namespace="shared", name="printer")[0])
    check("...and brought back from the deleted ones",
          "printer" in [d["name"] for d in s.deleted()])

    print("damaged while the server runs")
    check("found before", "router" in names(call("memory_search", query="hall")[0]))
    damage(s, "router")
    with contextlib.redirect_stderr(io.StringIO()):
        check("the search does not fail", call("memory_search", query="hall")[1] == "")
        check("memory_lint has it", "router" in [d["name"] for d in s.damaged()])

    print("the newest version in the history is damaged as well")
    s.update(namespace="shared", name="payroll", agent="user", share=None, _set_share=True,
             _trusted=True)
    s.update(namespace="shared", name="payroll", agent="user", share=["boss"], _set_share=True,
             _trusted=True)
    damage(s, "payroll")
    damage(s, "payroll", "history")
    with contextlib.redirect_stderr(io.StringIO()):
        with as_agent("guest"):  # the version that can be read was open to everybody
            check("an older, open version does not open it",
                  call("memory_history", namespace="shared", name="payroll")[1]
                  and "payroll" not in text_of(call("memory_lint")))
        check("the user still sees it", "payroll" in [d["name"] for d in s.damaged()])
        s.revert("shared", "payroll", -1, agent="user", _trusted=True)
    check("the user can bring back an older one, seen by nobody else until he says so",
          s.read("shared", "payroll")["share"] == [])

    print("whole namespaces")
    s.write(content="a", description="a", agent="claude", namespace="work", name="a")
    s.write(content="b", description="b", agent="claude", namespace="work", name="b")
    damage(s, "a", ns="work")
    for label, act in (("renaming", lambda: s.rename_namespace("work", "job")),
                       ("deleting", lambda: s.delete_namespace("work"))):
        try:
            act()
            err = ""
        except ValueError as e:
            err = str(e)
        check(f"{label} one stops and says why", "nothing was changed" in err
              and s.namespaces()["work"]["records"] == 2)

    print("no version is left")
    s.db.execute("DELETE FROM history WHERE name_idx=?", (s._idx("work", "a"),))
    s.db.commit()
    with contextlib.redirect_stderr(io.StringIO()):
        lost = [f for f in call("memory_lint")[0]["findings"]
                if f["check"] == "damaged" and f["namespace"] == "work"]
        check("memory_lint says that only a backup has it", len(lost) == 1
              and "only a backup" in lost[0]["detail"])
        check("/upkeep works", c.get("/upkeep").status_code == 200)
    s.close()

print("\n" + ("DAMAGED RECORD OK" if ok else "DAMAGED RECORD FAILED"))
sys.exit(0 if ok else 1)
