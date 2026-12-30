"""Take the README's screenshots again, from invented records.

    python docs/screenshots/make.py /path/to/chrome-headless-shell

Starts the admin web on a throw-away memory, without a login, and photographs it with a
headless Chromium. Needs ImageMagick (`magick`) for trimming and shrinking the files.
"""
import os
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
TMP = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ.update(AI_MEMORY_DATA_DIR=TMP.name, AI_MEMORY_CONFIG_DIR=TMP.name + "/config",
                  AI_MEMORY_DB=TMP.name + "/memory.db", TZ="Europe/Prague",
                  PYTHON_KEYRING_BACKEND="keyring.backends.fail.Keyring")

import uvicorn  # noqa: E402

from ai_memory.core import store as store_mod  # noqa: E402
from ai_memory.features import export  # noqa: E402
from ai_memory.web import webapp  # noqa: E402

PORT = 18123
clock = datetime(2026, 12, 14, 7, 12, tzinfo=timezone.utc)
store_mod._now = lambda: clock.isoformat()

AGENTS = {
    "claude-code": {"shared": "rw", "claude-code": "rw", "work": "rw"},
    "lm-studio": {"shared": "r", "lm-studio": "rw"},
    "gemini-cli": {"shared": "rw", "gemini-cli": "rw", "work": "none"},
    "home-assistant": {"household": "rw", "shared": "r"},
}

# (agent, namespace, name, type, tags, description, content, note), oldest first
RECORDS = [
    ("lm-studio", "lm-studio", "hardware-gpu", "reference", ["hardware"],
     "Workstation GPU: RTX 4070 Ti Super, 16 GB VRAM. 20B models in Q4 fit fully; 32B "
     "needs partial offload and runs at about 9 tokens/s.",
     "# GPU\n\nMeasured with a 4k context. Not used for films, see "
     "[[problem-jellyfin-transcoding]].\n", "measured on the workstation"),
    ("claude-code", "shared", "device-backup-nas", "device", ["hardware", "backup"],
     "Backup NAS in the hall closet: Synology DS224+, 2x8 TB SHR, at 10.0.0.20. Nightly "
     "Hyper Backup of the main server at 02:30, kept for 30 days.",
     "# Backup NAS\n\n## Schedule\nEvery night at 02:30. Its place: [[reference-home-network]].\n", "new NAS in service"),
    ("claude-code", "shared", "reference-home-network", "reference", ["network"],
     "Home network map: router 10.0.0.1, main server 10.0.0.10, backup NAS 10.0.0.20, IoT "
     "VLAN 30 (10.0.30.0/24) without internet access.",
     "# Home network\n\nThe NAS: [[device-backup-nas]]. The proxy: [[decision-reverse-proxy-caddy]].\n", "map after adding the IoT VLAN"),
    ("claude-code", "work", "project-quarterly-report", "project", ["development"],
     "Quarterly report generator: Python script that builds the PDF from the CSV exports. "
     "Q3 done; Q4 waits for the December export.",
     "# Quarterly report\n\n## State\nQ3 sent. The exports are kept on the [[device-backup-nas]].\n", "Q3 finished"),
    ("claude-code", "claude-code", "setup-session-hooks", "reference", ["development"],
     "How Claude Code is wired to this memory on the workstation: MCP entry in "
     "~/.claude.json, a SessionStart hook that warns when the memory is locked.",
     "# Session hooks\n\nOne hook, run at every start. How to answer: [[feedback-short-answers]].\n", "hook works after a reboot"),
    ("home-assistant", "household", "routine-waste-collection", "reference", ["household"],
     "Bins: mixed waste every Tuesday, plastic every other Thursday (even weeks), paper on "
     "the first Monday of the month.", "# Bins\n\nOut by 6:00.\n", "new schedule from the town"),
    ("home-assistant", "household", "routine-heating-schedule", "reference", ["household"],
     "Heating: 21 °C from 06:00 to 22:00 on workdays, 19 °C at night; living room 1 °C "
     "warmer on weekends.", "# Heating\n\nWinter schedule. The other routine: [[routine-waste-collection]].\n", "winter schedule"),
    ("gemini-cli", "shared", "feedback-short-answers", "feedback", ["decision"],
     "Owner's preference: short answers first, details on request. Commands as plain text "
     "that can be pasted line by line.", "# Short answers\n\nAsked for twice.\n",
     "asked for it again"),
    ("claude-code", "shared", "project-garden-irrigation", "project", ["hardware", "household"],
     "Garden irrigation on an ESP32 with ESPHome: 4 valves, soil moisture sensor, skips "
     "watering after rain. Running since 2026-06-14.",
     "# Irrigation\n\n## Parts\nESP32, 4 valves, in the IoT part of the "
     "[[reference-home-network]].\n", "closed for the winter"),
    ("gemini-cli", "shared", "problem-jellyfin-transcoding", "problem", ["media", "hardware"],
     "Jellyfin stutters on 4K HDR, 1080p is fine. Cause not known yet.",
     "4K HDR films stuttered in Jellyfin on the TV, 1080p was fine.\n",
     "symptom recorded, cause not known yet"),
    ("claude-code", "shared", "decision-reverse-proxy-caddy", "decision", ["network", "decision"],
     "All web services go through Caddy on the main server (decided 2026-10-02): automatic "
     "certificates with a DNS challenge, one place for access rules.",
     "# Caddy\n\nSee [[reference-home-network]].\n", "why not one proxy per service"),
]
SOLVED = ("SOLVED 2026-12-15: Jellyfin stuttered on 4K HDR because it transcoded on the CPU. "
          "Fix: /dev/dri passed into the container and Intel QSV with tone mapping.")
