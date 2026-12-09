"""Test of what a client KEEPS of the handshake (1.8.0).

Claude Code passes at most instructions.CLIENT_LIMIT characters of a server's
instructions to the model and cuts the rest. Until 1.8.0 the handshake was longer than
that, so the upkeep notice was cut in the middle and the index never arrived. This
test holds the three things 1.8.0 promises:

  1) with the built-in default text and EVERY optional block switched on (reminders at
     their cap, the onboarding pointer, upkeep, the update notice), everything up to
     and including the index counts line ends inside the limit, with a margin;
  2) the order: reminders, onboarding pointer, general text with SECURITY, upkeep,
     update notice, index counts, record names;
  3) the index no longer drops a namespace that is too long for one line, nor the
     namespaces after it, and the onboarding pointer exists only when the OWNER named
     a record and the agent can read it.
"""

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import os
import sys
import tempfile
from datetime import date, timedelta

from ai_memory.core.store import SecureStore
from ai_memory.core.version import __version__
from ai_memory.features import instructions as ins
from ai_memory.features import reminders, updates, upkeep
from ai_memory.server import server

MARGIN = 100  # the limit was measured with ASCII markers; leave room for doubt
ok = True


def check(label: str, cond: bool) -> None:
    global ok
    ok = ok and bool(cond)
    print(f"  {'OK  ' if cond else 'FAIL'} {label}")


def refused(fn, *args) -> bool:
    try:
        fn(*args)
    except ValueError:
        return True
    return False


YESTERDAY = (date.today() - timedelta(days=1)).isoformat()

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    s = SecureStore(os.path.join(tmp, "memory.db"), "handshake-budget-passphrase")
    server.STORE = s
    server.MODE_HTTP = False
    upkeep.invalidate()

    # a store shaped like a real one: a few small namespaces and one very large one
    tag = {"tags": ["dev"], "new_tags": ["dev"]}
    for ns, count in (("claude", 16), ("config", 1), ("household", 9), ("jarka", 1),
                      ("lmstudio-local", 1), ("work", 30)):
        for i in range(count):
            s.write(content="x", description="d", agent="claude", namespace=ns,
                    name=f"{ns}-record-number-{i:03d}", **tag)
    for i in range(230):
        s.write(content="x", description="d", agent="claude", namespace="shared",
                name=f"project-with-a-realistically-long-name-{i:03d}", **tag)

    # --- the onboarding pointer is the owner's setting, nothing else ---
    s.write(content="Read me first.", description="entry", agent="claude",
            namespace="config", name="onboarding", **tag)
    check("a record named config/onboarding alone changes nothing",
          "NEW HERE" not in server._build_instructions())
    check("the setting refuses anything that is not namespace/name",
          refused(ins.save_onboarding, s, "no-slash")
          and refused(ins.save_onboarding, s, "two words/name")
          and refused(ins.save_onboarding, s, "ns/" + "n" * ins.MAX_ONBOARDING_CHARS))
    ins.save_onboarding(s, "config/not-written-yet")
    check("a named record that does not exist is not announced",
          "NEW HERE" not in server._build_instructions())
    ins.save_onboarding(s, "config/onboarding")
    text = server._build_instructions()
    check("once the owner names it, the pointer opens the instructions",
          text.startswith("NEW HERE") and "config/onboarding" in text.split("\n\n")[0])
    check("an agent that cannot read the record gets no pointer",
          ins.onboarding_notice(s, lambda ns, name: False) == "")
    ins.save_onboarding(s, "")
    check("clearing the setting removes it", "NEW HERE" not in server._build_instructions())
    ins.save_onboarding(s, "config/onboarding")

    # --- everything on, at its largest ---
    upkeep.set_enabled(s, True)
    upkeep.invalidate()
    updates.save(s, enabled=True, tell_agents=True, latest="99.99.99")
    reminders.save_config(s, enabled=True, retention_days=180)
    for i in range(9):
        server.memory_write("", f"Chore number {i} " + "with a long description " * 8,
                            namespace="shared", name=f"r-chore-with-a-long-name-{i}",
                            due=YESTERDAY)
    text = server._build_instructions()
    block = reminders.agent_notice(s)
    check("reminders are due in this test", text.startswith("REMINDERS DUE"))
    # the block is cut to whole lines, so it rarely sits exactly at its cap; the
    # budget below is counted as if it did
    slack = reminders.MAX_BLOCK_CHARS - len(block)

    marks = ["REMINDERS DUE", "NEW HERE", "Shared memory for multiple AI agents",
             "SECURITY", "HOW TO USE IT", "MEMORY UPKEEP", "UPDATE AVAILABLE", "INDEX: "]
    where = [text.find(m) for m in marks]
    check("every block is there", all(w >= 0 for w in where))
    check("in the order of what may be lost: " + " < ".join(m.split()[0] for m in marks),
          where == sorted(where))

    counts_start = text.index("INDEX: ")
    counts_end = text.index("\n", counts_start)
    limit = ins.CLIENT_LIMIT
    worst = counts_end + slack
    check(f"everything through the index counts line ends at {worst} of {limit} with "
          f"the reminders block at its cap (margin {MARGIN})", worst <= limit - MARGIN)
    check("the limit is the same number the reminders module uses",
          reminders.CLIENT_INSTRUCTIONS_LIMIT == limit)
    check("the default text still carries the SECURITY paragraph, right after its "
          "opening line",
          ins.security_intact(ins.DEFAULT)
          and ins.DEFAULT.index("SECURITY") < ins.DEFAULT.index("HOW TO USE IT"))
    check(f"the update notice in this test names both versions ({__version__})",
          "99.99.99" in text and __version__ in text)

    # --- the index ---
    counts = text[counts_start:counts_end]
    check("the counts line names every namespace with its number",
          all(f"{ns} " in counts for ns in ("claude", "config", "household", "jarka",
                                             "lmstudio-local", "shared", "work")))
    check("and says where the full list is", "memory_list" in counts)
    names = text[counts_end + 1:]
    check("the large namespace is listed, shortened, not dropped",
          "\nshared/: project-with-a-realistically-long-name-000" in "\n" + names
          and "more)" in names)
    check("the namespace AFTER the large one is still listed (the 1.7.0 bug)",
          "\nwork/: work-record-number-000" in "\n" + names)
    check("small namespaces are complete",
          "claude-record-number-015" in names and "work-record-number-029" in names)
    check("the names stay inside their own budget",
          len(names) <= server.INDEX_MAX_CHARS + 200)
    check("a shortened index says so", "index truncated" in names)

    # --- many namespaces: the counts line itself stays bounded ---
    for i in range(60):
        s.write(content="x", description="d", agent="claude",
                namespace=f"namespace-number-{i:02d}", name="one", **tag)
    text = server._build_instructions()
    line = text[text.index("INDEX: "):].split("\n", 1)[0]
    check("sixty more namespaces: the counts line is shortened, largest first",
          len(line) <= server.INDEX_COUNTS_MAX_CHARS + 80 and "shared " in line
          and "..." in line)

    # --- the memory_lint description now carries the upkeep detail, and fits ---
    doc = server.memory_lint.__doc__ or ""
    check("memory_lint explains safe / ask_user / note",
          all(w in doc for w in ("'safe'", "'ask_user'", "'note'", "user_said_keep")))
    check(f"and stays inside what clients keep of a tool description ({len(doc)})",
          len(doc) <= limit - MARGIN)
    s.close()

print("\nHANDSHAKE BUDGET OK" if ok else "\nHANDSHAKE BUDGET FAILED")
sys.exit(0 if ok else 1)
