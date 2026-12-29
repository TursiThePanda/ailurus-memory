"""Test of the shared wiki-link parser (features/links.py), the encrypted
``memory_links`` index in SecureStore, backfill, ACL filtering, and no plaintext leaks.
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
    ok = ok and cond
    print(f"  {'OK  ' if cond else 'FAIL'} {label}")


def raises(exc, fn, *args, **kwargs) -> bool:
    try:
        fn(*args, **kwargs)
    except exc:
        return True
    return False


def pairs(items: list[dict]) -> set[tuple[str, str]]:
    return {(x["namespace"], x["name"]) for x in items}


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

# ---------- 2. Resolution priority ----------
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
check("same namespace beats shared and others",
      links.resolve_targets(["item"], "work", recs) == [("work", "item")])
check("shared beats other unique namespaces",
      links.resolve_targets(["item"], "alpha", recs) == [("shared", "item")])
check("single non-shared match resolves",
      links.resolve_targets(["unique"], "work", recs) == [("alpha", "unique")])
check("ambiguous bare target across foreign namespaces is skipped",
      links.resolve_targets(["ambig"], "work", recs) == [])
check("qualified target resolves exact namespace",
      links.resolve_targets(["other/item", "beta/ambig", "missing/item"], "work", recs)
      == [("other", "item"), ("beta", "ambig")])
check("qualified target has lowercase fallback",
      links.resolve_targets(["WORK/Item"], "alpha", recs) == [("work", "item")])
check("resolve_targets deduplicates equivalent forms",
      links.resolve_targets(["item", "work/item", "item|Alias"], "work", recs)
      == [("work", "item")])

# ---------- 3. Store lifecycle, backfill, ACL, and plaintext check ----------
print("Store lifecycle:")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    db = os.path.join(tmp, "memory.db")
    s = SecureStore(db, PW)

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
    check("reverse edge stored without duplicates",
          pairs(s.outgoing_links("shared", "beta")) == {("shared", SECRET_NAME)})

    # Forward-linking: creating target later links existing record pointing to it
    s.write(content="Ted uz existuji.", description="future", agent="user",
            namespace="shared", name="budouci", _trusted=True)
    check("creating a record links existing records referencing it",
          pairs(s.backlinks("shared", "budouci")) == {("shared", SECRET_NAME)})
    check("forward-link did not disturb beta's outgoing link",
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

    # Revert updates links to match restored content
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
    check("delete removes incoming edges to deleted record",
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
    check("cross-namespace link created",
          pairs(s.outgoing_links("tempns", "n1")) == {("shared", "beta")}
          and pairs(s.outgoing_links("shared", "gamma")) == {("tempns", "n1")})
    s.delete_namespace("tempns")
    check("delete_namespace clears links to deleted namespace",
          s.outgoing_links("shared", "gamma") == [])

    # Rename namespace updates both ends and rolls back on failure
    s.write(content="Internal [[oldns/b]] and [[shared/beta]].", description="a",
            agent="user", namespace="oldns", name="a", _trusted=True)
    s.write(content="Back [[a]].", description="b",
            agent="user", namespace="oldns", name="b", _trusted=True)
    s.update(namespace="shared", name="gamma", agent="user",
             content="Outside [[oldns/a]].", _trusted=True)
    before_links = s.db.execute(
        "SELECT source_namespace, source_name_idx, target_namespace, target_name_idx"
        " FROM memory_links ORDER BY 1, 2, 3, 4").fetchall()
    # Force rollback by corrupting one history row
    hid = s.db.execute("SELECT id FROM history WHERE namespace='oldns' LIMIT 1").fetchone()[0]
    orig_ct = s.db.execute("SELECT ct FROM history WHERE id=?", (hid,)).fetchone()[0]
    s.db.execute("UPDATE history SET ct=? WHERE id=?", (b"corrupt", hid))
    s.db.commit()
    check("failed rename_namespace raises", raises(Exception, s.rename_namespace, "oldns", "newns"))
    after_fail_links = s.db.execute(
        "SELECT source_namespace, source_name_idx, target_namespace, target_name_idx"
        " FROM memory_links ORDER BY 1, 2, 3, 4").fetchall()
    check("failed rename_namespace rolls back memory_links", before_links == after_fail_links)
    s.db.execute("UPDATE history SET ct=? WHERE id=?", (orig_ct, hid))
    s.db.commit()

    s.rename_namespace("oldns", "newns")
    check("rename_namespace updates internal outgoing links",
          pairs(s.outgoing_links("newns", "a")) == {("newns", "b"), ("shared", "beta")})
    check("rename_namespace updates internal backlinks",
          pairs(s.backlinks("newns", "b")) == {("newns", "a")})
    check("rename_namespace updates cross-namespace links",
          pairs(s.outgoing_links("shared", "gamma")) == {("newns", "a")})
    check("no leftover rows referencing oldns in memory_links",
          s.db.execute(
              "SELECT count(*) FROM memory_links"
              " WHERE source_namespace='oldns' OR target_namespace='oldns'"
          ).fetchone()[0] == 0)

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

    # ---------- 4. Backfill on existing DB and rebuild_links() ----------
    print("Backfill:")
    expected_count = s.db.execute("SELECT count(*) FROM memory_links").fetchone()[0]
    check("store has non-empty links before backfill test", expected_count >= 5)
    s.db.execute("DELETE FROM memory_links")
    s.db.execute("DELETE FROM meta WHERE k='links_backfilled'")
    s.db.commit()
    s.close()

    s = SecureStore(db, PW)
    backfilled_count = s.db.execute("SELECT count(*) FROM memory_links").fetchone()[0]
    check("opening existing DB backfills memory_links automatically",
          backfilled_count == expected_count)
    check("links_backfilled marker is stored in meta",
          s._meta("links_backfilled") is not None)
    rebuilt = s.rebuild_links()
    check("rebuild_links returns consistent edge count", rebuilt == expected_count)

    # ---------- 5. Two-layer ACL ----------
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

    # Writing as agent must not create edges to unreadable targets
    s.add_agent("writer", {"shared": "rw", "secretns": "none", "*": "none"})
    s.write(content="Tries [[secretns/hidden-ns]] and [[hidden-share]] and [[beta]].",
            description="agent note", agent="writer", namespace="shared",
            name="agent-note", _viewer="writer")
    check("agent write only links readable targets",
          pairs(s.outgoing_links("shared", "agent-note")) == {("shared", "beta")})

    # ---------- 6. No plaintext leakage on disk or in memory_links ----------
    print("Security:")
    link_rows = s.db.execute("SELECT * FROM memory_links").fetchall()
    joined_links = repr(link_rows)
    for forbidden in (SECRET_NAME, SECRET_ALIAS, SECRET_BODY, "hidden-ns", "hidden-share", "beta"):
        check(f"memory_links does not contain plaintext {forbidden!r}",
              forbidden not in joined_links)
    s.close()

    raw = open(db, "rb").read()
    for forbidden in (SECRET_NAME, SECRET_ALIAS, SECRET_BODY, "hidden-ns", "hidden-share"):
        check(f"db file does not contain plaintext {forbidden!r}",
              forbidden.encode() not in raw)

print("\n" + ("LINKS OK" if ok else "LINKS FAILED"))
sys.exit(0 if ok else 1)
