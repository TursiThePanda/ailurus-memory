"""Files from agents on other computers (server/transfer.py), and who counts as being on
this machine (server/netconf.py). Every check here tries to get around one safeguard, over
a real server on localhost; "another computer" is a request through a trusted proxy.
"""
import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import http.client
import json
import os
import shlex
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from unittest import mock

import uvicorn

from ai_memory.core.store import SecureStore, clean_filename
from ai_memory.server import app, netconf, server, transfer

failed = []
LAPTOP, OTHER = "192.168.7.7", "192.168.7.8"


def check(label, ok, detail=""):
    print(("  ok   " if ok else "  FAIL ") + label + (f"  -- {detail!a}" if detail and not ok else ""))
    if not ok:
        failed.append(label)


def request(method, path, body=None, headers=None, ip=LAPTOP):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=20)
    h = {"Host": "memory.example.org", **(headers or {})}
    if ip:
        h["X-Forwarded-For"] = ip
    try:
        # In one piece: a refusal closes the connection, and a body sent after that would
        # cost us the answer on some systems
        c.connect()
        parts, c.send = [], lambda data: parts.append(data)
        c.request(method, path, body=body, headers=h)
        c.sock.sendall(b"".join(parts))
        r = c.getresponse()
        return r.status, r.read().decode("utf-8", "replace"), dict(r.getheaders())
    finally:
        c.close()


class Agent:
    def __init__(self, key, ip=LAPTOP, **headers):
        self.ip = ip
        self.h = {"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                  "Accept": "application/json, text/event-stream", **headers}
        _, _, got = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                            "clientInfo": {"name": "t", "version": "1"}})
        self.h["mcp-session-id"] = {k.lower(): v for k, v in got.items()}["mcp-session-id"]

    def rpc(self, method, params, headers=None):
        return request("POST", "/mcp", json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}),
            {**self.h, **(headers or {})}, self.ip)

    def files(self, name="rec", ns="shared", headers=None, **args):
        """(answer, None) or (None, error)"""
        _, text, _ = self.rpc("tools/call", {"name": "memory_attachments", "arguments": {
            "namespace": ns, "name": name, **args}}, headers)
        data = next((x[6:] for x in text.splitlines() if x.startswith("data: ")), text)
        res = json.loads(data)["result"]
        out = res["content"][0]["text"] if res["content"] else ""
        return (None, out) if res.get("isError") else (json.loads(out), None)

    def link(self, **args):
        out, err = self.files(**{"add": "/home/me/report.md", **args})
        assert out, err
        return out["url"].split("example.org", 1)[1]


def raw(head, body=b"", wait=True):
    s = socket.create_connection(("127.0.0.1", PORT), timeout=20)
    s.sendall(head.replace("\n", "\r\n").encode() + b"\r\n" + body)
    if not wait:
        s.close()
        return b""
    got = s.recv(4000)
    s.close()
    return got


def put_head(path, length):
    return (f"PUT {path} HTTP/1.1\nHost: memory.example.org\nX-Forwarded-For: {LAPTOP}\n"
            f"{length}")


def names(s, name="rec"):
    return [a["filename"] for a in s.attachments("shared", name)]


def setup(s, **cfg):
    netconf.save(s, **{"bind": netconf.LOCAL, "trusted_proxies": ["127.0.0.1/32"],
                       "public_url": "", "link_any_ip": False,
                       "allowed_hosts": ["memory.example.org"], "local_paths": None, **cfg})


