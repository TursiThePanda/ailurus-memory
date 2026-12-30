"""AI Memory MCP server on top of an ENCRYPTED store (a single SQLite file).

Recommended setup: ONE running HTTP server, unlocked with the master passphrase at
startup; every client (Claude Code, LM Studio, ...) connects to it over HTTP with
its own API key. (stdio is only for local administration/tests — it also requires
the passphrase.)

Run:
    http:  ai-memory run   (admin + MCP on one port -- see ai_memory/server/app.py)
    stdio: ai-memory-mcp   (or python -m ai_memory.server.server)
Passphrase: env AI_MEMORY_PASSPHRASE / systemd-ask-password / prompt.
The key lives in RAM only.
"""

from __future__ import annotations

import functools
import os
import re
import time
from contextvars import ContextVar

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ai_memory.features import clock
from ai_memory.features import export
from ai_memory.features import instructions as ai_instructions
from ai_memory.features import lint
from ai_memory.server import netconf
from ai_memory.features import reminders
from ai_memory.features import sections
from ai_memory.features import timeline
from ai_memory.features import updates
from ai_memory.features import upkeep
from ai_memory.core import paths
from ai_memory.core.store import SecureStore, slugify
from ai_memory.core.unlock import get_passphrase

DB = str(paths.db_path())
TRANSPORT = os.environ.get("TRANSPORT", "stdio")
MODE_HTTP = TRANSPORT in ("streamable-http", "sse")
STDIO_AGENT = os.environ.get("AI_MEMORY_AGENT", "local-admin")  # identity for stdio admin only

STORE: SecureStore | None = None
current_agent: ContextVar[str | None] = ContextVar("current_agent", default=None)
# Whether the request comes from this very machine (BearerAuthMiddleware). Closed by default.
from_this_machine: ContextVar[bool] = ContextVar("from_this_machine", default=False)

# The default text lives in features/instructions.py; the owner can override it, and add
# a per-agent addendum, on the admin web's "AI instructions" page (since 1.3.0).
# INSTRUCTIONS stays as the name of the built-in default for older imports and tests.
INSTRUCTIONS = ai_instructions.DEFAULT

# The index (names only, grouped by namespace) is sent to the client on connect, in
# the `instructions` field of the initialize response. Without it an agent does not
# know what is in the memory and only searches when it happens to think of it.
# Deliberately WITHOUT descriptions and content — the initial payload should stay
# small; each agent fetches detail on demand.
INDEX_MAX_ITEMS = 400
INDEX_MAX_CHARS = 6000
INDEX_COUNTS_MAX_CHARS = 240   # the one index line that must survive a client's cut

# host/port are not constructor arguments in mcp 2.x; they belong to the transport.
# It makes no difference here: stdio needs neither, and the HTTP path runs
# streamable_http_app() under our own uvicorn (see main()), which carries them.
from ai_memory.core.version import __version__

mcp = MCPServer("ai-memory", version=__version__, instructions=INSTRUCTIONS)


