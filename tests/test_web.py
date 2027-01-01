"""Test of the admin web through Starlette TestClient (in-process)."""

import os as _os
import sys as _sys

# The project modules live one directory up; tests moved into tests/ in 2026-08. Without
# this, running a test file directly puts tests/ on sys.path instead of the project.
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import os
import re
import tempfile
import time
from unittest import mock

# safety copies go to the data folder: a test must never touch the real one
os.environ["AI_MEMORY_DATA_DIR"] = tempfile.mkdtemp()

from ai_memory.web import webapp
from starlette.testclient import TestClient
from ai_memory.core.store import SecureStore

PW = "web-test-passphrase"


def csrf_of(html_text):
    m = re.search(r'name=csrf value="([0-9a-f]+)"', html_text)
    assert m, "CSRF token not found"
    return m.group(1)


# ignore_cleanup_errors: on Windows an OPEN file cannot be deleted, so a store a
# test left open makes this cleanup raise WinError 32 and fails an otherwise green
# test. POSIX deletes it regardless, which is why it never showed up until the
# project first ran on Windows. SecureStore.close() is the real fix where a test
# owns the store; this keeps the temp dir from failing the run when it does not.
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    db = os.path.join(tmp, "memory.db")
    s = SecureStore(db, PW)
    s.write(content="secret content", description="seed record", agent="claude",
            namespace="shared", name="seed", tags=["network"], new_tags=["network"])
    # a second record with a different type and tag, so the filters have something to
    # separate — with one record every filter looks like it works
    s.write(content="other content", description="note record", agent="claude",
            namespace="shared", name="other", type="reference",
            tags=["hardware"], new_tags=["hardware"])
    webapp.STORE = s  # wire the store into the app

    c = TestClient(webapp.app)

    # not signed in -> redirect to /login
    r = c.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login", r.status_code
    print("auth guard OK (/ -> /login)")

    # login page + csrf
    r = c.get("/login")
    assert r.status_code == 200 and "Sign in" in r.text
    token = csrf_of(r.text)

    # wrong password
    r = c.post("/login", data={"password": "wrong", "csrf": token}, follow_redirects=False)
    assert "Wrong passphrase" in r.text, "the wrong password should have failed"
    print("wrong password rejected OK")

    # correct password -> 303 to /
    token = csrf_of(c.get("/login").text)
    r = c.post("/login", data={"password": PW, "csrf": token}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/", r.status_code
    print("login with the correct password OK")

    # dashboard
    r = c.get("/")
    assert r.status_code == 200 and "Recent changes" in r.text
    print("dashboard OK")

    # language: English by default, switch to Czech and back
    assert "Agents and keys" in c.get("/agents").text, "the default language should be English"
    r = c.post("/lang/cs", follow_redirects=False)
    assert r.status_code == 303, r.status_code
    html_cs = c.get("/agents").text
    assert "Agenti a klíče" in html_cs and "Agents and keys" not in html_cs, "switching to cs failed"
    assert 'lang=cs' in html_cs, "the lang attribute on <html> did not change"
    c.post("/lang/xx")  # unknown code -> fall back to the default
    assert "Agents and keys" in c.get("/agents").text, "an unknown code should fall back to English"
    c.post("/lang/en")
    print("language switcher OK")

    # creating an agent -> shows the key once
    token = csrf_of(c.get("/agents").text)
    r = c.post("/agents/create", data={"name": "lmstudio-local", "csrf": token})
    assert r.status_code == 200 and "aim_" in r.text
    m = re.search(r"aim_[0-9a-f]{48}", r.text)
    assert m and s.verify_key(m.group(0)) == "lmstudio-local"
    print("agent creation + key OK:", m.group(0)[:14] + "...")

    # setting a permission
    token = csrf_of(c.get("/agents").text)
    r = c.post("/agents/perm", data={"name": "lmstudio-local", "namespace": "claude",
                                     "perm": "none", "csrf": token}, follow_redirects=False)
    assert r.status_code == 303 and not s.can("lmstudio-local", "claude", "r")
    print("setting a permission OK")

    # permission matrix with checkboxes
    # (careful: httpx only form-encodes a dict; a list of pairs sends an empty body —
    #  repeated keys go in as a dict with a list of values)
    html = c.get("/agents").text
    assert "Save permissions" in html, "the permission matrix did not render"
    pairs = re.findall(r"name=pair value='([^']+)'", html)
    assert "lmstudio-local|shared" in pairs and "lmstudio-local|*" in pairs, pairs

    # only lmstudio-local -> shared = R+W is checked; the other cells stay empty = none
    r = c.post("/agents/perms", follow_redirects=False, data={
        "csrf": csrf_of(html), "pair": pairs,
        "perm": ["lmstudio-local|shared|r", "lmstudio-local|shared|w"]})
    assert r.status_code == 303, r.status_code
    assert s.can("lmstudio-local", "shared", "w"), "the write permission on shared was not saved"
    assert not s.can("lmstudio-local", "*", "r"), "unchecking the wildcard should disable the default"
    assert not s.can("lmstudio-local", "anything-else", "r"), "inheritance from * should be none"

    # write without read makes no sense -> saved as rw
    r = c.post("/agents/perms", follow_redirects=False, data={
        "csrf": csrf_of(c.get("/agents").text), "pair": pairs,
        "perm": ["lmstudio-local|shared|w"]})
    assert r.status_code == 303, r.status_code
    assert s.can("lmstudio-local", "shared", "r"), "write should imply read"
    print("permission matrix (checkboxes) OK")

    # sections: the current one is marked, also on a page below it
    for path, section, page in (("/agents", "Agents", "Agents and permissions"),
                                ("/tags", "Memory", "Tags"),
                                ("/memory?ns=shared&name=seed", "Memory", "All records"),
                                ("/passphrase", "Settings", "Password")):
        marked = re.findall(r'<a href=["\'][^"\']+["\'] class=here>([^<]+)</a>', c.get(path).text)
        assert marked == [section, page], (path, marked)
    # colours: remembered, only known values, and the way back stays on this site
    r = c.post("/theme", data={"theme": "dark"}, follow_redirects=False,
               headers={"referer": "https://evil.example//evil.example/x?a=1"})
    assert r.headers["location"] == "/evil.example/x?a=1", r.headers["location"]
    assert "data-theme=dark" in c.get("/").text
    c.post("/theme", data={"theme": "'><script>"})
    assert "data-theme=auto" in c.get("/").text
    print("sections and colours OK")

    # namespaces: a page to rename and delete them
    s.write(content="n", description="n", agent="claude", namespace="plans", name="one")
    page = c.get("/namespaces").text
    assert "/namespace?ns=plans" in page and "/namespace?ns=shared" not in page
    assert "no such namespace" in c.get("/namespace?ns=shared").text
    tok = csrf_of(c.get("/namespace?ns=plans").text)
    assert "CSRF" in c.post("/namespaces/rename", data={"ns": "plans", "new": "x"}).text
    assert "CSRF" in c.post("/namespaces/delete", data={"ns": "plans", "confirm": "plans"}).text
    r = c.post("/namespaces/rename", data={"csrf": tok, "ns": "plans", "new": "shared"})
    assert "built in" in r.text and s.read("plans", "one")
    r = c.post("/namespaces/rename", data={"csrf": tok, "ns": "plans", "new": "Big Plans"})
    assert "plans is now big-plans" in r.text and s.read("big-plans", "one")
    r = c.post("/namespaces/delete", data={"csrf": tok, "ns": "big-plans", "confirm": "plans"})
    assert "nothing was deleted" in r.text and s.read("big-plans", "one")
    r = c.post("/namespaces/delete", data={"csrf": tok, "ns": "big-plans", "confirm": "big-plans"})
    assert "big-plans deleted" in r.text and not s.list("big-plans")
    s.write(content="m", description="m", agent="claude", namespace="memory", name="one")
    c.post("/namespaces/delete", data={"csrf": tok, "ns": "???", "confirm": "???"})
    assert s.read("memory", "one"), "a name that is simplified to another must not reach it"
    s.delete("memory", "one", agent="claude")
    s.add_agent("o'brien")
    assert "return confirm(&quot;Delete agent o&#x27;brien?&quot;)" in c.get("/agents").text
    s.remove_agent("o'brien")
    print("namespaces page OK")

    # --- deleted records ---
    s.write(content="</textarea><b>x", description="gone one", agent="claude", namespace="bin",
            name="one", tags=["only-here"], _trusted=True, _share=["claude"])
    s.write(content="two", description="gone two", agent="claude", namespace="bin", name="two")
    s.write(content="moves", description="moves", agent="claude", namespace="bin", name="moved")
    made = s.read("bin", "one")["created"]
    from ai_memory.server import server as mcp_server
    was, mcp_server.STORE = mcp_server.STORE, s
    try:
        mcp_server.memory_move("bin", "moved", "elsewhere")
    finally:
        mcp_server.STORE = was
    for name in ("one", "two"):
        s.delete("bin", name, agent="claude", _trusted=True)
    page = c.get("/deleted?ns=bin").text
    assert "gone one" in page and "gone two" in page and "moves" not in page
    ids = {m["name"]: str(m["id"]) for m in s.deleted("bin")}
    one = c.get(f"/deleted?id={ids['one']}").text
    assert "&lt;/textarea&gt;&lt;b&gt;x" in one and "Only for these agents" in one
    assert "no such deleted record" in c.get("/deleted?id=999999").text
    c.post("/deleted/restore", data={"id": ids["one"]})
    assert not s.list("bin"), "restored without a CSRF token"
    s.write(content="newer", description="newer", agent="claude", namespace="bin", name="two")
    r = c.post("/deleted/restore", data={"csrf": tok, "id": [ids["one"], ids["two"], "x"]})
    assert "Records restored: 1." in r.text and "already exists" in r.text, r.text
    back = s.read("bin", "one")
    assert (back["share"], back["author"], back["created"], back["tags"]) == (
        ["claude"], "claude", made, ["only-here"]), back
    assert s.read("bin", "two")["content"] == "newer", "a new record must not be replaced"
    assert "gone one" not in c.get("/deleted?ns=bin").text
    assert TestClient(webapp.app).get("/deleted", follow_redirects=False).status_code == 303
    print("deleted records OK")

    # memory browser + detail
    assert "seed" in c.get("/memories").text
    r = c.get("/memory", params={"ns": "shared", "name": "seed"})
    assert "secret content" in r.text and "History" in r.text
    print("memory browser + detail + history OK")

    # filtering by type and by tag
    all_html = c.get("/memories").text
    assert "seed" in all_html and "other" in all_html
    by_type = c.get("/memories", params={"type": "reference"}).text
    assert "other" in by_type and ">seed<" not in by_type, "the type filter did not narrow"
    by_tag = c.get("/memories", params={"tag": "network"}).text
    assert "seed" in by_tag and ">other<" not in by_tag, "the tag filter did not narrow"
    combined = c.get("/memories", params={"type": "reference", "tag": "network"}).text
    assert ">seed<" not in combined and ">other<" not in combined, \
        "type AND tag should intersect, not union"
    assert "?ns=&type=&tag=network" in all_html.replace("&amp;", "&") \
        or "tag=network" in all_html, "tags should be click-through links"
    print("filtering by type and tag OK")

    # full-text search over the table
    found = c.get("/memories", params={"q": "secret"}).text
    assert ">seed<" in found and ">other<" not in found, "search did not narrow"
    assert ">seed<" not in c.get("/memories", params={"q": "nothingmatches"}).text

    # expandable row: the detail row is rendered but starts hidden
    listing = c.get("/memories").text
    assert "class=expander" in listing and "class=detail" in listing
    assert "hidden" in listing, "the detail row should start collapsed"
    # the tags column holds the tags themselves, as filter links
    assert "<td class=tags data-sort='network'><a class=tag href='/memories?tag=network'>" \
        in listing, "the tags column should list the tags as filter links"
    # size: no longer a column -- the detail row says it, and a record past the
    # full-read limit gets a warning sign beside its name
    seed_size = len(s.read("shared", "seed")["content"])
    assert f"{seed_size} characters" in listing, "the detail should give the size"
    s.write(content="x" * 13_000, description="big record", agent="claude",
            namespace="shared", name="long")
    big_listing = c.get("/memories").text
    row = big_listing[big_listing.index(">long</a>"):][:300]
    assert "class=stale" in row and "⚠" in row, "a record past the limit should be marked"
    s.delete("shared", "long", agent="claude")
    # sorting: headers are clickable, rows sit in a tbody the script can reorder
    assert "th class=sortable" in listing and "<tbody>" in listing
    assert "aria-sort" in listing, "the sort script should be on the page"
    # width: a long description is clamped (whole text stays in the detail row), the
    # table scrolls inside its own box and the list page is the wide layout -- before
    # this, one long path in a description pushed the table past the page
    assert "<td class=desc><div class=clamp>seed record</div></td>" in listing
    assert "<div class=tablewrap><table>" in listing and "<main class=wide>" in listing
    assert "<main class=wide>" not in c.get("/tags").text, "only the list is wide"
    # type is no longer a column (David 2026-11-17: room for the description) but
    # stays in the expanded detail and in the filter bar
    assert "<td>reference</td>" not in listing
    assert "<p><strong>type</strong> reference</p>" in listing
    # "visible to" went the same way: detail only, plus a lock beside a restricted name
    assert ">visible to</th>" not in listing and "<strong>visible to</strong>" in listing
    # what is left in the row: name (namespace in front), description, tags, updated
    heads = re.findall(r"<th[^>]*>([^<]*)</th>", listing[listing.index("<thead>"):])
    assert heads[:5] == ["", "name", "description", "tags", "updated"], heads
    assert "<span class=muted>shared/</span><a href=" in listing
    # checked: a relative age rather than a bare date
    assert webapp._ago(0.2) == "today" and webapp._ago(3.5) == "3 d ago"
    assert webapp._ago(100) == "3 mo ago"

    # editing a record through the UI: description, type, tags and content
    page = c.get("/memory", params={"ns": "shared", "name": "seed"}).text
    assert "<textarea" in page, "the content should be editable, not just displayed"
    r = c.post("/memory/save", follow_redirects=False, data={
        "csrf": csrf_of(page), "ns": "shared", "name": "seed",
        "description": "edited description", "type": "note",
        "tags": "network, hardware", "content": "edited content", "mode": "inherit"})
    assert r.status_code == 303, r.status_code
    m = s.read("shared", "seed")
    assert m["description"] == "edited description" and m["content"] == "edited content"
    assert m["tags"] == ["network", "hardware"], m["tags"]
    assert m["share"] is None, "inherit mode must leave share unset"
    print("editing a record through the UI OK")

    # per-record permissions: restrict, then lift
    page = c.get("/memory", params={"ns": "shared", "name": "seed"}).text
    assert "name=share" in page, "the agent checkboxes are missing"
    r = c.post("/memory/save", follow_redirects=False, data={
        "csrf": csrf_of(page), "ns": "shared", "name": "seed",
        "description": "edited description", "type": "note", "tags": "network",
        "content": "edited content", "mode": "restrict", "share": ["lmstudio-local"]})
    assert r.status_code == 303, r.status_code
    assert s.read("shared", "seed")["share"] == ["lmstudio-local"]
    assert s.list(agent="claude") == [] or all(
        x["name"] != "seed" for x in s.list(agent="claude")), "restriction not enforced"
    assert any(x["name"] == "seed" for x in s.list(agent="lmstudio-local"))
    assert "🔒" in c.get("/memories").text, "the table should mark a restricted record"

    r = c.post("/memory/save", follow_redirects=False, data={
        "csrf": csrf_of(c.get("/memory", params={"ns": "shared", "name": "seed"}).text),
        "ns": "shared", "name": "seed", "description": "edited description",
        "type": "note", "tags": "network", "content": "edited content",
        "mode": "inherit"})
    assert r.status_code == 303, r.status_code
    assert s.read("shared", "seed")["share"] is None, "the restriction was not lifted"

    # A browser sends a form with CR LF. Stored like that, an agent's memory_edit over two
    # lines found nothing and `rev` moved although nobody changed a word.
    from ai_memory.core.store import rev
    from ai_memory.server import server
    s.write(content="one\ntwo\nthree", description="lines", agent="claude",
            namespace="shared", name="lines")
    s.mark_verified("shared", "lines", agent="claude")
    save = lambda text, desc="lines": c.post("/memory/save", follow_redirects=False, data={  # noqa: E731
        "csrf": csrf_of(c.get("/memory", params={"ns": "shared", "name": "lines"}).text),
        "ns": "shared", "name": "lines", "description": desc, "type": "note", "tags": "",
        "content": text, "mode": "inherit"})
    before, versions = s.read("shared", "lines"), len(s.history("shared", "lines"))
    assert save("one\r\ntwo\r\nthree").status_code == 303
    now = s.read("shared", "lines")
    assert now["content"] == "one\ntwo\nthree" and rev(now["content"]) == rev(before["content"])
    assert now["verified"] and len(s.history("shared", "lines")) == versions, \
        "saving without a change must not make a version"
    assert save("one\r\ntwo\r\nfour").status_code == 303
    assert s.read("shared", "lines")["content"] == "one\ntwo\nfour"
    assert save("one\r\ntwo\r\nfour", "only the description").status_code == 303
    assert s.read("shared", "lines")["description"] == "only the description"
    # a record that an older version stored with CR LF
    s.update(namespace="shared", name="lines", agent="user", _trusted=True,
             content="one\r\ntwo\r\nfour")
    was, server.STORE = server.STORE, s
    r = server.memory_edit("shared", "lines", "one\ntwo", "1\n2")
    server.STORE = was
    assert r["changed"] and s.read("shared", "lines")["content"] == "1\n2\nfour", r
    s.delete("shared", "lines", agent="user", _trusted=True)
    print("line ends of a form OK")

    # error pages say what is wrong and lead back
    tok = csrf_of(c.get("/agents").text)
    for url, data, text, link in (
            ("/agents/rotate", {"name": "nobody"}, "No such agent.", "/agents"),
            ("/agents/perm", {"name": "nobody", "namespace": "shared", "perm": "r"},
             "No such agent.", "/agents"),
            ("/settings/tls/upload", {}, "Both files are needed.", "/settings"),
            ("/settings/tls/upload", {"cert": "", "key": ""}, "Both files are needed.", "/settings"),
            ("/settings/export/run", {}, "no destination folder is configured", "/settings")):
        page = c.post(url, data={"csrf": tok, **data}).text
        assert text in page and f"<a href='{link}'>back</a>" in page, (url, page[-400:])
    refused = 0
    for route in webapp.routes:
        if "POST" in (getattr(route, "methods", None) or ()) and "{" not in route.path \
                and route.path not in ("/login", "/logout"):
            page = c.post(route.path, data={"csrf": "wrong"}, follow_redirects=False).text
            if "CSRF token mismatch." in page and not page.startswith("{"):
                refused += 1
                assert ">back</a>" in page, f"no way back: {route.path}"
    assert refused > 25, refused
    print("error pages OK")

    # saving without a CSRF token must not go through
    r = c.post("/memory/save", data={
        "ns": "shared", "name": "seed", "description": "hacked",
        "type": "note", "tags": "", "content": "hacked", "mode": "inherit"})
    assert "CSRF" in r.text and s.read("shared", "seed")["description"] == "edited description"
    print("per-record permissions through the UI OK")

    # a duplicate key in the CS dict silently overwrites the earlier translation, and
    # the damage shows up on a completely unrelated page — catch it here
    import ast, collections
    for node in ast.walk(ast.parse(open(os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "ai_memory", "web", "i18n.py"), encoding="utf-8").read())):
        if isinstance(node, ast.Dict):
            keys = [ast.literal_eval(k) for k in node.keys]
            dupes = [k for k, n in collections.Counter(keys).items() if n > 1]
            assert not dupes, f"duplicate keys in the translation dict: {dupes}"
    print("translation dict has no duplicate keys OK")

    # tag administration through the UI
    html = c.get("/tags").text
    assert "network" in html and "hardware" in html
    r = c.post("/tags/rename", follow_redirects=False, data={
        "csrf": csrf_of(html), "old": "network", "new": "networking"})
    assert r.status_code == 303, r.status_code
    assert "networking" in s.known_tags() and "network" not in s.known_tags()
    r = c.post("/tags/delete", follow_redirects=False, data={
        "csrf": csrf_of(c.get("/tags").text), "tag": "hardware"})
    assert r.status_code == 303, r.status_code
    assert "hardware" not in s.known_tags(), "deleting the tag did not sweep the records"
    assert s.read("shared", "other") is not None, "deleting a tag must not delete records"
    r = c.post("/tags/rename", data={"old": "networking", "new": "x"})  # no CSRF
    assert "CSRF" in r.text and "networking" in s.known_tags()
    print("tag administration (rename/delete/CSRF) OK")

    # ---------- attachments ----------
    # The web upload path runs as agent="user" with _trusted=True — correct, since the
    # user is the authority on their own store, but worth pinning down.
    png = b"\x89PNG\r\n\x1a\n" + b"pixels" * 40
    token = csrf_of(c.get("/memory?ns=shared&name=seed").text)
    r = c.post("/memory/attachment/upload",
               data={"csrf": token, "ns": "shared", "name": "seed",
                     "description": "a screenshot"},
               files={"file": ("shot.png", png, "image/png")},
               follow_redirects=False)
    assert r.status_code == 303, r.status_code

    items = s.attachments("shared", "seed")
    assert len(items) == 1 and items[0]["filename"] == "shot.png", items
    assert items[0]["description"] == "a screenshot"
    assert items[0]["author"] == "user"

    page = c.get("/memory?ns=shared&name=seed").text
    assert "shot.png" in page, "the record page should list the attachment"
    assert "data:image/png;base64," in page, "an image should be previewed inline"

    att_id = items[0]["id"]
    r = c.get(f"/memory/attachment?ns=shared&name=seed&id={att_id}")
    assert r.content == png, "download must return the exact bytes"
    # arbitrary uploaded content must never render inline in the admin origin
    assert "attachment;" in r.headers.get("content-disposition", "")
    assert r.headers.get("x-content-type-options") == "nosniff"

    # A header is Latin-1 only, so a name with "ř" ended in a 500. A quote or a line break
    # in a name must not reach the header as it is. Names are cleaned when a file is stored
    # now; those of older versions are not.
    for given, plain, full in (
            ("příloha č. 1.txt", "p__loha _. 1.txt", "p%C5%99%C3%ADloha%20%C4%8D.%201.txt"),
            ('a"; filename="b.txt', "a_; filename=_b.txt", "a%22%3B%20filename%3D%22b.txt"),
            ("a\r\nX-Evil: 1\\.txt", "a__X-Evil: 1_.txt", "a__X-Evil%3A%201%5C.txt")):
        with mock.patch("ai_memory.core.store.clean_filename", lambda n: n):
            odd = s.attach("shared", "seed", data=b"odd name", filename=given, agent="user",
                           _trusted=True)["id"]
        r = TestClient(webapp.app, cookies=c.cookies, raise_server_exceptions=False).get(
            f"/memory/attachment?ns=shared&name=seed&id={odd}")
        assert r.status_code == 200 and r.content == b"odd name", (given, r.status_code)
        assert r.headers["content-disposition"] == (
            f"attachment; filename=\"{plain}\"; filename*=UTF-8''{full}"), r.headers
        assert "x-evil" not in r.headers
        s.detach("shared", "seed", odd, agent="user", _trusted=True)
    print("attachment names outside Latin-1 OK")

    r = c.post("/memory/attachment/upload",
               data={"ns": "shared", "name": "seed"},
               files={"file": ("x.png", b"x", "image/png")}, follow_redirects=False)
    assert "CSRF" in r.text, "an upload without a CSRF token must be refused"

    count = len(s.attachments("shared", "seed"))
    with mock.patch.object(webapp.transfer, "MAX_ATTACHMENT_MB", 0.001):
        for size, ok in ((webapp.transfer.max_bytes() + 1, False), (2_000_000, False),
                         (webapp.transfer.max_bytes(), True)):
            r = c.post("/memory/attachment/upload",
                       data={"csrf": csrf_of(c.get("/memory?ns=shared&name=seed").text),
                             "ns": "shared", "name": "seed"},
                       files={"file": ("big.bin", b"x" * size, "")}, follow_redirects=False)
            assert ("too large" in r.text) is not ok, (size, r.status_code)
    assert len(s.attachments("shared", "seed")) == count + 1, "the limit holds on the web too"
    s.detach("shared", "seed", next(a["id"] for a in s.attachments("shared", "seed")
                                    if a["filename"] == "big.bin"), agent="user", _trusted=True)
    print("attachment size limit OK")

    token = csrf_of(c.get("/memory?ns=shared&name=seed").text)
    r = c.post("/memory/attachment/delete",
               data={"csrf": token, "ns": "shared", "name": "seed", "id": att_id},
               follow_redirects=False)
    assert r.status_code == 303 and s.attachments("shared", "seed") == []
    print("attachments through the web OK")

    # CSRF protection: POST without a token
    r = c.post("/agents/create", data={"name": "hacker"})
    assert "CSRF" in r.text and s.verify_key  # not created
    assert not any(a["name"] == "hacker" for a in s.list_agents())
    print("CSRF protection OK")

    # password change through the UI
    assert c.get("/passphrase").status_code == 200
    token = csrf_of(c.get("/passphrase").text)
    r = c.post("/passphrase", data={"current": "wrong", "new": "novehesloXY",
                                    "confirm": "novehesloXY", "csrf": token})
    assert "does not match" in r.text  # wrong current password
    token = csrf_of(c.get("/passphrase").text)
    r = c.post("/passphrase", data={"current": PW, "new": "novehesloXY",
                                    "confirm": "novehesloXY", "csrf": token})
    assert "changed" in r.text and s.verify_master("novehesloXY") and not s.verify_master(PW)
    print("password change through the UI OK")

    # Autostart switch. The handler once called a csrf_ok() that did not exist, so every
    # save was a 500 and no test noticed because none posted the form. The real
    # set_autostart is mocked: a test must not touch systemd or the Startup folder.
    with mock.patch.object(webapp.cli, "autostart_status",
                           return_value={"service": False, "indicator": None}), \
         mock.patch.object(webapp.cli, "set_autostart") as set_as:
        page = c.get("/settings")
        assert page.status_code == 200 and "/settings/autostart" in page.text
        r = c.post("/settings/autostart", data={"csrf": csrf_of(page.text), "service": "1"},
                   follow_redirects=False)
        assert r.status_code == 303, r.status_code
        set_as.assert_called_once_with("service", True)
        r = c.post("/settings/autostart", data={"service": "1"}, follow_redirects=False)
        assert "CSRF" in r.text and set_as.call_count == 1, "no token, no change"
    print("autostart switch through the UI OK")

    # No systemd (the container image): the section says so instead of a 500.
    with mock.patch.object(webapp.cli, "autostart_status",
                           return_value={"service": None, "indicator": None}):
        page = c.get("/settings")
        assert page.status_code == 200, page.status_code
        assert "/settings/autostart" not in page.text and "no systemd" in page.text
    print("settings without systemd OK")

    # macOS: one switch with its own wording, and an explanation (no form) when the app
    # does not run from Applications.
    with mock.patch.object(webapp.cli, "autostart_status",
                           return_value={"service": False, "indicator": None, "mac": True}), \
         mock.patch.object(webapp.cli, "set_autostart") as set_as:
        page = c.get("/settings")
        assert "/settings/autostart" in page.text and "Start Ailurus Memory when I log in" in page.text
        assert "Keychain" in page.text and "systemd" not in page.text and "tray icon" not in page.text
        r = c.post("/settings/autostart", data={"csrf": csrf_of(page.text), "service": "1"},
                   follow_redirects=False)
        assert r.status_code == 303
        set_as.assert_called_once_with("service", True)
    with mock.patch.object(webapp.cli, "autostart_status",
                           return_value={"service": None, "indicator": None, "mac": True}), \
         mock.patch.object(webapp.cli, "set_autostart") as set_as:
        page = c.get("/settings")
        assert "/settings/autostart" not in page.text and "Applications" in page.text
        assert "systemd" not in page.text
        c.post("/settings/autostart", data={"csrf": csrf_of(page.text), "service": "1"},
               follow_redirects=False)
        assert not set_as.called, "outside Applications the web must not switch it on"
    print("macOS autostart switch through the UI OK")

    # Installation block: version, mode and every path, with the overriding variable
    # named only when it is actually set.
    from ai_memory.core.version import __version__
    with mock.patch.object(webapp.cli, "autostart_status",
                           return_value={"service": False, "indicator": None}), \
         mock.patch.dict(os.environ, {"AI_MEMORY_DB": db}):
        page = c.get("/settings").text
        assert "Installation" in page and __version__ in page
        assert "running from a source checkout" in page, "tests run unfrozen, no marker"
        assert "set by AI_MEMORY_DB" in page, "an override must be named"
        assert webapp.html.escape(db) in page
        i18n_mod = __import__("ai_memory.web.i18n", fromlist=["i18n"])
        i18n_mod.set_lang("cs")
        try:
            assert "Instalace" in webapp._installation_section()
        finally:
            i18n_mod.set_lang("en")
    print("installation block OK")

    # Network + TLS settings through the UI. The config dir is redirected first: the
    # certificate must never land in the developer's real ~/.config.
    os.environ["AI_MEMORY_CONFIG_DIR"] = os.path.join(tmp, "config")
    with mock.patch.object(webapp.cli, "autostart_status",
                           return_value={"service": False, "indicator": None}):
        page = c.get("/settings").text
        assert "Your request came from" in page and "/settings/tls" in page
        tok = csrf_of(page)
        base = {"csrf": tok, "bind": "0.0.0.0", "port": "8443", "allowed_hosts": "memory.example.org",
                "mcp_allow": "", "trusted_proxies": "10.0.0.1"}
        r = c.post("/settings/network", data={**base, "admin_allow": ""})
        assert "at least one" in r.text, "an empty admin allow-list must be refused"
        r = c.post("/settings/network", data={**base, "admin_allow": "laptop.local"})
        assert "not an IP" in r.text, "host names are not accepted as client addresses"
        r = c.post("/settings/network", data={**base, "admin_allow": "192.168.7.0/24"},
                   follow_redirects=False)
        assert r.status_code == 303
        cfg = webapp.netconf.config(s)
        assert cfg["port"] == 8443 and cfg["admin_allow"] == ["192.168.7.0/24"] \
            and cfg["trusted_proxies"] == ["10.0.0.1/32"] and cfg["key_in_query"] is False \
            and cfg["local_paths"] is None and cfg["public_url"] == "" and cfg["link_any_ip"] is False
        more = {**base, "admin_allow": "192.168.7.0/24", "public_url": "https://m.example.org/",
                "local_paths": "no"}
        r = c.post("/settings/network", data={**more, "public_url": "https://m.example.org/x'"})
        assert "not an address" in r.text and webapp.netconf.config(s)["public_url"] == ""
        r = c.post("/settings/network", data=more, follow_redirects=False)
        cfg = webapp.netconf.config(s)
        assert cfg["public_url"] == "https://m.example.org" and cfg["local_paths"] is False
        assert "<option value=no selected>" in c.get("/settings").text
        r = c.post("/settings/tls/generate", data={"csrf": tok}, follow_redirects=False)
        assert r.status_code == 303
        from ai_memory.server import tls
        info = tls.info()
        assert info and info["self_signed"] and "memory.example.org" in info["names"], info
        if os.name == "posix":  # Windows has no mode bits; the per-user profile protects it
            assert oct(os.stat(tls.key_path()).st_mode & 0o777) == "0o600", "the key must be private"
        assert c.get("/settings/tls/cert").text.startswith("-----BEGIN CERTIFICATE")
        r = c.post("/settings/tls", data={"csrf": tok, "tls": "self-signed"}, follow_redirects=False)
        assert r.status_code == 303 and webapp.netconf.config(s)["tls"] == "self-signed"
    os.environ.pop("AI_MEMORY_CONFIG_DIR")
    print("network and TLS settings OK")

    # AI instructions page (1.3.0): edit, warning when SECURITY goes, per-agent addendum,
    # preview, reset, CSRF, and the addendum dies with its agent.
    from ai_memory.features import instructions as ai_instr
    s.add_agent("instr-agent", {"shared": "rw"})
    page = c.get("/instructions")
    assert page.status_code == 200 and "AI instructions" in page.text
    assert "SECURITY" in page.text and "is missing or changed" not in page.text
    assert "built-in default is in use" in page.text
    r = c.post("/instructions", data={"text": "own text, no security"})
    assert "CSRF" in r.text and not ai_instr.is_custom(s), "no token, no change"
    r = c.post("/instructions", data={"csrf": csrf_of(page.text), "text": "own text, no security"},
               follow_redirects=False)
    assert r.status_code == 303 and ai_instr.general(s) == "own text, no security"
    page = c.get("/instructions")
    assert "is missing or changed" in page.text and "Your own text is in use" in page.text
    r = c.post("/instructions", data={"csrf": csrf_of(page.text),
                                      "text": "z" * (ai_instr.MAX_CHARS + 1)})
    assert "too long" in r.text and ai_instr.general(s) == "own text, no security"
    r = c.post("/instructions/agents", follow_redirects=False,
               data={"csrf": csrf_of(page.text), "agent::instr-agent": "Speak simply.",
                     "agent::no-such-agent": "ignored"})
    assert r.status_code == 303
    assert "FOR YOU (instr-agent)\nSpeak simply." in ai_instr.for_agent(s, "instr-agent")
    assert "no-such-agent" not in ai_instr.config(s)["agents"]
    prev = c.get("/instructions/preview?agent=instr-agent").text
    assert "Speak simply." in prev and "own text, no security" in prev
    assert "No such agent" in c.get("/instructions/preview?agent=ghost").text
    r = c.post("/instructions/reset", data={"csrf": csrf_of(c.get("/instructions").text)},
               follow_redirects=False)
    assert r.status_code == 303 and ai_instr.general(s) == ai_instr.DEFAULT
    # the onboarding record (1.8.0): the owner's setting, CSRF, validation, the warning
    # while the record is missing, and the pointer plus the length in the preview
    page = c.get("/instructions")
    assert "Onboarding record" in page.text
    r = c.post("/instructions/onboarding", data={"ref": "shared/seed"})
    assert "CSRF" in r.text and ai_instr.onboarding(s) is None, "no token, no change"
    r = c.post("/instructions/onboarding", data={"csrf": csrf_of(page.text), "ref": "no slash"})
    assert "namespace/name" in r.text and ai_instr.onboarding(s) is None
    r = c.post("/instructions/onboarding", follow_redirects=False,
               data={"csrf": csrf_of(page.text), "ref": "shared/not-there"})
    assert r.status_code == 303 and ai_instr.onboarding(s) == "shared/not-there"
    assert "does not exist yet" in c.get("/instructions").text
    assert "NEW HERE" not in c.get("/instructions/preview?agent=instr-agent").text
    c.post("/instructions/onboarding", data={"csrf": csrf_of(page.text), "ref": "shared/seed"})
    page = c.get("/instructions")
    assert "does not exist yet" not in page.text and "value='shared/seed'" in page.text
    prev = c.get("/instructions/preview?agent=instr-agent").text
    assert "NEW HERE" in prev and "shared/seed" in prev and "4,096" in prev
    c.post("/instructions/onboarding", data={"csrf": csrf_of(page.text), "ref": ""})
    assert ai_instr.onboarding(s) is None
    c.post("/agents/delete", data={"csrf": csrf_of(c.get("/agents").text), "name": "instr-agent"})
    assert "instr-agent" not in ai_instr.config(s)["agents"], "addendum must go with the agent"
    i18n_mod = __import__("ai_memory.web.i18n", fromlist=["i18n"])
    i18n_mod.set_lang("cs")
    try:
        assert i18n_mod.t("AI instructions") == "AI instrukce"
    finally:
        i18n_mod.set_lang("en")
    print("AI instructions page OK")

    # Update check (1.4.0): off by default, no banner; turning it on checks once (the
    # network is faked), the banner appears on every page; off again, the banner goes.
    from ai_memory.features import updates as upd
    from ai_memory.core.version import __version__ as _v
    _maj, _min, _ = upd.parse(_v)
    _newer = f"{_maj}.{_min + 1}.0"
    with mock.patch.object(webapp.cli, "autostart_status",
                           return_value={"service": False, "indicator": None}), \
         mock.patch.object(upd, "fetch_latest", return_value=_newer) as fetched:
        page = c.get("/settings").text
        assert "Update check" in page and "Never checked" in page
        assert "A new version is available" not in c.get("/").text
        r = c.post("/settings/updates", data={"enabled": "1", "tell_agents": "1"})
        assert "CSRF" in r.text and not upd.config(s)["enabled"], "no token, no change"
        r = c.post("/settings/updates", follow_redirects=False,
                   data={"csrf": csrf_of(page), "enabled": "1", "tell_agents": "1"})
        assert r.status_code == 303 and fetched.call_count == 1, "turning it on checks once"
        home = c.get("/").text
        assert "A new version is available" in home and _newer in home
        assert f"/releases/tag/v{_newer}" in home
        assert "a newer version is available" in c.get("/settings").text
        prev_agent = s.list_agents()[0]["name"]
        assert "UPDATE AVAILABLE" in c.get(f"/instructions/preview?agent={prev_agent}").text
        r = c.post("/settings/updates", follow_redirects=False,
                   data={"csrf": csrf_of(c.get("/settings").text)})
        assert not upd.config(s)["enabled"]
        assert "A new version is available" not in c.get("/").text, "off = silent"
    print("update check OK")

    # memory upkeep: off by default, one switch in Settings, a read-only page + overrule
    from ai_memory.features import upkeep as upk
    with mock.patch.object(webapp.cli, "autostart_status",
                           return_value={"service": False, "indicator": None}):
        page = c.get("/settings").text
        assert "Memory upkeep by the agents" in page and not upk.enabled(s)
        assert "Upkeep:" not in c.get("/").text, "off = no overview line"
        r = c.post("/settings/upkeep", follow_redirects=False,
                   data={"csrf": csrf_of(page), "enabled": "1"})
        assert r.status_code == 303 and upk.enabled(s)
    assert "Upkeep:" in c.get("/").text, "on = one line on the overview"
    up = c.get("/upkeep").text
    assert "Memory upkeep" in up and "Open" in up and "Decided" in up
    open_now, _ = upk.open_findings(s)
    if open_now:
        fid = open_now[0]["id"]
        r = c.post("/upkeep/overrule", follow_redirects=False,
                   data={"csrf": csrf_of(up), "id": fid, "action": "keep"})
        assert r.status_code == 303 and upk.decisions(s)[fid]["outcome"] == "user_said_keep"
        r = c.post("/upkeep/overrule", follow_redirects=False,
                   data={"csrf": csrf_of(c.get("/upkeep").text), "id": fid, "action": "reopen"})
        assert fid not in upk.decisions(s)
    r = c.post("/upkeep/overrule", data={"id": "x", "action": "keep"})
    assert "CSRF" in r.text, "no token, no change"
    with mock.patch.object(webapp.cli, "autostart_status",
                           return_value={"service": False, "indicator": None}):
        c.post("/settings/upkeep", data={"csrf": csrf_of(c.get("/settings").text)})
    assert not upk.enabled(s)
    print("upkeep OK")

    # reminders: off by default, a switch and a retention in Settings, a page to look at
    from ai_memory.features import reminders as rem
    with mock.patch.object(webapp.cli, "autostart_status",
                           return_value={"service": False, "indicator": None}):
        page = c.get("/settings").text
        assert "Let the agents use reminders" in page and not rem.enabled(s)
        r = c.post("/settings/reminders", follow_redirects=False,
                   data={"csrf": csrf_of(page), "enabled": "1", "retention_days": "90"})
        assert r.status_code == 303 and rem.config(s) == {"enabled": True, "retention_days": 90}
        from ai_memory.features import clock as clk
        page = c.get("/settings").text
        assert "Time zone" in page and "The server thinks it is" in page
        r = c.post("/settings/reminders", follow_redirects=False,
                   data={"csrf": csrf_of(page), "enabled": "1", "retention_days": "90",
                         "timezone": "Europe/Prague"})
        assert r.status_code == 303 and clk.config(s)["timezone"] == "Europe/Prague"
        r = c.post("/settings/reminders",
                   data={"csrf": csrf_of(c.get("/settings").text), "enabled": "1",
                         "retention_days": "90", "timezone": "Nowhere/Land"})
        assert "unknown time zone" in r.text and clk.config(s)["timezone"] == "Europe/Prague"
        r = c.post("/settings/reminders",
                   data={"csrf": csrf_of(c.get("/settings").text), "retention_days": "-5"})
        assert "retention must be" in r.text and rem.config(s)["retention_days"] == 90
    s.write(content="", description="Renew the certificate", agent="claude",
            namespace="shared", name="r-web", type="reminder",
            reminder={"status": "open", "due": "2026-01-01"})
    pg = c.get("/reminders").text
    assert "Renew the certificate" in pg and "Mark done" in pg and "Archive" in pg
    r = c.post("/reminders/act", follow_redirects=False,
               data={"csrf": csrf_of(pg), "ns": "shared", "name": "r-web", "action": "done"})
    assert r.status_code == 303
    assert s.read("shared", "r-web")["reminder"]["status"] == "done"
    assert s.read("shared", "r-web")["reminder"]["done_by"] == "owner"
    pg = c.get("/reminders").text
    assert "Reopen" in pg and "Nothing open." in pg
    r = c.post("/reminders/act", data={"ns": "shared", "name": "r-web", "action": "delete"})
    assert "CSRF" in r.text, "no token, no change"
    c.post("/reminders/act", data={"csrf": csrf_of(pg), "ns": "shared", "name": "r-web",
                                   "action": "delete"})
    assert not any(m["name"] == "r-web" for m in s.list()), "delete removes it for good"
    assert "The archive is empty." in c.get("/reminders").text
    # the version history of a record shows why each change was made
    s.write(content="a", description="noted", agent="claude", namespace="shared",
            name="noted", note="the reason for it")
    assert "the reason for it" in c.get("/memory?ns=shared&name=noted").text
    r = c.post("/reminders/act", data={"csrf": csrf_of(pg), "ns": "shared",
                                       "name": "noted", "action": "delete"})
    assert "is not a reminder" in r.text, "the page never purges an ordinary record"
    assert s.read("shared", "noted")["content"] == "a"
    print("reminders OK")

    # logout
    assert c.get("/logout").status_code == 405, "logout is POST-only"
    r = c.post("/logout", follow_redirects=False)
    assert r.status_code == 303
    assert c.get("/", follow_redirects=False).headers["location"] == "/login"
    print("logout OK")

    # Login throttling: five wrong passphrases are free, then even the RIGHT one is
    # refused until the wait is over, so a lucky guess during the wait tells nothing.
    def try_login(pw):
        tok = csrf_of(c.get("/login").text)
        return c.post("/login", data={"password": pw, "csrf": tok}, follow_redirects=False)
    webapp._login_fails.clear()
    for _ in range(webapp.LOGIN_FREE_ATTEMPTS):
        assert "Wrong passphrase" in try_login("wrong").text
    r = try_login("novehesloXY")
    assert r.status_code == 200 and "Too many wrong passphrases" in r.text, r.status_code
    webapp._login_fails["testclient"]["until"] = 0.0   # the wait has passed
    assert try_login("novehesloXY").status_code == 303
    assert "testclient" not in webapp._login_fails, "a good login resets the counter"
    c.post("/logout")
    # CSRF: a login POST without a token is refused, and an empty session token never matches
    r = c.post("/login", data={"password": "novehesloXY"}, follow_redirects=False)
    assert r.status_code == 200 and "CSRF" in r.text, "login without a CSRF token must fail"
    fresh = TestClient(webapp.app)
    r = fresh.post("/login", data={"password": "novehesloXY", "csrf": ""}, follow_redirects=False)
    assert r.status_code == 200, "empty token vs empty session must not match"
    print("login CSRF OK")
    print("login throttling OK")