def rules():
    """Who is on this machine, and who may open the admin web: no server needed."""
    d = netconf.defaults()
    via = {"x-forwarded-for": "203.0.113.9"}
    strict = {**d, "trusted_proxies": ["127.0.0.1/32"]}
    check("admin: the machine itself gets in",
          netconf.admin_refusal({**d, "admin_allow": ["10.9.9.9/32"]}, "127.0.0.1", "127.0.0.1", {}) is None)
    check("admin: an outside visitor of a proxy on this machine does not",
          netconf.admin_refusal(strict, "127.0.0.1", "203.0.113.9", via) is not None)
    check("admin: an allowed one does",
          netconf.admin_refusal(strict, "127.0.0.1", "192.168.1.5", {"x-forwarded-for": "192.168.1.5"}) is None)
    for h in (via, {"forwarded": "for=x"}, {"via": "1.1 x"}, {"x-real-ip": "1.2.3.4"}, {"x-forwarded-proto": "https"}):
        check(f"admin: nobody through a proxy that is not trusted ({next(iter(h))})",
              netconf.admin_refusal(d, "127.0.0.1", "127.0.0.1", h) is not None)
    check("admin: a trusted proxy that hides the address is refused",
          netconf.admin_refusal(strict, "127.0.0.1", "127.0.0.1", {"x-real-ip": "1.2.3.4"}) is not None)
    check("MCP: the address list holds behind such a proxy",
          netconf.mcp_refusal({**d, "mcp_allow": ["10.0.0.0/8"]}, "127.0.0.1", via) is not None)

    check("paths: on while only this machine can connect", netconf.local_paths(d))
    for c in ({"bind": "0.0.0.0"}, {"trusted_proxies": ["10.0.0.1/32"]}, {"allowed_hosts": ["m.example.org"]},
              {"local_paths": False}):
        check(f"paths: off with {c}", not netconf.local_paths({**d, **c}))
    check("paths: the owner can turn them on", netconf.local_paths({**d, "bind": "0.0.0.0", "local_paths": True}))

    def base(cfg, **kw):
        try:
            return netconf.link_base({**d, **cfg}, **{"scheme": "https", "host": None, "client": LAPTOP,
                                                      "proxied": False, "fwd": False, **kw})
        except ValueError:
            return None
    one, two = {"allowed_hosts": ["m.example.org"]}, {"allowed_hosts": ["m.example.org", "n.example.org"]}
    check("link: the allowed name the agent used", base(one, host="m.example.org") == "https://m.example.org")
    check("link: not a name that is not allowed", base(one, host="evil.example.net") is None)
    check("link: not a name with something in it",
          all(base({"allowed_hosts": ["*"]}, host=h) is None
              for h in ('a"; rm -rf ~; "', "a$(id)", "a/b", "u@evil", "a b", "a\nb", "")))
    check("link: no localhost for an agent elsewhere", base(one, host="127.0.0.1:8080") is None)
    check("link: behind a proxy the only allowed name",
          base(one, host="127.0.0.1:8080", proxied=True, fwd=True) == "https://m.example.org")
    check("link: two names are a guess, so none",
          base(two, host="127.0.0.1:8080", proxied=True, fwd=True) is None)
    check("link: what the owner set goes first",
          base({**one, "public_url": "https://x.example.org:8443"}, host="m.example.org") == "https://x.example.org:8443")
    for bad in ("x.example.org", "ftp://x", "https://x/path", 'https://x"; id', "https://u@x", "https://$(id)", "https://x y"):
        try:
            netconf.parse_public_url(bad)
            check(f"public address refused: {bad}", False)
        except ValueError:
            pass
    check("public address: an origin is fine", netconf.parse_public_url(" https://x.example.org:8443/ ") == "https://x.example.org:8443")


def file_names():
    for given, want in (("../../etc/passwd", "passwd"), ("..\\..\\x.bat", "x.bat"), ("C:\\a\\b.txt", "b.txt"),
                        ("con.txt", "_con.txt"), ("-rf", "rf"), ("a\u202egpj.exe", "agpj.exe"), ("a\r\nb.txt", "ab.txt"),
                        ("..", "file"), ("", "file"), ("Zpráva č. 1.md", "Zpráva č. 1.md"), ("x. . ", "x"), ("$(id)`id`.png", "_(id)_id_.png")):
        check(f"name {given!a}", clean_filename(given) == want, clean_filename(given))
    check("a long name keeps its ending", clean_filename("ž" * 300 + ".md").endswith("ž.md")
          and len(clean_filename("ž" * 300 + ".md").encode()) <= 200)