def tool(fn):
    """Register an MCP tool whose refusals the agent can read.

    The SDK passes on the text of a ToolError only; anything else arrives as "Error
    executing tool ...", without the reason or the way out that the message gives. The
    function itself stays as it is for direct callers."""
    @functools.wraps(fn)
    def call(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (ValueError, LookupError, FileNotFoundError, PermissionError) as e:
            raise ToolError(str(e)) from e
    mcp.tool()(call)
    return fn




def _readable_for(agent: str | None) -> list[dict]:
    """Records the given agent may read (all of them on stdio)."""
    items = STORE.list(agent=agent if MODE_HTTP else None)
    if MODE_HTTP:
        items = [m for m in items if STORE.can(agent, m["namespace"], "r")]
    return items


def _index_counts(by_ns: dict[str, list[str]], total: int) -> str:
    """One line every client keeps: how many records there are and where. Since 1.8.0
    this, not the list of names, is the part of the index that is guaranteed to
    arrive, because Claude Code cuts the instructions at instructions.CLIENT_LIMIT."""
    parts = [f"{ns} {len(names)}" for ns, names in by_ns.items()]
    line = f"INDEX: {total} records ({', '.join(parts)})."
    if len(line) > INDEX_COUNTS_MAX_CHARS:  # very many namespaces: keep the largest
        parts = [f"{ns} {len(names)}" for ns, names in
                 sorted(by_ns.items(), key=lambda kv: -len(kv[1]))]
        while parts and len(line) > INDEX_COUNTS_MAX_CHARS:
            parts.pop()
            line = f"INDEX: {total} records ({', '.join(parts)}, ...)."
    return line + " Names follow while they fit; memory_list has them all."


def _index_names(by_ns: dict[str, list[str]]) -> tuple[list[str], bool]:
    """Record names per namespace within INDEX_MAX_CHARS, and whether any were left
    out. Until 1.8.0 the loop stopped at the first namespace whose line did not fit,
    so one large namespace (in practice `shared`) removed itself AND every namespace
    after it. Now each namespace gets a fair share of what is left, smallest first, and
    a namespace that does not fit is shortened instead of dropped."""
    budget, left, truncated = INDEX_MAX_CHARS, len(by_ns), False
    lines: dict[str, str] = {}
    for ns, names in sorted(by_ns.items(), key=lambda kv: len(", ".join(kv[1]))):
        share = max(budget // left, 0)
        left -= 1
        head = f"{ns}/: "
        full = head + ", ".join(names)
        if len(full) <= share:
            line = full
        else:
            truncated = True
            kept, used = [], len(head) + 24  # room for the "(+N more)" note
            for n in names:
                if used + len(n) + 2 > share:
                    break
                kept.append(n)
                used += len(n) + 2
            more = f"(+{len(names) - len(kept)} more)"
            line = head + (", ".join(kept) + ", " if kept else "") + more
        lines[ns] = line
        budget -= len(line) + 1
    return [lines[ns] for ns in by_ns], truncated


def _build_instructions() -> str:
    """What an agent receives on connect. Never raises: on trouble it returns at least
    the base instructions, so the handshake cannot break.

    ORDER IS BY WHAT MAY BE LOST (1.8.0). Claude Code keeps the first
    instructions.CLIENT_LIMIT characters and cuts the rest, so the blocks go from
    "must arrive" to "nice to have":

      1. reminders that are due        (only when something is due)
      2. the onboarding pointer        (only when the owner named a record)
      3. the general text, SECURITY near its top, plus the per-agent addendum
      4. the upkeep notice             (only while upkeep is on)
      5. the update notice             (only when a newer release is known)
      6. the index: a counts line, then record names as the tail

    With the built-in default text, everything up to and including the counts line
    fits the limit (tests/test_handshake_budget.py). The names are the part a client
    may cut, and the counts line tells the agent to use memory_list for them."""
    base = INSTRUCTIONS
    try:
        agent = current_agent.get() if MODE_HTTP else STDIO_AGENT
        try:
            base = ai_instructions.for_agent(STORE, agent)
        except Exception:  # a broken setting must not cost the agent its protocol
            base = INSTRUCTIONS
        try:  # off unless the owner enabled upkeep (features/upkeep.py)
            care = upkeep.agent_notice(STORE)
        except Exception:
            care = ""
        if care:
            base = f"{base}\n\n{care}"
        try:  # off unless the owner enabled the update check (features/updates.py)
            notice = updates.agent_notice(STORE)
        except Exception:
            notice = ""
        if notice:
            base = f"{base}\n\n{notice}"
        # --- onboarding (1.8.0): the record the OWNER named in the admin web for a new
        # agent to read first. Left out when the agent cannot read that record.
        items = _readable_for(agent)
        try:
            can_see = {(m["namespace"], m["name"]) for m in items}
            first = ai_instructions.onboarding_notice(
                STORE, lambda ns, name: (ns, name) in can_see)
        except Exception:
            first = ""
        if first:
            base = f"{first}\n\n{base}"
        # --- reminders (1.7.0): the ONE block that goes in front of everything else.
        # Clients cut long instructions (Claude Code at 4,096 characters) and a due
        # reminder that is cut off has failed. Empty unless something is due, and
        # capped at reminders.MAX_BLOCK_CHARS.
        try:  # retention; its failure must not cost anyone a due reminder
            reminders.purge_if_due(STORE)
        except Exception:
            pass
        try:
            due = reminders.agent_notice(
                STORE, agent if MODE_HTTP else None,
                (lambda ns: STORE.can(agent, ns, "r")) if MODE_HTTP else None)
        except Exception:
            due = ""
        if due:
            base = f"{due}\n\n{base}"
        # --- end reminders
        if not items:
            return base + "\n\nINDEX\n(the store is still empty)"

        by_ns: dict[str, list[str]] = {}
        for m in sorted(items, key=lambda m: (m["namespace"], m["name"])):
            by_ns.setdefault(m["namespace"], []).append(m["name"])
        counts = _index_counts(by_ns, len(items))
        shown, seen = {}, 0  # INDEX_MAX_ITEMS still bounds how many names are offered
        for ns, names in by_ns.items():
            take = names[:max(INDEX_MAX_ITEMS - seen, 0)]
            seen += len(take)
            if take:
                shown[ns] = take
        lines, truncated = _index_names(shown)
        truncated = truncated or len(items) > INDEX_MAX_ITEMS
        tail = ("\n(index truncated — see the rest via memory_list / memory_search)"
                if truncated else "")
        return f"{base}\n\n{counts}\n" + "\n".join(lines) + tail
    except Exception:  # the index is a bonus, not a prerequisite
        return base


def _install_dynamic_instructions() -> None:
    """create_initialization_options() runs on every connection and reads
    `instructions` at that moment, so wrapping it lets us substitute a fresh index
    built for the connecting agent.

    Reaches into a private attribute on purpose — there is no public hook for a
    per-connection `instructions`. In mcp 2.x it was renamed `_mcp_server` ->
    `_lowlevel_server`; test_index.py is what proves this still reaches the client."""
    srv = mcp._lowlevel_server
    # Since the 2026 protocol revision there are TWO places a client gets the
    # instructions from: the `initialize` result, and `server/discover`, which newer
    # clients use instead (Claude Code 2.1.340 does). Both read `srv.instructions`.
    # Until 1.7.0 only the first was wrapped, so such a client received the built-in
    # text and nothing else: no index, no upkeep or update notice, not the owner's
    # edited instructions, no per-agent addendum. It looked like a client-side cut and
    # was found on 2026-12-09 only because a due reminder never arrived. Making the
    # attribute itself dynamic covers both routes, and any third one that reads it.
    try:
        srv.__class__ = type("DynamicInstructionsServer", (srv.__class__,), {
            "instructions": property(lambda self: _build_instructions(),
                                     lambda self, value: None)})
    except TypeError:  # a future SDK that forbids the class swap
        pass
    # The wrapper stays as well. If a later SDK stops reading the attribute in one of
    # the two places, the other still works; the price is building the text twice on
    # an `initialize`, once per connection.
    original = srv.create_initialization_options

    def with_index(*args, **kwargs):
        opts = original(*args, **kwargs)
        opts.instructions = _build_instructions()
        return opts

    srv.create_initialization_options = with_index


def _agent() -> str:
    return current_agent.get() or (STDIO_AGENT if not MODE_HTTP else "unknown")


def _viewer() -> str | None:
    """Who the per-record `share` check applies to. None on stdio, which is trusted
    local administration — the same reasoning as _enforce skipping the namespace ACL
    there. Keeping the two consistent matters: a record hidden by `share` but visible
    by namespace (or the reverse) would be a confusing half-permission."""
    return _agent() if MODE_HTTP else None


def _can_read(namespace: str) -> bool:
    return not MODE_HTTP or STORE.can(current_agent.get(), namespace, "r")


def _can_write(namespace: str) -> bool:
    return not MODE_HTTP or STORE.can(current_agent.get(), namespace, "w")


def _with_upkeep(out: dict, namespace: str, name: str) -> dict:
    """Attach the record's open upkeep items, if the owner turned upkeep on. Never
    raises and adds nothing when there is nothing to say."""
    try:
        hints = upkeep.hints_for(STORE, namespace, name, agent=_viewer(),
                                 readable=_can_read)
    except Exception:
        hints = []
    if hints:
        out["upkeep"] = hints
    try:
        nudges = reminders.for_record(STORE, namespace, name, agent=_viewer(),
                                      readable=_can_read)
    except Exception:
        nudges = []
    if nudges:
        out["reminders"] = nudges
    return _with_due(out)


def _with_due(out: dict) -> dict:
    """Hand over due reminders on a tool response (reminders.deliver): the route that
    does not depend on the client showing the connection instructions. Never raises."""
    try:
        handed = reminders.deliver(STORE, _viewer(), _can_read)
    except Exception:
        handed = None
    if handed:
        out["reminders_due"] = handed
    return out


def _reminder_fields(existing: dict | None, type_: str | None, namespace: str,
                     due, about, done) -> dict | None:
    """The `reminder` dict for a write, or None when this write is not about one.

    Kept out of the store on purpose: what a due date means and when a reminder is
    complete is this feature's business, the store only carries the result."""
    asked = due is not None or about is not None or done is not None
    if type_ != reminders.TYPE and not asked:
        return None
    if type_ != reminders.TYPE:
        raise ValueError("`due`, `about` and `done` belong to records of type 'reminder'")
    if not reminders.enabled(STORE):
        raise ValueError("reminders are turned off in this memory (the owner turns them "
                         "on in the admin web, Settings)")
    return reminders.build((existing or {}).get("reminder"), namespace=namespace,
                           agent=_agent(), due=due, about=about, done=done,
                           tz=clock.zone(STORE))


def _enforce(namespace: str, need: str) -> None:
    if not MODE_HTTP:
        return  # stdio = trusted local administration
    if not STORE.can(current_agent.get(), namespace, need):
        raise ValueError(
            f"access denied: '{current_agent.get()}' has no '{need}' on '{namespace}'")


# How alike two records have to look before a write says something. Same value as
# memory_overlaps, and for the same reason: the one genuine duplicate in the real
# store scored 0.698, so anything stricter would have stayed silent exactly when it
# mattered. Being a little chatty is the right failure here — the warning costs a
# line of output, the duplicate costs a fork in what the memory believes.
WRITE_SIMILAR_THRESHOLD = 0.65


def _reindex(namespace: str, name: str, description: str, content: str) -> list[dict]:
    """Embed a record that was just written and store its vector.

    Indexing on write is what keeps the semantic layer honest: before this, vectors
    were only built by a manual `ai-memory-manage embed --index`, so a record written today
    was invisible to memory_similar until someone remembered to run the pass — and
    the duplicate check below would have been comparing against a stale picture of
    the store.

    Returns the look-alikes, or [] when the embedding model is not installed. It must
    never raise: the record is already saved at this point, and failing here would
    report a write that actually succeeded as an error.
    """
    try:
        from ai_memory.features import semantic
        if not semantic.index_one(STORE, namespace, name, description, content):
            return []
        return semantic.similar_to(STORE, namespace, name, limit=3,
                                   threshold=WRITE_SIMILAR_THRESHOLD, agent=_viewer(),
                                   readable=_can_read)
    except Exception:
        return []


@tool
def memory_write(content: str, description: str, namespace: str | None = None,
                 name: str | None = None, type: str | None = None,
                 tags: list[str] | None = None,
                 new_tags: list[str] | None = None, note: str | None = None,
                 due: str | None = None, about: list[str] | None = None) -> dict:
    """Store a new memory (or overwrite one with the same name). Without a namespace
    it goes into your own.

    `note`: one sentence on WHY, like a commit message ("deploy failed, rolled back").
    memory_audit shows it, so the timeline says what happened and not just what was
    saved. Give it on every write.

    Tags must already exist — memory_tags returns the list. You may create a new tag
    only after the user approves it, and you must name it in `new_tags`. Prefer
    hierarchical tags (e.g. `category/subcategory`) when they fit the taxonomy, and
    link related records with `[[existing-name]]` or `[[namespace/name]]`.

    Keep `description` under ~300 characters: what the subject is, its current state,
    where to read on. It is returned with every search hit and list entry; history
    and version lists belong in `content` under a `##` heading.

    If the new record looks like one that already exists, the result carries a
    `similar` list. The write still happened — read it as "go and check", and if the
    two really are the same subject, fold them together with memory_update and delete
    the loser rather than leaving both.

    A REMINDER is a record the memory brings up later by itself. Pass `due` (ISO date,
    e.g. "2026-12-15") and/or `about` (records it concerns, e.g. ["shared/project-x"]);
    the type becomes 'reminder'. `due` may also be "today", "tomorrow", "+3d", "+2w",
    counted from the SERVER's date; the reply's `reminder_status` says what the server
    made of it. `description` is what will be shown, so write it as the thing to say.
    A due one arrives at the top of every agent's instructions on connect and as
    `reminders_due` on tool responses; one with `about` comes back in `reminders` when
    that record is read or written. It is not an alarm: it comes up the next time an
    agent uses the memory. Create one whenever something should come up again later;
    when it has been dealt with, memory_update(..., done=true)."""
    ns = namespace or _agent() or "shared"
    _enforce(ns, "w")
    asked = due is not None or about is not None
    # the store derives a missing name from the description; do the same to find what
    # this write is about to replace
    existing = STORE.peek(ns, name or slugify(description)[:60], agent=_viewer())
    was_reminder = bool(existing) and existing.get("type") == reminders.TYPE
    if type is None:
        # `type` left out means "note" for a new record -- but rewriting the text of a
        # reminder must not quietly turn it into a note that never comes up again
        type = reminders.TYPE if (asked or was_reminder) else "note"
    reminder = None
    if type == reminders.TYPE or asked:
        if existing and not was_reminder and type == reminders.TYPE:
            raise ValueError(
                f"{ns}/{existing['name']} already exists and is a {existing.get('type')}, "
                f"not a reminder. Give the reminder its own name (and point at that "
                f"record with `about`).")
        # restating due/about starts a fresh reminder: a name reused after the old one
        # was finished must not inherit "done"
        reminder = _reminder_fields(None if asked else existing, type, ns, due, about, None)
    out = STORE.write(content=content, description=description, agent=_agent(),
                      namespace=namespace, name=name, type=type, tags=tags,
                      new_tags=new_tags, note=note, reminder=reminder,
                      _viewer=_viewer())
    hits = _reindex(out["namespace"], out["name"], description, content)
    if reminder is not None:
        hits = []  # a reminder resembles the record it is about; that is not a duplicate
        out["reminder_status"] = reminders.write_status(STORE, reminder)
    if hits:
        out["similar"] = hits
        out["warning"] = (
            "an existing record covers similar ground — check whether this should have "
            "been a memory_update on it instead of a second record")
    return _with_upkeep(out, out["namespace"], out["name"])


@tool
def memory_update(namespace: str, name: str, content: str | None = None,
                  description: str | None = None, type: str | None = None,
                  tags: list[str] | None = None,
                  new_tags: list[str] | None = None, note: str | None = None,
                  due: str | None = None, about: list[str] | None = None,
                  done: bool | None = None) -> dict:
    """Update an existing memory (including a foreign or shared one). Records you as
    updated_by; the history is kept. The same tag rules as memory_write apply. Link
    related records with `[[existing-name]]` or `[[namespace/name]]` and prefer
    existing hierarchical tags (`category/subcategory`) where they fit.

    When the state changes, rewrite `description` to the current state (under ~300
    characters) rather than appending the news to it.

    `note`: one sentence on WHY this change, like a commit message; memory_audit shows
    it. Give it on every update.

    For a reminder: `done=true` once it has been dealt with (it stops being delivered
    and stays findable), or a new `due` ("+1d" postpones it) / `about` to move it."""
    _enforce(namespace, "w")
    reminder = None
    if (due is not None or about is not None or done is not None
            or type == reminders.TYPE):
        current = STORE.peek(namespace, name, agent=_viewer())
        if current is None:
            raise FileNotFoundError(f"memory does not exist: {namespace}/{name}")
        if type == reminders.TYPE and current.get("type") != reminders.TYPE:
            # a finished reminder is purged with its history after the retention
            # period; a knowledge record must never be able to end up on that path
            raise ValueError(
                f"{namespace}/{name} is a {current.get('type')}; an existing record "
                f"cannot be turned into a reminder. Create a reminder with its own name "
                f"and `about=[\"{namespace}/{name}\"]`.")
        reminder = _reminder_fields(current, type or current.get("type"), namespace,
                                    due, about, done)
    out = STORE.update(namespace=namespace, name=name, agent=_agent(),
                       content=content, description=description, type=type,
                       tags=tags, new_tags=new_tags, note=note, reminder=reminder,
                      _viewer=_viewer())
    # Re-embed, but say nothing about look-alikes: updating an existing record is the
    # behaviour the duplicate warning is trying to encourage, and warning here would
    # nag about the very thing we asked for.
    full = STORE.read(namespace, name, agent=_viewer())
    _reindex(out["namespace"], out["name"], full["description"], full["content"])
    if reminder is not None:
        out["reminder_status"] = reminders.write_status(STORE, reminder)
    return _with_upkeep(out, out["namespace"], out["name"])


@tool
def memory_verify(namespace: str, name: str) -> dict:
    """Stamp a record as checked against reality, right now.

    Call it when you actually confirmed what a record claims — you ran the command,
    hit the endpoint, saw the service answer. NOT when you merely read the record and
    it sounded plausible: a verification stamp nobody earned is worse than none,
    because the staleness check then stops pointing at the records that need looking
    at. Editing the content clears the stamp automatically."""
    _enforce(namespace, "w")
    out = STORE.mark_verified(namespace, name, agent=_agent())
    upkeep.invalidate()  # a stamp does not move the change token
    return out


@tool
def memory_edit(namespace: str, name: str, find: str, replace: str,
                expect: int = 1, note: str | None = None) -> dict:
    """Replace exact text inside a record, without reading the whole thing.

    For a small, surgical change to a record too big to pull into context — fixing a
    renamed [[link]], correcting one number, updating a path. `find` must be an exact
    substring.

    `expect` is how many occurrences you believe are there. If the real count differs,
    NOTHING is changed and the actual count comes back instead. That guard is the whole
    point: a blind replace across a record you have not read is how a "fix" silently
    rewrites three other sentences that happened to share a phrase.

    Use memory_update when you are rewriting a record you have read in full.

    `note`: one sentence on WHY, like a commit message; memory_audit shows it.
    """
    _enforce(namespace, "w")
    rec = STORE.read(namespace, name, agent=_viewer())
    content = rec.get("content") or ""
    found = content.count(find)
    if found != expect:
        return {"changed": False, "found": found, "expected": expect,
                "detail": f"{find!r} occurs {found} time(s), not {expect} — nothing was "
                          f"changed. Re-check the text, or pass expect={found}."}
    out = STORE.update(namespace=namespace, name=name, agent=_agent(),
                       content=content.replace(find, replace), note=note,
                       _viewer=_viewer())
    return _with_upkeep({"changed": True, "replacements": found, **out}, namespace, name)


@tool
def memory_read(namespace: str, name: str, section: str | None = None,
                outline: bool = False) -> dict:
    """Read one memory, with metadata and provenance.

    Long records are worth keeping long — the detail is the point — but pulling one
    into context costs the same whether you needed all of it or one number. So:

    * `outline=True` returns only the `##` headings with their sizes. Cheap way to see
      what a record covers before deciding what to read.
    * `section="..."` returns just that section (matched case-insensitively on the
      heading, substring is enough), plus the text above the first heading, which is
      usually where the status line lives.
    * Neither: the whole record. Above ~12k characters it comes back as the outline
      instead, with a note — ask for the section you want.

    `sections` is present on every response, so you always know what else is there.
    """
    _enforce(namespace, "r")
    rec = STORE.read(namespace, name, agent=_viewer())
    return _with_upkeep(sections.shape(rec, section=section, outline=outline),
                        rec["namespace"], rec["name"])


# How big a single attachment may be. Generous, because the owner's answer to "the database
# will grow" was that growth does not constrain him — but not unbounded, because the
# whole store is copied by every backup, 14 copies deep, over SMB.
MAX_ATTACHMENT_MB = float(os.environ.get("AI_MEMORY_MAX_ATTACHMENT_MB", "25"))

# Where an attachment is written when it is read out. Files are handed over as PATHS,
# never as bytes in the answer: a photo base64-encoded into the conversation can cost
# more context than every record in the store put together, and most of the time the
# agent only needs to know a file exists.
ATTACHMENT_OUT = str(paths.attachments_dir())

# These copies are decrypted, so they are for this account only and do not stay: a day is
# long enough for an agent to open one, and it can always ask for it again.
ATTACHMENT_COPY_SECONDS = 24 * 3600
_COPY_NAME = re.compile(r"[0-9a-f]{16}-.+", re.DOTALL)  # the names memory_attachment_get gives


def clean_attachment_copies() -> int:
    """Remove read-out copies older than a day; returns how many. Runs at start and
    before each read-out. Only files named the way memory_attachment_get names them:
    the folder can be set by the user, so anything else in it is not ours to delete."""
    removed = 0
    try:
        with os.scandir(ATTACHMENT_OUT) as entries:
            found = list(entries)
    except OSError:
        return 0
    for entry in found:
        try:
            if (_COPY_NAME.fullmatch(entry.name) and entry.is_file(follow_symlinks=False)
                    and time.time() - entry.stat(follow_symlinks=False).st_mtime
                    > ATTACHMENT_COPY_SECONDS):
                os.unlink(entry.path)
                removed += 1
        except OSError:
            pass  # open in another program (Windows), or already gone
    return removed


def _write_private(target: str, data: bytes) -> None:
    """A new file only this account can read. An older copy is replaced, not reused: it
    would keep the permissions it had."""
    try:
        os.unlink(target)
    except FileNotFoundError:
        pass
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)


def _elsewhere() -> bool:
    """The agent runs on another computer, so a path it names is a path on OURS.

    An agent on this machine can open its files anyway, and attaching them by path is
    how it is meant to work. One across the network cannot, and must not get to copy or
    overwrite whatever this server's account can reach."""
    return MODE_HTTP and not from_this_machine.get()


def _inbox() -> str:
    return os.path.join(ATTACHMENT_OUT, "inbox")


def _source_path(file_path: str) -> str:
    if not _elsewhere():
        return os.path.expanduser(file_path)
    os.makedirs(_inbox(), mode=0o700, exist_ok=True)
    inbox = os.path.realpath(_inbox())
    # A network path is refused unopened: on Windows a look at it already signs in there
    network = file_path[:2].replace("\\", "/") == "//"
    path = "" if network else os.path.realpath(os.path.join(inbox, file_path))
    if network or os.path.splitdrive(path)[0] != os.path.splitdrive(inbox)[0] \
            or os.path.commonpath([inbox, path]) != inbox:
        raise ValueError(
            "this path is on the memory's server, not on your computer. An agent on "
            f"another machine can only attach files from {inbox} there; the user can "
            "also add a file to the record in the admin web.")
    return path


@tool
def memory_attach(namespace: str, name: str, file_path: str,
                  description: str = "") -> dict:
    """Attach a local file to a memory — a diagram, a photo of the built thing, a
    screenshot of the error, a datasheet extract.

    The file is read from disk on the machine running this server (from another machine
    only out of the server's inbox folder; the error names it), encrypted, and stored inside the memory database, so it travels with it and is covered by the
    same backup. Returns metadata only.

    Use it for what a record cannot say in words. Do not attach something you could
    just as well write down — text is searchable and cheap, a picture is neither.
    """
    _enforce(namespace, "w")
    path = _source_path(file_path)
    if not os.path.isfile(path):
        raise ValueError(f"no such file: {file_path}")
    size = os.path.getsize(path)
    if size > MAX_ATTACHMENT_MB * 1_048_576:
        raise ValueError(
            f"{file_path} is {size / 1_048_576:.1f} MB, over the "
            f"{MAX_ATTACHMENT_MB} MB limit. Shrink it (a screenshot rarely needs to be "
            f"full resolution to make its point) or raise AI_MEMORY_MAX_ATTACHMENT_MB.")
    with open(path, "rb") as fh:
        data = fh.read()
    import mimetypes
    mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
    return STORE.attach(namespace, name, data=data, filename=os.path.basename(path),
                        agent=_agent(), mime=mime, description=description)


@tool
def memory_attachments(namespace: str, name: str) -> list[dict]:
    """What is attached to a record: id, filename, type, size, description. No bytes —
    use memory_attachment_get to actually retrieve one."""
    _enforce(namespace, "r")
    return STORE.attachments(namespace, name, agent=_viewer())


@tool
def memory_attachment_get(namespace: str, name: str, attachment_id: str,
                          save_to: str | None = None) -> dict:
    """Write one attachment to disk and return its metadata plus the path.

    Deliberately a path and not the bytes: an image inlined into the conversation can
    cost more context than the entire store, and it is usually not needed — knowing a
    diagram exists is often the whole point. Open the file yourself if you must see
    inside it. The path is on the server; `save_to` works only on that same machine.
    Without `save_to` the file is a temporary copy, removed after a day.
    """
    _enforce(namespace, "r")
    if save_to and _elsewhere():
        raise ValueError("save_to is a path on the memory's server, so it can only be used "
                         "by an agent running there; leave it out")
    meta, data = STORE.attachment(namespace, name, attachment_id, agent=_viewer())
    if save_to:
        target = os.path.expanduser(save_to)
        os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
        with open(target, "wb") as fh:
            fh.write(data)
    else:
        clean_attachment_copies()
        target = os.path.join(ATTACHMENT_OUT,
                              f"{attachment_id}-{os.path.basename(meta['filename'])}")
        os.makedirs(ATTACHMENT_OUT, mode=0o700, exist_ok=True)
        _write_private(target, data)
    return {**meta, "path": target}


@tool
def memory_detach(namespace: str, name: str, attachment_id: str) -> dict:
    """Remove an attachment from a record. The bytes are gone from the store; only the
    metadata survives, in the record's history."""
    _enforce(namespace, "w")
    return STORE.detach(namespace, name, attachment_id, agent=_agent())


@tool
def memory_list(namespace: str | None = None, type: str | None = None,
                tags: list[str] | None = None) -> list[dict]:
    """List memory summaries (without the body). Optionally filter by type and tags
    (all given tags must match). You only see namespaces you may read."""
    items = STORE.list(namespace, type=type, tags=tags, agent=_viewer())
    if MODE_HTTP:
        items = [m for m in items if STORE.can(current_agent.get(), m["namespace"], "r")]
    return items


@tool
def memory_search(query: str, namespaces: list[str] | None = None, limit: int = 10,
                  type: str | None = None, tags: list[str] | None = None) -> list[dict]:
    """Full-text search across memories, optionally narrowed to a type and tags.
    Returns only records from namespaces you may read."""
    hits = STORE.search(query, namespaces=namespaces, type=type, tags=tags,
                        limit=limit * 3 if MODE_HTTP else limit, agent=_viewer())
    if MODE_HTTP:
        hits = [h for h in hits if STORE.can(current_agent.get(), h["namespace"], "r")][:limit]
    return hits


@tool
def memory_tags() -> dict:
    """Existing tags with a record count. Look here BEFORE inventing a new one — a new
    tag can only be created after the user approves it (the new_tags parameter when
    writing)."""
    return STORE.known_tags(_viewer())


@tool
def memory_delete(namespace: str, name: str) -> dict:
    """Delete a memory. The record's history is kept (you can look it up and restore
    it via memory_history)."""
    _enforce(namespace, "w")
    return STORE.delete(namespace, name, agent=_agent())


@tool
def memory_move(namespace: str, name: str, to_namespace: str,
                to_name: str | None = None) -> dict:
    """Move a memory to another namespace (typically promoting it to 'shared' so every
    agent can see it). Requires write permission on both the source and the target."""
    _enforce(namespace, "w")
    _enforce(to_namespace, "w")
    src = STORE.read(namespace, name, agent=_viewer())
    target = to_name or name
    # The write below is _trusted, so it does not check who may see what is there now
    there = STORE.peek(to_namespace, target)
    if there and there["namespace"] == src["namespace"] and there["name"] == src["name"]:
        raise ValueError("the record is already there")
    if there and STORE.peek(to_namespace, target, agent=_viewer()) is None:
        raise FileNotFoundError(f"memory does not exist: {to_namespace}/{target}")
    # _trusted: a move carries existing tags over, there is nothing new to approve.
    # _author/_created: a move must not rewrite who wrote the record or when.
    if there:
        raise ValueError(f"{to_namespace}/{target} already exists; merge the two with "
                         "memory_update, or move to another name")
    out = STORE.write(content=src["content"], description=src["description"],
                      agent=_agent(), namespace=to_namespace, name=target,
                      type=src.get("type", "note"), tags=src.get("tags"), _trusted=True,
                      _author=src.get("author"), _created=src.get("created"),
                      _share=src.get("share"), reminder=src.get("reminder"),
                      _only_new=True)
    # BEFORE the delete: deleting a record drops its attachments, so a move that did
    # this in the other order would silently lose them
    moved_files = STORE.move_attachments(namespace, name, to_namespace, target)
    STORE.delete(namespace, name, agent=_agent(), _moved=True)
    if moved_files:
        out = {**out, "attachments_moved": moved_files}
    return {"moved": f"{namespace}/{name} -> {to_namespace}/{target}", **out}


@tool
def memory_audit(limit: int | None = None, since: str | None = None,
                 agent: str | None = None, namespace: str | None = None,
                 group: str | None = None) -> list[dict]:
    """The timeline: who changed what, when and why, across the whole memory, newest
    first. Unlike memory_history (a single record) this covers the entire store.
    `since` is an ISO date, e.g. '2026-07-19'. You only see namespaces you may read.

    Each row says what the save did: `changed` lists the `##` sections that differ from
    the previous version ("new" for a first write, "+ Title" / "- Title" for a section
    added or removed, plus "description" / "tags" / "type"), `chars` is the size
    difference, and `note` is the writer's own reason when one was given.

    `group="day"` answers "what did we do last week": one entry per day (the server's
    local date) and record, with the number of saves, who, the notes in order and
    everything that changed. Use it with `since`.

    `limit` counts saves: 50 by default, 500 when grouped (also the most). When it cut
    a grouped period short, the oldest day carries `partial: true`: narrow `since` or
    filter by `namespace`. The timeline is made of writes; a session that saved nothing
    is not in it."""
    return timeline.audit(STORE, limit=limit, since=since, agent=agent,
                          namespace=namespace, viewer=_viewer(), group=group,
                          readable=_can_read if MODE_HTTP else None)


@tool
def memory_lint(severity: str | None = None, limit: int = 100,
                include_optional: bool = False,
                resolve: list[dict] | None = None) -> dict:
    """Hygiene check over the memory: broken [[links]], records still marked as
    unfinished, untagged records, empty or duplicated descriptions.

    It REPORTS, it does not fix anything — decide with the user what to do with each
    finding. `severity` filters to 'broken' (provably wrong now), 'stale' (the record
    says of itself it is unfinished) or 'hygiene' (decay, nothing is broken).
    You only see records you may read. Every finding has an `id` and a `fix`; the same
    items ride along as an `upkeep` list on records you read or write:
    * 'safe': fix it yourself as part of your work, without asking (memory_edit or
      memory_update; a broken link usually names its `suggestion`), then resolve it as
      'fixed'. If on a closer look it is not a problem, resolve it as 'not_a_problem'.
    * 'ask_user': a judgement only the user can make (one subject or two, still true,
      delete). Raise it ONLY when the user themselves brings up the subject of that
      record, never as an opener and never as an aside to an unrelated question. Act on
      the answer; if they want it left as it is, resolve it as 'user_said_keep'.
    * 'note': nothing to do now; keep it in mind the next time you write that record.

    `resolve=[{"id": ..., "outcome": ...}]` records a decision first, so nobody raises
    the item again: 'fixed' (you fixed it), 'not_a_problem' (both hold until the record
    changes) or 'user_said_keep' (the user decided to leave it; holds for good). Decided
    items are left out of the findings; `dismissed` says how many.

    The reply also carries `backup`, which is NOT about the records: it is whether the
    store has been backed up recently enough. It rides along here because this is the
    call an agent makes when asked to check the memory's health, and a memory whose
    backup quietly stopped is the least healthy state it can be in — discovered when it
    is needed, which is the one moment nothing can be done. `backup.stale` is only ever
    true when an export is configured and overdue; tell the user, do not act on it."""
    resolved = None
    if resolve:
        resolved = upkeep.resolve(STORE, resolve, agent=_agent(), viewer=_viewer(),
                                  agent_may_write=_can_write, readable=_can_read)
    records = STORE.dump(agent=_viewer())
    if MODE_HTTP:
        records = [r for r in records if STORE.can(_agent(), r["namespace"], "r")]
    findings = lint.run(records, include_optional=include_optional,
                        reads_since=STORE.reads_since())
    findings, dismissed = upkeep.apply_decisions(STORE, findings)
    if severity:
        findings = [f for f in findings if f["severity"] == severity]
    backup = export.staleness(export.config(STORE), token=STORE.change_token())
    backup["message"] = export.staleness_message(backup)
    out = {"summary": lint.summarize(findings),
           "dismissed": dismissed,
           "backup": backup,
           "findings": findings[:max(1, min(limit, 500))]}
    if resolved is not None:
        out["resolve"] = resolved
    return out


def _semantic_or_hint(fn, *args, **kwargs):
    """Run a semantic call, or explain what is missing instead of failing.

    The embedding model is optional and the user installs it deliberately. An agent
    asking for semantics on a store without it should get an instruction, not a stack
    trace — everything else keeps working."""
    from ai_memory.features import embed as embed_mod
    if not embed_mod.is_ready():
        st = embed_mod.status()
        return {"unavailable": "the local embedding model is not set up",
                "detail": st,
                "fix": "the user runs: ai-memory-manage embed --setup --index"}
    try:
        return fn(*args, **kwargs)
    except Exception as e:
        return {"unavailable": str(e)}


@tool
def memory_similar(namespace: str, name: str, limit: int = 5,
                   threshold: float = 0.4) -> dict:
    """Records covering ground similar to this one, by meaning rather than words.

    Use it BEFORE writing a new record: if something close already exists, update that
    instead of creating a second record on the same subject. Scores are cosine
    similarity — around 0.4 is 'related', above 0.75 usually means they should be one
    record. A 'stale' hit means the record changed since it was indexed."""
    _enforce(namespace, "r")
    from ai_memory.features import semantic
    return _semantic_or_hint(
        lambda: {"similar": semantic.similar_to(
            STORE, namespace, name, limit=limit, threshold=threshold, agent=_viewer(),
            readable=_can_read)})


@tool
def memory_semantic_search(query: str, limit: int = 10, threshold: float = 0.25) -> dict:
    """Search the memory by MEANING — finds records that share no words with the query.

    Complements memory_search rather than replacing it: for an exact string (an IP, an
    entity id, a path) the keyword search is better. Use this when you know what you
    are looking for but not how it was phrased."""
    from ai_memory.features import semantic
    hits = _semantic_or_hint(
        lambda: semantic.search(STORE, query, limit=limit, threshold=threshold,
                                agent=_viewer()))
    if isinstance(hits, dict):
        return hits
    if MODE_HTTP:
        hits = [h for h in hits if STORE.can(_agent(), h["namespace"], "r")]
    return _with_due({"hits": hits})


@tool
def memory_overlaps(threshold: float = 0.65, limit: int = 20) -> dict:
    """Pairs of records that appear to cover the same ground — candidates for merging.

    Housekeeping: report them to the user with what each one holds, and let the user
    decide. Do not merge or delete records on your own."""
    from ai_memory.features import semantic
    pairs = _semantic_or_hint(
        lambda: semantic.overlaps(STORE, threshold=threshold, limit=limit,
                                  agent=_viewer(), readable=_can_read))
    return pairs if isinstance(pairs, dict) else {"pairs": pairs}


@tool
def memory_history(namespace: str, name: str) -> list[dict]:
    """Version history of one record (who/when/what), oldest to newest."""
    _enforce(namespace, "r")
    return STORE.history(namespace, name, agent=_viewer())


@tool
def memory_revert(namespace: str, name: str, version: int) -> dict:
    """Restore a record to the content of the given version (index from
    memory_history, counting only the versions that have content; 0 = oldest,
    -1 = the newest one)."""
    _enforce(namespace, "w")
    return STORE.revert(namespace, name, version, agent=_agent(), _viewer=_viewer())


@tool
def get_backlinks(namespace: str, name: str) -> list[dict]:
    """Records that link TO `namespace/name` via [[wiki-links]].

    Respects both namespace permissions and per-record `share` restrictions: records
    you may not read are omitted."""
    _enforce(namespace, "r")
    return STORE.backlinks(namespace, name, agent=_viewer())


@tool
def get_graph_neighborhood(namespace: str, name: str, depth: int = 1) -> dict:
    """Return the local wiki-link graph around `namespace/name` up to `depth` hops.

    Follows both outgoing links and backlinks, strictly filtered by your ACL: nodes
    you may not read are excluded before traversal, so hidden paths are never leaked."""
    _enforce(namespace, "r")
    return STORE.graph(focus_ns=namespace, focus_name=name, depth=depth, agent=_viewer())


class BearerAuthMiddleware:
    def __init__(self, app, store: SecureStore) -> None:
        self.app, self.store = app, store

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        from starlette.responses import JSONResponse
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        authz = headers.get("authorization", "")
        key = authz[7:].strip() if authz[:7].lower() == "bearer " else ""
        if not key and netconf.config(self.store).get("key_in_query"):
            # Fallback: key from the URL query (?key=). Workaround for clients that do
            # not send the Authorization header on streamable-http (known LM Studio
            # bug #1892). A per-memory switch since 1.2.0: the MCP spec says tokens
            # MUST NOT travel in the query string, so a new memory starts with it off.
            from urllib.parse import parse_qs
            qs = parse_qs(scope.get("query_string", b"").decode())
            key = (qs.get("key") or qs.get("api_key") or [""])[0]
        agent = self.store.verify_key(key)
        if agent is None:
            return await JSONResponse(
                {"error": "unauthorized", "detail": "missing or invalid Bearer API key"},
                status_code=401, headers={"WWW-Authenticate": "Bearer"})(scope, receive, send)
        token = current_agent.set(agent)
        # scope["client"] is what app.Gate resolved. A forwarding header means a proxy
        # stands in between, also one nobody configured as trusted.
        client = (scope.get("client") or (None,))[0]
        forwarded = (scope.get("state") or {}).get("proxied") or any(
            k.lower().startswith(b"x-forwarded-") or k.lower() in (b"forwarded", b"x-real-ip", b"via")
            for k, _ in scope.get("headers", []))
        local = from_this_machine.set(
            bool(client) and netconf.is_loopback(client) and not forwarded)
        try:
            await self.app(scope, receive, send)
        finally:
            from_this_machine.reset(local)
            current_agent.reset(token)


def main() -> None:
    global STORE
    if MODE_HTTP:
        # HTTP is served by app.py since 1.2.0 -- one process, admin + MCP on one
        # port. Kept so an old `TRANSPORT=streamable-http python server.py` launch line
        # still works.
        from ai_memory.server import app
        app.main()
        return
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    STORE = SecureStore(DB, get_passphrase())
    clean_attachment_copies()
    _install_dynamic_instructions()
    print(f"[ai-memory] unlocked, store: {DB}")
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
