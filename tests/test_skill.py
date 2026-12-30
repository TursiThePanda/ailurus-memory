"""The skill the server offers (features/skill.py): it fits the tools of this version, and
a client gets it over HTTP with a key.

When this fails after a tool was renamed, removed or lost an option, correct the text in
ai_memory/skills/memory-curation/SKILL.md; it is what agents work from.
"""
import asyncio
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("AI_MEMORY_DATA_DIR", tempfile.mkdtemp())
from ai_memory.core.store import SecureStore
from ai_memory.features import skill
from ai_memory.server import server

ok = True


def check(label: str, cond, detail="") -> None:
    global ok
    ok = ok and bool(cond)
    print(f"  {'OK  ' if cond else 'FAIL'} {label}" + (f"  {detail}" if detail and not cond else ""))


async def over_http(url: str, key: str) -> None:
    from mcp import Client
    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
    from mcp.extensions.skills.client import SkillsClientExtension

    def client(headers):
        http = create_mcp_http_client(headers=headers)
        return Client(streamable_http_client(url, http_client=http),
                      extensions=[SkillsClientExtension()])

    async with client({"Authorization": f"Bearer {key}"}) as c:
        api = c.extension(SkillsClientExtension)
        found = (await api.list_skills()).skills
        check("a client is offered this one skill",
              [x.uri for x in found] == [f"skill://{skill.NAME}/SKILL.md"], found)
        got = await api.read_file(found[0], "SKILL.md")
        check("and reads the text of this version", got.content == skill.FILE.read_bytes())
        check("the tools are offered as before",
              {t.name for t in (await c.list_tools()).tools} == offered.keys())
    try:
        async with client(None) as c:
            await c.extension(SkillsClientExtension).list_skills()
        check("without a key there is nothing", False)
    except BaseException:  # noqa: BLE001 -- anyio wraps the 401 in a group
        check("without a key there is nothing", True)


text = skill.FILE.read_text(encoding="utf-8")
offered = {t.name: set(t.input_schema["properties"])
           for t in asyncio.run(server.mcp.list_tools())}
options = set().union(*offered.values())

# --- the text and the tools ---
head = re.match(r"---\nname: (.+)\ndescription: (.+)\n---\n", text)
check("it has a name and a description", head and head[1] == skill.NAME == skill.FILE.parent.name)
check("the description fits the limit of 1024 characters", head and len(head[2]) <= 1024)
code = re.findall(r"`([^`\n]+)`", text)
named = set(re.findall(r"\b(?:memory|get)_[a-z_]+", text))
check("every tool it names is offered", named and named <= offered.keys(), named - offered.keys())
wrong = [f"{tool}({name})" for piece in code
         for tool, args in re.findall(r"\b(memory_[a-z_]+)\(([^)]*)\)", piece)
         for name in re.findall(r"(\w+)=", args) if name not in offered.get(tool, ())]
check("every option it gives to a tool exists there", not wrong, wrong)
source = Path(server.__file__).read_text(encoding="utf-8")
loose = {m[1] for c in code if (m := re.fullmatch(r"([a-z_]+)(=\S+)?", c))}
strange = {w for w in loose - named - options - {"shared"} if f'"{w}"' not in source}
check("every other name in it is an option or a field of a reply", not strange, strange)

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    s = SecureStore(os.path.join(tmp, "m.db"), "skill-test-passphrase")
    server.STORE = s
    key = s.add_agent("Bot")
    token = server.current_agent.set("Bot")
    try:
        server.memory_lint(severity="broken")
        server.memory_lint(overlaps=True)
        check("the calls to memory_lint work", True)
    finally:
        server.current_agent.reset(token)

    # --- over HTTP ---
    try:
        from mcp.extensions.skills.server import Skills  # noqa: F401
        library = True
    except ImportError:
        library = False
    if not library:
        check("without the library the server offers no skill and still starts",
              skill.extensions() == {} and offered)
        print("  (mcp older than 2.4: the rest was not run)")
    else:
        s.close()
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = str(free.getsockname()[1])
        env = {k: v for k, v in os.environ.items() if not k.startswith("AI_MEMORY_")}
        env |= {"AI_MEMORY_TLS": "off", "AI_MEMORY_DATA_DIR": tmp, "AI_MEMORY_DB": s.path,
                "AI_MEMORY_CONFIG_DIR": os.path.join(tmp, "config"),
                "AI_MEMORY_PASSPHRASE": "skill-test-passphrase",
                "TRANSPORT": "streamable-http", "HOST": "127.0.0.1", "PORT": port}
        proc = subprocess.Popen([sys.executable, "-m", "ai_memory.server.server"], env=env,
                                cwd=Path(__file__).resolve().parents[1],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(60):
                try:
                    socket.create_connection(("127.0.0.1", int(port)), timeout=0.5).close()
                    break
                except OSError:
                    time.sleep(0.25)
            asyncio.run(over_http(f"http://127.0.0.1:{port}/mcp", key))
        finally:
            proc.terminate()
            proc.wait(timeout=10)
    s.close()

print("\nSKILL OK" if ok else "\nSKILL FAILED")
sys.exit(0 if ok else 1)
