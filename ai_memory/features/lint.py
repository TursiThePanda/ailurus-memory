"""Deterministic hygiene checks over the memory — the curator's bottom layer.

Everything here is a fact, not a judgement: a link points at nothing, a record has
no tags, a record still says "AWAITING VERIFICATION". No model is involved and none
is needed, so these checks work when LM Studio is down, on a NAS, anywhere.

The rule this module lives by: **report, never edit.** A curator that quietly
rewrites records destroys the one thing that makes the memory trustworthy — knowing
who wrote what. Every finding names a record and says what is wrong; the user (or an
agent, with the user watching) decides.

Findings carry a severity so a caller can show the important ones first:
  "broken"  — provably wrong now (a link to a record that does not exist)
  "stale"   — the record says of itself that it is unfinished
  "hygiene" — untagged, orphan tags, overgrown descriptions: nothing is wrong, it
              just decays
"""
from __future__ import annotations

import difflib
import re
from collections import Counter
from datetime import datetime, timezone

from ai_memory.features import links

LINK_RE = links.LINK_RE
CODE_RE = links.CODE_RE
LINK_PLACEHOLDERS = links.LINK_PLACEHOLDERS

# How alike a name must be to be offered as the intended target of a broken link.
# High on purpose: a suggestion is what lets an agent fix the link without asking, so
# a wrong one is worse than none.
SUGGEST_CUTOFF = 0.8

HEADING_RE = re.compile(r"^#{1,6}\s+\S", re.MULTILINE)

# How long a description may grow before it is reported. The guidance agents are given
# is "under ~300 characters"; the check fires a little above that, so a description
# that is merely thorough stays quiet and only one that has turned into a log speaks.
DESCRIPTION_TARGET = 300
DESCRIPTION_LIMIT = 400

# Facts that rot: an address, a port, a version. A record that holds none of these —
# a decision, a preference, why something was chosen — can sit for years and stay
# true, and asking someone to re-confirm it is how a check earns its way into being
# ignored. Matching is deliberately narrow for the same reason: a bare number is not
# a version, so `1.2` and a year do not count.
VOLATILE_RE = (
    re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b"),          # an IPv4 address
    re.compile(r":\d{2,5}\b"),                            # a port
    re.compile(r"\bv?\d+\.\d+\.\d+\b"),                   # a three-part version
    re.compile(r"\b(?:https?|ssh)://", re.IGNORECASE),    # an endpoint
)

# How long a volatile fact may go unconfirmed before it is worth a second look.
# Half a year: long enough that a working setup is not nagged about every quarter,
# short enough to catch the ones nobody has opened since they were written.
STALE_AFTER_DAYS = 180

# How long a record may go unread before it is worth asking whether it earns its place.
UNREAD_AFTER_DAYS = 180

# Units that denote a MEASURED quantity — one that had to be observed, and that can
# drift or be guessed wrong.
#
# Calibrated against the real store, where a first, wider version flagged 21% of all
# records and most of it was noise of one kind: NAMEPLATE values. `12 V`, `5 V`,
# `16 A`, `30 mA`, `1800 mAh` are supply rails, breaker sizes and battery capacities —
# printed on the thing, never measured, and they do not rot. So volts, amps and
# capacity are out entirely; mV stays, because a millivolt figure in these records is
# always a battery reading someone took. Millimetres and prices were never in: a
# caliper reading and a receipt do not drift either.
MEASURED_RE = re.compile(
    r"\b\d{1,6}(?:[.,]\d+)?\s?(?:mW|kW|W|kWh|Wh|mV|"
    r"°C|dBm|dB|kbit/s|Mbit/s|rpm|ot/min|ms|µs|"
    r"%(?![a-z]))\b")

# Even in those units a number can be a specification rather than an observation —
# "rated 3680 W", "max 2500 W". A spec needs no provenance, so nearby wording that
# announces one silences the finding.
SPEC_RE = re.compile(
    r"\b(?:rated|rating|nominal|nameplate|spec|specified|limit|limited|max|maximum|"
    r"min|minimum|capacity|breaker|fuse|supply|threshold|setpoint|hysteresis|"
    r"jmenovit\w*|jisti[čc]\w*|pr[áa]h\w*|hysterez\w*|nastaven\w*|"
    r"[šs]t[íi]tk\w*|maxim\w*|kapacit\w*|nap[áa]jen\w*)",
    re.IGNORECASE)

