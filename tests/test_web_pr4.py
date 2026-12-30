"""Test of PR 4 knowledge graph UI: /graph, /assets/graph.js auth & CSP compliance,
tag prefix dropdown, XSS escaping in #graph-cfg, local graph card in /memory, and i18n.
"""

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import json
import os
import re
import sys
import tempfile

os.environ["AI_MEMORY_DATA_DIR"] = tempfile.mkdtemp()

from starlette.testclient import TestClient

from ai_memory.core.store import SecureStore
from ai_memory.web import webapp

PW = "web-pr4-test-passphrase"
ok = True


def check(label: str, cond: bool) -> None:
    global ok
    ok = ok and bool(cond)
    print(f"  {'OK  ' if cond else 'FAIL'} {label}")


def csrf_of(html_text: str) -> str:
    m = re.search(r'name=csrf value="([0-9a-f]+)"', html_text)
    assert m, "CSRF token not found"
    return m.group(1)


def extract_json(html_text: str, script_id: str) -> dict:
    m = re.search(
        rf'<script type="application/json" id="{re.escape(script_id)}">(.*?)</script>',
        html_text,
        re.DOTALL,
    )
    assert m, f"script #{script_id} not found"
    return json.loads(m.group(1))


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    db = os.path.join(tmp, "memory.db")
    s = SecureStore(db, PW)
    webapp.STORE = s

    s.write(content="Docker host linking [[compose]] and [[router]].",
            description="docker host", agent="user", namespace="shared", name="docker",
            tags=["homelab/docker", "homelab/net"], _trusted=True)
    s.write(content="Compose stack referencing [[docker]].",
            description="compose stack", agent="user", namespace="shared", name="compose",
            tags=["homelab/docker"], _trusted=True)
    s.write(content="Router config.",
            description="router config", agent="user", namespace="shared", name="router",
            tags=["homelab/net"], _trusted=True)
    s.write(content="Project roadmap.",
            description="work proj", agent="user", namespace="work", name="proj",
            tags=["work/proj"], _trusted=True)

    c = TestClient(webapp.app)

    # ---------- 1. Unauthenticated guards ----------
    print("Auth guards:")
    r = c.get("/graph", follow_redirects=False)
    check("unauthenticated GET /graph -> 303 /login",
          r.status_code == 303 and r.headers["location"] == "/login")
    r_js = c.get("/assets/graph.js")
    check("unauthenticated GET /assets/graph.js -> 401", r_js.status_code == 401)

    tok = csrf_of(c.get("/login").text)
    r = c.post("/login", data={"password": PW, "csrf": tok}, follow_redirects=False)
    check("admin login succeeds", r.status_code == 303)

    # ---------- 2. Local graph.js asset ----------
    print("Static asset:")
    r_js = c.get("/assets/graph.js")
    check("authenticated GET /assets/graph.js -> 200 JS",
          r_js.status_code == 200
          and "javascript" in r_js.headers.get("content-type", "")
          and "AilurusGraph" in r_js.text)

    # ---------- Try a search ----------
    print("Search page:")
    check("the search page needs a login",
          TestClient(webapp.app).get("/search?q=router", follow_redirects=False).status_code == 303)
    s.write(content="## Cable\nThe <b>router</b> hangs by the door.", description="x <i>",
            agent="user", namespace="work", name="door", _trusted=True)
    sp = c.get("/search?q=router").text
    check("it shows the record, the section and why",
          "work/door" in sp and "<strong>Cable</strong>" in sp and "found by words" in sp)
    check("text of a record is escaped", "<b>router</b>" not in sp and "x <i>" not in sp)
    s.add_agent("narrow", {"shared": "r"})
    as_agent = c.get("/search?q=router&agent=narrow").text
    check("as an agent: only what that agent may read",
          "shared/router" in as_agent and "work/door" not in as_agent)
    check("the query is escaped", "<script>x" not in c.get("/search", params={"q": "<script>x"}).text)
    check("nothing found is said", "Nothing found." in c.get("/search?q=xylophone").text)
    s.delete("work", "door", agent="user", _trusted=True)

    # ---------- 3. Global /graph page ----------
    print("Global /graph page:")
    g_html = c.get("/graph").text
    check("GET /graph renders wide layout and global canvas",
          "<main class=wide>" in g_html and "id=global-graph" in g_html and "<canvas>" in g_html)
    marked = re.findall(r'<a href=["\'][^"\']+["\'] class=here>([^<]+)</a>', g_html)
    check("nav marks Memory and Graph as current", marked == ["Memory", "Graph"])
    check("tag filter includes virtual prefix homelab (3) and leaf homelab/docker (2)",
          "homelab (3)</option>" in g_html and "homelab/docker (2)</option>" in g_html)
    check("loads local /assets/graph.js with zero external CDN",
          '<script src="/assets/graph.js"></script>' in g_html
          and '<script src="http' not in g_html.lower()
          and '<link href="http' not in g_html.lower())

    # Query params & XSS escaping in #graph-cfg
    xss_tag = "</script><img src=x onerror=alert(1)>"
    gf_html = c.get("/graph", params={
        "tag": xss_tag, "focus_ns": "shared", "focus_name": "docker", "depth": "2",
    }).text
    cfg = extract_json(gf_html, "graph-cfg")
    check("focus params round-trip safely through #graph-cfg",
          cfg["focus_ns"] == "shared" and cfg["focus_name"] == "docker" and cfg["depth"] == 2)
    check("XSS payload in tag param is escaped in #graph-cfg and HTML",
          cfg["tag"] == xss_tag and "</script><img" not in gf_html)

    # ---------- 4. Local graph in /memory ----------
    print("Local graph in /memory:")
    m_html = c.get("/memory", params={"ns": "shared", "name": "docker"}).text
    check("detail page includes local graph card and depth buttons",
          "id=local-graph-card" in m_html
          and "id=local-graph" in m_html
          and "class='ghost lg-depth active' data-depth=1" in m_html
          and "class='ghost lg-depth' data-depth=2" in m_html)
    check("detail page links to full graph with focus",
          "/graph?focus_ns=shared&focus_name=docker&depth=2" in m_html.replace("&amp;", "&"))
    check("detail page loads local /assets/graph.js with zero external CDN",
          '<script src="/assets/graph.js"></script>' in m_html
          and '<script src="http' not in m_html.lower()
          and '<link href="http' not in m_html.lower())

    # ---------- 5. API data endpoints consumed by graph UI ----------
    print("Graph API integration:")
    g_all = c.get("/api/graph").json()
    check("global /api/graph returns all 4 nodes", len(g_all["nodes"]) == 4)
    check("a node says the type of its record", all(n["type"] for n in g_all["nodes"]))
    g_hl = c.get("/api/graph", params={"tag": "homelab"}).json()
    check("prefix /api/graph?tag=homelab returns 3 nodes", len(g_hl["nodes"]) == 3)
    g_f1 = c.get("/api/graph", params={"focus_ns": "shared", "focus_name": "docker", "depth": "1"}).json()
    check("local /api/graph depth=1 returns docker + compose + router",
          {n["id"] for n in g_f1["nodes"]} == {"shared/docker", "shared/compose", "shared/router"})
    g_f2 = c.get("/api/graph", params={"focus_ns": "shared", "focus_name": "docker", "depth": "2"}).json()
    check("local /api/graph depth=2 stays connected component",
          {n["id"] for n in g_f2["nodes"]} == {"shared/docker", "shared/compose", "shared/router"})

    # ---------- 6. Czech i18n ----------
    print("Czech i18n:")
    c.post("/lang/cs")
    cs_g = c.get("/graph").text
    cs_m = c.get("/memory", params={"ns": "shared", "name": "docker"}).text
    check("Czech translations appear on /graph and /memory",
          "Vědomostní graf" in cs_g and "Graf" in cs_g
          and "Lokální graf" in cs_m and "Otevřít celý graf" in cs_m)
    c.post("/lang/en")
    s.close()

print("\n" + ("WEB PR4 OK" if ok else "WEB PR4 FAILED"))
sys.exit(0 if ok else 1)
