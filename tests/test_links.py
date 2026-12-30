"""Test of the shared wiki-link parser (features/links.py), on-read link graph
resolution in SecureStore, lifecycle consistency, ACL filtering, and no plaintext leaks.
"""

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import os
import sys
import tempfile

from ai_memory.core.store import SecureStore
from ai_memory.features import links
from ai_memory.server import server

PW = "links-test-passphrase"
ok = True


def check(label: str, cond: bool) -> None:
    global ok
    ok = ok and bool(cond)
    print(f"  {'OK  ' if cond else 'FAIL'} {label}")


def raises(exc, fn, *args, **kwargs) -> bool:
    try:
        fn(*args, **kwargs)
    except exc:
        return True
    return False


def pairs(items: list[dict]) -> set[tuple[str, str]]:
    return {(x["namespace"], x["name"]) for x in items}


def edge_set(store: SecureStore, agent: str | None = None) -> set[tuple[str, str]]:
    return {(e["source"], e["target"]) for e in store.graph(agent=agent)["links"]}


# ---------- 1. Parser unit tests ----------
print("Parser:")
extracted = links.extract_targets(
    "Plain [[alpha]], qualified [[work/beta]], alias [[gamma|Displayed Gamma]], "
    "qualified alias [[shared/delta|D]], spaces [[  epsilon  |  E  ]], dup [[alpha]], "
    "dup alias [[alpha|Again]], placeholder [[link]] [[NS/NAME]] [[...]], "
    "empty [[   ]] [[|only-label]], unclosed [[broken, nested [[a [[b]]]], "
    "inline `[[in-code]]`, fenced:\n```md\n[[in-fence]]\n[[fence/item|x]]\n```"
)
check("extracts targets with aliases, strips whitespace, deduplicates",
      extracted == ["alpha", "work/beta", "gamma", "shared/delta", "epsilon", "b"])
check("parse_target splits qualified and bare names",
      links.parse_target("work/beta") == ("work", "beta")
      and links.parse_target("alpha") == (None, "alpha"))

# ---------- 2. Resolution priority & Resolver ----------
print("Resolution priority:")
recs = [
    ("work", "item"),
    ("shared", "item"),
    ("other", "item"),
    ("shared", "global"),
    ("alpha", "unique"),
    ("beta", "ambig"),
    ("gamma", "ambig"),
]
resolver = links.Resolver(recs)
check("same namespace beats shared and others",
      links.resolve_targets(["item"], "work", recs) == [("work", "item")])
check("shared beats other unique namespaces",
      links.resolve_targets(["item"], "alpha", recs) == [("shared", "item")])
check("single non-shared match resolves",
      links.resolve_targets(["unique"], "work", recs) == [("alpha", "unique")])
check("ambiguous bare target across foreign namespaces is skipped",
      links.resolve_targets(["ambig"], "work", recs) == [])
check("ambiguous_namespaces reports conflicting namespaces",
      resolver.ambiguous_namespaces("ambig", "work") == ["beta", "gamma"]
      and resolver.ambiguous_namespaces("item", "work") == []
      and resolver.ambiguous_namespaces("beta/ambig", "work") == [])
check("qualified target resolves exact namespace",
      links.resolve_targets(["other/item", "beta/ambig", "missing/item"], "work", recs)
      == [("other", "item"), ("beta", "ambig")])
check("qualified target has lowercase fallback",
      links.resolve_targets(["WORK/Item"], "alpha", recs) == [("work", "item")])
check("resolve_targets deduplicates equivalent forms",
      links.resolve_targets(["item", "work/item", "item|Alias"], "work", recs)
      == [("work", "item")])

