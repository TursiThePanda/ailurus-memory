"""The timeline: memory_audit that says WHAT changed, and can be read by the day.

Until 1.7.0 the audit answered "which record was saved, when, by whom". Five saves of
one record in twenty minutes came back as five near-identical rows, and none of them
said what the save was about. Two questions it could not answer were the ones people
actually ask: "what did we do last week" and "what exactly was changed that day".

Nothing new is stored for this. The history table has kept the full payload of every
version since the first release, so the difference between two versions is computed
here, at read time:

* `changed` names the `##` sections whose text differs from the previous version (and
  "description", "tags", "type" when those moved), `chars` is the size difference;
* `note` is the writer's own one-line reason, given with the write (optional);
* `group="day"` folds the rows into one entry per day and record.

What it cannot show: a session that wrote nothing. The timeline is made of writes.
"""
from __future__ import annotations

from datetime import datetime
from difflib import SequenceMatcher

from ai_memory.features import clock
from ai_memory.features import sections

# What a row may hold after shaping. Anything else the store attached for the
# comparison (`_cur`, `_prev`) carries content and stays on the server.
INTRO = "(intro)"
MAX_CHANGED = 12


def _parts(content: str) -> dict[str, str]:
    """A record as {section title: text}, the text above the first heading as INTRO."""
    preamble, secs = sections.split(content or "")
    out = {INTRO: preamble.strip()} if preamble.strip() else {}
    for s in secs:
        # two sections with one title: keep both, the second under a numbered key
        key, n = s["title"], 2
        while key in out:
            key, n = f"{s['title']} ({n})", n + 1
        out[key] = s["body"].strip()
    return out


def diff(prev: dict | None, cur: dict) -> tuple[list[str], int]:
    """(what changed, size difference in characters) between two versions."""
    cur_text = cur.get("content") or ""
    if prev is None:
        return ["new"], len(cur_text)
    prev_text = prev.get("content") or ""
    changed: list[str] = []
    if prev_text != cur_text:
        a, b = _parts(prev_text), _parts(cur_text)
        for title in b:
            if title not in a:
                changed.append(f"+ {title}")
            elif a[title] != b[title]:
                changed.append(title)
        changed += [f"- {title}" for title in a if title not in b]
        if not changed:  # only whitespace between sections moved
            changed.append("(formatting)")
    for field in ("description", "type"):
        if (prev.get(field) or "") != (cur.get(field) or ""):
            changed.append(field)
    if sorted(prev.get("tags") or []) != sorted(cur.get("tags") or []):
        changed.append("tags")
    if (prev.get("reminder") or None) != (cur.get("reminder") or None):
        changed.append("reminder")
    if len(changed) > MAX_CHANGED:
        changed = changed[:MAX_CHANGED] + [f"(+{len(changed) - MAX_CHANGED} more)"]
    return changed, len(cur_text) - len(prev_text)


def text_diff(old: str, new: str, context: int = 2) -> list[list[str]]:
    """The two texts line by line: ["-", line] taken out, ["+", line] added, [" ", line]
    around them, ["…", ""] where unchanged lines are left out. [] when they are the same."""
    a, b = (old or "").splitlines(), (new or "").splitlines()
    out: list[list[str]] = []
    for group in SequenceMatcher(None, a, b, autojunk=False).get_grouped_opcodes(context):
        if group[0][1] or group[0][3]:
            out.append(["…", ""])
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                out += [[" ", x] for x in a[i1:i2]]
            else:
                out += [["-", x] for x in a[i1:i2]] + [["+", x] for x in b[j1:j2]]
    if out and (group[-1][2] < len(a) or group[-1][4] < len(b)):
        out.append(["…", ""])
    return out


def describe(row: dict) -> dict:
    """One audit row, with `changed`/`chars` worked out and the payloads removed."""
    cur, prev = row.get("_cur") or {}, row.get("_prev")
    out = {k: v for k, v in row.items() if not k.startswith("_")}
    action = row.get("action")
    if action in ("write", "update", "revert") and cur.get("content") is not None:
        out["changed"], out["chars"] = diff(prev, cur)
    elif action in ("attach", "detach"):
        name = (cur.get("attachment") or {}).get("filename", "?")
        out["changed"] = [f"attachment: {name}"]
    return out


def _local_day(ts: str, tz=None) -> str:
    """The calendar day of a stored (UTC) timestamp in the memory's zone (clock.py). A
    session that runs past midnight UTC but not past midnight at home should still
    read as one day."""
    try:
        return clock.localize(datetime.fromisoformat(ts), tz).date().isoformat()
    except ValueError:
        return ts[:10]


def by_day(rows: list[dict], tz=None) -> list[dict]:
    """Fold described rows (newest first) into one entry per day and record."""
    days: dict[str, dict[tuple[str, str], dict]] = {}
    for r in rows:
        day = days.setdefault(_local_day(r["ts"], tz), {})
        key = (r["namespace"], r["name"])
        e = day.get(key)
        if e is None:
            # rows arrive newest first, so the first one seen holds the latest state
            e = day[key] = {"namespace": r["namespace"], "name": r["name"],
                            "description": r.get("description", ""), "saves": 0,
                            "agents": [], "actions": [], "changed": [], "notes": [],
                            "chars": 0, "last": r["ts"]}
        e["saves"] += 1
        e["chars"] += r.get("chars", 0)
        for field, value in (("agents", r.get("agent")), ("actions", r.get("action"))):
            if value and value not in e[field]:
                e[field].append(value)
        for c in r.get("changed", []):
            if c not in e["changed"]:
                e["changed"].append(c)
        if r.get("note"):
            e["notes"].insert(0, r["note"])  # oldest first: they read as a story
    out = []
    for day in sorted(days, reverse=True):
        records = sorted(days[day].values(), key=lambda e: e["last"], reverse=True)
        for e in records:
            if not e["description"]:
                del e["description"]  # a delete row has none
            for empty in [k for k in ("changed", "notes") if not e[k]]:
                del e[empty]
        out.append({"day": day, "records": records})
    return out


def audit(store, *, limit: int | None = None, since: str | None = None,
          agent: str | None = None, namespace: str | None = None,
          viewer: str | None = None, readable=None, group: str | None = None) -> list[dict]:
    """The audit as memory_audit returns it. `readable(namespace)` is the caller's ACL."""
    if group not in (None, "", "day"):
        raise ValueError("group must be 'day' or omitted")
    # grouping is asked for a period, not for a number of rows: a week of real work is
    # a few hundred saves, and cutting it at 50 would silently drop the first days
    want = max(1, min(limit if limit is not None else (500 if group else 50), 500))
    # The caller's ACL goes into the query. Filtering afterwards (as before 1.7.0) let
    # a busy namespace the caller cannot read fill the limit and hide everything else.
    allowed = ([ns for ns in store.history_namespaces() if readable(ns)]
               if readable else None)
    rows = store.audit(limit=want, since=since, agent=agent, namespace=namespace,
                       viewer=viewer, detail=True, namespaces=allowed)
    capped = len(rows) >= want
    rows = [describe(r) for r in rows]
    if group != "day":
        return rows
    days = by_day(rows, clock.zone(store))
    if capped and days:
        # the limit cut the period short somewhere inside the oldest day shown: say so
        # rather than present half a day (and nothing before it) as the whole story
        days[-1]["partial"] = True
    return days