# What makes a number sourced: a date in any of the forms actually used in these
# records, a bare year, or a word claiming the number was observed.
SOURCED_RE = re.compile(
    r"\b(?:19|20)\d{2}\b|\b\d{1,2}\.\s?\d{1,2}\.\s?(?:19|20)?\d{2}\b|"
    r"\b(?:measured|verified|confirmed|observed|logged|telemetry|"
    r"nam[ěe][řr]en|ov[ěe][řr]en|zm[ěe][řr]en)",
    re.IGNORECASE)

# How far from a number to look for that evidence. Roughly a sentence either side —
# wide enough for "on 2026-08-28 the spin peaked at 199 W", narrow enough that a date
# in a distant paragraph does not vouch for everything below it.
SOURCE_WINDOW = 120

# Markers we write into records ourselves and then never come back to. Deliberately
# upper-case-only: prose like "the remaining work" should not trip this, but a heading
# that shouts "REMAINING" is a promise someone made.
PENDING_MARKERS = (
    "AWAITING", "NOT VERIFIED", "NOT TESTED", "UNVERIFIED", "UNRESOLVED",
    "TODO", "STILL OPEN", "NOT STARTED", "WAITING FOR", "TO VERIFY",
)


def _finding(severity: str, check: str, namespace: str, name: str, detail: str) -> dict:
    return {"severity": severity, "check": check, "namespace": namespace,
            "name": name, "detail": detail}


def check_damaged(damaged: list[dict]) -> list[dict]:
    """Records that cannot be decrypted (SecureStore.damaged). Every other check works on
    records that can be read, so without this one they would just be missing."""
    return [_finding("broken", "damaged", d["namespace"], d["name"],
                     f"{d['detail']} Tell the user: the disk or the file may be failing.")
            for d in damaged]


def check_links(records: list[dict], damaged: list[dict] = ()) -> list[dict]:
    """`[[links]]` pointing at a record that does not exist.

    Links are mostly written by NAME across every namespace -- `[[reference-lmstudio]]`
    -- but agents also write the full `[[shared/reference-lmstudio]]`, so both forms
    resolve. A rename therefore breaks every link to the old name, which is exactly
    what this catches.

    Not links: anything inside backticks or a fenced code block, and the handful of
    placeholder words (LINK_PLACEHOLDERS) used when prose explains the syntax itself.

    A broken link carries `target` and, when one existing name is close enough,
    `suggestion` -- the likely intended record, usually a rename or a typo.
    """
    there = [*records, *damaged]  # a damaged record exists, a link to it is no mistake
    names = {r["name"] for r in there}
    resolver = links.Resolver((r["namespace"], r["name"]) for r in there)
    out = []
    for r in records:
        for target in links.extract_targets(r.get("content") or ""):
            if resolver.resolve(target, r["namespace"]) is not None:
                continue
            ambig = resolver.ambiguous_namespaces(target, r["namespace"])
            bare = target.rsplit("/", 1)[-1]
            if ambig:
                choices = ", ".join(f"[[{ns}/{bare}]]" for ns in ambig)
                detail = (f"links to [[{target}]], which is ambiguous across "
                          f"{', '.join(ambig)} — qualify it as {choices}")
                f = _finding("broken", "ambiguous-link", r["namespace"], r["name"], detail)
                f["target"] = target
                f["candidates"] = [f"{ns}/{bare}" for ns in ambig]
                out.append(f)
                continue
            close = difflib.get_close_matches(bare, names, n=1, cutoff=SUGGEST_CUTOFF)
            detail = f"links to [[{target}]], which does not exist"
            if close:
                detail += f"; closest existing record: {close[0]}"
            f = _finding("broken", "link", r["namespace"], r["name"], detail)
            f["target"] = target
            if close:
                f["suggestion"] = close[0]
            out.append(f)
    return out


def check_pending(records: list[dict]) -> list[dict]:
    """Records that still shout about unfinished business."""
    out = []
    for r in records:
        content = r.get("content") or ""
        hits = sorted({m for m in PENDING_MARKERS if m in content})
        if hits:
            out.append(_finding(
                "stale", "pending", r["namespace"], r["name"],
                f"still marked: {', '.join(hits)} — check whether it is still true"))
    return out


