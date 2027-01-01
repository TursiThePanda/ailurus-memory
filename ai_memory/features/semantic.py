"""Semantic layer: indexing records and finding ones that overlap.

This is the curator's second layer. The first (lint.py) finds facts — a link that
points at nothing. This one finds *resemblance*, which is a judgement with a number
attached, so it is deliberately presented as "these two look related, go look" rather
than as a verdict.

It degrades: with the model missing, everything here raises EmbeddingUnavailable and
the caller falls back to the deterministic checks, which always work.
"""
from __future__ import annotations

import base64
import functools
import hashlib
import threading

from ai_memory.features import embed
from ai_memory.features import sections
from ai_memory.features import words

# A record has one vector for its beginning (what it is about: look-alikes, overlaps and
# the warning on write use that one) and one for every piece of its text, so that search
# also finds what stands far down in a long record. Change SPLIT whenever `pieces` cuts
# the text differently; stored pieces of another number are made again.
SPLIT = 1
PIECE_CHARS = 900      # about what the model reads at once (embed.MAX_TOKENS)
# A record of a hundred pieces has a hundred chances that one of them fits by accident,
# so its best piece is worth less, by this much per natural logarithm of their number.
# Without it long records push out the right ones (44 questions: 30 instead of 40 found).
MANY_PIECES = 0.04
JOIN_K, JOIN_DEPTH, JOIN_THRESHOLD = 10, 30, 0.25
JOIN_WORDS = 1.5      # a word that is there is better evidence than a text that is alike
BATCH = 8              # small: this may share a NAS with other containers


def fingerprint(record: dict) -> str:
    """Hash of the exact text that gets embedded, AND of the model that embeds it.

    This is the staleness signal. It used to be the record's `updated` timestamp,
    which has second resolution — an edit in the same second as the indexing pass
    slipped through and left a vector describing text that no longer existed. A hash
    of the input also means an edit that does not change the embedded text costs
    nothing to re-index.

    The model id joined it in 1.1.0, when the model changed for the first time. Without
    it, swapping models leaves every old vector looking current: same 384 numbers, same
    fingerprint, no shared meaning — and a search would rank them against new vectors and
    return confident nonsense. With it, changing the model marks the whole index stale,
    which is exactly what it is.
    """
    material = f"{embed.MODEL_ID}\n{embed.text_for(record)}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


def pieces(record: dict) -> list[tuple[int, str]]:
    """The whole text cut at headings, then at paragraphs: (position, text to embed).
    Each piece starts with the record's name and its heading, because "restart it twice"
    means nothing without knowing what."""
    content = record.get("content") or ""
    about = record.get("name", "").replace("-", " ")
    out = []
    for title, start, end in sections.spans(content):
        while start < end:
            stop = end
            if end - start > PIECE_CHARS:
                near, far = start + PIECE_CHARS // 2, start + PIECE_CHARS
                for sep in ("\n\n", "\n", ". ", " "):
                    at = content.rfind(sep, near, far)
                    if at > 0:
                        stop = at + len(sep)
                        break
                else:
                    stop = far
            text = content[start:stop].strip()
            if text:
                out.append((start, "\n".join(filter(None, (about, title, text)))))
            start = stop
    return out


def _hash(text: str) -> str:
    return hashlib.sha256(f"{embed.MODEL_ID}\n{text}".encode("utf-8")).hexdigest()[:12]


def _parts_current(parts: dict | None, hashes: list[str]) -> bool:
    return bool(parts) and parts.get("s") == SPLIT and parts.get("h") == hashes


def _is_current(entry: dict | None, record: dict) -> bool:
    return (entry is not None and entry["fp"] == fingerprint(record)
            and entry.get("m") == embed.MODEL_ID
            and _parts_current(entry.get("parts"), [_hash(x) for _, x in pieces(record)]))


def _embed_parts(texts: list[str], old: dict | None) -> dict:
    """Vectors of the pieces as whole numbers from -127 to 127, a quarter of the size of
    floats. A piece whose text did not change keeps the vector it has."""
    import numpy as np
    hashes = [_hash(x) for x in texts]
    have = {}
    if old and old.get("s") == SPLIT:
        raw = base64.b64decode(old["v"])
        have = {h: raw[i * embed.DIM:(i + 1) * embed.DIM] for i, h in enumerate(old["h"])}
    todo = [(h, x) for h, x in dict(zip(hashes, texts)).items() if h not in have]
    for i in range(0, len(todo), BATCH):
        chunk = todo[i:i + BATCH]
        for (h, _), v in zip(chunk, embed.embed([x for _, x in chunk])):
            have[h] = np.rint(v * (127 / max(float(np.abs(v).max()), 1e-9))
                              ).astype(np.int8).tobytes()
    return {"s": SPLIT, "h": hashes,
            "v": base64.b64encode(b"".join(have[h] for h in hashes)).decode()}