def holes(s, key, secret):
    """An agent that only looks as if it were on this machine."""
    setup(s, trusted_proxies=[])  # a tunnel nobody told the server about
    here = Agent(key, ip=None, Host="127.0.0.1")
    out, err = here.files(add=secret)
    check("through a tunnel, no header: the server's file is not attached",
          out and out.get("attached") is False and names(s) == [], err)
    out, err = here.files(get="x", save_to=secret + ".new")
    check("...and nothing is written", err and not os.path.exists(secret + ".new"))
    setup(s, allowed_hosts=[], trusted_proxies=[])
    out, err = here.files(add=secret)
    check("with the memory on this machine only, a path works", out and names(s) == ["secret.txt"], err)
    out, _ = here.files(add=secret, headers={"X-Forwarded-For": "1.2.3.4"})
    check("...but not with a forwarding header", not out or out.get("attached") is False)
    s.detach("shared", "rec", s.attachments("shared", "rec")[0]["id"], agent="user")
    setup(s)
    check("the login page is closed to an outside visitor of the proxy",
          request("GET", "/login", ip="203.0.113.9")[0] == 403)
    check("...and open to one from the LAN", request("GET", "/login")[0] == 200)


def one_use(s, a):
    url = a.link(description="a report")
    check("nothing is attached before the file comes", names(s) == [])
    for m in ("GET", "HEAD", "POST", "DELETE"):
        check(f"{m} does nothing", request(m, url)[0] in (404, 405))
    code, text, h = request("PUT", url, b"# hello")
    check("the file arrives", code == 201 and names(s) == ["report.md"], text)
    meta = s.attachments("shared", "rec")[0]
    check("...as the agent's, with its description",
          meta["author"] == "laptop" and meta["description"] == "a report", meta)
    check("...and the answer is not kept", h.get("cache-control") == "no-store")
    check("the link works once", request("PUT", url, b"again")[0] == 404 and len(names(s)) == 1)

    url, got = a.link(), []
    ts = [threading.Thread(target=lambda: got.append(request("PUT", url, b"x" * 1000)[0])) for _ in range(30)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    check("30 at the same time: one gets in", got.count(201) == 1 and len(names(s)) == 2, got)

    url = a.link()
    raw(put_head(url, "Content-Length: 1000\n"), b"half", wait=False)
    time.sleep(0.5)
    check("a transfer that broke off uses the link up",
          request("PUT", url, b"x")[0] == 404 and len(names(s)) == 2)


def limits(s, a):
    was, transfer.MAX_ATTACHMENT_MB = transfer.MAX_ATTACHMENT_MB, 0.001
    size = transfer.max_bytes()
    try:
        url = a.link()
        check("too large is refused by what it says", request("PUT", url, b"x" * (size + 1))[0] == 413)
        check("no size is refused", b" 411 " in raw(put_head(url, "Transfer-Encoding: chunked\n"), b"1\r\nx\r\n0\r\n\r\n"))
        for bad in ("-1", "1e3", "²"):
            check(f"a size of {bad} is refused",
                  raw(put_head(url, f"Content-Length: {bad}\n"), b"x").split(b" ")[1] in (b"400", b"411"))
        check("these did not use the link up, and the limit itself fits", request("PUT", url, b"x" * size)[0] == 201)
    finally:
        transfer.MAX_ATTACHMENT_MB = was
    check("no link, no reading: a huge upload ends at once",
          b" 404 " in raw(put_head("/mcp/files/nonsense", "Content-Length: 99999999999\n")))

    was, transfer.DEADLINE = transfer.DEADLINE, 1
    slow, got = [a.link() for _ in range(transfer.AT_ONCE_EACH)], []
    try:
        ts = [threading.Thread(target=lambda u=u: got.append(raw(put_head(u, "Content-Length: 10\n"), b"x"))) for u in slow]
        [t.start() for t in ts]
        time.sleep(0.4)
        url = a.link()
        code = request("PUT", url, b"x")[0]
        check("more than a few at once have to wait", code == 503, code)
        check("the server answers meanwhile", request("GET", "/healthz")[0] == 200)
        [t.join() for t in ts]
        check("a slow transfer is ended", all(b" 408 " in g for g in got), got)
        FILES._running += ["others"] * transfer.AT_ONCE
        check("...and who has none running waits when the others take all places", request("PUT", url, b"x")[0] == 503)
        FILES._running.clear()
        check("...its place is free again, and who waited can use the link", request("PUT", url, b"x")[0] == 201)
    finally:
        transfer.DEADLINE = was


def rights(s, a, key):
    count = len(names(s))
    url = a.link()
    check("from another address the link does not work", request("PUT", url, b"x", ip=OTHER)[0] == 403)
    check("...and is not used up by that", request("PUT", url, b"x")[0] == 201)
    url = a.link()
    setup(s, link_any_ip=True)
    check("...unless the owner allowed it", request("PUT", url, b"x", ip=OTHER)[0] == 201)
    setup(s)
    count += 2

    url = a.link()
    s.set_permission("laptop", "shared", "r")
    check("the right to write taken away: refused", request("PUT", url, b"x")[0] == 403)
    check("...and no new link", a.files(add="/x")[1])
    s.set_permission("laptop", "shared", "rw")

    # The right goes while the file is on its way
    url = a.link()
    c = socket.create_connection(("127.0.0.1", PORT), timeout=20)
    c.sendall((put_head(url, "Content-Length: 2\n")).replace("\n", "\r\n").encode() + b"\r\nx")
    time.sleep(0.4)
    s.set_permission("laptop", "shared", "r")
    c.sendall(b"y")
    check("...also in the middle of a transfer", b" 403 " in c.recv(4000))
    c.close()
    s.set_permission("laptop", "shared", "rw")

    s.write(content="x", description="x", agent="user", namespace="shared", name="gone")
    url, url2 = a.link(name="gone"), a.link(name="gone")
    s.update(namespace="shared", name="gone", agent="user", share=["someone"], _set_share=True, _trusted=True)
    check("the record hidden from the agent: refused", request("PUT", url, b"x")[0] in (403, 404))
    check("...and no link to it", a.files(name="gone", add="/x")[1])
    s.delete("shared", "gone", agent="user", _trusted=True)
    check("the record deleted: refused", request("PUT", url2, b"x")[0] == 404)
    check("no link to a record that does not exist", a.files(name="nothing", add="/x")[1])
    check("no link into another namespace", a.files(ns="private", name="rec", add="/x")[1])

    url = a.link()
    new = s.rotate_key("laptop")
    check("a new key makes the link void", request("PUT", url, b"x")[0] == 403)
    a = Agent(new)
    url = a.link()
    s.remove_agent("laptop")
    check("so does removing the agent", request("PUT", url, b"x")[0] == 403)
    s.add_agent("laptop", {"*": "rw"})
    check("...also with another one of that name", request("PUT", url, b"x")[0] == 404)
    check("nothing of all that was attached", len(names(s)) == count, names(s))


PICTURE = b"\x89PNG\r\n\x1a\n\x00\xff"


def put(s, data, name="rec", filename="photo.png", mime="image/png", ns="shared"):
    return s.attach(ns, name, data=data, filename=filename, agent="user", mime=mime, description="")["id"]


def fetch(url, ip=LAPTOP, method="GET"):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=20)
    try:
        c.request(method, url, headers={"Host": "memory.example.org", "X-Forwarded-For": ip})
        r = c.getresponse()
        return r.status, r.read(), {k.lower(): v for k, v in r.getheaders()}
    finally:
        c.close()


