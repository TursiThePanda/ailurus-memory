"""Renaming and deleting a whole namespace: the parts outside the records themselves.

The store moves or deletes the data (SecureStore.rename_namespace / delete_namespace).
Around it, this module makes a safety copy first and carries over the two settings that
name records as "namespace/name": the onboarding record and the upkeep decisions.

Only the admin web calls this. There is deliberately no MCP tool: an operation on a
whole namespace belongs to the owner, and every tool costs all agents some context.
"""
from __future__ import annotations

from ai_memory.features import instructions
from ai_memory.features import restore
from ai_memory.features import upkeep


def _renamed(ref: str, old: str, new: str) -> str:
    ns, sep, name = ref.partition("/")
    return f"{new}/{name}" if sep and ns == old else ref


KEEP_COPIES = 10


def _rotate(snap) -> None:
    """Keep the newest KEEP_COPIES of our copies: each is the whole database, attachments
    included. Only after the change went through, so a refused one costs no old copy."""
    ours = sorted(restore.snapshot_dir().glob("before-namespace-*.db"),
                  key=lambda p: p.stat().st_mtime, reverse=True)
    for old in ours[KEEP_COPIES:]:
        if old != snap:
            restore.discard(old)


def _decisions_after(store, old: str, new: str) -> list[tuple[str, str, dict]]:
    """(old id, new id, decision) for every decision that touches the namespace.

    A finding's id is a hash that includes the record's full name, so it changes with
    the namespace. Only findings that still exist can be mapped, and only decisions that
    still hold are worth it; the rest expire on their own."""
    decided = upkeep.decisions(store)
    if not decided:
        return []
    updated = upkeep._updated(store)
    out = []
    for f in upkeep.all_findings(store):
        d = decided.get(f["id"])
        if not d or not any(r.startswith(old + "/") for r in f["records"]):
            continue
        if not upkeep._holds(updated, d):
            continue
        g = {k: v for k, v in f.items() if k not in ("id", "fix", "records")}
        g["namespace"] = new if f["namespace"] == old else f["namespace"]
        for key in ("other", "target"):
            if g.get(key):
                g[key] = _renamed(g[key], old, new)
        g = upkeep._decorate(g)
        out.append((f["id"], g["id"], {**d, "records": g["records"]}))
    return out


def rename(store, old: str, new: str) -> dict:
    """Rename a namespace. Returns the store's counts plus the safety copy's path."""
    from ai_memory.core.store import _safe
    asked, old, new = new, _safe(old), _safe(new)
    ref = instructions.onboarding(store)
    if ref and len(_renamed(ref, old, new)) > instructions.MAX_ONBOARDING_CHARS:
        raise ValueError("the name is too long for the onboarding record")
    carried = _decisions_after(store, old, new)
    snap = restore.safety_copy(store, "before-namespace-rename")
    try:
        done = store.rename_namespace(old, asked)
    except BaseException:
        restore.discard(snap)  # nothing changed, so there is nothing to go back from
        raise
    _rotate(snap)
    upkeep.invalidate()

    if ref and _renamed(ref, old, new) != ref:
        instructions.save_onboarding(store, _renamed(ref, old, new))
    if carried:
        decided = upkeep.decisions(store)
        updated = upkeep._updated(store)
        for was, now, d in carried:
            decided.pop(was, None)
            decided[now] = {**d, "stamps": upkeep._stamps(updated, d["records"])}
        store.set_settings(upkeep.DECISIONS_KEY, decided)
    return {**done, "snapshot": str(snap)}


def delete(store, namespace: str) -> dict:
    """Delete a namespace's records. Returns the counts plus the safety copy's path."""
    snap = restore.safety_copy(store, "before-namespace-delete")
    try:
        done = store.delete_namespace(namespace)
    except BaseException:
        restore.discard(snap)
        raise
    _rotate(snap)
    upkeep.invalidate()
    return {**done, "snapshot": str(snap)}