def reindex(store, *, force: bool = False, progress=None) -> dict:
    """Embed records that have no vector, or whose vector is out of date.

    Returns counts rather than the vectors themselves — this is a maintenance
    operation, and 400 records worth of floats is not something to hand back.
    """
    records = store.dump()
    known = store.vectors()
    # Out of date: the text changed, the vector came from a different model, or the
    # pieces are missing (written before 1.12) or were cut by other rules.
    todo = [r for r in records
            if force or not _is_current(known.get((r["namespace"], r["name"])), r)]
    for i, record in enumerate(todo, 1):
        _index(store, record, known.get((record["namespace"], record["name"])), force)
        if progress:
            progress(i, len(todo))
    return {"indexed": len(todo), "skipped": len(records) - len(todo), "total": len(records)}


def _index(store, record: dict, old: dict | None, force: bool = False) -> None:
    fp = fingerprint(record)
    if not force and old and old["fp"] == fp and old.get("m") == embed.MODEL_ID:
        vector = old["v"]
    else:
        vector = embed.embed([embed.text_for(record)])[0]
    parts = _embed_parts([x for _, x in pieces(record)],
                         None if force else (old or {}).get("parts"))
    store.set_vector(record["namespace"], record["name"], vector, fp,
                     model=embed.MODEL_ID, parts=parts)


def usable(vectors: dict) -> dict:
    """Only the vectors this model produced.

    Anything else is not a worse match, it is a meaningless one — a different model's
    384 numbers share no space with these. Dropping them silently is right for a search
    (fewer results, all valid); what must NOT happen is ranking them. `stale_count`
    below is how the user finds out an index needs rebuilding.
    """
    return {k: v for k, v in vectors.items() if v.get("m") == embed.MODEL_ID}


def stale_count(vectors: dict) -> int:
    """How many stored vectors came from another model (or from before 1.1.0)."""
    return sum(1 for v in vectors.values() if v.get("m") != embed.MODEL_ID)


def _cosine(a: list[float], b: list[float]) -> float:
    # the stored vectors are already L2-normalised, so a dot product is the cosine
    return sum(x * y for x, y in zip(a, b))


def index_one(store, namespace: str, name: str, description: str, content: str,
              *, pieces_later: bool = False) -> bool:
    """Embed one record and store its vectors. False when the model is not installed.
    `pieces_later` does only the first vector and leaves the pieces to the Worker."""
    if not embed.is_ready():
        return False
    record = {"namespace": namespace, "name": name, "description": description,
              "content": content}
    old = store.vector(namespace, name)
    if pieces_later:
        store.set_vector(namespace, name, embed.embed([embed.text_for(record)])[0],
                         fingerprint(record), model=embed.MODEL_ID,
                         parts=(old or {}).get("parts"))
    else:
        _index(store, record, old)
    return True


class Worker:
    """Keeps the vectors in step with the records, in the background.

    The store says when a record changed (`store.changed`), whatever changed it: an agent,
    the admin web, a restore. Until 1.11.0 each tool had to renew the vector itself, and
    edit, revert and move did not. The first round also catches up on everything an older
    version left behind."""

    SETTLE_SECONDS = 1.0   # several saves in a row are one round

    def __init__(self, store) -> None:
        self.store = store
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        if self._thread is not None or not embed.is_ready():
            return False
        self.store.changed.set()
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="ai-memory-vectors")
        self._thread.start()
        self.store.vectors_in_background = True
        return True

    def _loop(self) -> None:
        import time
        said = ""
        while True:
            self.store.changed.wait()
            time.sleep(self.SETTLE_SECONDS)
            self.store.changed.clear()
            try:
                reindex(self.store)
                said = ""
            except Exception as e:  # must never take the server down
                if self.store.closed:
                    return
                if str(e) != said:  # it tries again every minute
                    said = str(e)
                    print(f"[ai-memory] renewing the search vectors failed: {e}", flush=True)
                time.sleep(60)
                self.store.changed.set()


