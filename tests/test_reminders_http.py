"""Reminders and the timeline over a REAL connection (HTTP, two agents, the ACL).

test_reminders.py and test_timeline.py call the tool functions directly. That cannot
show the three things that only exist on the wire: that the due block really is the
first thing in the `instructions` a client receives, that it is built for the agent who
connected (identity crosses from the auth middleware into the handshake), and that the
new parameters are optional in the published tool schemas -- three clients call these
tools with hand-built JSON and must keep working unchanged.
"""

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import asyncio
import contextlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from datetime import date, timedelta

from mcp import Client, ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
from ai_memory.core.store import SecureStore
from ai_memory.features import reminders

PORT = "8096"
URL = f"http://127.0.0.1:{PORT}/mcp"
PW = "throwaway-test-passphrase"
YESTERDAY = (date.today() - timedelta(days=1)).isoformat()


@contextlib.asynccontextmanager
async def connect(key: str):
    async with create_mcp_http_client(headers={"Authorization": f"Bearer {key}"}) as http:
        async with streamable_http_client(URL, http_client=http) as (r, w):
            async with ClientSession(r, w) as s:
                yield s


def payload(res):
    if res.structured_content is not None:
        d = res.structured_content
        return d.get("result", d) if isinstance(d, dict) else d
    return json.loads(res.content[0].text)


async def run(key_wide: str, key_narrow: str) -> bool:
    checks = []

    def check(label, cond):
        checks.append((label, bool(cond)))

    async with connect(key_wide) as s:
        first = (await s.initialize()).instructions or ""
        check("nothing due: the handshake starts with the protocol",
              first.startswith("Shared memory for multiple AI agents"))

        tools = {t.name: t.input_schema for t in (await s.list_tools()).tools}
        for tool, new in (("memory_write", ("note", "due", "about")),
                          ("memory_update", ("note", "due", "about", "done")),
                          ("memory_edit", ("note",)), ("memory_audit", ("group",))):
            props, required = tools[tool]["properties"], tools[tool].get("required", [])
            check(f"{tool}: new parameters are published and optional",
                  all(p in props and p not in required for p in new))
        check("no reminder tool was added (graph tools bring total to 23)",
              "memory_remind" not in tools and len(tools) == 23)

        made = payload(await s.call_tool("memory_write", {
            "content": "", "description": "Renew the certificate", "namespace": "shared",
            "name": "r-cert", "due": YESTERDAY, "note": "the user asked"}))
        check("an agent creates a reminder with the ordinary write",
              made["type"] == "reminder" and made["reminder"]["due"] == YESTERDAY)
        check("the reply says what the server made of the date, and hands it over",
              made["reminder_status"].startswith("WARNING")
              and made["reminders_due"]["items"][0]["name"] == "r-cert")
        payload(await s.call_tool("memory_write", {
            "content": "", "description": "Private chore", "namespace": "wide-ns",
            "name": "r-private", "due": YESTERDAY}))

        # the hand-built call config-sync makes: three arguments, nothing else
        res = await s.call_tool("memory_update", {
            "namespace": "shared", "name": "plain", "content": "new body\n\n## Part 01\nx"})
        out = payload(res)
        check("memory_update(namespace, name, content) is unchanged",
              not res.is_error and out["description"] == "a plain record"
              and out["type"] == "reference" and out["tags"] == ["cfg"])
        got = payload(await s.call_tool("memory_read", {
            "namespace": "shared", "name": "plain", "section": "Part 01"}))
        check("memory_read(section=) still returns head text plus the section",
              got["content"].startswith("new body") and "## Part 01" in got["content"]
              and "updated_by" in got and "author" in got and "reminders" not in got)
        listed = payload(await s.call_tool("memory_list", {"type": "reference"}))
        check("memory_list(type=) does not pick up reminders",
              [m["name"] for m in listed] == ["plain"])

        audit = payload(await s.call_tool("memory_audit", {"limit": 10}))
        row = next(a for a in audit if a["name"] == "plain")
        check("audit over the wire: what changed", row["changed"] == ["(intro)", "+ Part 01"])
        row = next(a for a in audit if a["name"] == "r-cert")
        check("audit over the wire: why", row["note"] == "the user asked")
        days = payload(await s.call_tool("memory_audit", {"group": "day"}))
        check("audit by day over the wire",
              len(days) == 1 and {r["name"] for r in days[0]["records"]} >=
              {"plain", "r-cert", "r-private"})

    async with connect(key_wide) as s:
        wide = (await s.initialize()).instructions or ""
    async with connect(key_narrow) as s:
        narrow = (await s.initialize()).instructions or ""
        res = await s.call_tool("memory_update", {
            "namespace": "shared", "name": "r-cert", "done": True})
        check("another agent finishes it", payload(res)["reminder"]["done_by"] == "narrow-ns")

    check("a due reminder is the first thing a connecting agent reads",
          wide.startswith("REMINDERS DUE (2)"))
    check("the protocol and the index still follow",
          "Shared memory for multiple AI agents" in wide and "INDEX: " in wide)
    check("each agent gets its own: narrow sees the shared one only",
          narrow.startswith("REMINDERS DUE (1)") and "r-cert" in narrow
          and "r-private" not in narrow)

    # The route newer clients use (Claude Code among them): `server/discover` instead
    # of the `initialize` result. Until 1.7.0 it returned the static text only.
    for key, who in ((key_wide, "wide"), (key_narrow, "narrow")):
        async with create_mcp_http_client(headers={"Authorization": f"Bearer {key}"}) as http:
            async with Client(streamable_http_client(URL, http_client=http), mode="auto") as c:
                seen = c.instructions or ""
        check(f"server/discover delivers the dynamic text too ({who})",
              "INDEX: " in seen and "Shared memory for multiple AI agents" in seen)
        if who == "wide":
            check("server/discover: a due reminder comes first",
                  seen.startswith("REMINDERS DUE") and "r-private" in seen)
        else:
            check("server/discover: built for the agent that asked",
                  "r-private" not in seen)

    async with connect(key_narrow) as s:
        after = (await s.initialize()).instructions or ""
    check("once finished it is gone from the next connection",
          after.startswith("Shared memory for multiple AI agents"))

    ok = True
    for label, good in checks:
        ok = ok and good
        print(f"  {'OK  ' if good else 'FAIL'} {label}")
    if not ok:
        print("\n--- instructions (wide) ---\n" + wide[:900])
    return ok