# --- the backup warning -----------------------------------------------------------
#
# It is put on every page a signed-in user sees, so the two failure modes are equal and
# opposite: not warning when the backup has stopped, and warning when there is nothing
# wrong. The second one is what makes the first one dangerous later.
from datetime import datetime, timedelta, timezone   # noqa: E402

from ai_memory.features import export # noqa: E402
from ai_memory.web import i18n # noqa: E402

_now = datetime.now(timezone.utc)
_real_config = export.config


def _with_cfg(**kw):
    cfg = dict(export.DEFAULTS, enabled=True, folder="/somewhere")
    cfg.update(kw)
    webapp.export.config = lambda store: cfg


try:
    _with_cfg(last_run=(_now - timedelta(hours=2)).isoformat())
    assert webapp.backup_banner() == "", "a healthy backup must not put a banner on the page"

    _with_cfg(enabled=False, last_run=(_now - timedelta(days=90)).isoformat())
    assert webapp.backup_banner() == "", "an export switched off is not a warning"

    _with_cfg(last_run=(_now - timedelta(days=9)).isoformat())
    banner = webapp.backup_banner()
    assert "banner" in banner and "9 days" in banner, banner
    assert "/settings" in banner, "the warning must link to where it is fixed"

    i18n.set_lang("cs")
    assert "9 dní" in webapp.backup_banner(), webapp.backup_banner()
    i18n.set_lang("en")

    _with_cfg()
    assert "No backup has ever been taken" in webapp.backup_banner(), webapp.backup_banner()

    # A warning that can break the page it warns on is worse than no warning.
    webapp.export.config = lambda store: (_ for _ in ()).throw(RuntimeError("boom"))
    assert webapp.backup_banner() == "", "a failing check must degrade to silence"
    print("backup warning OK")
