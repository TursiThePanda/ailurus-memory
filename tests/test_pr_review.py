"""Regression checks for the review of PRs 8 to 11. Exits non-zero on failure."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from starlette.testclient import TestClient

from ai_memory.core.store import SecureStore
from ai_memory.server import app, netconf, server
from ai_memory.web import webapp

failed = []
stores = []


def check(label, ok):
    print("  ok  " if ok else "  FAIL", label)
    if not ok:
        failed.append(label)


def new_store():
    st = SecureStore(str(Path(tempfile.mkdtemp()) / "m.db"), "test-pass")
    stores.append(st)
    return st


def put(s, ns, name, content, description="d", tags=()):
    s.write(content=content, description=description, agent="user", namespace=ns,
            name=name, tags=list(tags), new_tags=list(tags), _trusted=True)


def edges(s):
    return {(e["source"], e["target"]) for e in s.graph()["links"]}


try:
    # 1: the MCP IP allow-list also holds for agent keys on /api
    s = new_store()
    put(s, "shared", "r", "text")
    key = s.add_agent("bot", {"shared": "rw"})
    netconf.config(s)["mcp_allow"] = netconf.parse_networks("10.9.9.9")

    gate = TestClient(app.build(s), base_url="http://127.0.0.1", client=("192.168.1.50", 5))
    status = gate.get("/api/memory/version?ns=shared&name=r&version=0",
                      headers={"Authorization": "Bearer " + key}).status_code
    check("1 agent key is refused on /api", status in (401, 403))

    # 2: links always match the current text and records
    s = new_store()
    put(s, "shared", "foo", "x"); put(s, "a", "src", "[[foo]]"); put(s, "a", "foo", "y")
    check("2 a closer target replaces the old one", edges(s) == {("a/src", "a/foo")})
    s.delete("a", "foo", agent="user")
    check("2 a deleted target falls back to shared", edges(s) == {("a/src", "shared/foo")})
    s = new_store()
    put(s, "b", "foo", "x"); put(s, "a", "src", "[[foo]]"); put(s, "c", "foo", "y")
    check("2 an ambiguous link has no edge", edges(s) == set())
    s = new_store()
    put(s, "secret", "t", "x"); put(s, "shared", "src", "[[secret/t]]")
    s.add_agent("bot", {"shared": "rw"})
    s.update(namespace="shared", name="src", agent="bot", content="[[secret/t]] edited",
             _viewer="bot")
    check("2 an agent's edit keeps the owner's link", edges(s) == {("shared/src", "secret/t")})

    # 3: a hidden record does not change what an agent sees
    def backlinks_seen(hidden):
        st = new_store()
        server.STORE, server.MODE_HTTP = st, True
        st.add_agent("bot", {"a": "rw", "b": "rw"})
        put(st, "b", "foo", "x"); put(st, "a", "src", "old")
        if hidden:
            put(st, "secret", "foo", "x")
        token = server.current_agent.set("bot")
        try:
            server.memory_edit("a", "src", "old", "[[foo]]")
            return [b["name"] for b in st.backlinks("b", "foo", agent="bot")]
        finally:
            server.current_agent.reset(token)

    check("3 a hidden record is not revealed", backlinks_seen(False) == backlinks_seen(True))

    # 5: a damaged record does not stop the database from opening
    s = new_store()
    put(s, "shared", "a", "x")
    s.db.execute("UPDATE memories SET ct=x'00'")
    s.db.execute("DELETE FROM meta WHERE k='links_backfilled'")
    s.db.commit(); s.close()
    try:
        SecureStore(s.path, "test-pass").close()
        opened = True
    except Exception:
        opened = False
    check("5 opens with a damaged record", opened)

    # 6: no link table in clear text
    s = new_store()
    check("6 no memory_links table", not s.db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='memory_links'").fetchone())

    # 7, 8, 9: the web pages
    webapp.STORE = s
    orig_authed = webapp.authed
    webapp.authed = lambda request: True
    try:
        for i in range(520):
            put(s, "shared", f"r{i}", "needle needle needle")
        for i in range(15):
            put(s, "shared", f"z{i}", "needle", tags=["rare"])
        put(s, "shared", "x", "x", description="<!--<script>")
        web = TestClient(webapp.make_app(s))
        page = web.get("/memory?ns=shared&name=r1").text
        meta = page.split('id="mem-meta">', 1)[1].split("</script>", 1)[0]
        check("7 no raw < in the embedded JSON", "<" not in meta)
        check("8 lookups have no prototype", "var byName = Object.create(null)" in page)
        check("9 tag and search together find all 15",
              "15 of 536" in web.get("/memories?q=needle&tag=rare").text)
    finally:
        webapp.authed = orig_authed

    # 10: graph.js is packaged for macOS
    spec = Path(__file__).resolve().parents[1] / "packaging" / "ailurus-memory-mac.spec"
    check("10 graph.js is in the macOS build", "graph.js" in spec.read_text(encoding="utf-8"))
finally:
    for st in stores:
        st.close()

print("FAILED" if failed else "ALL OK")
sys.exit(bool(failed))
