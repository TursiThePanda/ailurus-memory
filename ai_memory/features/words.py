"""Word search: an index that lives in RAM only.

Until 1.11.0 a search cut the query at everything outside a-z and 0-9 and counted raw
substrings. "záloha paměti" became z, loha, pam and ti, and the longest record won
nearly every question, because it held the most copies of "the".

* Text is folded: lower case, accents removed, so "zaloha" finds "záloha".
* Records are ranked with BM25: a rare word weighs more, and the name and the description
  weigh more than the body.
* A record is worth as much as its best section. Scored as a whole, a very long record lost
  to short ones even when it was the only one with the answer (1.12.0).
* `192.168.1.5`, `sensor.living_room` or a path is matched as a whole, not in pieces.
* When no word matches, the text is looked for inside words.

WHY NOT SQLite FTS5. Its scores count every record in the index, also those the asking
agent may not see. An agent could write a record with a word and read from the score how
many hidden records use it. Here the counts come from the visible records only.

NOTHING IS WRITTEN TO DISK. A word list beside an encrypted store would undo the
encryption. The index is built from the records after unlocking and dies with the process.
"""
from __future__ import annotations

import math
import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections import Counter

from ai_memory.features import sections

WORD = re.compile(r"[^\W_]+")
FIELD_WEIGHT = {"name": 8, "description": 4, "tags": 4}
# Measured on 44 questions in English and Czech and 16 in seven languages, over 66 records
# of ordinary length and over 615 with three very long ones (58 to 154 thousand characters).
K1, B = 1.2, 0.6
PART_WORDS = 400      # a longer section is scored in pieces of this many words
ELSEWHERE = 0.4       # what a word is worth that stands in another part than the best one
MIN_RARE = 4          # shorter words look alike in too many languages
PREFIX, STEM = 0.6, 0.3    # what a longer word, or another ending of the word, is worth
MIN_PREFIX, MIN_STEM = 3, 5


class _Fold(dict):
    def __missing__(self, code: int) -> str:
        c = chr(code)
        base = [x for x in unicodedata.normalize("NFKD", c) if not unicodedata.combining(x)]
        out = (base[0] if base else c).lower()[:1] or c
        self[code] = out
        return out


_FOLD = _Fold()


def fold(text: str) -> str:
    """Lower case without accents. Same length as the NFC form of the text, so a place
    found in one is the same place in the other."""
    return unicodedata.normalize("NFC", text).translate(_FOLD)


def terms_of(query: str) -> list[tuple[str, ...]]:
    """The query as terms. A piece with punctuation inside is one term of several words."""
    out = []
    for piece in fold(query).split():
        words = tuple(WORD.findall(piece))
        if words and words not in out:
            out.append(words)
    return out


_EXACT = re.compile(r"[^\W_][./\\:@_]+[^\W_]|\d-[^\W_]|[^\W_]-\d")


def has_exact(query: str) -> bool:
    """Whether the query holds an address, a path, an entity id, a version."""
    return bool(_EXACT.search(query))


def _phrase(words: tuple[str, ...]) -> re.Pattern:
    return re.compile(r"(?<![^\W_])" + r"[\W_]{1,3}".join(map(re.escape, words))
                      + r"(?![^\W_])")


def _idf(found: int, total: int) -> float:
    return math.log(1 + (total - found + 0.5) / (found + 0.5))


