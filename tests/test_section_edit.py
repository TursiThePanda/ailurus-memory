"""Changing one part of a record without sending all of it, and not over a newer text."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ai_memory.core.store import SecureStore
from ai_memory.features import sections
from ai_memory.server import server

ok = True


def check(label: str, cond: bool) -> None:
    global ok
    ok = ok and bool(cond)
    print(f"  {'OK  ' if cond else 'FAIL'} {label}")


def refused(fn, *args, **kw) -> str:
    try:
        fn(*args, **kw)
    except (ValueError, LookupError, FileNotFoundError) as e:
        return str(e) or "refused"
    return ""


DOC = """Status: fine.

## Status
Old line.

### Detail
Kept inside.

## Log
- first

## Status of the pump
Dry.
"""

new = sections.replace(DOC, "status", "New line.")
check("the exact heading wins over a longer one", "New line." in new and "Dry." in new)
check("the heading stays", "## Status\nNew line.\n\n## Log" in new)
check("everything else is untouched", new == DOC.replace(
      "Old line.\n\n### Detail\nKept inside.", "New line."))
check("a heading of its own renames the section",
      "## State\nx\n\n## Log" in sections.replace(DOC, "Status", "## State\nx"))
check("a deeper heading is part of the text",
      "## Status\n### Detail\nx\n\n## Log" in sections.replace(DOC, "Status", "### Detail\nx"))
check("empty content takes the section out",
      sections.replace(DOC, "Log", "") == DOC.replace("## Log\n- first\n\n", ""))
check("the last section too", sections.replace(DOC, "pump", "").endswith("- first\n")
      or sections.replace(DOC, "pump", "").endswith("- first"))
check("a list goes on under its last item",
      "- first\n- second\n\n## Status of" in sections.append(DOC, "- second", "Log"))
check("text gets a blank line",
      "Kept inside.\n\nMore.\n\n## Log" in sections.append(DOC, "More.", "Status"))
check("a new section at the end",
      sections.append(DOC, "## New\nx").endswith("Dry.\n\n## New\nx\n"))
check("appending to an empty record", sections.append("", "x") == "x")
check("no such section: refused, with the headings",
      "Log" in refused(sections.replace, DOC, "nope", "x"))
check("a part that fits several: refused",
      "fits 2" in refused(sections.replace, DOC, "stat", "x"))

same = "## A\none\n\n## A\ntwo\n"
check("two sections with one heading: refused", "fits 2" in refused(sections.replace, same, "A", "x"))
from ai_memory.features import words  # noqa: E402
kept = words.place(DOC, DOC.index("Kept"), 200)
check("a place in the text knows its section and stays inside it",
      kept == {"section": "Status", "text": "…Kept inside."})
check("the heading is not repeated in the text",
      words.place(DOC, DOC.index("## Log"), 200) == {"section": "Log", "text": "- first"})
check("above the first heading there is no section",
      words.place(DOC, 0, 200) == {"text": "Status: fine."})
titled = "# Title\n\nIntro.\n\n## One\na\n\n## Two\nb\n"
check("a single title above does not get in the way",
      sections.replace(titled, "One", "c") == titled.replace("\na\n", "\nc\n"))

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    s = server.STORE = SecureStore(os.path.join(tmp, "memory.db"), "section-edit-passphrase")
    server.memory_write(content=DOC, description="d", namespace="shared", name="pump")
    read = lambda: s.read("shared", "pump")["content"]  # noqa: E731

    out = server.memory_update("shared", "pump", content="Changed.", section="Status")
    check("memory_update changes one section", "## Status\nChanged.\n\n## Log" in read())
    check("...and answers with the rev of the new text",
          out["rev"] == server.memory_read("shared", "pump")["rev"])
    server.memory_update("shared", "pump", content="- second", section="Log", append=True)
    check("memory_update appends to a section", "- first\n- second\n" in read())
    server.memory_update("shared", "pump", content="## Parts\nseal", append=True)
    check("memory_update appends a section", read().endswith("## Parts\nseal\n"))
    check("section without content: refused",
          refused(server.memory_update, "shared", "pump", section="Log"))
    check("nothing to append: refused",
          refused(server.memory_update, "shared", "pump", content=" ", append=True))
    check("a missing record: refused",
          refused(server.memory_update, "shared", "none", content="x", section="A"))

    old = server.memory_read("shared", "pump")["rev"]
    server.memory_edit("shared", "pump", "seal", "gasket")
    before = read()
    why = refused(server.memory_update, "shared", "pump", content="all new", if_rev=old)
    check("a newer text is not overwritten", "Nothing was saved" in why and read() == before)
    now = server.memory_read("shared", "pump")["rev"]
    server.memory_update("shared", "pump", tags=[], description="other")
    server.memory_update("shared", "pump", content="all new", if_rev=now)
    check("a new description is not a new text", read() == "all new")
    check("an empty `find` is refused", refused(server.memory_edit, "shared", "pump", "", "x"))

    # --- brief reads ---
    server.memory_update("shared", "pump", content=DOC)
    full = server.memory_read("shared", "pump", section="Log")
    brief = server.memory_read("shared", "pump", section="Log", brief=True)
    check("a normal section read is what it was",
          "sections" in full and full["content"].startswith("Status: fine."))
    check("a brief one leaves out the headings and the top",
          "sections" not in brief and brief["content"] == "## Log\n- first")
    check("...and says so", "NOT read" in brief["note"])
    check("brief does not hide that nothing matched",
          "No section matches" in server.memory_read("shared", "pump", section="zzz",
                                                      brief=True)["note"])
    s.close()

print("\nSECTION EDIT OK" if ok else "\nSECTION EDIT FAILED")
sys.exit(0 if ok else 1)