# ---------- 3. Store lifecycle, on-read resolution, ACL, and plaintext check ----------
print("Store lifecycle:")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    db = os.path.join(tmp, "memory.db")
    s = SecureStore(db, PW)

    check("no stored memory_links table exists",
          s.db.execute("SELECT 1 FROM sqlite_master WHERE name='memory_links'").fetchone() is None)

    SECRET_NAME = "tajny-nazev-zaznamu"
    SECRET_ALIAS = "SUPER-TAJNY-ALIAS"
    SECRET_BODY = "Obsah s tajnou poznamkou"

    s.write(content=f"{SECRET_BODY} a odkaz na [[beta|{SECRET_ALIAS}]] a [[budouci]]. "
                    f"Self: [[{SECRET_NAME}]].",
            description="alpha desc", agent="user", namespace="shared",
            name=SECRET_NAME, _trusted=True)
    s.write(content=f"Zpet na [[{SECRET_NAME}]] i [[shared/{SECRET_NAME}|alias]].",
            description="beta desc", agent="user", namespace="shared",
            name="beta", _trusted=True)

    check("outgoing links resolve existing target and skip self-link",
          pairs(s.outgoing_links("shared", SECRET_NAME)) == {("shared", "beta")})
    check("backlinks match outgoing link",
          pairs(s.backlinks("shared", "beta")) == {("shared", SECRET_NAME)})
    check("reverse edge returned without duplicates",
          pairs(s.outgoing_links("shared", "beta")) == {("shared", SECRET_NAME)})

    # Forward-linking: creating target later links existing record pointing to it
    s.write(content="Ted uz existuji.", description="future", agent="user",
            namespace="shared", name="budouci", _trusted=True)
    check("creating a record resolves existing records referencing it",
          pairs(s.backlinks("shared", "budouci")) == {("shared", SECRET_NAME)})
    check("beta's outgoing link stays intact",
          pairs(s.outgoing_links("shared", "beta")) == {("shared", SECRET_NAME)})

    # Update removes/changes links
    s.write(content="Novy cil.", description="gamma", agent="user",
            namespace="shared", name="gamma", _trusted=True)
    s.update(namespace="shared", name=SECRET_NAME, agent="user",
             content="Ted uz jen [[gamma]].", _trusted=True)
    check("update replaces outgoing links",
          pairs(s.outgoing_links("shared", SECRET_NAME)) == {("shared", "gamma")})
    check("removed link gone from old target backlinks",
          pairs(s.backlinks("shared", "beta")) == set())
    check("removed link gone from buduoci backlinks",
          pairs(s.backlinks("shared", "budouci")) == set())
    check("new link present in gamma backlinks",
          pairs(s.backlinks("shared", "gamma")) == {("shared", SECRET_NAME)})

    # Revert updates resolved links to match restored content
    s.revert("shared", SECRET_NAME, 0, agent="user")
    check("revert restores links from previous version",
          pairs(s.outgoing_links("shared", SECRET_NAME))
          == {("shared", "beta"), ("shared", "budouci")})
    check("revert drops link absent in restored version",
          pairs(s.backlinks("shared", "gamma")) == set())

    # Update to linkless content clears outgoing links
    s.update(namespace="shared", name="gamma", agent="user", content="Zadne odkazy.", _trusted=True)
    check("clearing content clears outgoing links",
          s.outgoing_links("shared", "gamma") == [])

    # Delete and restore_deleted
    s.delete("shared", "budouci", agent="user", _trusted=True)
    check("delete drops incoming edges to deleted record",
          pairs(s.outgoing_links("shared", SECRET_NAME)) == {("shared", "beta")})
    deleted_id = next(d["id"] for d in s.deleted("shared") if d["name"] == "budouci")
    s.restore_deleted(deleted_id)
    check("restore_deleted re-establishes incoming links",
          pairs(s.backlinks("shared", "budouci")) == {("shared", SECRET_NAME)})

    # Purge removes edges
    s.write(content="Odkaz na [[gamma]] a zpet.", description="temp", agent="user",
            namespace="shared", name="temp-purge", _trusted=True)
    s.update(namespace="shared", name="gamma", agent="user",
             content="Vidim [[temp-purge]].", _trusted=True)
    s.purge("shared", "temp-purge")
    check("purge removes both outgoing and incoming edges",
          s.outgoing_links("shared", "gamma") == [])

    # Delete namespace removes edges involving it
    s.write(content="Ref na [[shared/beta]].", description="n1", agent="user",
            namespace="tempns", name="n1", _trusted=True)
    s.update(namespace="shared", name="gamma", agent="user",
             content="Ref na [[tempns/n1]].", _trusted=True)
    check("cross-namespace link resolved",
          pairs(s.outgoing_links("tempns", "n1")) == {("shared", "beta")}
          and pairs(s.outgoing_links("shared", "gamma")) == {("tempns", "n1")})
    s.delete_namespace("tempns")
    check("delete_namespace clears links to deleted namespace",
          s.outgoing_links("shared", "gamma") == [])

    # Rename namespace updates references atomically and rolls back on failure
    s.write(content="Internal [[oldns/b]] and [[shared/beta]].", description="a",
            agent="user", namespace="oldns", name="a", _trusted=True)
    s.write(content="Back [[a]].", description="b",
            agent="user", namespace="oldns", name="b", _trusted=True)
    s.update(namespace="shared", name="gamma", agent="user",
             content="Outside [[oldns/a]].", _trusted=True)
    before_edges = edge_set(s)
    hid = s.db.execute("SELECT id FROM history WHERE namespace='oldns' LIMIT 1").fetchone()[0]
    orig_ct = s.db.execute("SELECT ct FROM history WHERE id=?", (hid,)).fetchone()[0]
    s.db.execute("UPDATE history SET ct=? WHERE id=?", (b"corrupt", hid))
    s.db.commit()
    check("failed rename_namespace raises", raises(Exception, s.rename_namespace, "oldns", "newns"))
    check("failed rename_namespace leaves graph unchanged", before_edges == edge_set(s))
    s.db.execute("UPDATE history SET ct=? WHERE id=?", (orig_ct, hid))
    s.db.commit()

    s.rename_namespace("oldns", "newns")
    check("rename_namespace updates internal outgoing links",
          pairs(s.outgoing_links("newns", "a")) == {("newns", "b"), ("shared", "beta")})
    check("rename_namespace updates internal backlinks",
          pairs(s.backlinks("newns", "b")) == {("newns", "a")})
    check("rename_namespace updates cross-namespace links",
          pairs(s.outgoing_links("shared", "gamma")) == {("newns", "a")})

    # memory_move keeps links consistent (bare link in source ns -> moved target in shared)
    s.write(content="Bare link to [[moveme]].", description="holder",
            agent="user", namespace="newns", name="holder", _trusted=True)
    s.write(content="Moves to shared; sees [[shared/beta]].", description="moveme",
            agent="user", namespace="newns", name="moveme", _trusted=True)
    old_store, old_mode = server.STORE, server.MODE_HTTP
    server.STORE, server.MODE_HTTP = s, False
    try:
        server.memory_move("newns", "moveme", "shared")
    finally:
        server.STORE, server.MODE_HTTP = old_store, old_mode
    check("memory_move re-links bare incoming link to new namespace",
          pairs(s.outgoing_links("newns", "holder")) == {("shared", "moveme")})
    check("memory_move preserves outgoing link from moved record",
          pairs(s.outgoing_links("shared", "moveme")) == {("shared", "beta")})

    # Dynamic resolution always stays consistent with live records
    s.write(content="Shared target.", description="s", agent="user",
            namespace="shared", name="dyn", _trusted=True)
    s.write(content="Points at [[dyn]].", description="d", agent="user",
            namespace="newns", name="src-dyn", _trusted=True)
    check("bare link initially resolves to shared/dyn",
          pairs(s.outgoing_links("newns", "src-dyn")) == {("shared", "dyn")})
    s.write(content="Local target.", description="l", agent="user",
            namespace="newns", name="dyn", _trusted=True)
    check("closer same-namespace target replaces shared/dyn immediately",
          pairs(s.outgoing_links("newns", "src-dyn")) == {("newns", "dyn")})
    s.delete("newns", "dyn", agent="user", _trusted=True)
    check("deleting closer target falls back to shared/dyn immediately",
          pairs(s.outgoing_links("newns", "src-dyn")) == {("shared", "dyn")})

    # ---------- 4. Two-layer ACL ----------
    print("ACL:")
    s.add_agent("reader", {"shared": "r", "secretns": "none", "*": "none"})
    s.add_agent("full", {"shared": "rw", "secretns": "r", "*": "none"})
    s.write(content="Links to [[shared/beta]].", description="secret ns rec",
            agent="user", namespace="secretns", name="hidden-ns", _trusted=True)
    s.write(content="Links to [[shared/beta]].", description="restricted rec",
            agent="user", namespace="shared", name="hidden-share", _trusted=True)
    s.update(namespace="shared", name="hidden-share", agent="user",
             share=["full"], _set_share=True, _trusted=True)
    s.update(namespace="shared", name="beta", agent="user",
             content=f"Links [[{SECRET_NAME}]], [[secretns/hidden-ns]], [[hidden-share]].",
             _trusted=True)

    check("admin sees all backlinks of beta",
          {("secretns", "hidden-ns"), ("shared", "hidden-share"), ("shared", SECRET_NAME)}
          <= pairs(s.backlinks("shared", "beta")))
    check("reader does not see namespace-denied or share-denied backlinks",
          pairs(s.backlinks("shared", "beta", agent="reader"))
          == {("shared", SECRET_NAME), ("shared", "moveme")})
    check("reader does not see namespace-denied or share-denied outgoing links",
          pairs(s.outgoing_links("shared", "beta", agent="reader")) == {("shared", SECRET_NAME)})
    check("full agent sees share-allowed and namespace-allowed links",
          pairs(s.outgoing_links("shared", "beta", agent="full"))
          == {("secretns", "hidden-ns"), ("shared", "hidden-share"), ("shared", SECRET_NAME)})
    check("reader gets FileNotFoundError probing namespace-denied record",
          raises(FileNotFoundError, s.backlinks, "secretns", "hidden-ns", agent="reader"))
    check("reader gets FileNotFoundError probing share-denied record",
          raises(FileNotFoundError, s.outgoing_links, "shared", "hidden-share", agent="reader"))

    # Agent edit keeps owner's link to a hidden target intact
    s.add_agent("writer", {"shared": "rw", "secretns": "none", "*": "none"})
    s.update(namespace="shared", name="beta", agent="writer",
             content=f"Links [[{SECRET_NAME}]], [[secretns/hidden-ns]], [[hidden-share]] edited.",
             _viewer="writer")
    check("agent edit does not drop owner's hidden target link",
          ("shared/beta", "secretns/hidden-ns") in edge_set(s))
    check("agent still does not see hidden target link in graph",
          ("shared/beta", "secretns/hidden-ns") not in edge_set(s, agent="writer"))

    # ---------- 5. No plaintext leakage on disk ----------
    print("Security:")
    s.close()

    raw = open(db, "rb").read()
    for forbidden in (SECRET_NAME, SECRET_ALIAS, SECRET_BODY, "hidden-ns", "hidden-share"):
        check(f"db file does not contain plaintext {forbidden!r}",
              forbidden.encode() not in raw)

print("\n" + ("LINKS OK" if ok else "LINKS FAILED"))
sys.exit(0 if ok else 1)
