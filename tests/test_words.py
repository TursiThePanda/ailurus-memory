"""Word search (features/words.py): accents, ranking, exact strings, access, excerpts.

The index is in RAM and follows the store by itself, so most checks here change a record
in one way or another and then ask again.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ai_memory.core.store import SecureStore
from ai_memory.features import words

PW = "words-test-passphrase"
ok = True


def check(label: str, cond: bool) -> None:
    global ok
    ok = ok and bool(cond)
    print(f"  {'OK  ' if cond else 'FAIL'} {label}")


check("folding keeps the length", all(len(words.fold(x)) == len(x) for x in
      ("Příliš žluťoučký KŮŇ", "straße", "İstanbul", "ﬁne ½ ǅ", "Ωμέγα", "日本語")))
check("folding drops case and accents", words.fold("Příliš KŮŇ") == "prilis kun")

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    path = os.path.join(tmp, "memory.db")
    s = SecureStore(path, PW)

    def put(name, content, description="", ns="shared", **kw):
        s.write(content=content, description=description, agent="claude", namespace=ns,
                name=name, _trusted=True, **kw)

    def names(query, **kw):
        return [h["name"] for h in s.search(query, **kw)]

    put("backup", "Záloha paměti běží každou noc ve tři.", "Zálohování na NAS")
    put("long-log", "the log of the week and what the team did for the store. " * 400
        + "One backup of the photos.", "A long log")
    put("redis", "We did not take Redis: a second service to run.", "Why SQLite and not Redis")
    put("router", "The router is at 192.168.1.5 and the switch at 192.168.1.50.\n\n"
        "## Sensors\nThe entity is sensor.living_room_temp, set in /etc/hosts.d/lan.conf.",
        "Network at home")

    check("a word with accents is found", names("záloha paměti")[:1] == ["backup"])
    check("...and typed without them", names("zaloha pameti")[:1] == ["backup"])
    check("another ending of the word", names("zálohy")[:1] == ["backup"])
    check("a long record does not win on common words",
          names("why did we not take redis for the store")[:1] == ["redis"])
    check("part of a word is found when nothing else is", names("outer") == ["router"])

    # --- a very long record: scored by its best section (1.12.1) ---
    chapters = "\n\n".join(f"## Part {i}\n" + f"Notes on topic{i} and the server. " * 60
                           for i in range(40))
    put("project", chapters + "\n\n## Queue\nWe decided against Kafka for the queue: "
        "too much to run.\n\n## Rest\n" + "The server again. " * 900, "The whole project")
    for i in range(12):
        put(f"short-{i}", f"We decided about the server for job{i} against the plan.", "Note")
    check("the only record with the answer comes first, however long it is",
          names("we decided against Kafka for the server")[:1] == ["project"])
    check("...and the excerpt shows the section",
          s.search("decided against Kafka", excerpt=120)[0]["match"]["section"] == "Queue")
    put("edge", "word " * (words.PART_WORDS - 2) + "10.20.30.40 and more", "Edge")
    check("an address across the edge of two pieces", names("10.20.30.40") == ["edge"])
    check("an exact string in a late section", names("topic39") == ["project"])
    put("spread", "## A\nThe okapi eats.\n\n## B\nThe teapot is blue.", "Two things")
    put("together", "## A\nNothing.\n\n## B\nThe okapi has a teapot.", "One thing")
    check("words in one section beat the same words far apart",
          names("okapi teapot") == ["together", "spread"])
    put("no-text", "", "Only a description about a zeppelin")
    check("a record without a text is found by its description",
          names("zeppelin") == ["no-text"])
    check("nothing for a word nobody wrote", names("xylophone") == [])
    check("nothing for an empty query", names("") == [] and names(" ... ") == [])

    check("an address is found", names("192.168.1.5") == ["router"])
    put("other", "The printer is at 192.168.1.50.", "Printer")
    check("...as a whole, not the longer one", names("192.168.1.5") == ["router"])
    check("an entity id", names("sensor.living_room_temp") == ["router"])
    check("a path", names("/etc/hosts.d/lan.conf") == ["router"])
    check("a name with hyphens", names("long-log")[:1] == ["long-log"])

    check("what counts as an exact string",
          all(map(words.has_exact, ("10.0.0.7", "sensor.x", "/etc/fstab", "a_b", "v1.2", "CVE-2026-1")))
          and not any(map(words.has_exact, ("read-only mode", "What is it?", "a. b"))))

    # --- excerpts ---
    m = s.search("living_room_temp", excerpt=80)[0].get("match") or {}
    check("a hit names the section and shows the place",
          m.get("section") == "Sensors" and "living_room" in m.get("text", ""))
    check("...within the size asked for", len(m.get("text", "")) <= 84)
    check("no excerpt unless asked", "match" not in s.search("router")[0])
    check("none for a hit in the description only",
          "match" not in s.search("home", excerpt=80)[0])
    check("an excerpt works on accents",
          "Záloha" in s.search("zaloha", excerpt=80)[0]["match"]["text"])
    check("the text at the far end of a long record",
          "photos" in s.search("photos", excerpt=80)[0]["match"]["text"])

    # --- the index follows every kind of change ---
    s.update(namespace="shared", name="redis", agent="claude", content="Now about walruses.")
    check("after an update", names("walruses") == ["redis"])
    s.revert("shared", "redis", 0, agent="claude")
    check("after a revert", names("walruses") == [] and "redis" in names("second service"))
    s.delete("shared", "redis", agent="claude")
    check("after a delete", "redis" not in names("redis"))
    s.restore_deleted(s.deleted()[0]["id"])
    check("after a restore", "redis" in names("redis"))
    put("one", "Capybara facts.", ns="old-ns")
    s.rename_namespace("old-ns", "new-ns")
    check("after renaming a namespace",
          [h["namespace"] for h in s.search("capybara")] == ["new-ns"])
    second = SecureStore(path, PW)
    second.write(content="Written by another process: narwhal.", description="n",
                 agent="claude", namespace="shared", name="elsewhere")
    second.close()
    check("after a change made by another process", names("narwhal") == ["elsewhere"])

    # --- what an agent may not see leaves no trace ---
    put("secret", "The merger with Initech.", ns="private")
    put("hidden", "The merger is on Friday.")
    s.update(namespace="shared", name="hidden", agent="user", _trusted=True,
             share=["somebody"], _set_share=True)
    put("mine", "A merger of two lists.")
    may = lambda ns: ns != "private"  # noqa: E731
    seen = s.search("merger", agent="claude", readable=may)
    check("hidden records are not found", [h["name"] for h in seen] == ["mine"])
    before = seen[0]["score"]
    for i in range(20):
        put(f"secret-{i}", "merger " * 5, ns="private")
    check("the score does not tell how many hidden records use the word",
          s.search("merger", agent="claude", readable=may)[0]["score"] == before)
    check("hidden records do not use up the limit",
          [h["name"] for h in s.search("merger", agent="claude", readable=may, limit=1)]
          == ["mine"])

    # --- how much of a question the records know ---
    known = lambda q: s.known_words(q, agent="claude", readable=may)[0]  # noqa: E731
    check("a question in the words of the records is known", known("merger lists") == 1.0)
    check("one in another language is not", known("fusione elenchi") == 0.0)
    check("half of it is half", known("merger xxxxxx") == 0.5)
    check("words of hidden records do not count", known("Initech") == 0.0)
    rare = lambda q: s.known_words(q, agent="claude", readable=may)[1:]  # noqa: E731
    check("a rare word names its record, whatever language the rest is in",
          rare("perché non narwhal")[1] == {("shared", "elsewhere")}
          and rare("perché non narwhal")[0] > 0.5)
    check("a hidden record is not named by its rare word", rare("Initech") == (0.0, set()))

    with open(path, "rb") as fh:
        raw = fh.read()
    check("no word reaches the disk", b"capybara" not in raw.lower() and b"narwhal" not in raw)
    s.close()

print("\nWORDS OK" if ok else "\nWORDS FAILED")
sys.exit(0 if ok else 1)
