"""Test of the timeline (features/timeline.py) and the `note` on writes.

What it has to guarantee: memory_audit says WHAT a save changed and WHY, from data the
history table already holds, and `group="day"` folds a busy day into one entry per
record. And what it must not break: callers that send only the old arguments get the
old fields, unchanged -- three clients parse these responses by hand.
"""

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import os
import sys
import tempfile

from ai_memory.core.store import NOTE_MAX_CHARS, SecureStore
from ai_memory.features import timeline
from ai_memory.server import server

PW = "timeline-test-passphrase"
ok = True


def check(label: str, cond: bool) -> None:
    global ok
    ok = ok and cond
    print(f"  {'OK  ' if cond else 'FAIL'} {label}")


BODY = ("Status: running.\n\n"
        "## Setup\nInstalled on the Pi.\n\n"
        "## Log\n2026-12-01 first run.\n")

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    s = SecureStore(os.path.join(tmp, "memory.db"), PW)
    server.STORE = s
    server.MODE_HTTP = False

    # --- old callers: nothing moves ---
    out = server.memory_write(BODY, "the service", namespace="shared", name="svc")
    check("memory_write without a note still works", out["name"] == "svc")
    out = server.memory_update("shared", "svc", content=BODY + "2026-12-02 restarted.\n")
    check("memory_update with only content keeps description, type and tags",
          out["description"] == "the service" and out["type"] == "note" and out["tags"] == [])
    row = server.memory_audit()[0]
    check("an audit row keeps its old fields",
          {"ts", "action", "agent", "namespace", "name", "description"} <= set(row))
    check("no note given, no `note` key", "note" not in row)

    # --- what changed ---
    check("the update names the section that changed", row["changed"] == ["Log"])
    check("and the size difference", row["chars"] == len("2026-12-02 restarted.\n"))
    first = server.memory_audit()[-1]
    check("a first write is 'new'", first["action"] == "write" and first["changed"] == ["new"])

    full = s.read("shared", "svc")["content"]
    server.memory_update("shared", "svc", content=full.replace("Status: running.",
                                                               "Status: stopped."),
                         note="stopped for the migration")
    row = server.memory_audit()[0]
    check("text above the first heading is reported as the intro",
          row["changed"] == [timeline.INTRO])
    check("the note comes back on the row", row["note"] == "stopped for the migration")

    full = s.read("shared", "svc")["content"]
    server.memory_update("shared", "svc", content=full + "\n## Rollback\nUse the tarball.\n",
                         description="the service, stopped", note="added the rollback")
    row = server.memory_audit()[0]
    check("a new section is marked with +, a changed description is named",
          row["changed"] == ["+ Rollback", "description"])

    full = s.read("shared", "svc")["content"]
    server.memory_update("shared", "svc", content=full.split("## Setup")[0]
                         + "## Log" + full.split("## Log")[1])
    check("a removed section is marked with -",
          "- Setup" in server.memory_audit()[0]["changed"])

    server.memory_update("shared", "svc", tags=["network"], new_tags=["network"])
    row = server.memory_audit()[0]
    check("a tag-only update says so and reports no text change",
          row["changed"] == ["tags"] and row["chars"] == 0)

    # --- memory_edit carries a note too ---
    out = server.memory_edit("shared", "svc", "Use the tarball.", "Use the snapshot.",
                             note="tarball was removed")
    row = server.memory_audit()[0]
    check("memory_edit: note and changed section",
          out["changed"] is True and row["note"] == "tarball was removed"
          and row["changed"] == ["Rollback"])

    # --- the note belongs to the version, not the record ---
    check("the record itself carries no note", "note" not in s.read("shared", "svc"))
    hist = server.memory_history("shared", "svc")
    check("memory_history shows the note on its version",
          hist[-1].get("note") == "tarball was removed" and "note" not in hist[0])
    server.memory_update("shared", "svc", description="x", note="n" * 1000)
    check("an overlong note is cut",
          len(server.memory_audit()[0]["note"]) == NOTE_MAX_CHARS)
    check("payloads used for the comparison never leave the server",
          not any(k.startswith("_") for r in server.memory_audit() for k in r))

    # --- delete, and a record that comes back ---
    server.memory_write("gone soon", "temp", namespace="shared", name="temp")
    server.memory_delete("shared", "temp")
    row = server.memory_audit()[0]
    check("a delete row has no `changed`", row["action"] == "delete" and "changed" not in row)
    server.memory_write("gone soon, again", "temp", namespace="shared", name="temp")
    check("a name used again after a delete is a new record, not an edit",
          server.memory_audit()[0]["changed"] == ["new"])

    # --- by day ---
    days = server.memory_audit(group="day")
    check("grouped: one day", len(days) == 1 and set(days[0]) == {"day", "records"})
    svc = next(r for r in days[0]["records"] if r["name"] == "svc")
    check("grouped: one entry per record with the number of saves", svc["saves"] == 8)
    check("grouped: notes in the order they were written",
          svc["notes"][:2] == ["stopped for the migration", "added the rollback"])
    check("grouped: everything that changed, once each",
          {"new", "Log", timeline.INTRO, "+ Rollback", "tags"} <= set(svc["changed"])
          and len(svc["changed"]) == len(set(svc["changed"])))
    check("grouped: the newest record of the day comes first",
          days[0]["records"][0]["name"] == "temp")
    check("grouped: actions seen", set(svc["actions"]) == {"write", "update"})

    # --- the day is the memory's day, not UTC's ---
    from ai_memory.features import clock
    late = [{"ts": "2026-12-09T23:30:00+00:00", "namespace": "shared", "name": "x",
             "agent": "a", "action": "write"}]
    clock.save(s, "Asia/Tokyo")
    check("a save at 23:30 UTC belongs to the next day in Tokyo",
          timeline.by_day(late, clock.zone(s))[0]["day"] == "2026-12-10")
    clock.save(s, "America/Los_Angeles")
    check("and to the same day in Los Angeles",
          timeline.by_day(late, clock.zone(s))[0]["day"] == "2026-12-09")
    clock.save(s, "")

    # --- limits and filters ---
    check("limit counts rows", len(server.memory_audit(limit=3)) == 3)
    check("namespace filter still works",
          server.memory_audit(namespace="nowhere") == [])
    try:
        server.memory_audit(group="week")
        check("an unknown group is refused", False)
    except ValueError:
        check("an unknown group is refused", True)

    # --- ACL: the caller's namespaces only ---
    s.write(content="secret", description="private", agent="other", namespace="vault",
            name="hidden", note="must not leak")
    rows = timeline.audit(s, readable=lambda ns: ns != "vault")
    check("rows from an unreadable namespace are dropped",
          all(r["namespace"] != "vault" for r in rows))
    days = timeline.audit(s, readable=lambda ns: ns != "vault", group="day")
    check("and so are they when grouped",
          all(r["namespace"] != "vault" for d in days for r in d["records"]))
    check("a period that fits is not marked partial", "partial" not in days[-1])

    # a busy namespace the caller cannot read must not use up the limit
    for i in range(30):
        s.write(content=f"noise {i}", description="noise", agent="other",
                namespace="vault", name="hidden")
    rows = timeline.audit(s, limit=5, readable=lambda ns: ns != "vault")
    check("the limit is spent on rows the caller may read",
          len(rows) == 5 and all(r["namespace"] == "shared" for r in rows))
    check("no readable namespace at all: nothing, not an error",
          timeline.audit(s, readable=lambda ns: False) == [])
    days = timeline.audit(s, limit=3, group="day")
    check("a grouped view cut by the limit says so on its oldest day",
          days[-1].get("partial") is True)
    check("the history lookup has its index",
          any(r[1] == "history_record" for r in s.db.execute("PRAGMA index_list(history)")))
    s.close()

print("\nTIMELINE OK" if ok else "\nTIMELINE FAILED")
sys.exit(0 if ok else 1)