def until(what, seconds=10):
    end = time.monotonic() + seconds
    while not what() and time.monotonic() < end:
        time.sleep(0.05)
    return what()


def reading(s, a):
    """The other direction: a file that is not text, by a link that hands it out once."""
    def link(att, **args):
        out, err = a.files(get=att, **args)
        assert out, err
        return out["url"].split("example.org", 1)[1]
    server.TICKETS._open.clear()

    def command(att):
        out, _ = a.files(get=att)
        return out["command"].replace(out["url"], "URL")
    with mock.patch("ai_memory.core.store.clean_filename", lambda n: n):  # kept before 1.14
        for evil, ending in (('$(id)";rm -rf ~.png', ".png"), ("x.$(id)", ""), ("x.p`id`", ""), ("x.png\n", ""),
                             ("CLAUDE.md", ".md"), (".bashrc", ".bashrc"), ("x.aaaaaaaaa", ""), ("x.JPG", ".jpg"), ("", "")):
            att = put(s, PICTURE, filename=evil)
            check(f"read: of the name {evil!a} only a plain ending is in the command",
                  command(att) == f'curl -f -g -sS -o "{att}{ending}" "URL"', command(att))
    server.TICKETS._open.clear()
    att = put(s, PICTURE)
    out, _ = a.files(get=att)
    check("read: no key in the answer", a.h["Authorization"][7:] not in json.dumps(out))
    url, count = out["url"].split("example.org", 1)[1], len(names(s))
    check("read: nothing can be sent to it", request("PUT", url, b"x")[0] == 404 and len(names(s)) == count)
    for m in ("HEAD", "POST", "DELETE"):
        code = fetch(url, method=m)[0]
        check(f"read: {m} does nothing", code in (404, 405), code)
    check("read: from another address it does not work", fetch(url, ip=OTHER)[0] == 403)
    setup(s, link_any_ip=True)
    check("...also when the owner allows that for uploads", fetch(url, ip=OTHER)[0] == 403)
    setup(s)
    code, data, h = fetch(url)
    check("read: none of that used it up, and the file is whole", code == 200 and data == PICTURE, code)
    check("read: it works once", fetch(url)[0] == 404)
    up = a.link()
    check("read: a link to send a file hands nothing out", fetch(up)[0] == 404 and request("PUT", up, b"x")[0] == 201)

    att = put(s, b"<script>alert(1)</script>" * 10_000, filename="x.html", mime="text/html\r\nX-Bad: 1")
    _, data, h = fetch(link(att))
    check("read: a page is not a page for a browser",
          h["content-type"] == "application/octet-stream" and h["content-disposition"] == "attachment"
          and h["x-content-type-options"] == "nosniff" and "sandbox" in h["content-security-policy"]
          and h["cache-control"] == "no-store" and "x-bad" not in h, h)

    att, got = put(s, PICTURE * 1000), []
    url = link(att)
    ts = [threading.Thread(target=lambda: got.append(fetch(url)[0])) for _ in range(30)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    check("read: 30 at the same time, one gets it", got.count(200) == 1, got)

    # Who may have it is looked at when the link is used
    url = link(att)
    s.set_permission("laptop", "shared", "none")
    check("read: the right taken away", fetch(url)[0] == 403)
    check("...and no new link", a.files(get=att)[1])
    s.set_permission("laptop", "shared", "r")
    check("read: the right to read is enough", fetch(link(att))[0] == 200)
    s.set_permission("laptop", "shared", "rw")
    s.write(content="x", description="x", agent="user", namespace="shared", name="mine")
    hidden = put(s, PICTURE, name="mine")
    check("read: not as a file of another record", a.files(get=hidden)[1])
    urls = [link(hidden, name="mine") for _ in range(3)]
    s.update(namespace="shared", name="mine", agent="user", share=["someone"], _set_share=True, _trusted=True)
    check("read: the record hidden from the agent", fetch(urls[0])[0] in (403, 404) and a.files(name="mine", get=hidden)[1])
    s.update(namespace="shared", name="mine", agent="user", share=None, _set_share=True, _trusted=True)
    s.detach("shared", "mine", hidden, agent="user")
    check("read: the file removed", fetch(urls[1])[0] == 404)
    s.delete("shared", "mine", agent="user", _trusted=True)
    check("read: the record deleted", fetch(urls[2])[0] == 404)
    private = put(s, PICTURE, ns="private")
    check("read: another namespace, while the agent may read it", fetch(link(private, ns="private"))[0] == 200)
    url = link(private, ns="private")
    s.set_permission("laptop", "private", "none")
    check("read: ...and when it may not", fetch(url)[0] == 403 and a.files(ns="private", get=private)[1])

    # Who does not read must not keep the file in memory, nor the place
    big = put(s, os.urandom(1_000_000) * 20)
    was, transfer.DEADLINE = transfer.DEADLINE, 2
    other = Agent(s.add_agent("desktop", {"shared": "rw"}))
    ends, lazy = [link(big) for _ in range(transfer.AT_ONCE_EACH)], []
    try:
        for u in ends:
            c = socket.create_connection(("127.0.0.1", PORT), timeout=20)
            c.sendall(f"GET {u} HTTP/1.1\r\nHost: memory.example.org\r\nX-Forwarded-For: {LAPTOP}\r\n\r\n".encode())
            lazy.append(c)
        check("read: two who do not read hold the places", until(lambda: len(FILES._running) == transfer.AT_ONCE_EACH))
        url = link(att)
        check("...the next of this agent has to wait", fetch(url)[0] == 503)
        check("...another agent does not", request("PUT", other.link(), b"x")[0] == 201)
        check("...and the server answers", request("GET", "/healthz")[0] == 200)
        check("read: they are cut off", until(lambda: not FILES._running))
        total = 0
        while chunk := lazy[0].recv(1_000_000):
            total += len(chunk)
        check("...without the whole file", total < 20_000_000, total)
        check("...and who waited gets through", fetch(url)[0] == 200)
    finally:
        transfer.DEADLINE = was
        [c.close() for c in lazy]
    url = link(big)
    raw(f"GET {url} HTTP/1.1\nHost: memory.example.org\nX-Forwarded-For: {LAPTOP}\n", wait=False)
    check("read: broken off, the link is used up and the place free",
          until(lambda: server.TICKETS.look(url.rsplit("/", 1)[1]) is None) and until(lambda: not FILES._running))

    s.write(content="x", description="x", agent="user", namespace="shared", name="moving")
    gone = put(s, PICTURE, name="moving")
    url = link(gone, name="moving")
    s.move_attachments("shared", "moving", "private", "rec")
    check("read: the file moved to where the agent may not read", fetch(url)[0] == 404)

    def no(*a, **k):
        raise AssertionError("decrypted")
    with mock.patch.object(s, "attachment", no):
        check("read: a large file is not decrypted to make a link", a.files(get=big)[0])

    url = link(att)
    a = Agent(s.rotate_key("laptop"))
    check("read: a new key makes the link void", fetch(url)[0] == 403)
    url = link(att)
    s.remove_agent("laptop")
    check("read: so does removing the agent", fetch(url)[0] == 403)
    return Agent(s.add_agent("laptop", {"shared": "rw"}))


def caps(s, a):
    server.TICKETS._open.clear()
    urls = [a.link() for _ in range(transfer.PER_AGENT)]
    check("an agent can hold so many links and no more", a.files(add="/x")[1])
    for k, t in list(server.TICKETS._open.items()):
        server.TICKETS._open[k] = transfer.Ticket(**{**t.__dict__, "expires": time.monotonic() - 1})
    check("an expired link does not work", request("PUT", urls[0], b"x")[0] == 404)
    check("...and makes room", a.link())
    token = a.link().rsplit("/", 1)[1]
    check("the link itself is not kept", token not in repr(server.TICKETS._open))


def what_the_agent_sees(s, a, tmp):
    s.set_permission("laptop", "private", "none")
    evil = '/tmp/$(id)";`id`;rm -rf ~/{a,b}[1].md'
    out, _ = a.files(add=evil, headers={"X-Forwarded-Host": "evil.example.net", "Forwarded": "host=evil.example.net"})
    check("no file name in the command", out["command"].replace(out["url"], "URL") == 'curl -g -sS -T "FILE" "URL"')
    check("the address is not one a header made up", out["url"].startswith("http://memory.example.org/mcp/files/"), out["url"])
    check("no key in the answer", a.h["Authorization"][7:] not in json.dumps(out))

    os.makedirs(server._inbox(), exist_ok=True)
    with open(os.path.join(server._inbox(), "report.md"), "w") as fh:
        fh.write("somebody else's")
    check("a bare name is never the one in the inbox", a.files(add="report.md")[0]["attached"] is False)
    out, err = a.files(add="inbox/report.md")
    check("...that one has to be named", out and "sha256" in out, err)

    before = os.listdir(server.ATTACHMENT_OUT)
    out, err = a.files(get=out["id"])
    check("a text file is read as text", out and out["text"] == "somebody else's", err)
    check("...without a copy on the server", os.listdir(server.ATTACHMENT_OUT) == before and "path" not in out)
    for label, data in (("a picture", PICTURE), ("zeros", b"a\x00b"), ("a very long text", b"x" * (server.MAX_ATTACHMENT_TEXT + 1))):
        out, err = a.files(get=put(s, data))
        check(f"{label} is not poured into the conversation", out and out["downloaded"] is False and "text" not in out, err)
        check("...and no copy is left on the server", os.listdir(server.ATTACHMENT_OUT) == before and "path" not in out)

    curl = shutil.which("curl")
    if not curl:
        print("  skip  curl is not installed")
        return
    setup(s, public_url=f"http://127.0.0.1:{PORT}", link_any_ip=True)
    path = os.path.join(tmp, "my {a,b}[1] report.md")
    with open(path, "wb") as fh:
        fh.write(b"from curl\r\n" * 200_000)
    out, _ = a.files(add=path)
    cmd = [curl, "-g", "-sS", "-T", path, out["url"]]
    check("the command is the one tested here", out["command"] == f'curl -g -sS -T "FILE" "{out["url"]}"')
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    check("curl sends the file", '"sha256"' in r.stdout, r.stdout + r.stderr)
    check("...under its name", "my {a,b}[1] report.md" in names(s), names(s))
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    check("...and the second time says why not", "used already" in r.stdout, r.stdout + r.stderr)

    setup(s, public_url=f"http://127.0.0.1:{PORT}")
    a = Agent(s.rotate_key("laptop"), ip="127.0.0.1")  # curl comes from here
    att = put(s, PICTURE * 50_000)
    target = os.path.join(tmp, att + ".png")
    out, _ = a.files(get=att)
    cmd = shlex.split(out["command"])
    cmd[0] = curl
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=30, cwd=tmp)
    with open(target, "rb") as fh:
        check("curl fetches the file", fh.read() == PICTURE * 50_000, r.stderr)
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=30, cwd=tmp)
    with open(target, "rb") as fh:
        check("...and the second time fails and leaves the file alone",
              r.returncode and "404" in r.stderr and fh.read() == PICTURE * 50_000, r.stderr)


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    os.environ["AI_MEMORY_CONFIG_DIR"] = os.path.join(tmp, "config")
    server.ATTACHMENT_OUT = os.path.join(tmp, "att")
    rules()
    file_names()
    store = SecureStore(os.path.join(tmp, "m.db"), "pw-transfer-test")
    store.write(content="x", description="x", agent="user", namespace="shared", name="rec")
    store.write(content="x", description="x", agent="user", namespace="private", name="rec")
    key = store.add_agent("laptop", {"shared": "rw"})
    secret = os.path.join(tmp, "secret.txt")
    with open(secret, "w") as fh:
        fh.write("the server's own file")
    setup(store)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        PORT = sock.getsockname()[1]
    made, real = [], transfer.Endpoint
    transfer.Endpoint = lambda *a: made.append(real(*a)) or made[-1]
    the_app = app.build(store)
    transfer.Endpoint, FILES = real, made[0]
    srv = uvicorn.Server(uvicorn.Config(the_app, host="127.0.0.1", port=PORT, log_level="error",
                                        proxy_headers=False))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    while not srv.started:
        time.sleep(0.05)
    try:
        holes(store, key, secret)
        agent = Agent(key)
        one_use(store, agent)
        limits(store, agent)
        rights(store, agent, key)
        agent = Agent(store.rotate_key("laptop"))
        agent = reading(store, agent)
        caps(store, agent)
        server.TICKETS._open.clear()
        what_the_agent_sees(store, agent, tmp)
    finally:
        srv.should_exit = True
        thread.join(10)
        store.close()

if failed:
    raise SystemExit(f"{len(failed)} failed: {failed}")
print("transfer OK")