def check_tags(records: list[dict]) -> list[dict]:
    """Records with no tags at all — nothing will ever filter to them."""
    return [
        _finding("hygiene", "untagged", r["namespace"], r["name"],
                 "has no tags, so no filter will ever find it")
        for r in records if not r.get("tags")
    ]


def check_lonely_tags(records: list[dict]) -> list[dict]:
    """Tags used by exactly one record — OPT-IN, see below.

    The idea was that a single-use tag is either a typo of a real tag or a category
    that never caught on. The first real run said otherwise: 9 of 19 findings were
    lonely tags and not one was actionable, because in a small memory plenty of
    perfectly good categories legitimately have one member (3d-printing, audit,
    opencode). A check that is nine parts noise trains you to skim past the other ten,
    so it only runs when asked for. It starts earning its place once the taxonomy is
    big enough that a genuine typo hides among the singletons.
    """
    counts = Counter(t for r in records for t in (r.get("tags") or []))
    out = []
    for tag, n in sorted(counts.items()):
        if n == 1:
            owner = next(r for r in records if tag in (r.get("tags") or []))
            out.append(_finding(
                "hygiene", "lonely-tag", owner["namespace"], owner["name"],
                f"tag '{tag}' is used by this record only"))
    return out


def check_empty(records: list[dict]) -> list[dict]:
    """Records with no content, or a description that just repeats the name."""
    out = []
    for r in records:
        if not (r.get("content") or "").strip():
            out.append(_finding("broken", "empty", r["namespace"], r["name"],
                                "has no content"))
        desc = (r.get("description") or "").strip()
        if not desc:
            out.append(_finding("hygiene", "no-description", r["namespace"], r["name"],
                                "has no description, so it is invisible in listings"))
        elif desc.lower().replace(" ", "-") == r["name"].lower():
            out.append(_finding("hygiene", "echo-description", r["namespace"], r["name"],
                                "the description only repeats the name"))
    return out


def _age_days(stamp: str, now: datetime) -> float | None:
    try:
        when = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return (now - when).total_seconds() / 86400


def check_unverified(records: list[dict], *, max_age_days: int = STALE_AFTER_DAYS,
                     now: datetime | None = None) -> list[dict]:
    """Records holding a volatile fact that nobody has confirmed in a long time.

    The server tells every agent that records are a point in time and to verify before
    relying on one. Nothing recorded whether anyone ever did, so the instruction was
    unenforceable — `updated` only says when the text last changed, and for an
    untouched record that is the day it was written. `verified` is the missing half,
    and this check is what makes writing it worth the trouble.

    The clock starts at `verified` when there is one, otherwise at `updated`: a record
    edited last week has effectively been looked at, whatever the stamp says. Silence
    is the intended output on a young memory — nothing here fires until something has
    genuinely been sitting unread for half a year.
    """
    now = now or datetime.now(timezone.utc)
    out = []
    for r in records:
        text = f"{r.get('description') or ''}\n{r.get('content') or ''}"
        if not any(rx.search(text) for rx in VOLATILE_RE):
            continue
        basis = r.get("verified") or r.get("updated") or ""
        age = _age_days(basis, now)
        if age is None or age < max_age_days:
            continue
        how = "confirmed" if r.get("verified") else "edited"
        out.append(_finding(
            "stale", "unverified", r["namespace"], r["name"],
            f"holds an address, port or version last {how} {int(age)} days ago — "
            f"re-check it and save that with memory_update(verified=true)"))
    return out