def _readable(vectors: dict, readable) -> dict:
    return vectors if readable is None else {k: v for k, v in vectors.items()
                                             if readable(k[0])}


def similar_to(store, namespace: str, name: str, *, limit: int = 5,
               threshold: float = 0.4, agent: str | None = None,
               readable=None) -> list[dict]:
    """Records resembling one specific record, most alike first. `readable(namespace)`
    is the caller's ACL, applied before the limit."""
    vectors = _readable(usable(store.vectors(agent=agent)), readable)
    target = vectors.get((namespace, name))
    if target is None:
        raise LookupError(
            f"{namespace}/{name} has no vector yet — run `ai-memory-manage embed --index`")
    hits = [
        {"namespace": ns, "name": nm, "score": round(_cosine(target["v"], data["v"]), 3)}
        for (ns, nm), data in vectors.items()
        if (ns, nm) != (namespace, name) and _cosine(target["v"], data["v"]) >= threshold
    ]
    hits.sort(key=lambda h: h["score"], reverse=True)
    return hits[:limit]


def overlaps(store, *, threshold: float = 0.65, limit: int = 20,
             agent: str | None = None, readable=None) -> list[dict]:
    """Pairs of records that look like they cover the same ground.

    The default was 0.75 until the first run over a real store, where the one genuine
    duplicate scored 0.698 and would have been missed — while a merely related pair
    (two records about the same air conditioner) scored 0.737. Textual resemblance and
    actual redundancy are not the same thing, so no threshold separates them: this is
    a magnifying glass, not a verdict, which is also why it reports and never merges.
    """
    vectors = _readable(usable(store.vectors(agent=agent)), readable)
    keys = sorted(vectors)
    pairs = []
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            score = _cosine(vectors[a]["v"], vectors[b]["v"])
            if score >= threshold:
                pairs.append({"a": f"{a[0]}/{a[1]}", "b": f"{b[0]}/{b[1]}",
                              "score": round(score, 3)})
    pairs.sort(key=lambda p: p["score"], reverse=True)
    return pairs[:limit]


def search(store, query: str, *, limit: int = 10, threshold: float = 0.25,
           agent: str | None = None, readable=None, excerpt: int = 0,
           among=None) -> list[dict]:
    """Semantic search: finds records by meaning, where the word search finds none.

    Complements `store.search()` rather than replacing it — exact terms (an IP, an
    entity id, a token) are what the keyword search is good at, and this is worse at
    them. `readable(namespace)` is the caller's ACL and `among` a set of (namespace, name)
    to stay within, both applied before the limit. `excerpt` adds `match`: the section and
    about that many characters of the piece that fits.
    """
    out = []
    for hit, place in _ranked(store, query, limit, threshold, agent, readable, among):
        match = place(excerpt) if excerpt else None
        out.append({**hit, "match": match} if match else hit)
    return out


def _ranked(store, query, limit, threshold, agent, readable, among) -> list[tuple]:
    """(hit, a function that finds its place in the text), best first. A function,
    because finding the place reads the whole record and most hits do not need it."""
    import math

    import numpy as np
    vectors = _readable(usable(store.vectors(agent=agent)), readable)
    if among is not None:
        vectors = {k: v for k, v in vectors.items() if k in among}
    if not vectors:
        return []
    q = embed.embed([query])[0]
    keys = list(vectors)
    score = np.array([vectors[k]["v"] for k in keys], dtype=np.float32) @ q
    best = [None] * len(keys)
    raw, counts, owners = [], [], []
    for i, k in enumerate(keys):
        parts = vectors[k].get("parts")
        if parts and parts.get("s") == SPLIT and parts["h"]:
            raw.append(base64.b64decode(parts["v"]))
            counts.append(len(parts["h"]))
            owners.append(i)
    if raw:
        m = np.frombuffer(b"".join(raw), dtype=np.int8).reshape(-1, embed.DIM).astype(np.float32)
        fits = (m @ q) / np.maximum(np.linalg.norm(m, axis=1), 1e-9)
        start = 0
        for i, n in zip(owners, counts):
            top = int(np.argmax(fits[start:start + n]))
            x = fits[start + top] - MANY_PIECES * math.log(n)
            best[i] = top
            score[i] = max(score[i], x)
            start += n
    hits = []
    for i in np.argsort(-score, kind="stable"):
        if len(hits) >= limit or score[i] < threshold:
            break
        ns, name = keys[i]
        try:
            rec = store.peek(ns, name, agent=agent)
        except ValueError:  # damaged since it was indexed
            rec = None
        if rec is None:  # deleted in this very moment
            continue
        hits.append(({"namespace": ns, "name": name, "score": round(float(score[i]), 3),
                      "description": rec["description"]},
                     functools.partial(_place, store, keys[i], best[i],
                                       (vectors[keys[i]].get("parts") or {}).get("h"))))
    return hits


