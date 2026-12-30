"""Word search: an index that lives in RAM only.

Until 1.11.0 a search cut the query at everything outside a-z and 0-9 and counted raw
substrings. "záloha paměti" became z, loha, pam and ti, and the longest record won
nearly every question, because it held the most copies of "the".

* Text is folded: lower case, accents removed, so "zaloha" finds "záloha".
* Records are ranked with BM25: a rare word weighs more, a long record gets no advantage,
  and the name and the description weigh more than the body.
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
from bisect import bisect_left
from collections import Counter

from ai_memory.features import sections

WORD = re.compile(r"[^\W_]+")
FIELD_WEIGHT = {"name": 8, "description": 4, "tags": 4}
K1, B = 1.2, 0.9      # measured on 44 questions over 66 records of very uneven length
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


class Index:
    """Not thread-safe by itself: the store calls it under its own lock."""

    def __init__(self) -> None:
        self.docs: dict = {}      # key -> {"nonce", "meta", "tf", "len", "text"}
        self.post: dict = {}      # word -> {key: weighted count}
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
                self._add(key, nonce, load(key))
        for key in [k for k in self.docs if k not in seen]:
            self._drop(key)

    def _add(self, key, nonce, payload: dict) -> None:
        body = fold(payload.get("content") or "")
        tf = Counter(WORD.findall(body))
        size = sum(tf.values())
        head = {"name": fold(payload["name"]),
                "description": fold(payload.get("description") or ""),
                "tags": fold(" ".join(payload.get("tags") or []))}
        for field, text in head.items():
            for w in WORD.findall(text):
                tf[w] += FIELD_WEIGHT[field]
                size += 1
        self.docs[key] = {"nonce": nonce, "tf": tf, "len": size,
                          "head": "\n".join(head.values()), "body": body,
                          "meta": {k: v for k, v in payload.items() if k != "content"}}
        for w, n in tf.items():
            if w not in self.post:
                self.post[w] = {}
                self._vocab = None
            self.post[w][key] = n

    def _drop(self, key) -> None:
        doc = self.docs.pop(key, None)
        for w in (doc["tf"] if doc else ()):
            held = self.post[w]
            del held[key]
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
        """{key: weighted count} of the visible records a term is found in."""
        found: dict = {}
        if len(term) > 1:
            keys = set(allowed)
            for w in term:
                keys &= self.post.get(w, {}).keys()
            rx = _phrase(term)
            for k in keys:
                n = (len(rx.findall(self.docs[k]["body"]))
                     + FIELD_WEIGHT["description"] * len(rx.findall(self.docs[k]["head"])))
                if n:
                    found[k] = n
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
                for k, n in self.post.get(w, {}).items():
                    if k in allowed:
                        found[k] = found.get(k, 0) + n * worth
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

    def search(self, query: str, allowed: set) -> list[tuple[object, float]]:
        """(key, score) of the matching records among `allowed`, best first."""
        terms = terms_of(query)
        if not terms or not allowed:
            return []
        total = len(allowed)
        average = sum(self.docs[k]["len"] for k in allowed) / total or 1
        score: dict = {}
        for term in terms:
            found = self._counts(term, allowed)
            idf = math.log(1 + (total - len(found) + 0.5) / (len(found) + 0.5))
            for k, n in found.items():
                norm = K1 * (1 - B + B * self.docs[k]["len"] / average)
                score[k] = score.get(k, 0) + idf * n * (K1 + 1) / (n + norm)
        if not score:
            return self._inside(query, allowed)
        ranked = [(k, round(s, 2) or 0.01) for k, s in score.items()]
        ranked.sort(key=lambda x: (-x[1], self.docs[x[0]]["len"]))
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