def check_unsourced_numbers(records: list[dict], *, min_hits: int = 2) -> list[dict]:
    """Measured-looking quantities with nothing nearby saying where they came from.

    The failure this exists for, from 2026-08-29: a record stated "spin = 300-500 W"
    as flatly as every real measurement around it. It was an early guess that got
    written down, and months later it was used to argue how to tell wash programs
    apart. The real figure, once measured, was 199-277 W. Nothing was lying — the
    record simply could not say which of its numbers had ever been checked.

    A finding here is NOT an error. It says: this number reads like a measurement and
    carries no date or word claiming it is one. Either add where it came from, or
    mark it as an estimate.

    Kept narrow on purpose, because a noisy check gets ignored (see check_lonely_tags):
      * only units that denote a MEASURED quantity — power, energy, temperature,
        signal, duration. Physical dimensions (mm, cm) and prices are excluded: those
        come off a caliper or a receipt and do not drift.
      * a number counts as sourced if a date, a year or a word like "measured" sits
        within `WINDOW` characters of it — the way people actually write it down.
      * `min_hits` unsourced numbers before the record is reported at all, so a single
        stray figure in prose stays quiet.
    """
    out = []
    for r in records:
        text = f"{r.get('description') or ''}\n{r.get('content') or ''}"
        bare = []
        for m in MEASURED_RE.finditer(text):
            lo = max(0, m.start() - SOURCE_WINDOW)
            around = text[lo:m.end() + SOURCE_WINDOW]
            if SOURCED_RE.search(around):
                continue
            # a specification is not an observation and needs no provenance; look in a
            # tighter window than for dates, since "rated" governs the phrase it is in,
            # not the paragraph
            if SPEC_RE.search(text[max(0, m.start() - 40):m.end() + 40]):
                continue
            bare.append(m.group(0).strip())
            if len(bare) > 12:
                break
        if len(bare) < min_hits:
            continue
        shown = ", ".join(dict.fromkeys(bare))[:160]
        out.append(_finding(
            "hygiene", "unsourced-numbers", r["namespace"], r["name"],
            f"{len(bare)} quantities with no date or source nearby ({shown}) — "
            f"say when they were measured, or mark them as estimates"))
    return out


def check_unstructured(records: list[dict], *, min_chars: int = 12_000) -> list[dict]:
    """Big records with no headings to read them by.

    memory_read can return one `##` section of a record instead of the whole thing,
    which is what keeps a thorough record from being expensive to consult. A long
    record with no headings cannot be split, so every agent that needs one fact out
    of it pays for all of it — and the alternative, truncating, would hand back a
    silently incomplete record.

    The threshold matches sections.FULL_READ_LIMIT: below it a whole read is cheap
    enough that structure is a matter of taste, not cost.
    """
    out = []
    for r in records:
        content = r.get("content") or ""
        if len(content) < min_chars:
            continue
        if HEADING_RE.search(content):
            continue
        out.append(_finding(
            "hygiene", "unstructured", r["namespace"], r["name"],
            f"{len(content)} characters with no headings — every read pays for the "
            f"whole record; add `##` headings so it can be read in parts"))
    return out


def check_long_description(records: list[dict], *,
                           max_chars: int = DESCRIPTION_LIMIT) -> list[dict]:
    """Descriptions that have grown into a changelog.

    The description rides along with every search hit and every list entry, so its
    length is paid on every lookup, by every agent, whether or not the record is the
    one they wanted. The body is paid for only when somebody reads it.

    The failure this exists for, measured on the live store 2026-12-07: 247 records,
    124k characters of descriptions, 84 of them over 500 and the longest at 4,669.
    Nobody wrote them long -- each update appended the latest news (a release, a
    commit, "Before: ...") to the description instead of rewriting it, and a search
    with ten hits came back at 10-15k characters before a single record was opened.

    The fix is always the same and safe to make without asking: move the history into
    the body under a `##` heading and rewrite the description to what the record is,
    its current state, and where to read on.
    """
    out = []
    for r in records:
        desc = (r.get("description") or "").strip()
        if len(desc) <= max_chars:
            continue
        out.append(_finding(
            "hygiene", "long-description", r["namespace"], r["name"],
            f"description is {len(desc)} characters and is returned with every search "
            f"hit and list entry -- rewrite it to under ~{DESCRIPTION_TARGET} (what it "
            f"is, current state, where to read on) and move history into the body "
            f"under a `##` heading"))
    return out


def check_unread(records: list[dict], *, min_age_days: int = UNREAD_AFTER_DAYS,
                 since: str | None = None, now: datetime | None = None) -> list[dict]:
    """Records no agent has opened since read counting began.

    A memory decays by accumulating records that are true and useless. `updated` and
    `verified` cannot tell those apart — both look the same on a record nobody has
    ever needed. Read counts can: a record that no model has opened in half a year is
    a candidate for deletion, or for a description that would have made it findable.

    Reported as `hygiene`, never worse: being unread is not evidence of being wrong,
    and some records exist precisely so a rare question can be answered once.

    `since` is when counting started. Records that existed before it, and the window
    right after it, are skipped — otherwise this fires on the entire store on day one.
    """
    now = now or datetime.now(timezone.utc)
    # No start date means we cannot tell "nobody wants this" from "we started counting
    # this morning". Silence is the only honest answer, and it fails safe: a caller
    # that forgets to pass `since` gets nothing, not a finding on every record.
    counting_for = _age_days(since, now) if since else None
    if counting_for is None or counting_for < min_age_days:
        return []
    out = []
    for r in records:
        if r.get("reads"):
            continue
        age = _age_days(r.get("created") or r.get("updated") or "", now)
        if age is None or age < min_age_days:
            continue
        out.append(_finding(
            "hygiene", "unread", r["namespace"], r["name"],
            f"no agent has read this in the {int(min_age_days)} days since counting "
            f"began — either it is dead weight, or its description does not say "
            f"what it is for"))
    return out


