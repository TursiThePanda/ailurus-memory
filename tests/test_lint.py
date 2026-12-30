"""Test of the deterministic hygiene checks (lint.py).

The checks exist to catch what we demonstrably got wrong by hand: on 2026-07-19 the
memory held three [[links]] pointing at records that had been renamed or never
written, and nobody noticed until someone followed one.

What matters as much as finding problems is NOT inventing them — a linter that cries
about healthy records gets ignored, and then it catches nothing at all.
"""

import os as _os
import sys as _sys

# The project modules live one directory up; tests moved into tests/ in 2026-08. Without
# this, running a test file directly puts tests/ on sys.path instead of the project.
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import os
import sys
import tempfile

from ai_memory.features import lint
from ai_memory.core.store import SecureStore

PW = "lint-test-passphrase"
ok = True


def check(label: str, cond: bool) -> None:
    global ok
    ok = ok and cond
    print(f"  {'OK  ' if cond else 'FAIL'} {label}")


def names_for(findings, check_name):
    return {f["name"] for f in findings if f["check"] == check_name}


# ignore_cleanup_errors: on Windows an OPEN file cannot be deleted, so a store a
# test left open makes this cleanup raise WinError 32 and fails an otherwise green
# test. POSIX deletes it regardless, which is why it never showed up until the
# project first ran on Windows. SecureStore.close() is the real fix where a test
# owns the store; this keeps the temp dir from failing the run when it does not.
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    s = SecureStore(os.path.join(tmp, "memory.db"), PW)

    s.write(content="Points at [[good]] and at [[ghost]].\nAWAITING VERIFICATION.",
            description="a record with problems", agent="claude",
            namespace="shared", name="bad", tags=["network"], new_tags=["network"])
    s.write(content="Nothing wrong here, mentions [[bad]].", description="a healthy record",
            agent="claude", namespace="shared", name="good", tags=["network"])
    s.write(content="", description="", agent="claude", namespace="shared", name="hollow")

    findings = lint.run(s.dump())

    # broken links
    check("finds a link to a record that does not exist", "bad" in names_for(findings, "link"))
    check("does not flag a link that resolves", len(names_for(findings, "link")) == 1)
    check("a broken link counts as broken",
          all(f["severity"] == "broken" for f in findings if f["check"] == "link"))

    # links that are NOT broken, measured on the live store 2026-11-17: the full
    # ns/name form, syntax examples in prose, and anything quoted as code
    s.write(content="See [[shared/good]]. Keep a one-line [[link]] to [[links]].\n"
                    "Aliases: [[good|Good Alias]], [[shared/good|Full Alias]], [[ghost|Missing]].\n"
                    "Case-insensitive: [[Good]].\n"
                    "Write it as `[[ghost-in-code]]`, or:\n```\n[[ghost-in-fence]]\n```\n"
                    "But [[shared/ghost]] and [[goood]] are real mistakes.",
            description="links in every form", agent="claude",
            namespace="shared", name="forms", tags=["network"])
    found = [f for f in lint.check_links(s.dump()) if f["name"] == "forms"]
    targets = {f["target"] for f in found}
    check("ns/name link to an existing record resolves", "shared/good" not in targets)
    check("case-insensitive link resolves consistently with Resolver", "Good" not in targets)
    check("aliased links to existing records resolve",
          "good|Good Alias" not in targets and "shared/good|Full Alias" not in targets)
    check("aliased broken link reports the bare target", "ghost" in targets)

    # Ambiguous bare link across foreign namespaces is reported separately
    from ai_memory.features import upkeep
    s.write(content="One.", description="d", agent="claude", namespace="ns1", name="dup", tags=["network"])
    s.write(content="Two.", description="d", agent="claude", namespace="ns2", name="dup", tags=["network"])
    s.write(content="Points at [[dup]].", description="d", agent="claude", namespace="ns3", name="caller", tags=["network"])
    ambig_findings = [f for f in lint.check_links(s.dump()) if f["name"] == "caller"]
    check("ambiguous bare link is reported as ambiguous-link",
          len(ambig_findings) == 1
          and ambig_findings[0]["check"] == "ambiguous-link"
          and ambig_findings[0]["candidates"] == ["ns1/dup", "ns2/dup"]
          and upkeep.fix_for(ambig_findings[0]) == "ask_user")
    s.delete("ns1", "dup", agent="claude")
    s.delete("ns2", "dup", agent="claude")
    s.delete("ns3", "caller", agent="claude")
    check("placeholder words are not links", not ({"link", "links"} & targets))
    check("links inside code are ignored",
          not ({"ghost-in-code", "ghost-in-fence"} & targets))
    check("a missing ns/name link is still caught", "shared/ghost" in targets)
    typo = [f for f in found if f["target"] == "goood"]
    check("a typo gets the closest existing name as suggestion",
          bool(typo) and typo[0].get("suggestion") == "good")
    ghost = [f for f in found if f["target"] == "shared/ghost"]
    check("no suggestion when nothing is close", bool(ghost) and "suggestion" not in ghost[0])
    s.delete("shared", "forms", agent="claude")

    # pending markers
    check("finds a leftover pending marker", "bad" in names_for(findings, "pending"))
    check("does not flag a healthy record as pending",
          "good" not in names_for(findings, "pending"))

    # empty / description
    check("finds an empty record", "hollow" in names_for(findings, "empty"))
    check("finds a missing description", "hollow" in names_for(findings, "no-description"))
    check("does not call a written record empty", "good" not in names_for(findings, "empty"))

    # tags
    check("finds an untagged record", names_for(findings, "untagged") == {"hollow"})

    # single-use tags are opt-in: on a real 40-record store they were 9 of 19 findings
    # and none were actionable, which teaches you to skim past the ones that matter
    s.write(content="Only this record uses that tag.", description="a lone tag",
            agent="claude", namespace="shared", name="lone",
            tags=["solitary"], new_tags=["solitary"])
    default_run = lint.run(s.dump())
    opted_in = lint.run(s.dump(), include_optional=True)
    check("single-use tags are silent by default",
          names_for(default_run, "lonely-tag") == set())
    check("--all surfaces them", "lone" in names_for(opted_in, "lonely-tag"))
    check("the optional check adds nothing else",
          {f["check"] for f in opted_in} - {f["check"] for f in default_run} == {"lonely-tag"})

    # overgrown descriptions: the live store had 84 over 500 characters on 2026-12-07,
    # each one an update that appended news instead of rewriting the description
    s.write(content="Body.", description="x" * (lint.DESCRIPTION_LIMIT + 1),
            agent="claude", namespace="shared", name="bloated", tags=["network"])
    s.write(content="Body.", description="y" * lint.DESCRIPTION_LIMIT,
            agent="claude", namespace="shared", name="at-limit", tags=["network"])
    long_found = lint.check_long_description(s.dump())
    check("finds a description over the limit", names_for(long_found, "long-description") == {"bloated"})
    check("a description at the limit is not flagged", "at-limit" not in names_for(long_found, "long-description"))
    check("an overgrown description is hygiene, not broken",
          all(f["severity"] == "hygiene" for f in long_found))
    check("the default run includes it", "bloated" in names_for(lint.run(s.dump()), "long-description"))
    s.delete("shared", "bloated", agent="claude")
    s.delete("shared", "at-limit", agent="claude")

    # ordering and summary
    check("worst findings come first", findings[0]["severity"] == "broken")
    summary = lint.summarize(findings)
    check("the summary counts everything", summary["total"] == len(findings))
    check("the summary splits by severity", set(summary["by_severity"]) <= {"broken", "stale", "hygiene"})

    # prose must not trip the marker check — only shouted markers count
    s.write(content="There is remaining work to do and a todo list somewhere.",
            description="lower case prose", agent="claude", namespace="shared",
            name="prose", tags=["network"])
    check("lower-case prose is not a pending marker",
          "prose" not in names_for(lint.run(s.dump()), "pending"))

    # a clean store reports nothing
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp2:
        s2 = SecureStore(os.path.join(tmp2, "memory.db"), PW)
        s2.write(content="All good, see [[second]].", description="the first one",
                 agent="claude", namespace="shared", name="first",
                 tags=["network"], new_tags=["network"])
        s2.write(content="Also good.", description="the second one", agent="claude",
                 namespace="shared", name="second", tags=["network"])
        check("a clean store produces no findings", lint.run(s2.dump()) == [])

    # lint must never write
    before = {r["name"]: r["content"] for r in s.dump()}
    lint.run(s.dump())
    check("lint does not modify anything",
          {r["name"]: r["content"] for r in s.dump()} == before)

print("\n" + ("LINT OK " if ok else "LINT FAILED"))
sys.exit(0 if ok else 1)
