"""Test of PR 2 REST endpoints (/api/graph, /api/memory/versions, /api/memory/version,
/api/memory/restore) and MCP tools (get_backlinks, get_graph_neighborhood).
"""

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import os
import re
import sys
import tempfile

os.environ["AI_MEMORY_DATA_DIR"] = tempfile.mkdtemp()

from starlette.testclient import TestClient

from ai_memory.core.store import SecureStore
from ai_memory.server import server
from ai_memory.web import webapp

PW = "api-mcp-test-passphrase"
ok = True


def check(label: str, cond: bool) -> None:
    global ok
    ok = ok and bool(cond)
    print(f"  {'OK  ' if cond else 'FAIL'} {label}")


def csrf_of(html_text: str) -> str:
    m = re.search(r'name=csrf value="([0-9a-f]+)"', html_text)
    assert m, "CSRF token not found"
    return m.group(1)


def raises(exc, fn, *args, **kwargs) -> bool:
    try:
        fn(*args, **kwargs)
    except exc:
        return True
    return False


def node_ids(graph_data: dict) -> set[str]:
    return {n["id"] for n in graph_data["nodes"]}


def edge_pairs(graph_data: dict) -> set[tuple[str, str]]:
    return {(e["source"], e["target"]) for e in graph_data["links"]}


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    db = os.path.join(tmp, "memory.db")
    s = SecureStore(db, PW)
    webapp.STORE = s

    # Seed graph:
    #   shared/hub --links--> shared/docker, shared/net, secretns/hidden-ns, shared/hidden-share
    #   shared/docker --links--> shared/compose
    #   shared/hidden-share --links--> shared/behind-hidden (2-hop path through share-restricted node)
    #   secretns/hidden-ns --links--> shared/behind-ns (2-hop path through ns-restricted node)
    s.write(content="v0 hub [[docker]] [[net]] [[secretns/hidden-ns]] [[hidden-share]].",
            description="hub record", agent="user", namespace="shared", name="hub",
            tags=["homelab"], new_tags=["homelab"], note="initial hub", _trusted=True)
    # Non-content history event between v0 and v1 to verify version index alignment
    s.attach("shared", "hub", data=b"diag", filename="diag.txt", agent="user", _trusted=True)
    s.update(namespace="shared", name="hub", agent="user",
             content="v1 hub [[docker]] [[net]] [[secretns/hidden-ns]] [[hidden-share]] updated.",
             note="updated hub", _trusted=True)

    s.write(content="Docker host linking [[compose]].", description="docker",
            agent="user", namespace="shared", name="docker",
            tags=["homelab/docker"], new_tags=["homelab/docker"], _trusted=True)
    s.write(content="Compose stack.", description="compose",
            agent="user", namespace="shared", name="compose",
            tags=["homelab/docker"], _trusted=True)
    s.write(content="Network setup.", description="net",
            agent="user", namespace="shared", name="net",
            tags=["homelab/net"], new_tags=["homelab/net"], _trusted=True)
    s.write(content="Hidden share links [[behind-hidden]] and [[hub]].",
            description="hidden share", agent="user", namespace="shared",
            name="hidden-share", tags=["secret"], new_tags=["secret"], _trusted=True)
    s.update(namespace="shared", name="hidden-share", agent="user",
             share=["full"], _set_share=True, _trusted=True)
    s.write(content="Behind share node.", description="behind hidden",
            agent="user", namespace="shared", name="behind-hidden",
            tags=["homelab/other"], new_tags=["homelab/other"], _trusted=True)
    s.write(content="Hidden ns links [[behind-ns]] and [[shared/hub]].",
            description="hidden ns", agent="user", namespace="secretns",
            name="hidden-ns", tags=["secret"], _trusted=True)
    s.write(content="Behind ns node.", description="behind ns",
            agent="user", namespace="shared", name="behind-ns",
            tags=["homelab/other"], _trusted=True)

    k_reader = s.add_agent("reader", {"shared": "r", "secretns": "none", "*": "none"})
    k_writer = s.add_agent("writer", {"shared": "rw", "secretns": "none", "*": "none"})
    k_full = s.add_agent("full", {"shared": "rw", "secretns": "r", "*": "none"})

    c = TestClient(webapp.app)

    # ---------- 1. Unauthenticated / invalid bearer ----------
    print("Auth & HTTP codes:")
    for method, url in (
        ("GET", "/api/graph"),
        ("GET", "/api/memory/versions?ns=shared&name=hub"),
        ("GET", "/api/memory/version?ns=shared&name=hub&version=0"),
        ("POST", "/api/memory/restore"),
    ):
        r = c.request(method, url)
        check(f"unauthenticated {method} {url} -> 401", r.status_code == 401)
    r = c.get("/api/graph", headers={"Authorization": "Bearer aim_invalid"})
    check("invalid bearer token -> 401", r.status_code == 401)
    r = c.get("/api/graph", headers={"Authorization": "Bearer   "})
    check("empty bearer token -> 401", r.status_code == 401)

    # ---------- 2. Admin session login, graph, versions, restore + CSRF ----------
    print("Admin session API:")
    tok = csrf_of(c.get("/login").text)
    r = c.post("/login", data={"password": PW, "csrf": tok}, follow_redirects=False)
    check("admin login succeeds", r.status_code == 303)
    api_csrf = csrf_of(c.get("/agents").text)

    r = c.get("/api/graph")
    check("admin GET /api/graph -> 200", r.status_code == 200)
    g_all = r.json()
    check("admin sees all 8 nodes", len(node_ids(g_all)) == 8)
    check("graph includes cross-namespace and share-restricted edges for admin",
          ("shared/hub", "secretns/hidden-ns") in edge_pairs(g_all)
          and ("shared/hub", "shared/hidden-share") in edge_pairs(g_all))

    # Tag prefix filter
    r = c.get("/api/graph?tag=homelab")
    check("tag=homelab matches prefix homelab/*",
          node_ids(r.json()) == {
              "shared/hub", "shared/docker", "shared/compose",
              "shared/net", "shared/behind-hidden", "shared/behind-ns",
          })
    r = c.get("/api/graph?tag=homelab/docker")
    check("tag=homelab/docker matches only docker subtree",
          node_ids(r.json()) == {"shared/docker", "shared/compose"})
    check("filtered edges stay inside filtered nodes",
          edge_pairs(r.json()) == {("shared/docker", "shared/compose")})

    # Local focus BFS depth 0, 1, 2
    r0 = c.get("/api/graph?focus_ns=shared&focus_name=hub&depth=0").json()
    check("focus depth=0 returns only start node", node_ids(r0) == {"shared/hub"} and r0["links"] == [])
    r1 = c.get("/api/graph?focus_ns=shared&focus_name=hub&depth=1").json()
    check("focus depth=1 returns direct neighbors (both directions)",
          node_ids(r1) == {"shared/hub", "shared/docker", "shared/net",
                           "secretns/hidden-ns", "shared/hidden-share"})
    r2 = c.get("/api/graph?focus_ns=shared&focus_name=hub&depth=2").json()
    check("admin focus depth=2 reaches 2-hop nodes including behind hidden nodes",
          {"shared/compose", "shared/behind-hidden", "shared/behind-ns"} <= node_ids(r2))

    # Bad parameters & 404
    check("focus_ns without focus_name -> 400",
          c.get("/api/graph?focus_ns=shared").status_code == 400)
    check("negative depth -> 400",
          c.get("/api/graph?focus_ns=shared&focus_name=hub&depth=-1").status_code == 400)
    check("non-integer depth -> 400",
          c.get("/api/graph?focus_ns=shared&focus_name=hub&depth=abc").status_code == 400)
    check("focus on missing record -> 404",
          c.get("/api/graph?focus_ns=shared&focus_name=missing").status_code == 404)
    check("versions missing params -> 400",
          c.get("/api/memory/versions?ns=shared").status_code == 400)
    check("versions missing record -> 404",
          c.get("/api/memory/versions?ns=shared&name=missing").status_code == 404)
    check("version non-integer -> 400",
          c.get("/api/memory/version?ns=shared&name=hub&version=x").status_code == 400)
    check("version out of range -> 404",
          c.get("/api/memory/version?ns=shared&name=hub&version=99").status_code == 404)
    check("version negative -> 404",
          c.get("/api/memory/version?ns=shared&name=hub&version=-1").status_code == 404)

    # Version listing aligned despite attach event between v0 and v1
    rv = c.get("/api/memory/versions?ns=shared&name=hub")
    check("GET /api/memory/versions -> 200", rv.status_code == 200)
    vers = rv.json()["versions"]
    check("only content-bearing versions listed as [0, 1]",
          [v["version"] for v in vers] == [0, 1])
    check("version metadata includes diff summary (changed, chars, note)",
          vers[0]["changed"] == ["new"] and vers[0]["note"] == "initial hub"
          and isinstance(vers[1]["chars"], int) and vers[1]["chars"] > 0)

    r_v0 = c.get("/api/memory/version?ns=shared&name=hub&version=0")
    check("GET /api/memory/version?version=0 returns v0 content",
          r_v0.status_code == 200 and r_v0.json()["content"].startswith("v0 hub"))
    r_v1 = c.get("/api/memory/version?ns=shared&name=hub&version=1")
    check("GET /api/memory/version?version=1 returns v1 content",
          r_v1.status_code == 200 and r_v1.json()["content"].startswith("v1 hub"))

    # Restore CSRF checks + form & JSON restore
    check("POST /api/memory/restore without CSRF -> 403",
          c.post("/api/memory/restore",
                 data={"ns": "shared", "name": "hub", "version": "0"}).status_code == 403)
    check("POST /api/memory/restore with bad CSRF -> 403",
          c.post("/api/memory/restore",
                 data={"ns": "shared", "name": "hub", "version": "0", "csrf": "wrong"}
                 ).status_code == 403)
    check("POST /api/memory/restore with negative version -> 404",
          c.post("/api/memory/restore",
                 data={"ns": "shared", "name": "hub", "version": "-1", "csrf": api_csrf}
                 ).status_code == 404)
    check("POST /api/memory/restore with bool version -> 400",
          c.post("/api/memory/restore",
                 json={"ns": "shared", "name": "hub", "version": True},
                 headers={"X-CSRF-Token": api_csrf}).status_code == 400)
    r_res = c.post("/api/memory/restore",
                   data={"ns": "shared", "name": "hub", "version": "0", "csrf": api_csrf})
    check("POST /api/memory/restore form -> 200 and restores v0",
          r_res.status_code == 200 and r_res.json()["restored"] is True
          and s.read("shared", "hub")["content"].startswith("v0 hub"))
    # Verify restore appended a revert row to history and kept links synced
    rv2 = c.get("/api/memory/versions?ns=shared&name=hub").json()["versions"]
    check("restore appended revert version (index 2)",
          [v["version"] for v in rv2] == [0, 1, 2] and rv2[2]["action"] == "revert")
    check("links remain intact after restore",
          ("shared", "docker") in {(x["namespace"], x["name"]) for x in s.outgoing_links("shared", "hub")})

    # Admin JSON restore via X-CSRF-Token header on a share-restricted record
    s.update(namespace="shared", name="hidden-share", agent="user",
             content="Modified hidden share [[behind-hidden]].", _trusted=True)
    r_hs = c.post("/api/memory/restore",
                  json={"ns": "shared", "name": "hidden-share", "version": 0},
                  headers={"X-CSRF-Token": api_csrf})
    check("admin JSON restore on share-restricted record -> 200",
          r_hs.status_code == 200
          and s.read("shared", "hidden-share")["content"].startswith("Hidden share links"))

    # ---------- 3. Bearer token ACL ----------
    print("Bearer API ACL:")
    hr = {"Authorization": f"Bearer {k_reader}"}
    hw = {"Authorization": f"Bearer {k_writer}"}
    hf = {"Authorization": f"Bearer {k_full}"}

    g_reader = c.get("/api/graph", headers=hr).json()
    check("reader global graph hides secretns and share-restricted nodes",
          "secretns/hidden-ns" not in node_ids(g_reader)
          and "shared/hidden-share" not in node_ids(g_reader)
          and "shared/hub" in node_ids(g_reader))
    check("reader global graph hides edges to restricted nodes",
          not any(e["source"] in ("secretns/hidden-ns", "shared/hidden-share")
                  or e["target"] in ("secretns/hidden-ns", "shared/hidden-share")
                  for e in g_reader["links"]))

    g_r2 = c.get("/api/graph?focus_ns=shared&focus_name=hub&depth=2", headers=hr).json()
    check("reader BFS depth=2 reaches visible 2-hop node shared/compose",
          "shared/compose" in node_ids(g_r2))
    check("reader BFS depth=2 does NOT traverse through hidden-share or hidden-ns",
          "shared/behind-hidden" not in node_ids(g_r2)
          and "shared/behind-ns" not in node_ids(g_r2)
          and "shared/hidden-share" not in node_ids(g_r2)
          and "secretns/hidden-ns" not in node_ids(g_r2))

    check("reader focus on denied namespace -> 403",
          c.get("/api/graph?focus_ns=secretns&focus_name=hidden-ns", headers=hr).status_code == 403)
    check("reader focus on share-restricted record -> 404",
          c.get("/api/graph?focus_ns=shared&focus_name=hidden-share", headers=hr).status_code == 404)
    check("reader versions on denied namespace -> 403",
          c.get("/api/memory/versions?ns=secretns&name=hidden-ns", headers=hr).status_code == 403)
    check("reader versions on share-restricted record -> 404",
          c.get("/api/memory/versions?ns=shared&name=hidden-share", headers=hr).status_code == 404)
    check("reader version on denied namespace -> 403",
          c.get("/api/memory/version?ns=secretns&name=hidden-ns&version=0", headers=hr).status_code == 403)
    check("reader version on share-restricted record -> 404",
          c.get("/api/memory/version?ns=shared&name=hidden-share&version=0", headers=hr).status_code == 404)

    check("read-only bearer restore -> 403",
          c.post("/api/memory/restore",
                 json={"ns": "shared", "name": "hub", "version": 1}, headers=hr).status_code == 403)
    check("rw bearer restore on allowed record -> 200",
          c.post("/api/memory/restore",
                 json={"ns": "shared", "name": "hub", "version": 1}, headers=hw).status_code == 200
          and s.read("shared", "hub")["content"].startswith("v1 hub"))
    check("rw bearer restore on share-restricted record -> 404",
          c.post("/api/memory/restore",
                 json={"ns": "shared", "name": "hidden-share", "version": 0}, headers=hw).status_code == 404)
    check("full bearer sees hidden-share and secretns/hidden-ns in graph",
          {"secretns/hidden-ns", "shared/hidden-share", "shared/behind-hidden", "shared/behind-ns"}
          <= node_ids(c.get("/api/graph?focus_ns=shared&focus_name=hub&depth=2", headers=hf).json()))

    # ---------- 4. MCP tools ----------
    print("MCP tools:")
    old_store, old_mode = server.STORE, server.MODE_HTTP
    server.STORE = s
    try:
        # HTTP mode as reader
        server.MODE_HTTP = True
        tok_agent = server.current_agent.set("reader")
        try:
            bl = server.get_backlinks("shared", "hub")
            check("MCP get_backlinks hides denied namespace and share-restricted sources",
                  {(b["namespace"], b["name"]) for b in bl} == set())
            bl_docker = server.get_backlinks("shared", "docker")
            check("MCP get_backlinks returns allowed backlink",
                  {(b["namespace"], b["name"]) for b in bl_docker} == {("shared", "hub")})
            check("MCP get_backlinks on denied namespace raises ValueError",
                  raises(ValueError, server.get_backlinks, "secretns", "hidden-ns"))
            check("MCP get_backlinks on share-restricted record raises FileNotFoundError",
                  raises(FileNotFoundError, server.get_backlinks, "shared", "hidden-share"))

            nb = server.get_graph_neighborhood("shared", "hub", depth=2)
            check("MCP get_graph_neighborhood filters hidden nodes and blocks traversal",
                  node_ids(nb) == {"shared/hub", "shared/docker", "shared/compose", "shared/net"})
            check("MCP get_graph_neighborhood on denied namespace raises ValueError",
                  raises(ValueError, server.get_graph_neighborhood, "secretns", "hidden-ns"))
            check("MCP get_graph_neighborhood on share-restricted record raises FileNotFoundError",
                  raises(FileNotFoundError, server.get_graph_neighborhood, "shared", "hidden-share"))
        finally:
            server.current_agent.reset(tok_agent)

        # HTTP mode as full
        tok_agent = server.current_agent.set("full")
        try:
            bl_full = server.get_backlinks("shared", "hub")
            check("MCP get_backlinks as full sees allowed restricted backlinks",
                  {(b["namespace"], b["name"]) for b in bl_full}
                  == {("secretns", "hidden-ns"), ("shared", "hidden-share")})
        finally:
            server.current_agent.reset(tok_agent)

        # stdio mode sees everything
        server.MODE_HTTP = False
        nb_stdio = server.get_graph_neighborhood("shared", "hub", depth=2)
        check("MCP stdio mode returns full neighborhood", len(node_ids(nb_stdio)) == 8)
    finally:
        server.STORE, server.MODE_HTTP = old_store, old_mode
    s.close()

print("\n" + ("API/MCP OK" if ok else "API/MCP FAILED"))
sys.exit(0 if ok else 1)