REMINDER_OVERDUE_DAYS = 30


def check_reminders(records: list[dict], damaged: list[dict] = ()) -> list[dict]:
    """Reminders that will never be delivered, or have been ignored for a month.

    A reminder is the one record the server brings up unasked (features/reminders.py),
    so its failure is silent by nature: one with no due date and no subject, or whose
    subject was deleted, simply never comes up again.
    """
    known = {f"{r['namespace']}/{r['name']}" for r in [*records, *damaged]}
    now = datetime.now(timezone.utc)
    out = []
    for r in records:
        if r.get("type") != "reminder":
            continue
        rem = r.get("reminder") or {}
        if rem.get("status") == "done":
            continue
        due, about = rem.get("due"), rem.get("about") or []
        if not due and not about:
            out.append(_finding("broken", "reminder-invalid", r["namespace"], r["name"],
                                "a reminder with neither `due` nor `about` is never "
                                "delivered: give it one, or change its type"))
            continue
        missing = [a for a in about if a not in known]
        if missing and not due and len(missing) == len(about):
            out.append(_finding("broken", "reminder-orphan", r["namespace"], r["name"],
                                f"it is about {', '.join(missing)}, which no longer "
                                f"exists, so it will never come up"))
        if due:
            try:
                when = datetime.fromisoformat(due)
                if when.tzinfo is None:
                    when = when.astimezone()
                late = (now - when).days
            except ValueError:
                continue
            if late >= REMINDER_OVERDUE_DAYS:
                out.append(_finding("stale", "reminder-overdue", r["namespace"], r["name"],
                                    f"due {due[:10]}, {late} days ago, and still open: "
                                    f"done, moved or dropped?"))
    return out


CHECKS = (check_links, check_pending, check_tags, check_empty, check_unverified,
          check_unsourced_numbers, check_unread, check_unstructured,
          check_long_description, check_reminders)
# These judge a record as a piece of knowledge: is it tagged, verified, read, filled in.
# A reminder is a note-to-self with a lifetime of days; holding it to them would bury
# the real findings under one complaint per reminder.
NOT_FOR_REMINDERS = (check_pending, check_tags, check_empty, check_unverified,
                     check_unsourced_numbers, check_unread, check_unstructured)
OPTIONAL_CHECKS = (check_lonely_tags,)


def run(records: list[dict], *, include_optional: bool = False,
        reads_since: str | None = None, damaged: list[dict] = ()) -> list[dict]:
    """Every check over already-loaded records. Sorted worst first, then by record.

    `include_optional` adds the checks that are too noisy to be worth reading every
    time — see check_lonely_tags for what "too noisy" meant in practice.

    `reads_since` is when read counting started; check_unread stays silent without it,
    since it cannot tell "nobody wants this" from "we only started counting today".

    `damaged` is what SecureStore.damaged() returns.
    """
    order = {"broken": 0, "stale": 1, "hygiene": 2}
    checks = CHECKS + (OPTIONAL_CHECKS if include_optional else ())
    findings = check_damaged(damaged)
    knowledge = [r for r in records if r.get("type") != "reminder"]
    for check in checks:
        subject = knowledge if check in NOT_FOR_REMINDERS else records
        findings.extend(check(subject, since=reads_since) if check is check_unread
                        else check(subject, damaged) if check in (check_links, check_reminders)
                        else check(subject))
    findings.sort(key=lambda f: (order.get(f["severity"], 9), f["namespace"], f["name"]))
    return findings


def summarize(findings: list[dict]) -> dict:
    """Counts by severity and by check — the one-line version for a handshake or a UI."""
    return {"total": len(findings),
            "by_severity": dict(Counter(f["severity"] for f in findings)),
            "by_check": dict(Counter(f["check"] for f in findings))}
