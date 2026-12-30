"""Shared parser and resolver for ``[[wiki-links]]`` inside record content.

Used by both ``SecureStore`` (to work out the link graph on read) and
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


# A record name in running text, also as namespace/name
_NAME_RE = re.compile(r"[\w.-]+(?:/[\w.-]+)?")
FENCE_RE = re.compile(r"```.*?```", re.DOTALL)


def unlinked(text: str, records: Iterable[tuple[str, str]], source_ns: str,
             source_name: str) -> list[str]:
    """Records the text names without linking them anywhere, as namespace/name.

    Only names with a hyphen count: `guitar` or `memory` is an ordinary word far more often
    than it is the record of that name. A name in backticks counts, a code block does not."""
    records = list(records)
    resolver = Resolver(records)
    linked = {resolver.resolve(t, source_ns) for t in extract_targets(text)}
    out: list[str] = []
    for word in _NAME_RE.findall(LINK_RE.sub(" ", FENCE_RE.sub(" ", text or ""))):
        word = word.strip(".-_")
        if "-" not in word:
            continue
        hit = resolver.resolve(word, source_ns)
        if hit and hit not in linked and hit != (source_ns, source_name):
            linked.add(hit)
            out.append("/".join(hit))
    return out


def parse_target(target: str) -> tuple[str | None, str]:
    """Split ``target`` into ``(namespace | None, name)``."""
    if "/" in target:
        ns, name = target.split("/", 1)
        return ns.strip(), name.strip()
    return None, target.strip()


class Resolver:
    """Resolve link targets against one fixed set of ``(namespace, name)`` pairs.

    Build it once per pass over the store and pass only records the viewer may read:
    resolving against hidden records tells the viewer that they exist.
    """

    def __init__(self, records: Iterable[tuple[str, str]]) -> None:
        self._full: set[tuple[str, str]] = set()
        self._by_name: dict[str, set[str]] = {}
        for ns, name in records:
            self._full.add((ns, name))
            self._by_name.setdefault(name, set()).add(ns)

    def resolve(self, target: str, source_ns: str) -> tuple[str, str] | None:
        ns, name = parse_target(target)
        if ns is not None:
            for pair in ((ns, name), (ns.lower(), name.lower())):
                if pair in self._full:
                    return pair
            return None
        key = name if name in self._by_name else name.lower()
        namespaces = self._by_name.get(key, set())
        if source_ns in namespaces:
            return source_ns, key
        if "shared" in namespaces:
            return "shared", key
        if len(namespaces) == 1:
            return next(iter(namespaces)), key
        return None

    def ambiguous_namespaces(self, target: str, source_ns: str) -> list[str]:
        """Sorted namespaces matching an unresolved bare ``target`` when ambiguous."""
        if self.resolve(target, source_ns) is not None:
            return []
        ns, name = parse_target(target)
        if ns is not None:
            return []
        key = name if name in self._by_name else name.lower()
        namespaces = self._by_name.get(key, set())
        return sorted(namespaces) if len(namespaces) > 1 else []


def resolve_targets(targets: Iterable[str], source_ns: str,
                    records: Iterable[tuple[str, str]]) -> list[tuple[str, str]]:
    """One-off form of ``Resolver``. Do not call it in a loop over records."""
    resolver = Resolver(records)
    return list(dict.fromkeys(
        hit for t in targets if (hit := resolver.resolve(t, source_ns)) is not None))