class Index:
    """Not thread-safe by itself: the store calls it under its own lock."""

    def __init__(self) -> None:
        self.docs: dict = {}      # key -> what _add() keeps of a record
        self.post: dict = {}      # word -> the records it stands in
        self._vocab: list | None = None

    def sync(self, rows, load) -> None:
        """Take over what changed. `rows` is (key, nonce); a record gets a new nonce every
        time it is encrypted, so this notices every change, whoever made it, without any
        of the code that writes having to remember to say so."""
        seen = set()
        for key, nonce in rows:
            seen.add(key)
            doc = self.docs.get(key)
            if doc is None or doc["nonce"] != nonce:
                self._drop(key)
                payload = load(key)
                if payload is not None:  # None: it cannot be decrypted
                    self._add(key, nonce, payload)
        for key in [k for k in self.docs if k not in seen]:
            self._drop(key)

    def _add(self, key, nonce, payload: dict) -> None:
        content = unicodedata.normalize("NFC", payload.get("content") or "")
        body = fold(content)
        starts = []      # where each of them begins in the text
        parts = []       # one Counter of words for each section, or piece of a long one
        for _, start, end in sections.spans(content) or [("", 0, len(content))]:
            found = list(WORD.finditer(body, start, end))
            for i in range(0, len(found), PART_WORDS):
                piece = found[i:i + PART_WORDS]
                parts.append(Counter(m[0] for m in piece))
                starts.append(piece[0].start())
        head = {"name": fold(payload["name"]),
                "description": fold(payload.get("description") or ""),
                "tags": fold(" ".join(payload.get("tags") or []))}
        head_tf: Counter = Counter()
        for field, text in head.items():
            for w in WORD.findall(text):
                head_tf[w] += FIELD_WEIGHT[field]
        size = sum(len(WORD.findall(t)) for t in head.values())
        parts = parts or [Counter()]
        words = set(head_tf).union(*parts)
        self.docs[key] = {"nonce": nonce, "words": words, "head_tf": head_tf, "parts": parts,
                          "starts": starts,
                          "lens": [size + sum(p.values()) for p in parts],
                          "head": "\n".join(head.values()), "body": body,
                          "meta": {k: v for k, v in payload.items() if k != "content"}}
        for w in words:
            if w not in self.post:
                self.post[w] = set()
                self._vocab = None
            self.post[w].add(key)

    def _drop(self, key) -> None:
        doc = self.docs.pop(key, None)
        for w in (doc["words"] if doc else ()):
            held = self.post[w]
            held.discard(key)
            if not held:
                del self.post[w]
                self._vocab = None

    def _starting(self, prefix: str):
        if self._vocab is None:
            self._vocab = sorted(self.post)
        i = bisect_left(self._vocab, prefix)
        while i < len(self._vocab) and self._vocab[i].startswith(prefix):
            yield self._vocab[i]
            i += 1

    def _counts(self, term: tuple[str, ...], allowed: set) -> dict:
        """{key: {part: weighted count}} of the visible records a term is found in. The name,
        the description and the tags belong to every part."""
        found: dict = {}
        if len(term) > 1:
            keys = set(allowed)
            for w in term:
                keys &= self.post.get(w, set())
            rx = _phrase(term)
            for k in keys:
                doc = self.docs[k]
                head = FIELD_WEIGHT["description"] * len(rx.findall(doc["head"]))
                # by where it begins: it may run over the edge of a piece
                hits = Counter(bisect_right(doc["starts"], m.start()) - 1
                               for m in rx.finditer(doc["body"]))
                if head or hits:
                    found[k] = {None: head, **hits}
            return found
        word = term[0]
        tiers = [((word,), 1.0)]
        if word.isalpha() and len(word) >= MIN_PREFIX:
            tiers.append((self._starting(word), PREFIX))
        if word.isalpha() and len(word) >= MIN_STEM:
            tiers.append((self._starting(word[:max(4, len(word) - 2)]), STEM))
        done = set()
        for words, worth in tiers:
            for w in words:
                if w in done:
                    continue
                done.add(w)
                for k in self.post.get(w, ()):
                    if k in allowed:
                        doc, hits = self.docs[k], found.setdefault(k, {None: 0})
                        hits[None] += doc["head_tf"].get(w, 0) * worth
                        for i, part in enumerate(doc["parts"]):
                            if w in part:
                                hits[i] = hits.get(i, 0) + part[w] * worth
        return found

    def known(self, query: str, allowed: set) -> float:
        """How much of the query (0 to 1, by length) is words that stand in the visible
        records. Low means it is asked in another language than the records are written in."""
        all_ = have = 0
        for term in terms_of(query):
            size = sum(map(len, term))
            all_ += size
            for w in term:
                forms = [w]
                if len(term) == 1 and w.isalpha() and len(w) >= MIN_PREFIX:
                    forms = self._starting(w)
                if not any(k in allowed for f in forms for k in self.post.get(f, ())):
                    break
            else:
                have += size
        return have / all_ if all_ else 0.0

    def rare(self, query: str, allowed: set) -> tuple[float, set]:
        """How rare (0 to 1) the rarest word of the query is that stands in the visible
        records as it is, and the records it stands in. A name such as `Redis` says more
        about which record is meant than everything else in the question."""
        best: tuple[float, set] = (0.0, set())
        for term in terms_of(query):
            if len(term) == 1 and len(term[0]) >= MIN_RARE:
                held = self.post.get(term[0], set()) & allowed
                if held:
                    worth = _idf(len(held), len(allowed)) / _idf(0, len(allowed))
                    if worth > best[0]:
                        best = worth, held
        return best

    def search(self, query: str, allowed: set) -> list[tuple[object, float]]:
        """(key, score) of the matching records among `allowed`, best first."""
        terms = terms_of(query)
        if not terms or not allowed:
            return []
        total = len(allowed)
        lens = [n for k in allowed for n in self.docs[k]["lens"]]
        average = sum(lens) / len(lens) or 1
        score: dict = {}      # key -> for each term {part: points}
        for term in terms:
            found = self._counts(term, allowed)
            idf = _idf(len(found), total)
            for k, hits in found.items():
                doc, head = self.docs[k], hits.pop(None)
                points = {}
                for i in (range(len(doc["parts"])) if head else hits):
                    n = head + hits.get(i, 0)
                    norm = K1 * (1 - B + B * doc["lens"][i] / average)
                    points[i] = idf * n * (K1 + 1) / (n + norm)
                score.setdefault(k, []).append(points)
        if not score:
            return self._inside(query, allowed)
        ranked = []
        for k, terms_found in score.items():
            # what the best part is worth, and a little for words that stand elsewhere
            anywhere = sum(max(p.values()) for p in terms_found)
            best = max(sum(p.get(i, 0) for p in terms_found)
                       for i in range(len(self.docs[k]["parts"])))
            ranked.append((k, round(best + ELSEWHERE * (anywhere - best), 2) or 0.01))
        ranked.sort(key=lambda x: (-x[1], sum(self.docs[x[0]]["lens"])))
        return ranked

    def _inside(self, query: str, allowed: set) -> list[tuple[object, float]]:
        """No word matched: look for the pieces anywhere, also in the middle of a word."""
        pieces = [p for p in fold(query).split() if len(p) >= MIN_PREFIX]
        if not pieces:
            return []
        out = []
        for k in allowed:
            d = self.docs[k]
            if all(p in d["head"] or p in d["body"] for p in pieces):
                out.append((k, 0.01))
        return out


