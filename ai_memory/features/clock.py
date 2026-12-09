"""What day it is, according to this memory.

Two features need a calendar day and not just an instant: a reminder "due 2026-12-15"
becomes due at the start of that day somewhere, and the timeline groups saves by day.
Until 1.7.0 "somewhere" was whatever time zone the operating system had, which is the
owner's zone on a home server and UTC in the published Docker image. There a bare date
came due at four in the afternoon of the day before for a user in California, and a
late evening of work was split across two days.

So the zone is a setting (admin web, Settings, Reminders). Unset means the operating
system's zone, which keeps every existing install exactly as it was.

The other half of the problem is the model, which may not know today's date at all, or
believe it is two years ago. It never has to: the server decides what is due. But a
model WRITES dates, so everything that takes one says what the server thinks today is.
"""
from __future__ import annotations

from datetime import date, datetime, timezone, tzinfo

SETTINGS_KEY = "clock"


def config(store) -> dict:
    cfg = store.get_settings(SETTINGS_KEY, {})
    cfg.setdefault("timezone", "")
    return cfg


def _load(name: str) -> tzinfo:
    from zoneinfo import ZoneInfo
    return ZoneInfo(name)


def save(store, name: str) -> dict:
    """Set the zone by its IANA name ('Europe/Prague'); '' goes back to the OS zone."""
    name = (name or "").strip()
    if name:
        try:
            _load(name)
        except Exception:
            raise ValueError(f"unknown time zone {name!r}: use an IANA name such as "
                             f"Europe/Prague or America/Los_Angeles") from None
    cfg = config(store)
    cfg["timezone"] = name
    store.set_settings(SETTINGS_KEY, cfg)
    return cfg


def zone(store) -> tzinfo | None:
    """The configured zone, or None for "the operating system's". Never raises: a zone
    that stopped resolving (the tz database went missing) falls back to the OS zone."""
    try:
        name = config(store).get("timezone") or ""
        return _load(name) if name else None
    except Exception:
        return None


def localize(when: datetime, tz: tzinfo | None) -> datetime:
    """An aware datetime in the memory's zone. A naive one is read as local time there."""
    if when.tzinfo is None:
        return when.replace(tzinfo=tz) if tz else when.astimezone()
    return when.astimezone(tz) if tz else when.astimezone()


def now(store=None, tz: tzinfo | None = None) -> datetime:
    return localize(datetime.now(timezone.utc), tz if tz is not None or store is None
                    else zone(store))


def start_of(day: date, tz: tzinfo | None) -> datetime:
    return localize(datetime.combine(day, datetime.min.time()), tz)


def label(when: datetime) -> str:
    """'2026-12-09 18:24 CET' -- what the server thinks the time is, for a model to read."""
    name = when.tzname() or when.strftime("%z")
    return f"{when:%Y-%m-%d %H:%M} {name}"
