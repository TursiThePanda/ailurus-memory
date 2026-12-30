"""How often agents call which tool: numbers for the owner, so that a change to the tools
can be judged by what agents do with it.

Counted per week, agent and tool: calls, refused calls, and which optional parameters were
used. Never what was asked, which record it was about, or a value of a parameter.

Kept encrypted in the settings, like everything else. Counts are collected in RAM and saved
at most once a minute, so a crash loses the last minute; the store is not written on every
search. A read is not a change of the memory: nothing here moves the change token, so it
does not cause a backup.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone

SETTINGS_KEY = "usage"
WEEKS_KEPT = 26
SAVE_SECONDS = 60

_lock = threading.Lock()
_pending: dict = {}      # (week, agent, tool) -> [calls, refused, {parameter: times}]
_saved_at = 0.0


def week_of(when: datetime | None = None) -> str:
    """'2026-W53'. Sorts by time as text."""
    year, week, _ = (when or datetime.now(timezone.utc)).isocalendar()
    return f"{year}-W{week:02d}"


def _add(into: list, calls: int, refused: int, params: dict) -> None:
    into[0] += calls
    into[1] += refused
    for p, n in params.items():
        into[2][p] = into[2].get(p, 0) + n


def note(store, agent: str, tool: str, params=(), refused: bool = False) -> None:
    """Count one call. Never raises: a call must not fail because of its own statistics."""
    try:
        with _lock:
            row = _pending.setdefault((week_of(), agent, tool), [0, 0, {}])
            _add(row, 1, int(refused), {p: 1 for p in params})
            due = time.monotonic() - _saved_at >= SAVE_SECONDS
        if due:
            flush(store)
    except Exception:
        pass


def flush(store) -> None:
    """Save what was collected and drop weeks that are too old."""
    global _saved_at
    with _lock:
        _saved_at = time.monotonic()
        if not _pending:
            return
        data = store.get_settings(SETTINGS_KEY, {})
        weeks = data.setdefault("weeks", {})
        data.setdefault("since", datetime.now(timezone.utc).date().isoformat())
        for (week, agent, tool), (calls, refused, params) in _pending.items():
            row = weeks.setdefault(week, {}).setdefault(agent, {}).setdefault(tool, [0, 0, {}])
            _add(row, calls, refused, params)
        oldest = week_of(datetime.now(timezone.utc) - timedelta(weeks=WEEKS_KEPT - 1))
        data["weeks"] = {w: a for w, a in weeks.items() if w >= oldest}
        store.set_settings(SETTINGS_KEY, data)
        _pending.clear()


def report(store, weeks: int = 4, agent: str | None = None) -> dict:
    """{"since", "agents", "tools": {tool: {"calls", "refused", "params"}}} of the last
    `weeks` weeks, this one included."""
    flush(store)
    data = store.get_settings(SETTINGS_KEY, {})
    first = week_of(datetime.now(timezone.utc) - timedelta(weeks=weeks - 1))
    total: dict = {}
    agents = set()
    for week, by_agent in data.get("weeks", {}).items():
        for name, tools in by_agent.items():
            agents.add(name)
            if week < first or (agent and name != agent):
                continue
            for tool, (calls, refused, params) in tools.items():
                _add(total.setdefault(tool, [0, 0, {}]), calls, refused, params)
    return {"since": data.get("since"), "agents": sorted(agents),
            "tools": {t: {"calls": c, "refused": r, "params": p}
                      for t, (c, r, p) in total.items()}}