def main() -> None:
    tmp = tempfile.mkdtemp(prefix="aimem-reminders-")
    db = os.path.join(tmp, "memory.db")
    s = SecureStore(db, PW)
    key_wide = s.add_agent("wide-ns", {"wide-ns": "rw", "shared": "rw", "*": "r"})
    key_narrow = s.add_agent("narrow-ns", {"narrow-ns": "rw", "shared": "rw", "*": "none"})
    s.write(content="old body", description="a plain record", agent="wide-ns",
            namespace="shared", name="plain", type="reference", tags=["cfg"],
            new_tags=["cfg"])
    reminders.save_config(s, enabled=True, retention_days=180)
    s.db.close()

    seed = {k: v for k, v in os.environ.items()
            if (not k.startswith("AI_MEMORY_") or k == "AI_MEMORY_MODEL_DIR")
            and k not in ("HOST", "PORT")}
    env = {**seed, "AI_MEMORY_TLS": "off", "AI_MEMORY_HOST": "127.0.0.1",
           "AI_MEMORY_DATA_DIR": tmp, "AI_MEMORY_CONFIG_DIR": os.path.join(tmp, "config"),
           "AI_MEMORY_DB": db, "AI_MEMORY_PASSPHRASE": PW,
           "TRANSPORT": "streamable-http", "HOST": "127.0.0.1", "PORT": PORT}
    proc = subprocess.Popen([sys.executable, "-m", "ai_memory.server.server"], env=env,
                            cwd=_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(40):
            try:
                socket.create_connection(("127.0.0.1", int(PORT)), timeout=0.5).close()
                break
            except OSError:
                time.sleep(0.25)
        ok = asyncio.run(run(key_wide, key_narrow))
    finally:
        proc.terminate()
        proc.wait(timeout=5)

    print("\n" + ("REMINDERS OVER HTTP OK" if ok else "TEST FAILED"))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