def excerpt(content: str, query: str, chars: int) -> dict | None:
    """Where in the text the query was found: {"section", "text"}, or None when it was
    found in the name, the description or the tags only."""
    content = unicodedata.normalize("NFC", content or "")
    folded = fold(content)
    places = []  # (position, which term, worth)
    for i, term in enumerate(terms_of(query)):
        if len(term) > 1:
            found = [m.start() for m in _phrase(term).finditer(folded)]
        else:
            w = term[0]
            rx = r"(?<![^\W_])" + re.escape(w)
            found = [m.start() for m in re.finditer(rx + r"(?![^\W_])", folded)]
            if not found and len(w) >= MIN_PREFIX:
                found = [m.start() for m in re.finditer(rx, folded)]
            if not found and len(w) >= MIN_STEM:
                found = [m.start() for m in re.finditer(
                    r"(?<![^\W_])" + re.escape(w[:max(4, len(w) - 2)]), folded)]
            if not found and len(w) >= MIN_PREFIX:
                found = [m.start() for m in re.finditer(re.escape(w), folded)]
        # a word used all over the record says little about where to look
        places += [(p, i, 1 / (1 + math.log(len(found)))) for p in found]
    if not places:
        return None
    places.sort()
    best, best_worth = places[0][0], -1.0
    left = 0
    held: Counter = Counter()
    worth = {}
    for pos, i, w in places:
        held[i] += 1
        worth[i] = w
        while pos - places[left][0] > chars * 2 // 3:
            held[places[left][1]] -= 1
            left += 1
        value = sum(worth[t] for t, n in held.items() if n)
        if value > best_worth:
            best_worth, best = value, places[left][0]
    return place(content, best, chars)


def place(content: str, pos: int, chars: int) -> dict:
    """{"section", "text"} around a position. The text stays inside the section and leaves
    out its heading, which is already there as `section`."""
    for title, start, end in sections.spans(content):
        if start <= pos < end:
            if title:
                body = content.find("\n", start, end) + 1
                if body and content[body:end].strip():
                    start = body
            pos = max(pos, start)
            return {**({"section": title} if title else {}),
                    "text": cut(content[start:end].rstrip(), pos - start, chars)}
    return {"text": cut(content, pos, chars)}


def cut(content: str, pos: int, chars: int) -> str:
    """About `chars` characters around a place, on one line, without half words."""
    start = max(0, pos - chars // 4)
    line = content.rfind("\n", start, pos)
    if line >= 0:
        start = line + 1
    elif start:
        start = content.find(" ", start, pos) + 1 or start
    end = min(len(content), start + chars)
    if end < len(content):
        space = content.rfind(" ", pos + 1, end)
        end = space if space > pos else end
    text = " ".join(content[start:end].split())
    return ("…" if start else "") + text + ("…" if end < len(content) else "")