def _place(store, key: tuple[str, str], piece: int | None, hashes: list[str] | None,
           chars: int) -> dict | None:
    try:
        rec = store.text(*key) if piece is not None else None
    except ValueError:  # damaged since it was indexed
        rec = None
    found = pieces(rec) if rec else []
    # a record changed a moment ago can have other pieces than its vectors
    if piece is None or piece >= len(found) or _hash(found[piece][1]) != hashes[piece]:
        return None
    return words.place(rec["content"], found[piece][0], chars)


def joined(store, query: str, *, limit: int = 10, namespaces: list[str] | None = None,
           type: str | None = None, tags: list[str] | None = None,
           agent: str | None = None, readable=None, excerpt: int = 0,
           places: int = 5) -> list[dict]:
    """Word search and meaning search as one list, in the shape of `store.search()`.

    Each list gives a record points for its place in it (reciprocal rank fusion), because
    the scores of the two have nothing in common. `found_by` says which one found it.
    Only the first `places` hits get an excerpt: it makes a hit half as long again, and
    the lower ones are rarely the answer.
    Words only when the model is missing or broken (embed.last_error), when the query is a
    single word, or when it holds an exact string (an address, a path, an entity id): meaning
    adds only noise there.
    """
    kw = dict(namespaces=namespaces, type=type, tags=tags, agent=agent, readable=readable)
    depth = max(JOIN_DEPTH, limit)
    ranked = None
    if len(words.terms_of(query)) >= 2 and not words.has_exact(query) and embed.is_ready():
        known = store.matching(**kw)
        try:
            ranked = _ranked(store, query, depth, JOIN_THRESHOLD, agent, readable, known.keys())
        except Exception as e:  # a broken model must not take the word search with it
            embed.report(e)
    if ranked is None:
        out = [{**h, "found_by": "words"} for h in store.search(query, limit=limit, **kw)]
        for h in out[:places] if excerpt else ():
            match = store.excerpt(h["namespace"], h["name"], query, excerpt)
            if match:
                h["match"] = match
        return out
    by_words = store.search(query, limit=depth, **kw)
    # A question in another language than the records matches only words that happen to look
    # the same, so the word search gets as much say as there are words it knows. A record
    # that holds a rare word of the question gets more, whatever language the rest is in.
    trust, rare, holders = store.known_words(query, **kw)
    points: dict = {}
    for place, h in enumerate(by_words, 1):
        key = (h["namespace"], h["name"])
        say = max(trust, rare if key in holders else 0) * (h["score"] / by_words[0]["score"]) ** 0.5
        points[key] = JOIN_WORDS * say / (JOIN_K + place)
    for place, (h, _) in enumerate(ranked, 1):
        key = (h["namespace"], h["name"])
        points[key] = points.get(key, 0) + 1 / (JOIN_K + place)
    worded = {(h["namespace"], h["name"]) for h in by_words}
    meant = {(h["namespace"], h["name"]): place for h, place in ranked}
    out = []
    for key in sorted(points, key=lambda k: -points[k])[:limit]:
        if key not in known:  # written in this very moment
            continue
        hit = {**known[key], "score": round(points[key] * 100, 2),
               "found_by": ("both" if key in meant else "words") if key in worded else "meaning"}
        if excerpt and len(out) < places:
            match = store.excerpt(*key, query, excerpt) if key in worded else None
            if not match and key in meant:
                match = meant[key](excerpt)
            if match:
                hit["match"] = match
        out.append(hit)
    return out


def index_status(store) -> dict:
    """How much of the store is indexed and how much has drifted since."""
    records = store.dump()
    known = store.vectors()
    missing = stale = 0
    for r in records:
        entry = known.get((r["namespace"], r["name"]))
        if entry is None:
            missing += 1
        elif not _is_current(entry, r):
            stale += 1
    return {"total": len(records), "indexed": len(records) - missing,
            "missing": missing, "stale": stale,
            "up_to_date": len(records) - missing - stale}
