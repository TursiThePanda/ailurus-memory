"""Test of PR 3 admin web UI: hierarchical tag tree & prefix filtering on /memories,
Markdown editor with live preview & [[autocomplete]], backlinks, extended history
preview/restore panel, XSS escaping in embedded JSON, zero external CDN, and i18n.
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

PW = "web-pr3-test-passphrase"
ok = True


def check(label: str, cond: bool) -> None:
    global ok
    ok = ok and bool(cond)
    print(f"  {'OK  ' if cond else 'FAIL'} {label}")


def csrf_of(html_text: str) -> str:
    m = re.search(r'name=csrf value="([0-9a-f]+)"', html_text)
    assert m, "CSRF token not found"
    return m.group(1)


def extract_mem_meta(html_text: str) -> dict:
    m = re.search(r'<script type="application/json" id="mem-meta">(.*?)</script>', html_text, re.DOTALL)
    assert m, "mem-meta script tag not found"
    return json.loads(m.group(1))


def row_names(html_text: str) -> set[str]:
    tbody = html_text.split("<tbody>", 1)[1].split("</tbody>", 1)[0]
    return set(re.findall(r"<tr class=rec>.*?<a href='/memory\?[^']+'>([^<]+)</a>", tbody, re.DOTALL))


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    db = os.path.join(tmp, "memory.db")
    s = SecureStore(db, PW)
    webapp.STORE = s

    # Seed hierarchical tags, including one record carrying TWO tags under homelab/*
    # to confirm deduplicated branch counts.
    s.write(content="v0 docker notes linking [[compose]].",
            description="docker host", agent="user", namespace="shared", name="docker",
            tags=["homelab/docker", "homelab/net"], note="initial docker", _trusted=True)
    s.attach("shared", "docker", data=b"cfg", filename="cfg.txt", agent="user", _trusted=True)
    s.update(namespace="shared", name="docker", agent="user",
             content="v1 docker notes linking [[compose]] updated.",
             note="updated docker", _trusted=True)

    s.write(content="Compose stack referencing [[docker]].",
            description="compose stack", agent="user", namespace="shared", name="compose",
            tags=["homelab/docker/compose"], _trusted=True)
    s.write(content="Router and DNS config.",
            description="router config", agent="user", namespace="shared", name="router",
            tags=["homelab/net"], _trusted=True)
    s.write(content="Project roadmap.",
            description="work proj", agent="user", namespace="work", name="proj",
            tags=["work/proj"], _trusted=True)
    s.write(content="Flat network tag record.",
            description="flat net", agent="user", namespace="shared", name="flat-net",
            tags=["network"], _trusted=True)
    # XSS probe inside description embedded in #mem-meta
    XSS_DESC = "evil </script><img src=x onerror=alert(1)>"
    s.write(content="Standalone record without backlinks.",
            description=XSS_DESC, agent="user", namespace="shared", name="isolated",
            tags=[], _trusted=True)

    c = TestClient(webapp.app)
    tok = csrf_of(c.get("/login").text)
    r = c.post("/login", data={"password": PW, "csrf": tok}, follow_redirects=False)
    check("admin login succeeds", r.status_code == 303)

    # ---------- 1. Virtual folders (tag tree) & prefix filtering ----------
    print("Tag tree & prefix filtering:")
    html_all = c.get("/memories").text
    check("tag tree sidebar is rendered", "<aside class=tagtree" in html_all)
    check("tree shows top-level branches homelab, work, network",
          "<span>homelab</span>" in html_all
          and "<span>work</span>" in html_all
          and "<span>network</span>" in html_all)
    check("tree shows nested segments docker, compose, net, proj",
          all(f"<span>{seg}</span>" in html_all for seg in ("docker", "compose", "net", "proj")))
    # Deduplicated count on homelab: docker (has 2 homelab tags), compose, router => 3 (NOT 4)
    m_hl = re.search(r"tag=homelab'><span>homelab</span><span class=treecnt>(\d+)</span>", html_all)
    check("homelab branch deduplicates record count (3, not 4)",
          bool(m_hl) and m_hl.group(1) == "3")
    check("no external CDN on /memories",
          '<script src="http' not in html_all.lower() and '<link href="http' not in html_all.lower())

    html_hl = c.get("/memories", params={"tag": "homelab"}).text
    check("?tag=homelab matches full homelab/* subtree",
          row_names(html_hl) == {"docker", "compose", "router"})
    check("virtual parent tag homelab stays selected in filter dropdown",
          "<option value='homelab' selected>homelab (3)</option>" in html_hl)
    check("active homelab branch is marked open and here",
          "class=treebranch open" in html_hl and "class='treeitem here' href='/memories?tag=homelab'" in html_hl)

    html_dk = c.get("/memories", params={"tag": "homelab/docker"}).text
    check("?tag=homelab/docker narrows to docker and compose only",
          row_names(html_dk) == {"docker", "compose"})

    html_net = c.get("/memories", params={"tag": "net"}).text
    check("?tag=net does NOT match flat tag 'network'",
          row_names(html_net) == set())

    html_q = c.get("/memories", params={"tag": "homelab", "q": "router"}).text
    check("?tag=homelab combined with q=router intersects",
          row_names(html_q) == {"router"})

    # Tag tree counts respect active namespace/query filters and double slashes
    html_work = c.get("/memories", params={"ns": "work"}).text
    check("tag tree filters counts by active namespace (work -> no homelab branch)",
          "<span>work</span>" in html_work and "<span>homelab</span>" not in html_work)
    s.write(content="Double slash tag.", description="ds", agent="user",
            namespace="shared", name="dslash", tags=["a//b"], _trusted=True)
    html_ab = c.get("/memories", params={"tag": "a/b"}).text
    check("tag a//b is counted and matched under a/b",
          row_names(html_ab) == {"dslash"}
          and "tag=a%2Fb'><span>b</span><span class=treecnt>1</span>" in html_ab)
    s.delete("shared", "dslash", agent="user", _trusted=True)

    # Restore dialog reads JSON error field from server
    check("MEMORY_EDITOR_JS surfaces server error field on restore/preview failures",
          "d && d.error" in webapp.MEMORY_EDITOR_JS)

    # ---------- 2. Record detail: editor, autocomplete, backlinks, history, XSS ----------
    print("Memory editor, backlinks & history UI:")
    page = c.get("/memory", params={"ns": "shared", "name": "docker"}).text
    check("editor toolbar and mode buttons present",
          "class=edbar" in page
          and "data-mode=edit" in page
          and "data-mode=split" in page
          and "data-mode=preview" in page)
    check("textarea id=mem-content and preview pane and autocomplete box present",
          "id=mem-content" in page and "name=content" in page
          and "id=mem-preview" in page and "id=wiki-ac" in page
          and "id=ver-dialog" in page)
    check("no external CDN on /memory",
          '<script src="http' not in page.lower() and '<link href="http' not in page.lower())

    # XSS escaping inside embedded JSON
    meta = extract_mem_meta(page)
    iso_entry = next(x for x in meta["records"] if x["name"] == "isolated")
    check("mem-meta escapes </script> safely and round-trips exact text",
          iso_entry["desc"] == XSS_DESC
          and "</script><img" not in page)

    # Backlinks panel (with backlink vs empty state)
    check("backlinks section lists compose for docker",
          "id=backlinks" in page and "Backlinks (1)" in page and "compose" in page.split("id=backlinks", 1)[1].split("</section>", 1)[0])
    iso_page = c.get("/memory", params={"ns": "shared", "name": "isolated"}).text
    check("empty backlinks state shown for isolated record",
          "Backlinks (0)" in iso_page and "No other records link here yet." in iso_page)

    # History preview & restore buttons aligned past non-content attach event
    check("history has preview buttons for content versions 0 and 1",
          "class='ghost ver-preview' data-version='0' data-latest='0'" in page
          and "class='ghost ver-preview' data-version='1' data-latest='1'" in page)
    check("history has restore button only for older version 0 (not latest 1)",
          "class='ghost ver-restore' data-version='0'" in page
          and "class='ghost ver-restore' data-version='1'" not in page)
    check("non-content attach row has no preview/restore button",
          len(re.findall(r"class='ghost ver-preview'", page)) == 2
          and len(re.findall(r"class='ghost ver-restore'", page)) == 1)

    # End-to-end API flow using CSRF extracted from #mem-meta
    rv = c.get("/api/memory/version", params={"ns": "shared", "name": "docker", "version": 0})
    check("preview API returns v0 content",
          rv.status_code == 200 and rv.json()["content"].startswith("v0 docker"))
    rr = c.post("/api/memory/restore",
                json={"ns": "shared", "name": "docker", "version": 0},
                headers={"X-CSRF-Token": meta["csrf"]})
    check("restore API succeeds with CSRF from mem-meta",
          rr.status_code == 200
          and s.read("shared", "docker")["content"].startswith("v0 docker"))

    # ---------- 3. Czech i18n ----------
    print("Czech i18n:")
    c.post("/lang/cs")
    cs_list = c.get("/memories").text
    cs_detail = c.get("/memory", params={"ns": "shared", "name": "docker"}).text
    check("Czech translations appear on /memories and /memory",
          "Složky" in cs_list and "Zpětné odkazy" in cs_detail and "Rozdělený" in cs_detail)
    c.post("/lang/en")

    # ---------- 4. Store with no tags omits empty sidebar ----------
    s_empty = SecureStore(os.path.join(tmp, "empty.db"), PW)
    s_empty.write(content="no tags", description="plain", agent="user",
                  namespace="shared", name="plain", _trusted=True)
    webapp.STORE = s_empty
    c2 = TestClient(webapp.app)
    t2 = csrf_of(c2.get("/login").text)
    c2.post("/login", data={"password": PW, "csrf": t2}, follow_redirects=False)
    check("memories page omits tag tree sidebar when no tags exist",
          "<aside class=tagtree" not in c2.get("/memories").text)
    s_empty.close()
    s.close()

print("\n" + ("WEB PR3 OK" if ok else "WEB PR3 FAILED"))
sys.exit(0 if ok else 1)