finally:
    webapp.export.config = _real_config

print("\nADMIN WEB OK")

# Stored timestamps are UTC; the admin web shows them in local time. Switching the
# zone needs time.tzset(), which exists only on POSIX; Windows CI skips the check.
if hasattr(time, "tzset"):
    _tz = os.environ.get("TZ")
    os.environ["TZ"] = "Europe/Prague"
    time.tzset()
    assert webapp.local_time("2026-10-26T20:29:50+00:00", seconds=True) == "2026-10-26 21:29:50"
    assert webapp.local_time("2026-07-01T10:00:00+00:00") == "2026-07-01 12:00", "summer time"
    if _tz is None:
        os.environ.pop("TZ")
    else:
        os.environ["TZ"] = _tz
    time.tzset()
assert webapp.local_time("") == "" and webapp.local_time("garbage") == "garbage"
# Every stored timestamp goes through local_time. The record page printed `created` as a
# raw UTC slice (13:53) next to `last ... at` in local time (14:53), and agent, attachment
# and verified times were raw too.
_src = open(webapp.__file__, encoding="utf-8").read()
for _raw in ("esc(a['created'][:", "esc((a.get('created')", "esc((m.get('created')", "esc(v[:16])"):
    assert _raw not in _src, f"raw UTC timestamp printed: {_raw}"
print("local time OK")

# colour rule: green = success, yellow = warning, red = error -- and every class used exists
assert ".warn{color:var(--warn)}" in webapp.CSS and "--warn:" in webapp.CSS
assert ".stale{color:var(--warn)}" in webapp.CSS, "a stale record is a warning, not an error"
assert "class=err>" not in open(webapp.__file__, encoding="utf-8").read(), "no such CSS class"
print("colour rule OK")

# "\\25b8" in a plain Python string is a control character and "b8", and the folders of the
# record list showed exactly that instead of an arrow
assert not re.search(r"[\x00-\x08\x0b-\x1f]", webapp.CSS), "a CSS escape needs a double backslash"
assert r'.treebranch>summary::before{content:"\25b8"' in webapp.CSS
assert r'.treebranch[open]>summary::before{content:"\25be"' in webapp.CSS
print("folder arrows OK")
