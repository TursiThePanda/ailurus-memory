"""Reading a long record without paying for all of it.

Records here are meant to be thorough — the value is in the detail that would
otherwise be re-derived. But an agent that wants one threshold pays the same context
cost as one that wants the whole history, and the biggest records are exactly the
ones consulted most often.

So a record is addressable by its `##` headings. Nothing about how records are
written changes: the split is derived from the markdown that is already there, and a
record with no headings behaves exactly as before.

The rule that shapes everything below: **never silently return less than was asked
for.** Every partial response says so, and says what it left out, so an agent can
tell "the record does not mention X" apart from "you did not read the part with X".
"""
from __future__ import annotations

import re

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$", re.MULTILINE)

# Above this many characters a full read is refused in favour of the outline. Picked
# from the real store: the largest records run 8-15k, and a 12k body is roughly 3k
# tokens — worth one deliberate decision rather than an accident.
FULL_READ_LIMIT = 12_000


def split(content: str) -> tuple[str, list[dict]]:
    """(preamble, sections). Preamble is whatever precedes the first heading.

    Only the shallowest heading level present is treated as a section boundary, so a
    record built from `##` splits on `##` and its `###` subheadings stay inside their
    parent — splitting on both would scatter one topic across several fragments.
    """
    heads = list(HEADING_RE.finditer(content))
    if not heads:
        return content, []

    # Descend to the first level that actually divides the record. Plenty of records
    # open with a single `#` title and put everything under `##`; splitting on the
    # shallowest level then yields ONE section holding the whole body, which is the
    # same as not splitting at all. Found on the real store, where the largest record
    # (24k characters) came back as a single section.
    levels = sorted({len(m.group(1)) for m in heads})
    for level in levels:
        at_level = [m for m in heads if len(m.group(1)) == level]
        if len(at_level) > 1:
            heads = at_level
            break
    else:
        heads = [m for m in heads if len(m.group(1)) == levels[0]]
    preamble = content[:heads[0].start()].strip()
    out = []
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(content)
        out.append({"title": m.group(2).strip(),
                    "body": content[m.start():end].rstrip()})
    return preamble, out


def spans(content: str) -> list[tuple[str, int, int]]:
    """(title, start, end) of the text above the first heading (title "") and of each
    section, in the order they stand in the record."""
    preamble_end = len(content)
    out, pos = [], 0
    for s in split(content)[1]:
        start = content.index(s["body"], pos)
        if not out:
            preamble_end = start
        out.append([s["title"], start, len(content)])
        if len(out) > 1:
            out[-2][2] = start
        pos = start + len(s["body"])
    head = [["", 0, preamble_end]] if content[:preamble_end].strip() else []
    return [tuple(x) for x in head + out]


def at(content: str, pos: int) -> dict:
    """{"section": title} for a place in the record, {} above the first heading."""
    for title, start, end in spans(content):
        if start <= pos < end:
            return {"section": title} if title else {}
    return {}


def find(content: str, section: str) -> tuple[str, int, int]:
    """The one section `section` names: the exact title, or else a part of it that fits
    a single section. Raises when it fits none or several, naming them."""
    want = section.strip().lstrip("#").strip().lower()
    named = [s for s in spans(content) if s[0]]
    hit = ([s for s in named if s[0].lower() == want]
           or [s for s in named if want and want in s[0].lower()])
    if len(hit) == 1:
        return hit[0]
    titles = "; ".join(s[0] for s in (hit or named)) or "none"
    raise ValueError(f"{section!r} fits {len(hit)} sections, not one. "
                     f"{'They are' if hit else 'The record has'}: {titles}")


def _heading_level(text: str) -> int:
    m = HEADING_RE.match(text)
    return len(m.group(1)) if m else 0


def replace(content: str, section: str, new: str) -> str:
    """`content` with one section rewritten. The heading stays unless `new` brings its
    own of the same level; an empty `new` takes the section out."""
    _, start, end = find(content, section)
    old = content[start:end]
    gap = old[len(old.rstrip()):]
    if not new.strip():
        return (content[:start] + content[end:]).rstrip() + ("\n" if content[end:] else "")
    new = new.strip("\n").rstrip()
    if _heading_level(new) != _heading_level(old):
        new = old.split("\n", 1)[0].rstrip() + "\n" + new
    return content[:start] + new + gap + content[end:]


_ITEM = re.compile(r"\s*([-*+]|\d+[.)]|\|)\s?")


def append(content: str, new: str, section: str | None = None) -> str:
    """`content` with `new` at the end of the record, or at the end of one section.
    A list item or a table row goes on right under the last one."""
    start, end = 0, len(content)
    if section is not None:
        _, start, end = find(content, section)
    old = content[start:end]
    body, new = old.rstrip(), new.strip("\n").rstrip()
    last = body.rsplit("\n", 1)[-1]
    sep = "\n" if _ITEM.match(last) and _ITEM.match(new) else "\n\n"
    return content[:start] + (body + sep if body else "") + new + old[len(body):] + content[end:]


def outline_of(sections_: list[dict]) -> list[dict]:
    return [{"title": s["title"], "chars": len(s["body"])} for s in sections_]


def shape(rec: dict, *, section: str | None = None, outline: bool = False,
          brief: bool = False) -> dict:
    """Return `rec` whole, as an outline, or narrowed to one section.

    `brief` is for the second and later sections of one record: the list of headings and
    the text above the first one are left out, and the note says so."""
    content = rec.get("content") or ""
    preamble, secs = split(content)
    titles = outline_of(secs)
    base = {k: v for k, v in rec.items() if k != "content"}
    if secs:
        base["sections"] = titles

    if outline:
        return {**base, "content": preamble,
                "note": "Outline only. Call memory_read again with section=\"<title>\" "
                        "for the part you need, or outline=false for everything."}

    if section is not None:
        want = section.strip().lower()
        hit = ([s for s in secs if s["title"].lower() == want]
               or [s for s in secs if want in s["title"].lower()])
        if not hit:
            return {**base, "content": preamble,
                    "note": f"No section matches {section!r}. The headings above are "
                            f"everything this record has; omit `section` to read it whole."}
        body = "\n\n".join(s["body"] for s in hit)
        if brief:
            return {**{k: rec[k] for k in ("namespace", "name", "updated", "verified")
                       if rec.get(k)},
                    "content": body,
                    "note": f"Section {hit[0]['title']!r} of {len(secs)} only. The text above "
                            f"the first heading and the other sections were NOT read."}
        return {**base,
                "content": f"{preamble}\n\n{body}".strip() if preamble else body,
                "note": f"Section {hit[0]['title']!r} of {len(secs)} (plus the text "
                        f"above the first heading). Other sections were NOT read."}

    if len(content) > FULL_READ_LIMIT:
        if secs:
            return {**base, "content": preamble,
                    "note": f"This record is {len(content)} characters, over the "
                            f"{FULL_READ_LIMIT} full-read limit, so only the outline and "
                            f"the text above the first heading were returned. Call again "
                            f"with section=\"<title>\" for the part you need."}
        # No headings at all: there is nothing to address, and truncating would hand
        # back a silently incomplete record — the one outcome this module exists to
        # prevent. Return it whole and say why it cost what it did; lint's
        # `unstructured` check nags about the same records so they eventually get
        # headings and become cheap to read.
        return {**base, "content": content,
                "note": f"This record is {len(content)} characters and has no headings, "
                        f"so it could not be read in parts and was returned whole. "
                        f"Adding `##` headings to it would make future reads cheaper."}

    return {**base, "content": content}
