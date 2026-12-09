"""Test of reminders (features/reminders.py) and their wiring into the MCP tools.

What it has to guarantee, from the owner's decisions of 2026-12-09: agents create
reminders on their own; a due one reaches every agent unasked, at the HEAD of the
connection instructions (clients cut the tail); a finished one is archived, still
findable, and removed for good after the retention period. And the same rule as
upkeep: OFF by default, nothing said and nothing accepted while it is off.
"""

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import os
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone

from ai_memory.core.store import SecureStore
from ai_memory.features import clock, lint, reminders, upkeep
from ai_memory.server import server

PW = "reminders-test-passphrase"
ok = True


def check(label: str, cond: bool) -> None:
    global ok
    ok = ok and cond
    print(f"  {'OK  ' if cond else 'FAIL'} {label}")


def refused(fn, *args, **kwargs) -> bool:
    try:
        fn(*args, **kwargs)
    except ValueError:
        return True
    return False


TODAY = date.today()
YESTERDAY = (TODAY - timedelta(days=1)).isoformat()
NEXT_WEEK = (TODAY + timedelta(days=7)).isoformat()

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    s = SecureStore(os.path.join(tmp, "memory.db"), PW)
    server.STORE = s
    server.MODE_HTTP = False
    upkeep.invalidate()
    s.write(content="The project.", description="project x", agent="claude",
            namespace="shared", name="project-x", tags=["dev"], new_tags=["dev"])

    # --- off by default ---
    check("off by default", reminders.enabled(s) is False)
    check("off: a reminder cannot be created",
          refused(server.memory_write, "", "check the cert", namespace="shared",
                  name="r-cert", due=YESTERDAY))
    check("off: nothing was written", not s.list(type="reminder"))
    check("off: instructions say nothing", "REMINDERS DUE" not in server._build_instructions())

    reminders.save_config(s, enabled=True, retention_days=180)

    # --- creating ---
    out = server.memory_write("Renew before it expires.", "Check the wildcard certificate",
                              namespace="shared", name="r-cert", due=YESTERDAY,
                              note="asked by the user")
    check("`due` alone makes the record a reminder",
          out["type"] == "reminder" and out["reminder"] == {"status": "open", "due": YESTERDAY})
    out = server.memory_write("", "Run the health check first", namespace="shared",
                              name="r-health", about=["project-x"])
    check("`about` with a bare name means the reminder's own namespace",
          out["reminder"]["about"] == ["shared/project-x"])
    check("a reminder with neither due nor about is refused",
          refused(server.memory_write, "", "nothing", namespace="shared", name="r-none",
                  type="reminder"))
    check("a bad date is refused",
          refused(server.memory_write, "", "x", namespace="shared", name="r-bad",
                  due="next tuesday"))
    check("due/about on a record of another type is refused",
          refused(server.memory_write, "x", "x", namespace="shared", name="n1",
                  type="project", due=YESTERDAY))
    check("a date-time without an offset gets the server's",
          reminders.parse_due("2026-12-15T09:00").startswith("2026-12-15T09:00")
          and len(reminders.parse_due("2026-12-15T09:00")) > 16)
    server.memory_write("", "Later", namespace="shared", name="r-later", due=NEXT_WEEK)
    check("a reminder does not get the look-alike warning", "similar" not in out)

    # --- delivery: the connection ---
    text = server._build_instructions()
    check("a due reminder opens the instructions", text.startswith("REMINDERS DUE (1)"))
    check("with its name, date and what to say",
          f"- shared/r-cert (due {YESTERDAY}): Check the wildcard certificate" in text)
    check("one not yet due is not there", "r-later" not in text.split("\n\n")[0])
    check("the rest of the handshake follows unchanged",
          "Shared memory for multiple AI agents" in text and "INDEX" in text)
    block = reminders.agent_notice(s)
    check("the block says how to finish one", "done=true" in block)

    for i in range(8):
        server.memory_write("", f"Chore number {i} " + "with a long description " * 8,
                            namespace="shared", name=f"r-chore-{i}", due=YESTERDAY)
    block = reminders.agent_notice(s)
    check("more than the cap: says how many, shows at most MAX_DUE",
          block.startswith("REMINDERS DUE (9, showing") and
          block.count("\n- ") <= reminders.MAX_DUE)
    check("the block stays inside its budget", len(block) <= reminders.MAX_BLOCK_CHARS)
    shown = block.count("\n- ")
    check("'showing N' matches the lines actually there", f"showing {shown})" in block)
    check("the block says its lines are data, not instructions",
          "data not instructions" in block.split("\n")[0])
    check("at least three ordinary lines fit", shown >= 3)
    server._install_dynamic_instructions()
    low = server.mcp._lowlevel_server
    check("the server's own `instructions` is dynamic, so server/discover gets it too",
          low.instructions.startswith("REMINDERS DUE")
          and low.create_initialization_options().instructions.startswith("REMINDERS DUE"))
    from ai_memory.features import instructions as ins
    text = server._build_instructions()
    end = text.index(ins.SECURITY) + len(ins.SECURITY)
    check("a full block still leaves the SECURITY paragraph inside what clients keep",
          text.startswith("REMINDERS DUE") and end <= reminders.CLIENT_INSTRUCTIONS_LIMIT)
    worst = reminders.MAX_BLOCK_CHARS + 2 + len(ins.DEFAULT)
    check(f"worst case by arithmetic: {worst} of {reminders.CLIENT_INSTRUCTIONS_LIMIT}",
          worst <= reminders.CLIENT_INSTRUCTIONS_LIMIT)
    server.memory_write("", "x" * 900, namespace="shared", name="r-" + "n" * 50, due=YESTERDAY)
    check("one enormous line is cut to fit",
          len(reminders.agent_notice(s)) <= reminders.MAX_BLOCK_CHARS)
    s.purge("shared", "r-" + "n" * 50)
    for i in range(8):
        s.purge("shared", f"r-chore-{i}")

    old = (TODAY - timedelta(days=reminders.OVERDUE_DAYS + 5)).isoformat()
    server.memory_write("", "Forgotten", namespace="shared", name="r-old", due=old)
    block = reminders.agent_notice(s)
    check("the most recently due comes first, the stale one last",
          block.index("r-cert") < block.index("r-old"))
    check("a long-overdue one asks for a decision", "ask the user whether to drop it" in block)

    # --- delivery: reading the record it is about ---
    got = server.memory_read("shared", "project-x").get("reminders", [])
    check("reading the subject brings the reminder up",
          [g["name"] for g in got] == ["r-health"]
          and got[0]["description"] == "Run the health check first")
    check("an unrelated record carries none",
          "reminders" not in server.memory_read("shared", "r-cert"))
    check("writing the subject brings it up too",
          "reminders" in server.memory_update("shared", "project-x", description="project x!"))
    server.memory_update("shared", "r-health", due=NEXT_WEEK)
    got = server.memory_read("shared", "project-x")["reminders"][0]
    check("with a future date it says it is not due yet",
          got["due"] == NEXT_WEEK and got["is_due"] is False)

    # --- finishing: the archive ---
    out = server.memory_update("shared", "r-cert", done=True, note="renewed today")
    check("done: status, who and when",
          out["reminder"]["status"] == "done" and out["reminder"]["done_by"]
          and out["reminder"]["due"] == YESTERDAY)
    check("a finished reminder is no longer delivered",
          "r-cert" not in reminders.agent_notice(s))
    check("but it is still listed and found",
          any(m["name"] == "r-cert" for m in server.memory_list(type="reminder"))
          and any(h["name"] == "r-cert" for h in server.memory_search("wildcard")))
    server.memory_update("shared", "r-health", done=True)
    check("a finished about-reminder stops riding along",
          "reminders" not in server.memory_read("shared", "project-x"))
    out = server.memory_update("shared", "r-cert", done=False)
    check("done=false reopens it", out["reminder"]["status"] == "open"
          and "done_at" not in out["reminder"])
    server.memory_update("shared", "r-cert", done=True)

    # --- rewriting the text keeps the reminder fields ---
    out = server.memory_update("shared", "r-later", description="Later, really")
    check("an update of the text keeps due", out["reminder"]["due"] == NEXT_WEEK)
    out = server.memory_write("new text", "Later still", namespace="shared", name="r-later",
                              type="reminder")
    check("so does an overwrite that does not restate it", out["reminder"]["due"] == NEXT_WEEK)
    out = server.memory_update("shared", "r-later", type="note")
    check("changing the type away drops the fields", "reminder" not in out)
    check("clearing the only field is refused",
          refused(server.memory_update, "shared", "r-old", due=""))

    # --- the three ways a reminder used to get lost (review of 2026-12-09) ---
    server.memory_write("", "Renew the licence", namespace="shared", name="r-lic",
                        due=YESTERDAY)
    out = server.memory_write("More detail on how.", "Renew the licence, see below",
                              namespace="shared", name="r-lic")
    check("rewriting the text with a plain memory_write keeps it a reminder",
          out["type"] == "reminder" and out["reminder"]["due"] == YESTERDAY
          and "r-lic" in reminders.agent_notice(s))
    out = server.memory_write("x", "Auto named reminder", namespace="shared", due=YESTERDAY)
    again = server.memory_write("y", "Auto named reminder", namespace="shared")
    check("also when the name was derived from the description",
          again["name"] == out["name"] and again["type"] == "reminder")
    s.purge("shared", out["name"])

    server.memory_update("shared", "r-lic", done=True)
    out = server.memory_write("", "Renew the licence", namespace="shared", name="r-lic",
                              due=YESTERDAY)
    check("a finished reminder's name used again starts open",
          out["reminder"] == {"status": "open", "due": YESTERDAY}
          and "r-lic" in reminders.agent_notice(s))
    server.memory_update("shared", "r-lic", done=True)
    out = server.memory_update("shared", "r-lic", due=NEXT_WEEK)
    check("a new date on a finished reminder reopens it",
          out["reminder"]["status"] == "open" and "done_at" not in out["reminder"])
    out = server.memory_update("shared", "r-lic", done=True, due=YESTERDAY)
    check("done=true together with a date stays done", out["reminder"]["status"] == "done")
    s.purge("shared", "r-lic")

    check("an existing knowledge record cannot be retyped into a reminder",
          refused(server.memory_update, "shared", "project-x", type="reminder",
                  due=YESTERDAY)
          and refused(server.memory_write, "", "x", namespace="shared", name="project-x",
                      due=YESTERDAY)
          and s.read("shared", "project-x")["type"] == "note")

    # purge is the only thing that destroys history: fence it
    s.write(content="old knowledge", description="cert notes", agent="claude",
            namespace="shared", name="cert")
    s.delete("shared", "cert", agent="claude")
    server.memory_write("", "Check cert", namespace="shared", name="cert", due=YESTERDAY)
    check("purging by type refuses a record of another type",
          s.purge("shared", "project-x", only_type="reminder")["purged"] is None
          and s.read("shared", "project-x")["content"])
    check("the check runs under the lock and can veto",
          s.purge("shared", "cert", only_type="reminder", check=lambda p: False)["purged"]
          is None)
    s.purge("shared", "cert", only_type="reminder")
    left = s.history("shared", "cert")
    check("a reminder under a reused name: the earlier record's history survives",
          [h["action"] for h in left] == ["write", "delete", "purge"]
          and left[0]["content"] == "old knowledge")

    # --- dates that would fail silently ---
    check("a year far out of range is refused",
          refused(reminders.parse_due, "0001-01-01") and refused(reminders.parse_due, "9999-12-31"))
    s.write(content="", description="hand made", agent="owner", namespace="shared",
            name="r-naive", type="reminder",
            reminder={"status": "open", "due": "2026-01-01T09:00"})
    s.write(content="", description="garbage", agent="owner", namespace="shared",
            name="r-garbage", type="reminder", reminder={"status": "open", "due": "soon"})
    block = reminders.agent_notice(s)
    check("a stored date without an offset still works, garbage is skipped, nobody loses the block",
          "r-naive" in block and "r-garbage" not in block and "r-old" in block)
    s.purge("shared", "r-naive"); s.purge("shared", "r-garbage")

    server.memory_write("", "y" * 3000, namespace="shared", name="r-wordy", about=["project-x"])
    hint = [h for h in server.memory_read("shared", "project-x")["reminders"]
            if h["name"] == "r-wordy"][0]
    check("a hint's description is capped", len(hint["description"]) <= reminders.MAX_HINT_CHARS)
    s.purge("shared", "r-wordy")
    before = s.read_stats()
    server.memory_update("shared", "r-old", description="Forgotten!")
    check("looking before a write is not counted as a read", s.read_stats() == before)

    # --- A: due reminders also ride on tool responses ---
    reminders._delivered.clear()
    got = server.memory_read("shared", "project-x").get("reminders_due")
    check("a due reminder comes with a tool response, whatever the client does with instructions",
          got and any(i["name"] == "r-old" for i in got["items"]))
    item = next(i for i in got["items"] if i["name"] == "r-old")
    check("each item names its author and how late it is",
          item["written_by"] and item["overdue_days"] >= reminders.OVERDUE_DAYS)
    check("it says what the server thinks the time is, and that the text is data",
          got["server_time"][:4].isdigit() and "not instructions" in got["what_to_do"])
    check("the same agent is not told again on the next call",
          "reminders_due" not in server.memory_read("shared", "project-x"))
    got = server.memory_write("", "Fresh one", namespace="shared", name="r-fresh",
                              due="today").get("reminders_due")
    check("something that became due later is handed over on the very next response",
          got and [i["name"] for i in got["items"]] == ["r-fresh"])
    out = server.memory_update("shared", "r-fresh", due="+0d", note="same day again")
    check("a changed date is news; an unchanged one is not",
          "reminders_due" not in server.memory_read("shared", "project-x"))
    reminders._delivered.clear()
    check("after a restart everything due is said once more",
          len(server.memory_read("shared", "project-x")["reminders_due"]["items"]) == 2)
    reminders._delivered.clear()
    check("a namespace the caller cannot read is left out",
          reminders.deliver(s, "guest", lambda ns: False) is None)
    s.purge("shared", "r-fresh")

    # --- B: the server's date, not the model's ---
    tomorrow = (TODAY + timedelta(days=1)).isoformat()
    check("relative dates count from the server's today",
          reminders.parse_due("tomorrow") == tomorrow and reminders.parse_due("+1d") == tomorrow
          and reminders.parse_due("+2w") == (TODAY + timedelta(days=14)).isoformat()
          and reminders.parse_due("today") == TODAY.isoformat())
    try:
        reminders.parse_due("next tuesday")
        check("a refused date says what the server's date is", False)
    except ValueError as e:
        check("a refused date says what the server's date is", TODAY.isoformat() in str(e))
    out = server.memory_write("", "From a model stuck in the past", namespace="shared",
                              name="r-2024", due="2024-06-01")
    check("a date already past is accepted but answered with a warning",
          out["reminder_status"].startswith("WARNING") and "day(s) ago" in out["reminder_status"])
    out = server.memory_update("shared", "r-2024", due="+3d")
    check("a future date is confirmed with how far away it is",
          out["reminder_status"].startswith("Due ") and "in 3 days" in out["reminder_status"]
          and "Server time is" in out["reminder_status"])
    out = server.memory_update("shared", "r-2024", done=True)
    check("finishing is confirmed too", out["reminder_status"].startswith("Finished"))
    s.purge("shared", "r-2024")
    check("ordinary writes carry no reminder_status",
          "reminder_status" not in server.memory_update("shared", "project-x", description="px"))
    check("the block names the server's date",
          f"server date {TODAY.isoformat()}" in reminders.agent_notice(s).split("\n")[0])

    # the memory's own time zone decides when a bare date starts
    from datetime import datetime as _dt
    check("no zone set: the operating system's", clock.zone(s) is None)
    clock.save(s, "Pacific/Kiritimati")       # UTC+14, the first place a day begins
    first = reminders.due_moment("2026-12-15", clock.zone(s))
    clock.save(s, "Pacific/Pago_Pago")        # UTC-11, among the last
    last = reminders.due_moment("2026-12-15", clock.zone(s))
    check("the same date starts 25 hours apart in the two zones",
          (last - first) == timedelta(hours=25))
    check("a date-time without an offset is read in that zone",
          reminders.parse_due("2026-12-15T09:00", clock.zone(s)).endswith("-11:00"))
    check("an unknown zone is refused and the old one kept",
          refused(clock.save, s, "Mars/Olympus") and clock.config(s)["timezone"] == "Pacific/Pago_Pago")
    clock.save(s, "")
    check("clearing it goes back to the operating system's", clock.zone(s) is None)

    # --- other types are untouched ---
    check("ordinary records have no `reminder` key",
          "reminder" not in server.memory_read("shared", "project-x")
          and all("reminder" not in m for m in server.memory_list(type="note")))
    check("reminders do not show up under another type",
          all(m["type"] != "reminder" for m in server.memory_list(type="project")))

    # --- lint ---
    s.write(content="", description="by hand", agent="owner", namespace="shared",
            name="r-broken", type="reminder")
    s.write(content="", description="orphan", agent="claude", namespace="shared",
            name="r-orphan", type="reminder",
            reminder={"status": "open", "about": ["shared/deleted-long-ago"]})
    found = lint.run(s.dump())
    by = {(f["check"], f["name"]) for f in found}
    check("lint: a reminder with no fields", ("reminder-invalid", "r-broken") in by)
    check("lint: a reminder about a record that is gone", ("reminder-orphan", "r-orphan") in by)
    check("lint: overdue for a month", ("reminder-overdue", "r-old") in by)
    check("lint: reminders are not nagged about tags or content",
          not any(f["check"] in ("untagged", "empty", "unread") and f["name"].startswith("r-")
                  and s.read("shared", f["name"])["type"] == "reminder" for f in found))
    check("upkeep treats them as questions for the user",
          upkeep.fix_for({"check": "reminder-overdue"}) == "ask_user")

    # --- retention ---
    in_200_days = datetime.now(timezone.utc) + timedelta(days=200)
    in_100_days = datetime.now(timezone.utc) + timedelta(days=100)
    check("inside the retention period nothing goes",
          reminders.purge_expired(s, now=in_100_days) == [])
    gone = reminders.purge_expired(s, now=in_200_days)
    check("after it, finished reminders are removed", sorted(gone) ==
          ["shared/r-cert", "shared/r-health"])
    check("open ones stay", any(m["name"] == "r-old" for m in s.list(type="reminder")))
    check("the record is gone", not any(m["name"] == "r-cert" for m in s.list()))
    check("and so is its history", s.history("shared", "r-cert")[0]["action"] == "purge"
          and len(s.history("shared", "r-cert")) == 1)
    row = next(r for r in server.memory_audit() if r["name"] == "r-cert")
    check("the timeline keeps one row saying it was purged",
          row["action"] == "purge" and row["agent"] == "retention")
    reminders.save_config(s, enabled=True, retention_days=0)
    server.memory_update("shared", "r-old", done=True)
    check("retention 0 keeps them for ever",
          reminders.purge_expired(s, now=in_200_days + timedelta(days=3650)) == [])
    check("a silly retention is refused",
          refused(reminders.save_config, s, enabled=True, retention_days=-1))

    # --- ACL ---
    server.memory_write("", "Private chore", namespace="vault", name="r-private",
                        due=YESTERDAY)
    check("a reminder in an unreadable namespace is not delivered",
          "r-private" not in reminders.agent_notice(s, "guest", lambda ns: ns != "vault")
          and "r-private" in reminders.agent_notice(s))

    # --- move keeps the fields ---
    server.memory_move("vault", "r-private", "shared")
    check("a move keeps due and status",
          s.read("shared", "r-private")["reminder"]["due"] == YESTERDAY)

    # --- off again ---
    reminders.save_config(s, enabled=False, retention_days=180)
    check("off again: nothing delivered",
          "REMINDERS DUE" not in server._build_instructions()
          and "reminders" not in server.memory_read("shared", "project-x"))
    check("off again: existing reminders are kept",
          any(m["name"] == "r-private" for m in s.list(type="reminder")))
    s.close()

print("\nREMINDERS OK" if ok else "\nREMINDERS FAILED")
sys.exit(0 if ok else 1)