SOLVED_TEXT = """4K HDR films stuttered in Jellyfin on the TV, 1080p was fine.

## Symptom
CPU at 100 % during playback, the dashboard showed transcoding without hardware acceleration.

## Cause
The container had no access to the iGPU, so Jellyfin fell back to software transcoding.

## Fix
- `devices: [/dev/dri:/dev/dri]` in the compose file, the container user added to group `render`
- Dashboard > Playback > Transcoding: Intel QuickSync, tone mapping on

Tested 2026-12-15 on three 4K HDR films: CPU about 15 %, no stutter.
Jellyfin is reached through Caddy, see [[decision-reverse-proxy-caddy]].
"""


def fill() -> None:
    global clock
    s = webapp.STORE = store_mod.SecureStore(TMP.name + "/memory.db", "only-for-screenshots")
    for name, perms in AGENTS.items():
        s.add_agent(name, perms)
    for agent, ns, name, kind, tags, description, content, note in RECORDS:
        clock += timedelta(hours=3, minutes=17)
        s.write(content=content, description=description, agent=agent, namespace=ns, name=name,
                type=kind, tags=tags, note=note, _trusted=True)
    clock += timedelta(hours=2, minutes=5)
    s.update(namespace="shared", name="problem-jellyfin-transcoding", agent="claude-code",
             content=SOLVED_TEXT, description=SOLVED,
             note="fixed: hardware transcoding on, tested on three 4K films")
    s.set_settings(export.SETTINGS_KEY, {"enabled": True, "dest": TMP.name, "interval_hours": 24,
                                         "last_run": clock.isoformat(),
                                         "last_token": s.change_token()})


RESET_VIEW = b"""<script>setTimeout(function () {
  document.querySelector('#g-reset, #lg-reset').click();
}, 9000)</script>"""


def serve() -> None:
    webapp.authed = lambda request: True
    webapp.backup_banner = lambda: ""
    app = webapp.make_app(webapp.STORE)

    async def themed(scope, receive, send):  # ?theme=dark stands in for the cookie
        if scope["type"] == "http":
            theme = b"dark" if b"theme=dark" in scope["query_string"] else b"light"
            scope = {**scope, "headers": [*scope["headers"], (b"cookie", b"aimem_theme=" + theme)]}
        if scope.get("path") not in ("/graph", "/memory"):
            return await app(scope, receive, send)

        # The graph keeps moving after it has fitted itself to the window: once it has settled,
        # press Reset view, as a person would.
        async def with_click(message):
            if message["type"] == "http.response.start":
                message = {**message, "headers": [h for h in message["headers"] if h[0].lower()
                                                  not in (b"content-length", b"content-security-policy")]}
            elif message["type"] == "http.response.body" and not message.get("more_body"):
                message = {**message, "body": message.get("body", b"") + RESET_VIEW}
            await send(message)
        await app(scope, receive, with_click)

    threading.Thread(target=uvicorn.Server(uvicorn.Config(
        themed, host="127.0.0.1", port=PORT, log_level="error")).run, daemon=True).start()
    time.sleep(1.5)


def shoot(browser: str, name: str, path: str, height: int, trim: bool = True) -> None:
    raw = f"{TMP.name}/{name}.png"
    subprocess.run([browser, "--headless", "--hide-scrollbars", "--force-device-scale-factor=2",
                    "--virtual-time-budget=12000",  # the graph needs a moment to settle
                    f"--window-size=1280,{height}", f"--screenshot={raw}",
                    f"http://127.0.0.1:{PORT}{path}"], check=True, capture_output=True)
    edge = ["-define", "trim:edges=south", "-trim", "+repage", "-gravity", "South",
            "-background", "%[pixel:p{0,h-1}]", "-splice", "0x64"] if trim else []
    subprocess.run(["magick", raw, *edge, "+dither", "-colors", "255", f"PNG8:{HERE / name}.png"], check=True)


if __name__ == "__main__":
    fill()
    serve()
    chrome = sys.argv[1]
    record = "/memory?ns=shared&name=problem-jellyfin-transcoding"
    shoot(chrome, "overview", "/", 1400)
    shoot(chrome, "records", "/memories", 1600)
    shoot(chrome, "records-dark", "/memories?theme=dark", 1600)
    shoot(chrome, "agents", "/agents", 1500)
    shoot(chrome, "record-history", record, 3600)
    shoot(chrome, "graph", "/graph?focus_ns=shared&focus_name=reference-home-network&depth=2", 900, trim=False)
    shoot(chrome, "ai-instructions", "/instructions", 760, trim=False)
