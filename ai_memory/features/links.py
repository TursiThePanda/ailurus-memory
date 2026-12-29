"""Shared parser and resolver for ``[[wiki-links]]`` inside record content.

Used by both ``SecureStore`` (to keep the ``memory_links`` index current) and
``features/lint.py`` (to report broken links) so the two can never disagree on
what counts as a link — including aliases (``[[target|display text]]``),
code blocks, and prose placeholders.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

LINK_RE = re.compile(r"\[\[([^\[\]\n]+)\]\]")

# Code is quoted, not linked: a `[[name]]` inside backticks or a fenced block is an
# example of the syntax (the conventions and the instructions are full of them).
CODE_RE = re.compile(r"```.*?```|`[^`\n]*`", re.DOTALL)

# Placeholders people write when they talk ABOUT links in prose -- "keeps a one-line
# [[link]]". Measured 2026-11-17: these were 2 of the 6 "broken links" in the live
# store, and both were records explaining the convention.
LINK_PLACEHOLDERS = frozenset({
    "link", "links", "name", "names", "their-name", "record", "record-name", "ns/name",
    "namespace/name", "...", "x",
})


def extract_targets(text: str) -> list[str]:
    """Return deduplicated link targets in order of appearance.

    Strips aliases (``[[target|label]]`` -> ``target``), ignores inline code and
    fenced code blocks, and skips empty strings and ``LINK_PLACEHOLDERS``.
    """
    cleaned = CODE_RE.sub(" ", text or "")
    out: list[str] = []
    seen: set[str] = set()
    for raw in LINK_RE.findall(cleaned):
        target = raw.split("|", 1)[0].strip()
        if not target or target.lower() in LINK_PLACEHOLDERS or target in seen:
            continue
        seen.add(target)
        out.append(target)
    return out


def parse_target(target: str) -> tuple[str | None, str]:
    """Split ``target`` into ``(namespace | None, name)``."""
    if "/" in target:
        ns, name = target.split("/", 1)
        return ns.strip(), name.strip()
    return None, target.strip()


def resolve_targets(
    targets: Iterable[str],
    source_ns: str,
    records: Iterable[tuple[str, str]],
) -> list[tuple[str, str]]:
    """Resolve extracted targets against live ``(namespace, name)`` pairs.

    Qualified targets (``ns/name``) match only that exact pair (with a lowercase
    fallback). Bare targets resolve by priority:
      1. same namespace as ``source_ns``,
      2. ``shared``,
      3. the only namespace that contains the name,
      4. otherwise ambiguous — skipped.
    """
    by_full: set[tuple[str, str]] = set()
    by_name: dict[str, set[str]] = {}
    for ns, name in records:
        by_full.add((ns, name))
        by_name.setdefault(name, set()).add(ns)
    by_name_sorted = {name: sorted(nss) for name, nss in by_name.items()}

    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for target in targets:
        ns_part, name_part = parse_target(target)
        resolved: tuple[str, str] | None = None
        if ns_part is not None:
            if (ns_part, name_part) in by_full:
                resolved = (ns_part, name_part)
            elif (ns_part.lower(), name_part.lower()) in by_full:
                resolved = (ns_part.lower(), name_part.lower())
        else:
            key = name_part if name_part in by_name_sorted else name_part.lower()
            nss = by_name_sorted.get(key) or []
            if source_ns in nss:
                resolved = (source_ns, key)
            elif "shared" in nss:
                resolved = ("shared", key)
            elif len(nss) == 1:
                resolved = (nss[0], key)
        if resolved is not None and resolved not in seen:
            seen.add(resolved)
            out.append(resolved)
    return out
