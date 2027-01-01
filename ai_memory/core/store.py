"""AI Memory — an encrypted, portable store (a single SQLite file).

Everything (memories + history + agents/keys/permissions) lives in one encrypted
file. Only ciphertext hits the disk: content, descriptions, names and tags are
AES-GCM; records and keys are looked up through a deterministic blind index (names
do not leak). The namespace stays plaintext (needed for ACL and listings; it is
just an agent name).

The key is derived from the master passphrase (scrypt) entered at startup — it
lives in RAM only. History is a version table inside the DB (audit / revert), with
no dependency on git.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
import sys
import threading
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import os

from cryptography.exceptions import InvalidTag

from ai_memory.core.crypto import Cipher, derive_kek, unwrap_dek, wrap_dek
from ai_memory.features import links
from ai_memory.features import words

SLUG_RE = re.compile(r"[^a-z0-9]+")
PERMS = ("none", "r", "rw")
KEY_PREFIX = "aim_"

# A note says why a change was made, like a commit message. Long enough for two
# sentences; anything longer is content and belongs in the record.
NOTE_MAX_CHARS = 300


class WrongPassphrase(Exception):
    pass


class DamagedRecord(ValueError):
    """A record is there, but its row cannot be decrypted. `gov` says who may know: the
    newest version in the history that can be read, or nobody but the user."""

    def __init__(self, message: str, gov: dict) -> None:
        super().__init__(message)
        self.gov = gov


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def rev(content: str | None) -> str:
    """Which text a record holds, short enough to send along. Not the time of the last
    change: that has a resolution of one second, and a new tag moves it too."""
    return hashlib.sha256((content or "").encode()).hexdigest()[:10]


def lf(text: str) -> str:
    """Line ends as every record holds them. A browser sends a form with CR LF."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


_DEVICES = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?", re.IGNORECASE)


def clean_filename(name: str) -> str:
    """The name an attachment is kept under. It comes from somebody else and ends up on the
    disks of others: the last part only, by the rules of every system, without characters
    that cannot be seen, that Windows refuses or that a shell runs inside quotes, and short
    enough for any file system."""
    name = re.split(r"[\\/]", name or "")[-1]
    name = "".join(c for c in name if unicodedata.category(c) not in ("Cc", "Cf", "Cs"))
    name = re.sub(r'[<>:"|?*$`]', "_", name).strip().lstrip("-").rstrip(". ")
    if _DEVICES.fullmatch(name):
        name = "_" + name
    stem, ext = os.path.splitext(name)
    ext = ext if len(ext.encode()) <= 20 else ""
    while len((stem + ext).encode()) > 180:
        stem = stem[:-1]
    return stem + ext or "file"


def slugify(text: str) -> str:
    s = SLUG_RE.sub("-", text.strip().lower()).strip("-")
    return s or "memory"


def _safe(name: str) -> str:
    c = slugify(name)
    if not c or c in {".", ".."}:
        raise ValueError(f"invalid name: {name!r}")
    return c


def normalize_permissions(perms: dict | None) -> dict:
    """Permission keys in the form records are stored under.

    A namespace is always slugified on its way into the store ("Claude - MAC" becomes
    "claude-mac"), but until 1.9.2 a permission kept the name as it was typed. The two
    never met: a "none" set on "Work" protected nothing. Applied on every READ of the
    permissions, so it also covers stores and backups written before the fix.

    "*" is the default, not a namespace, and stays as it is. When two spellings meet
    in one name the stricter one wins: a refusal somebody set must not be lost.
    """
    out: dict = {}
    for ns, perm in (perms or {}).items():
        key = "*" if ns == "*" else slugify(ns)
        perm = perm if perm in PERMS else "none"
        out[key] = min(out.get(key, perm), perm, key=PERMS.index)
    return out


class SecureStore:
    def __init__(self, path: str, passphrase: str) -> None:
        self.path = str(Path(path).expanduser())
        new = not Path(self.path).exists()
        self._lock = threading.Lock()
        self._words = words.Index()   # both in RAM only, brought up to date on use
        self._vectors: dict = {}
        self._reported: set = set()  # damaged rows the log already has
        self.changed = threading.Event()     # a record changed; semantic.Worker waits for it
        self.vectors_in_background = False   # that worker runs
        self.closed = False
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA busy_timeout=5000")  # tolerates the MCP server and the admin web running concurrently
        # The connection is opened BEFORE the passphrase can be checked, so a failed
        # construction must not leave it open. It matters on Windows, where an open
        # handle locks the file: a wrong passphrase left the database undeletable, and
        # every retry leaked another handle -- the wizard's adopt path allows three.
        # On POSIX nothing visible happened, which is why it stood until the project
        # first ran on Windows and test_backup's rotation checks failed on it.
        try:
            self._init_schema()
            if new:
                self._bootstrap(passphrase)
            self.cipher = self._unlock(passphrase)
            self._drop_link_table()
        except BaseException:
            self.db.close()
            raise

    def text(self, namespace: str, name: str, *, agent: str | None = None) -> dict | None:
        """name, description and content of a record without counting it as read; None
        when it does not exist or is hidden from `agent`."""
        with self._lock:
            p = self._visible(namespace, name, agent)
        if p is None:
            return None
        return {"name": p["name"], "description": p.get("description", ""),
                "content": p.get("content") or "", "updated": p.get("updated", "")}

    def close(self) -> None:
        """Release the database file.

        Matters on WINDOWS: an open file cannot be deleted there, so a test that
        leaves a store open makes its own TemporaryDirectory cleanup fail with
        WinError 32. On POSIX the deletion succeeds regardless, which is why this was
        never needed until the project first ran on Windows.
        """
        self.closed = True
        try:
            self.db.close()
        except Exception:
            pass

    def __enter__(self) -> "SecureStore":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    # ---------- schema / unlock ----------
    def _init_schema(self) -> None:
        c = self.db
        c.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v BLOB)")
        c.execute("CREATE TABLE IF NOT EXISTS memories ("
                  "namespace TEXT, name_idx TEXT, nonce BLOB, ct BLOB,"
                  " PRIMARY KEY (namespace, name_idx))")
        c.execute("CREATE TABLE IF NOT EXISTS history ("
                  "id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, namespace TEXT,"
                  " name_idx TEXT, action TEXT, agent TEXT, nonce BLOB, ct BLOB)")
        # The timeline looks up "the version before this one" for every row it shows.
        # Without this index each lookup walked the table backwards from the row; at
        # 15,000 history rows a week's view took over a second on a desktop.
        c.execute("CREATE INDEX IF NOT EXISTS history_record"
                  " ON history (namespace, name_idx, id)")
        # Settings the user changes in the admin web (currently the scheduled export).
        # ENCRYPTED like everything else: a backup destination can name an internal
        # share, and this file is deliberately allowed to sit on a NAS and offsite.
        # In the store rather than a config file so "the whole system is one file"
        # stays true -- settings travel with a restored backup.
        c.execute("CREATE TABLE IF NOT EXISTS settings ("
                  "k TEXT PRIMARY KEY, nonce BLOB, ct BLOB)")
        c.execute("CREATE TABLE IF NOT EXISTS agents ("
                  "name TEXT PRIMARY KEY, key_idx TEXT, nonce BLOB, ct BLOB)")
        # Vectors are ENCRYPTED like everything else. An embedding is partially
        # invertible — enough of the source text can be recovered from one that
        # leaving it in the clear beside an encrypted payload would defeat the point
        # of encrypting the store at all.
        c.execute("CREATE TABLE IF NOT EXISTS vectors ("
                  "namespace TEXT, name_idx TEXT, nonce BLOB, ct BLOB,"
                  " PRIMARY KEY (namespace, name_idx))")
        # Attachments: files belonging to a record — a wiring diagram, a photo of the
        # printed case, a screenshot of the error. Content AND metadata are encrypted
        # like everything else; a filename leaks as much as a description would.
        # Stored as blobs in this same file so "the whole memory is one file" stays
        # true, which is what makes backup and moving it trivial.
        c.execute("CREATE TABLE IF NOT EXISTS attachments ("
                  "id TEXT PRIMARY KEY, namespace TEXT, name_idx TEXT,"
                  " meta_nonce BLOB, meta_ct BLOB,"
                  " data_nonce BLOB, data_ct BLOB)")
        c.execute("CREATE INDEX IF NOT EXISTS attachments_owner"
                  " ON attachments (namespace, name_idx)")
        # Read counters. Deliberately NOT in the record payload: that would rewrite
        # (and re-encrypt) a record on every read, turning a read into a write for a
        # fact that is not part of the record's content. Nothing sensitive is stored
        # in the clear here that is not already — `namespace` and `agent` are plaintext
        # in `history` too, and `name_idx` is the blind index, so names still do not leak.
        c.execute("CREATE TABLE IF NOT EXISTS reads ("
                  "namespace TEXT, name_idx TEXT, n INTEGER NOT NULL DEFAULT 0,"
                  " last_ts TEXT, last_agent TEXT,"
                  " PRIMARY KEY (namespace, name_idx))")
        # When counting began. Without it, every record that predates this feature looks
        # unread forever and check_unread would fire on the whole store the day it ships
        # — the noisy-check mistake check_lonely_tags already taught us once.
        if self._meta("reads_since") is None:
            c.execute("INSERT OR IGNORE INTO meta (k,v) VALUES (?,?)",
                      ("reads_since", _now().encode()))
        c.commit()

    def _drop_link_table(self) -> None:
        """Remove `memory_links`, which development builds before 1.11 kept in clear text:
        which record links to which. Links are worked out on read now."""
        if not self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table'"
                               " AND name='memory_links'").fetchone():
            return
        # Without secure_delete the rows would stay readable in the file's free pages
        before = self.db.execute("PRAGMA secure_delete").fetchone()[0]
        self.db.execute("PRAGMA secure_delete=ON")
        try:
            self.db.execute("DROP TABLE IF EXISTS memory_links")
            self.db.commit()
            self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        except sqlite3.OperationalError:
            self.db.rollback()  # another process holds the database: next start does it
        finally:
            self.db.execute(f"PRAGMA secure_delete={int(before)}")

    def _meta(self, k: str):
        row = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return row[0] if row else None

    def _bootstrap(self, passphrase: str) -> None:
        # a random data key (DEK) encrypts the data; the KEK from the passphrase only wraps it
        salt = os.urandom(16)
        dek = os.urandom(32)
        kek = derive_kek(passphrase, salt)
        nonce, ct = wrap_dek(kek, dek)
        self.db.execute("INSERT INTO meta (k,v) VALUES (?,?)", ("salt", salt))
        self.db.execute("INSERT INTO meta (k,v) VALUES (?,?)", ("dek_nonce", nonce))
        self.db.execute("INSERT INTO meta (k,v) VALUES (?,?)", ("dek_ct", ct))
        self.db.commit()

    def _unlock(self, passphrase: str) -> Cipher:
        kek = derive_kek(passphrase, bytes(self._meta("salt")))
        try:
            self._dek = unwrap_dek(kek, self._meta("dek_nonce"), self._meta("dek_ct"))
        except Exception:
            raise WrongPassphrase("wrong master passphrase")
        return Cipher(self._dek)

    def verify_master(self, passphrase: str) -> bool:
        try:
            kek = derive_kek(passphrase, bytes(self._meta("salt")))
            unwrap_dek(kek, self._meta("dek_nonce"), self._meta("dek_ct"))
            return True
        except Exception:
            return False

    def change_passphrase(self, new_passphrase: str) -> None:
        """Re-wrap the DEK with a new password (the data is NOT re-encrypted). Running
        processes keep working; the new password applies from the next unlock."""
        with self._lock:
            salt = os.urandom(16)
            kek = derive_kek(new_passphrase, salt)
            nonce, ct = wrap_dek(kek, self._dek)
            self.db.execute("UPDATE meta SET v=? WHERE k=?", (salt, "salt"))
            self.db.execute("UPDATE meta SET v=? WHERE k=?", (nonce, "dek_nonce"))
            self.db.execute("UPDATE meta SET v=? WHERE k=?", (ct, "dek_ct"))
            self.db.commit()

    # ---------- helpers ----------
    def _idx(self, namespace: str, name: str) -> str:
        return self.cipher.blind_index(f"{_safe(namespace)}/{_safe(name)}")

    def _summary(self, ns: str, p: dict) -> dict:
        return {"namespace": ns, "name": p["name"], "description": p.get("description", ""),
                "author": p.get("author", "unknown"), "updated": p.get("updated", ""),
                "updated_by": p.get("updated_by", ""), "type": p.get("type", "note"),
                "tags": p.get("tags", []), "share": p.get("share"),
                "verified": p.get("verified"), "verified_by": p.get("verified_by"),
                # only on reminders (features/reminders.py); every other record's
                # summary keeps the exact shape clients have parsed since 1.0
                **({"reminder": p["reminder"]} if p.get("reminder") else {})}

    # ---------- per-record permissions ----------
    @staticmethod
    def can_record(agent: str | None, p: dict) -> bool:
        """Whether `agent` may see this particular record.

        `share` is None for the overwhelming majority of records — they inherit the
        namespace ACL and this returns True. A list restricts the record to exactly
        those agents, on top of (never instead of) the namespace ACL: being on the
        list does not grant access to a namespace the agent cannot read.

        `agent is None` is the user acting through the admin web — the user set these
        restrictions and is not subject to them.
        """
        share = p.get("share")
        if share is None or agent is None:
            return True
        return agent in share

    def _lives(self, namespace: str, idx: str) -> list[dict]:
        """A record's history split into lives (caller holds the lock), oldest first.

        A name can be used again after a delete, by anybody who may write here. Those
        are different records, so each life is judged by its own state: `gov` is the
        payload that says who may see it, which is the live record for the present life
        and the last full version for one that was deleted or whose live row is damaged.
        `rows` are (id, ts, action, agent, payload).

        A version that cannot be read may have been the one that restricted the record,
        so until a newer one can be read, only the user sees it."""
        lives: list[dict] = [{"rows": [], "gov": None, "live": False}]
        for hid, ts, action, by, nonce, ct in self.db.execute(
                "SELECT id, ts, action, agent, nonce, ct FROM history"
                " WHERE namespace=? AND name_idx=? ORDER BY id", (_safe(namespace), idx)):
            p = self._decrypt(nonce, ct)
            if p is None:
                p = {"content": None, "note": "this version is damaged and cannot be decrypted"}
                if action in ("write", "update", "revert"):
                    lives[-1]["gov"] = {**(lives[-1]["gov"] or {}), "share": []}
            lives[-1]["rows"].append((hid, ts, action, by, p))
            if p.get("content") is not None or (  # a purge leaves only its restriction
                    lives[-1]["gov"] is None and p.get("share") is not None):
                lives[-1]["gov"] = p
            if action in ("delete", "purge"):
                lives.append({"rows": [], "gov": None, "live": False})
        row = self.db.execute("SELECT nonce, ct FROM memories WHERE namespace=? AND name_idx=?",
                              (_safe(namespace), idx)).fetchone()
        if row:
            p = self._decrypt(*row)
            lives[-1].update(gov=p or lives[-1]["gov"] or {"share": []}, live=True)
        elif not lives[-1]["rows"]:
            lives.pop()
        return lives

    def _visible_lives(self, namespace: str, idx: str, agent: str | None) -> list[dict]:
        return [life for life in self._lives(namespace, idx)
                if life["gov"] is None or self.can_record(agent, life["gov"])]

    def _get_payload(self, namespace: str, name: str):
        idx = self._idx(namespace, name)
        row = self.db.execute("SELECT nonce, ct FROM memories WHERE namespace=? AND name_idx=?",
                              (_safe(namespace), idx)).fetchone()
        if not row:
            return None
        p = self._live_payload(_safe(namespace), idx, *row)
        if p is None:
            life = self._lives(namespace, idx)[-1]
            raise DamagedRecord(f"{_safe(namespace)}/{_safe(name)} {self._damage(life)}",
                                life["gov"])
        return p

    def _visible(self, namespace: str, name: str, viewer: str | None) -> dict | None:
        """The payload, or None when there is no such record or `viewer` may not see it.
        Raises DamagedRecord only to somebody who may see the record."""
        try:
            p = self._get_payload(namespace, name)
        except DamagedRecord as e:
            if self.can_record(viewer, e.gov):
                raise
            return None
        return p if p is not None and self.can_record(viewer, p) else None

    # ---------- damaged rows ----------
    def _decrypt(self, nonce, ct) -> dict | None:
        """The payload of a row, or None when it cannot be decrypted."""
        try:
            return self.cipher.decrypt(nonce, ct)
        except (InvalidTag, ValueError, TypeError):
            return None

    def _live_payload(self, ns: str, idx: str, nonce, ct) -> dict | None:
        """The payload of a row of `memories`. None when it is damaged: one such row must
        not take the whole memory down. The log gets it once, without the name, which is
        not readable in the file either. Takes no lock."""
        p = self._decrypt(nonce, ct)
        if p is None and (ns, idx, nonce) not in self._reported:
            self._reported.add((ns, idx, nonce))
            print(f"[ai-memory] a record in '{ns}' cannot be decrypted (table memories, "
                  f"name_idx {idx}). It is left out of lists and searches; memory_lint "
                  "says what can be done.", file=sys.stderr, flush=True)
        return p

    @staticmethod
    def _damage(life: dict) -> str:
        last = next((ts for _, ts, _, _, p in reversed(life["rows"])
                     if p.get("content") is not None), None)
        return ("cannot be decrypted: its data in the database is damaged. "
                + (f"The newest version in its history that can be read is from {last}; "
                   "memory_revert with version=-1 brings it back." if last else
                   "No version in its history can be read either, so only a backup has it."))

    def damaged(self, *, agent: str | None = None) -> list[dict]:
        """Records whose row cannot be decrypted: namespace, name and what can be done.
        The name comes from the history; without one it is a stand-in in brackets."""
        out = []
        with self._lock:
            for ns, idx, nonce, ct in self.db.execute(
                    "SELECT namespace, name_idx, nonce, ct FROM memories").fetchall():
                if self._live_payload(ns, idx, nonce, ct) is not None:
                    continue
                life = self._lives(ns, idx)[-1]
                if self.can_record(agent, life["gov"]):
                    name = next((p["name"] for *_, p in reversed(life["rows"])
                                 if p.get("name")), f"(unreadable {idx[:8]})")
                    out.append({"namespace": ns, "name": name, "detail": self._damage(life)})
        return out

    def _whole(self, nonce, ct) -> dict:
        """For a change to a whole namespace, which must not skip anything."""
        p = self._decrypt(nonce, ct)
        if p is None:
            raise ValueError("a record or a version in the history cannot be decrypted, so "
                             "nothing was changed. memory_lint lists damaged records; restore "
                             "or delete them first.")
        return p

    def _log(self, action: str, agent: str, namespace: str, name: str,
             payload: dict | None, note: str | None = None, **extra) -> None:
        body = (payload if payload is not None
                else {"name": _safe(name), "content": None, **extra})
        # `note` is the writer's one-line "why" (1.7.0). It belongs to this VERSION, not
        # to the record, so it lives in the history row only and never in `memories`.
        note = (note or "").strip()
        if note:
            body = {**body, "note": note[:NOTE_MAX_CHARS]}
        nonce, ct = self.cipher.encrypt(body)
        self.db.execute(
            "INSERT INTO history (ts, namespace, name_idx, action, agent, nonce, ct)"
            " VALUES (?,?,?,?,?,?,?)",
            (_now(), _safe(namespace), self._idx(namespace, name), action, agent, nonce, ct))
        self.changed.set()  # the caller commits before it lets go of the lock

    # ---------- tags ----------
    def known_tags(self, viewer: str | None = None) -> dict[str, int]:
        """Existing tags with a record count. Derived from the data — a tag comes into
        existence with its first use and disappears with its last.

        With a `viewer`, only from the records that agent may read: a tag can name a
        client or a project just as well as a record can."""
        counts: dict[str, int] = {}
        with self._lock:
            rows = self.db.execute("SELECT namespace, name_idx, nonce, ct FROM memories").fetchall()
        readable = {ns: viewer is None or self.can(viewer, ns, "r") for ns in {x[0] for x in rows}}
        for ns, idx, nonce, ct in rows:
            if not readable[ns]:
                continue
            p = self._live_payload(ns, idx, nonce, ct)
            if p is None or not self.can_record(viewer, p):
                continue
            for t in p.get("tags", []):
                counts[t] = counts.get(t, 0) + 1
        return dict(sorted(counts.items()))

    def _check_tags(self, tags: list[str] | None, new_tags: list[str] | None,
                    viewer: str | None = None) -> None:
        """A new tag may only appear if the caller declares it in `new_tags` (meaning the
        user approved it). Prevents the taxonomy from fragmenting into 'net' / 'network' /
        'networking' depending on which model happens to be writing."""
        if not tags:
            return
        known = self.known_tags(viewer)
        allowed = set(new_tags or [])
        unknown = [t for t in tags if t not in known and t not in allowed]
        if unknown:
            raise ValueError(
                f"unknown tags: {', '.join(sorted(unknown))}. "
                f"Existing: {', '.join(known) or '(none yet)'}. "
                f"If the user approved them, repeat the call with new_tags={sorted(unknown)}.")

    def rename_tag(self, old: str, new: str) -> int:
        """Rename a tag across all records (user authority, no validation).

        Renaming onto an existing tag merges the two, so the result is deduplicated —
        a record carrying both would otherwise end up with the new tag twice."""
        n = 0
        for m in self.list():
            tags = m.get("tags") or []
            if old in tags:
                renamed = [new if t == old else t for t in tags]
                self.update(namespace=m["namespace"], name=m["name"], agent="user",
                            tags=list(dict.fromkeys(renamed)), _trusted=True)
                n += 1
        return n

    def delete_tag(self, tag: str) -> int:
        """Remove a tag from all records (user authority)."""
        n = 0
        for m in self.list():
            tags = m.get("tags") or []
            if tag in tags:
                self.update(namespace=m["namespace"], name=m["name"], agent="user",
                            tags=[t for t in tags if t != tag], _trusted=True)
                n += 1
        return n

    # ---------- CRUD ----------
    def write(self, *, content: str, description: str, agent: str,
              namespace: str | None = None, name: str | None = None,
              type: str = "note", tags: list[str] | None = None,
              new_tags: list[str] | None = None, _trusted: bool = False,
              _action: str = "write", _author: str | None = None,
              _created: str | None = None, _share: list[str] | None = None,
              note: str | None = None, reminder: dict | None = None,
               _viewer: str | None = None, _only_new: bool = False,
              _repair: bool = False) -> dict:
        """`_only_new` refuses to replace a record that exists. `_repair` (revert) may replace
        one that cannot be decrypted; anything else would lose what it was.

        `_author`/`_created`/`_share` carry provenance and the user's sharing setting over
        when a record is recreated elsewhere (a move) — without them the mover would become
        the author, the creation date would reset to now, and a restricted record would
        silently become visible to everyone."""
        if not _trusted:
            self._check_tags(tags, new_tags, _viewer)
        with self._lock:
            namespace = _safe(namespace or agent or "shared")
            name = _safe(name or slugify(description)[:60])
            now = _now()
            refusal = None
            try:
                existing = self._get_payload(namespace, name)
            except DamagedRecord as e:
                existing, refusal = e.gov, None if _repair else e
            if existing and not self.can_record(None if _trusted else agent, existing):
                raise FileNotFoundError(f"memory does not exist: {namespace}/{name}")
            if refusal:
                raise refusal
            if existing and _only_new:
                raise ValueError(f"{namespace}/{name} already exists")
            created = (existing or {}).get("created") or _created or now
            author = (existing or {}).get("author") or _author or agent
            # the payload is rebuilt from scratch here, so anything the caller does not
            # pass has to be carried over explicitly — `share` is the user's setting and
            # an agent overwriting the record must not silently clear it
            share = existing.get("share") if existing else _share
            # `verified` is deliberately NOT carried over from `existing`: this call
            # replaces the content wholesale, and a confirmation that applied to the
            # old text says nothing about the new. Re-verifying is cheap; trusting a
            # stamp that outlived what it vouched for is not.
            payload = {"name": name, "description": description, "content": content,
                       "author": author, "created": created, "updated": now,
                       "updated_by": agent, "type": type, "tags": tags or [],
                       "share": share, "verified": None, "verified_by": None}
            # a reminder's due date / subject / state: carried over like `share` when
            # the caller rewrites the text without restating them, dropped when the
            # record stops being a reminder
            if type == "reminder":
                kept = reminder if reminder is not None else (existing or {}).get("reminder")
                if kept:
                    payload["reminder"] = kept
            nonce, ct = self.cipher.encrypt(payload)
            self.db.execute(
                "INSERT INTO memories (namespace, name_idx, nonce, ct) VALUES (?,?,?,?)"
                " ON CONFLICT(namespace, name_idx) DO UPDATE SET nonce=excluded.nonce, ct=excluded.ct",
                (namespace, self._idx(namespace, name), nonce, ct))
            self._log(_action, agent, namespace, name, payload, note)
            self.db.commit()
            return self._summary(namespace, payload)

    def update(self, *, namespace: str, name: str, agent: str,
               content: str | None = None, description: str | None = None,
               type: str | None = None, tags: list[str] | None = None,
               new_tags: list[str] | None = None, _trusted: bool = False,
               share: list[str] | None = None, _set_share: bool = False,
               note: str | None = None, reminder: dict | None = None,
               _viewer: str | None = None, if_rev: str | None = None) -> dict:
        """`if_rev` refuses the change when the text is no longer the one the caller read.

        `share` is only honoured together with `_trusted` and `_set_share` — it is
        the user's control, set from the admin web. An agent must never be able to
        widen (or narrow) who can see a record; otherwise a model could simply grant
        itself access to something the user restricted."""
        if not _trusted:
            self._check_tags(tags, new_tags, _viewer)
        if _set_share and not _trusted:
            raise PermissionError("share can only be set by the user, not by an agent")
        with self._lock:
            p = self._visible(namespace, name, None if _trusted else agent)
            if p is None:
                raise FileNotFoundError(f"memory does not exist: {namespace}/{name}")
            if if_rev and if_rev != rev(p.get("content")):
                raise ValueError(f"{namespace}/{name} was changed by {p.get('updated_by')} at "
                                 f"{p.get('updated')}, after you read it. Nothing was saved: "
                                 f"read it again and repeat your change on the new text.")
            if content is not None:
                p["content"] = content
                # the body changed, so an earlier "I checked this" no longer covers what
                # the record now says. Re-tagging or renaming a type does not invalidate
                # anything, which is why only content clears it.
                p["verified"] = p["verified_by"] = None
            if description is not None: p["description"] = description
            if type is not None: p["type"] = type
            if tags is not None: p["tags"] = tags
            if _set_share: p["share"] = share
            if reminder is not None: p["reminder"] = reminder
            if p.get("type") != "reminder": p.pop("reminder", None)
            p["updated"] = _now()
            p["updated_by"] = agent
            nonce, ct = self.cipher.encrypt(p)
            self.db.execute("UPDATE memories SET nonce=?, ct=? WHERE namespace=? AND name_idx=?",
                            (nonce, ct, _safe(namespace), self._idx(namespace, name)))
            self._log("update", agent, namespace, name, p, note)
            self.db.commit()
            return self._summary(_safe(namespace), p)

    def mark_verified(self, namespace: str, name: str, *, agent: str,
                      _trusted: bool = False) -> dict:
        """Record that someone checked this record against reality, just now.

        This is a different fact from `updated`, and conflating the two is what made
        the memory quietly untrustworthy: `updated` says when the text last changed,
        which for a record nobody has touched in a year is the day it was written —
        it cannot distinguish "still true, confirmed yesterday" from "written once
        and never looked at again". Only the second kind needs re-checking.

        It touches no other field and writes no history entry: nothing about the
        record's content changed, and burying real edits under a stream of "still
        fine" entries would make the history harder to read for no gain.
        """
        with self._lock:
            p = self._visible(namespace, name, None if _trusted else agent)
            if p is None:
                raise FileNotFoundError(f"memory does not exist: {namespace}/{name}")
            p["verified"] = _now()
            p["verified_by"] = agent
            nonce, ct = self.cipher.encrypt(p)
            self.db.execute("UPDATE memories SET nonce=?, ct=? WHERE namespace=? AND name_idx=?",
                            (nonce, ct, _safe(namespace), self._idx(namespace, name)))
            self.db.commit()
            return self._summary(_safe(namespace), p)

    def read(self, namespace: str, name: str, *, agent: str | None = None) -> dict:
        with self._lock:
            p = self._visible(namespace, name, agent)
            if p is None:
                # deliberately one error for a missing and a hidden record: a restricted
                # record must not be discoverable by probing for names
                raise FileNotFoundError(f"memory does not exist: {namespace}/{name}")
            self._note_read(namespace, name, agent)
            return {**self._summary(_safe(namespace), p),
                    "created": p.get("created", ""), "content": p["content"]}

    def peek(self, namespace: str, name: str, *, agent: str | None = None) -> dict | None:
        """A record's summary, or None when it does not exist or is hidden from `agent`.
        Unlike read() it is not counted as a read: the server uses it to look before a
        write, and that must not make a record nobody consults look alive."""
        with self._lock:
            p = self._visible(namespace, name, agent)
            if p is None:
                return None
            return self._summary(_safe(namespace), p)

    def _note_read(self, namespace: str, name: str, agent: str | None) -> None:
        """Count a full read of the record. Caller holds the lock.

        Only agents are counted. The question this data answers is "does any model
        still use this record", and a user paging through the admin web would make
        every record look alive — which is exactly the signal being looked for.
        Listing and searching do not count either: seeing a summary in a result is
        not the same as needing the record.
        """
        if agent is None:
            return
        self.db.execute(
            "INSERT INTO reads (namespace, name_idx, n, last_ts, last_agent)"
            " VALUES (?,?,1,?,?)"
            " ON CONFLICT(namespace, name_idx) DO UPDATE SET"
            " n = n + 1, last_ts = excluded.last_ts, last_agent = excluded.last_agent",
            (_safe(namespace), self._idx(namespace, name), _now(), agent))
        self.db.commit()

    # ---------- attachments ----------
    def _owner_or_raise(self, namespace: str, name: str, agent: str | None,
                        _trusted: bool = False) -> dict:
        """The record an attachment hangs off, or the same 'does not exist' error the
        rest of the store gives. Attachments inherit the record's visibility — there is
        no separate ACL, because a file that outlived its record's restriction would be
        a hole in the per-record permissions."""
        p = self._visible(namespace, name, None if _trusted else agent)
        if p is None:
            raise FileNotFoundError(f"memory does not exist: {namespace}/{name}")
        return p

    def attach(self, namespace: str, name: str, *, data: bytes, filename: str,
               agent: str, mime: str = "application/octet-stream",
               description: str = "", _trusted: bool = False) -> dict:
        """Attach a file to a record. Returns its metadata (never the bytes)."""
        import hashlib
        import secrets as _secrets
        filename = clean_filename(filename)
        with self._lock:
            self._owner_or_raise(namespace, name, agent, _trusted)
            meta = {"id": _secrets.token_hex(8), "filename": filename, "mime": mime,
                    "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                    "description": description, "author": agent, "created": _now()}
            mn, mc = self.cipher.encrypt(meta)
            dn, dc = self.cipher.encrypt_bytes(data)
            self.db.execute(
                "INSERT INTO attachments (id, namespace, name_idx, meta_nonce, meta_ct,"
                " data_nonce, data_ct) VALUES (?,?,?,?,?,?,?)",
                (meta["id"], _safe(namespace), self._idx(namespace, name), mn, mc, dn, dc))
            # logged without the bytes: history is for "who changed what", and copying
            # every version of a 5 MB photo into it would bloat the store for nothing
            self._log("attach", agent, namespace, name,
                      {"name": _safe(name), "attachment": meta})
            self.db.commit()
            return meta

    def attachments(self, namespace: str, name: str, *,
                    agent: str | None = None) -> list[dict]:
        """Metadata of everything attached to a record, newest last. No bytes."""
        with self._lock:
            self._owner_or_raise(namespace, name, agent)
            rows = self.db.execute(
                "SELECT meta_nonce, meta_ct FROM attachments"
                " WHERE namespace=? AND name_idx=?",
                (_safe(namespace), self._idx(namespace, name))).fetchall()
        metas = [self.cipher.decrypt(n, c) for n, c in rows]
        return sorted(metas, key=lambda m: m.get("created", ""))

    def attachment(self, namespace: str, name: str, att_id: str, *,
                   agent: str | None = None) -> tuple[dict, bytes]:
        """One attachment's metadata and its bytes."""
        with self._lock:
            self._owner_or_raise(namespace, name, agent)
            row = self.db.execute(
                "SELECT meta_nonce, meta_ct, data_nonce, data_ct FROM attachments"
                " WHERE id=? AND namespace=? AND name_idx=?",
                (att_id, _safe(namespace), self._idx(namespace, name))).fetchone()
        if not row:
            raise FileNotFoundError(f"no attachment {att_id} on {namespace}/{name}")
        return self.cipher.decrypt(row[0], row[1]), self.cipher.decrypt_bytes(row[2], row[3])

    def detach(self, namespace: str, name: str, att_id: str, *, agent: str,
               _trusted: bool = False) -> dict:
        with self._lock:
            self._owner_or_raise(namespace, name, agent, _trusted)
            row = self.db.execute(
                "SELECT meta_nonce, meta_ct FROM attachments"
                " WHERE id=? AND namespace=? AND name_idx=?",
                (att_id, _safe(namespace), self._idx(namespace, name))).fetchone()
            if not row:
                raise FileNotFoundError(f"no attachment {att_id} on {namespace}/{name}")
            meta = self.cipher.decrypt(row[0], row[1])
            self.db.execute("DELETE FROM attachments WHERE id=?", (att_id,))
            self._log("detach", agent, namespace, name,
                      {"name": _safe(name), "attachment": meta})
            self.db.commit()
            return meta

    def move_attachments(self, namespace: str, name: str,
                         to_namespace: str, to_name: str) -> int:
        """Re-point a record's attachments at its new location.

        Called by a move BEFORE the source record is deleted, because deleting a record
        drops its attachments. Without this, promoting a record to `shared` would throw
        its files away silently — the record would arrive intact and the diagram that
        explained it would not.
        """
        with self._lock:
            cur = self.db.execute(
                "UPDATE attachments SET namespace=?, name_idx=?"
                " WHERE namespace=? AND name_idx=?",
                (_safe(to_namespace), self._idx(to_namespace, to_name),
                 _safe(namespace), self._idx(namespace, name)))
            self.db.commit()
            return cur.rowcount

    def attachment_totals(self) -> dict:
        """How much space attachments take. The store is copied whole by every backup,
        so this is the number that decides whether that is still cheap."""
        row = self.db.execute(
            "SELECT count(*), coalesce(sum(length(data_ct)), 0) FROM attachments").fetchone()
        return {"count": row[0], "bytes": row[1]}

    def read_stats(self) -> dict[tuple[str, str], dict]:
        """Read counters keyed by (namespace, name_idx) — join on the blind index."""
        rows = self.db.execute(
            "SELECT namespace, name_idx, n, last_ts, last_agent FROM reads").fetchall()
        return {(r[0], r[1]): {"reads": r[2], "last_read": r[3], "last_read_by": r[4]}
                for r in rows}

    def reads_since(self) -> str:
        """When read counting started. Anything before this has no history, not zero use."""
        v = self._meta("reads_since")
        return bytes(v).decode() if v else ""

    def delete(self, namespace: str, name: str, *, agent: str,
               _trusted: bool = False, _moved: bool = False) -> dict:
        with self._lock:
            try:
                p = self._get_payload(namespace, name)
            except DamagedRecord as e:  # can go like any other; its history stays
                p = e.gov
            if p is not None and not self.can_record(None if _trusted else agent, p):
                raise FileNotFoundError(f"memory does not exist: {namespace}/{name}")
            idx = self._idx(namespace, name)
            cur = self.db.execute("DELETE FROM memories WHERE namespace=? AND name_idx=?",
                                  (_safe(namespace), idx))
            if cur.rowcount == 0:
                raise FileNotFoundError(f"memory does not exist: {namespace}/{name}")
            # inline rather than via drop_vector(): we already hold the lock, and it is
            # not reentrant. An orphan vector would keep describing a deleted record.
            self.db.execute("DELETE FROM vectors WHERE namespace=? AND name_idx=?",
                            (_safe(namespace), idx))
            # same reasoning for attachments: a file whose record is gone can never be
            # reached again (they are addressed through the record), so leaving it would
            # be dead weight nobody can see — and it would still be in every backup.
            # A MOVE must therefore call move_attachments() BEFORE deleting the source.
            self.db.execute("DELETE FROM attachments WHERE namespace=? AND name_idx=?",
                            (_safe(namespace), idx))
            self._log("delete", agent, namespace, name, None,
                      **({"moved": True} if _moved else {}))
            self.db.commit()
            return {"deleted": f"{_safe(namespace)}/{_safe(name)}"}

    def list(self, namespace: str | None = None, *, type: str | None = None,
             tags: list[str] | None = None, agent: str | None = None) -> list[dict]:
        """Record summaries. `tags` = must contain ALL of the given tags (AND)."""
        with self._lock:
            if namespace:
                rows = self.db.execute("SELECT namespace, name_idx, nonce, ct FROM memories"
                                       " WHERE namespace=?", (_safe(namespace),)).fetchall()
            else:
                rows = self.db.execute(
                    "SELECT namespace, name_idx, nonce, ct FROM memories").fetchall()
            payloads = [(r[0], self._live_payload(*r)) for r in rows]
            out = [self._summary(ns, p) for ns, p in payloads
                   if p is not None and self.can_record(agent, p)]
        if type:
            out = [m for m in out if m["type"] == type]
        if tags:
            want = set(tags)
            out = [m for m in out if want <= set(m.get("tags") or [])]
        out.sort(key=lambda m: m["updated"], reverse=True)
        return out

    def sizes(self) -> dict[tuple[str, str], int]:
        """Content length in characters for every record, keyed by (namespace, name).

        Kept out of the summary on purpose: list() feeds memory_list, and every agent
        would pay for a number only the admin table uses."""
        with self._lock:
            rows = self.db.execute("SELECT namespace, name_idx, nonce, ct FROM memories").fetchall()
            out = {}
            for row in rows:
                p = self._live_payload(*row)
                if p is not None:
                    out[(row[0], p["name"])] = len(p.get("content", ""))
        return out

    # ---------- vectors ----------
    def set_vector(self, namespace: str, name: str, vector, fingerprint: str,
                   model: str | None = None, parts: dict | None = None) -> None:
        """Store one record's embedding, encrypted.

        `fingerprint` is a hash of the exact text that was embedded, and it is what
        marks a vector stale later. It replaced the record's `updated` timestamp, which
        looked equivalent and was not: timestamps here have SECOND resolution, so an
        edit landing in the same second as the indexing pass left the vector looking
        current while describing text that no longer existed. A hash has no such blind
        spot, and it also avoids re-embedding a record whose edit did not touch the
        embedded text.

        NOTE: this takes the lock, so it must NOT be called from inside another method
        that already holds it (`self._lock` is a plain Lock, not reentrant). Indexing
        is therefore a separate pass over the store, not a side effect of write().
        """
        # `model` is stored alongside so a search can REFUSE vectors from a different
        # model rather than ranking them. Two models produce 384 numbers each and no
        # shared meaning between them; comparing across would return confident nonsense,
        # which is worse than returning nothing. A vector written before 1.1.0 has no
        # model recorded and is treated as foreign, so it is re-indexed rather than used.
        # `parts` are the vectors of the pieces of the text (features/semantic.py). They
        # sit in the same row, so a rename, a move or a delete takes them along, and an
        # older version that reads this file still finds the vector it knows.
        payload = {"v": [float(x) for x in vector], "fp": fingerprint, "m": model}
        if parts is not None:
            payload["parts"] = parts
        nonce, ct = self.cipher.encrypt(payload)
        with self._lock:
            # computing a vector takes a while; the record may be gone by now
            if not self.db.execute("SELECT 1 FROM memories WHERE namespace=? AND name_idx=?",
                                   (_safe(namespace), self._idx(namespace, name))).fetchone():
                return
            self.db.execute(
                "INSERT INTO vectors (namespace, name_idx, nonce, ct) VALUES (?,?,?,?)"
                " ON CONFLICT(namespace, name_idx) DO UPDATE SET"
                " nonce=excluded.nonce, ct=excluded.ct",
                (_safe(namespace), self._idx(namespace, name), nonce, ct))
            self.db.commit()

    def drop_vector(self, namespace: str, name: str) -> None:
        with self._lock:
            self.db.execute("DELETE FROM vectors WHERE namespace=? AND name_idx=?",
                            (_safe(namespace), self._idx(namespace, name)))
            self.db.commit()

    def vectors(self, *, agent: str | None = None) -> dict[tuple[str, str], dict]:
        """Every stored vector the agent may see, keyed by (namespace, name).

        Vectors are matched back to records through the blind index, so a vector whose
        record is gone — or is hidden from this agent by `share` — is skipped rather
        than returned. That matters: a vector on its own still leaks roughly what its
        record was about, so per-record permissions have to reach here too.

        Each value is {"v": [...], "fp": ..., "m": ..., "parts": ...}, kept in RAM and shared
        between calls: do not change it. Comparing `fp` against the
        current text is how the caller decides whether a vector is stale, and `m` names
        the model that produced it so vectors from different models are never compared
        (see semantic.py — this layer deliberately knows nothing about either).
        """
        with self._lock:
            self._sync_words()  # names and `share`, without decrypting every record
            rows = self.db.execute("SELECT namespace, name_idx, nonce, ct FROM vectors").fetchall()
            out, held = {}, {}
            for ns, idx, nonce, ct in rows:
                doc = self._words.docs.get((ns, idx))
                if doc is None:
                    continue
                old = self._vectors.get((ns, idx))
                if old is None or old[0] != nonce:
                    p = self.cipher.decrypt(nonce, ct)
                    old = (nonce, {"v": p["v"], "fp": p.get("fp", ""), "m": p.get("m"),
                                   "parts": p.get("parts")})
                held[(ns, idx)] = old
                if self.can_record(agent, doc["meta"]):
                    out[(ns, doc["meta"]["name"])] = old[1]
            self._vectors = held
        return out

    def vector(self, namespace: str, name: str) -> dict | None:
        """The stored vector of one record, or None."""
        with self._lock:
            row = self.db.execute("SELECT nonce, ct FROM vectors WHERE namespace=? AND name_idx=?",
                                  (_safe(namespace), self._idx(namespace, name))).fetchone()
            return self.cipher.decrypt(*row) if row else None

    def vector_coverage(self) -> tuple[int, int]:
        """(records with a vector, records total) — how much of the store is indexed."""
        with self._lock:
            n_vec = self.db.execute("SELECT COUNT(*) FROM vectors").fetchone()[0]
            n_mem = self.db.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        return n_vec, n_mem

    def dump(self, *, agent: str | None = None) -> list[dict]:
        """Every readable record WITH its content. `list()` deliberately omits content
        to keep listings cheap; the hygiene checks need the body to find links and
        markers, so this is the one place that pays for decrypting everything."""
        with self._lock:
            rows = self.db.execute("SELECT namespace, name_idx, nonce, ct FROM memories").fetchall()
            payloads = [(row[0], self._live_payload(*row)) for row in rows]
            stats = self.read_stats()
        return [{**self._summary(ns, p), "created": p.get("created", ""),
                 "content": p.get("content", ""),
                 **stats.get((ns, self._idx(ns, p["name"])),
                             {"reads": 0, "last_read": None, "last_read_by": None})}
                for ns, p in payloads if p is not None and self.can_record(agent, p)]

    def search(self, query: str, *, namespaces: list[str] | None = None,
               limit: int | None = 10, type: str | None = None,
               tags: list[str] | None = None, agent: str | None = None,
               excerpt: int = 0, readable=None) -> list[dict]:
        """Ranked word search (features/words.py). `excerpt` adds, to each hit found in the
        text, `match`: the section and about that many characters around the place.
        `readable(namespace)` is the caller's ACL, applied before the ranking."""
        allowed = self._matching(namespaces, type, tags, agent, readable)
        with self._lock:
            # a record can be gone since; what may be seen was settled above
            hits = self._words.search(query, allowed & self._words.docs.keys())[:limit]
            out = [{**self._summary(key[0], self._words.docs[key]["meta"]), "score": score}
                   for key, score in hits]
        if excerpt:
            for r in out:
                m = self.excerpt(r["namespace"], r["name"], query, excerpt)
                if m:
                    r["match"] = m
        return out

    def known_words(self, query: str, namespaces: list[str] | None = None, *,
                    type: str | None = None, tags: list[str] | None = None,
                    agent: str | None = None, readable=None) -> tuple[float, float, set]:
        """What part of the query stands in the records that fit (words.Index.known), how
        rare its rarest word is and which records hold that (words.Index.rare)."""
        allowed = self._matching(namespaces, type, tags, agent, readable)
        with self._lock:
            allowed &= self._words.docs.keys()
            worth, held = self._words.rare(query, allowed)
            return (self._words.known(query, allowed), worth,
                    {(k[0], self._words.docs[k]["meta"]["name"]) for k in held})

    def excerpt(self, namespace: str, name: str, query: str, chars: int) -> dict | None:
        """Where a record's text has the words of the query (words.excerpt)."""
        try:
            rec = self.text(namespace, name)
        except DamagedRecord:  # since it was indexed
            return None
        return words.excerpt(rec["content"], query, chars) if rec else None

    def matching(self, namespaces: list[str] | None = None, *, type: str | None = None,
                 tags: list[str] | None = None, agent: str | None = None,
                 readable=None) -> dict[tuple[str, str], dict]:
        """Summaries of the records that fit, keyed by (namespace, name)."""
        allowed = self._matching(namespaces, type, tags, agent, readable)
        with self._lock:
            metas = [(k[0], self._words.docs[k]["meta"]) for k in allowed
                     if k in self._words.docs]
            return {(ns, m["name"]): self._summary(ns, m) for ns, m in metas}

    def _matching(self, namespaces, type, tags, agent, readable) -> set:
        want_tags = set(tags or [])
        with self._lock:
            may = {r[0] for r in self.db.execute("SELECT DISTINCT namespace FROM memories")}
        if namespaces:
            may &= {_safe(n) for n in namespaces}
        if readable is not None:  # not under the lock: can() takes it too
            may = {ns for ns in may if readable(ns)}
        with self._lock:
            self._sync_words()
            return {key for key, doc in self._words.docs.items()
                    if key[0] in may and self.can_record(agent, doc["meta"])
                    and (not type or doc["meta"].get("type", "note") == type)
                    and (not want_tags or want_tags <= set(doc["meta"].get("tags") or []))}

    def _sync_words(self) -> None:
        """Bring the RAM index up to date. The caller holds the lock."""
        def load(key):
            row = self.db.execute("SELECT nonce, ct FROM memories WHERE namespace=?"
                                  " AND name_idx=?", key).fetchone()
            return self._live_payload(*key, *row)
        self._words.sync([((ns, idx), bytes(nonce)) for ns, idx, nonce in self.db.execute(
            "SELECT namespace, name_idx, nonce FROM memories").fetchall()], load)

    def warm_up(self) -> None:
        """Build the word index before the first question needs it."""
        with self._lock:
            self._sync_words()

    # ---------- history ----------
    def history(self, namespace: str, name: str, *, agent: str | None = None) -> list[dict]:
        with self._lock:
            # an agent that may not see the record now must not reach its past versions
            # either, and deleting a restricted record must not be what opens it
            seen = self._visible_lives(namespace, self._idx(namespace, name), agent)
        if not seen:  # the same answer for a hidden name and one never used
            raise FileNotFoundError(f"memory does not exist: {namespace}/{name}")
        out = []
        for _, ts, action, by, p in (row for life in seen for row in life["rows"]):
            out.append({"ts": ts, "action": action, "agent": by,
                        "description": p.get("description", ""), "type": p.get("type", "note"),
                        "tags": p.get("tags", []), "content": p.get("content"),
                        **({"note": p["note"]} if p.get("note") else {}),
                        **({"reminder": p["reminder"]} if p.get("reminder") else {})})
        return out

    def audit(self, *, limit: int = 50, since: str | None = None,
              agent: str | None = None, namespace: str | None = None,
              viewer: str | None = None, detail: bool = False,
              namespaces: list[str] | None = None) -> list[dict]:
        """Across all records: who did what, when and where. Newest first.

        `history()` only covers one specific record — this is a view over the whole
        store (because of the blind index the name is taken from the decrypted
        payload). `since` is an ISO date/time compared as a string (ISO sorts
        lexicographically). Content is not returned; use history()/read() for that.

        `agent` FILTERS by who acted; `viewer` is who is asking, and hides rows for
        records that viewer may not see (otherwise the audit would leak the names and
        descriptions of restricted records).

        `detail` adds, under `_cur` and `_prev`, this version's payload and the one it
        replaced, so features/timeline.py can say WHAT changed. They hold content and
        must never be returned to a client as they are.
        """
        sql = ("SELECT ts, namespace, action, agent, nonce, ct, id, name_idx"
               " FROM history WHERE 1=1")
        params: list = []
        if since:
            sql += " AND ts >= ?"; params.append(since)
        if agent:
            sql += " AND agent = ?"; params.append(agent)
        if namespace:
            sql += " AND namespace = ?"; params.append(_safe(namespace))
        if namespaces is not None:
            # the caller's readable namespaces, applied BEFORE the limit: filtering
            # afterwards let a busy namespace the caller cannot read use up the whole
            # limit and return nothing, although readable rows existed further back
            if not namespaces:
                return []
            sql += f" AND namespace IN ({','.join('?' * len(namespaces))})"
            params.extend(namespaces)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(limit, 500)))
        with self._lock:
            rows = self.db.execute(sql, params).fetchall()
            allowed = None
            if viewer is not None:
                # a restricted record must not show up here, whether it still exists or
                # was deleted: rows without content (a delete, an attachment) name it too
                allowed = {row[0] for ns_, idx_ in {(x[1], x[7]) for x in rows}
                           for life in self._visible_lives(ns_, idx_, viewer)
                           for row in life["rows"]}
        out = []
        for ts, ns, action, ag, nonce, ct, hid, idx in rows:
            try:
                p = self.cipher.decrypt(nonce, ct)
            except Exception:
                continue
            if allowed is not None and hid not in allowed:
                continue
            row = {"ts": ts, "action": action, "agent": ag, "namespace": ns,
                   "name": p.get("name", "?"), "description": p.get("description", "")}
            if p.get("note"):
                row["note"] = p["note"]
            if detail:
                row["_cur"] = p
                row["_prev"] = self._previous_version(ns, idx, hid)
            out.append(row)
        return out

    def _previous_version(self, ns: str, idx: str, before_id: int) -> dict | None:
        """The version of a record that history row `before_id` replaced, or None when
        that row started a new life: nothing before it, or the record had been deleted
        (a name used again is a new record, not an edit of the old one)."""
        with self._lock:
            rows = self.db.execute(
                "SELECT action, nonce, ct FROM history WHERE namespace=? AND name_idx=?"
                " AND id<? AND action IN ('write','update','revert','delete','purge')"
                " ORDER BY id DESC LIMIT 1",
                (ns, idx, before_id)).fetchall()
        for action, nonce, ct in rows:
            if action in ("delete", "purge"):
                return None
            try:
                return self.cipher.decrypt(nonce, ct)
            except Exception:
                return None
        return None

    def history_namespaces(self) -> list[str]:
        """Every namespace that has history (the column is plaintext)."""
        with self._lock:
            return [r[0] for r in self.db.execute(
                "SELECT DISTINCT namespace FROM history").fetchall()]

    # ---------- whole namespaces (user authority, admin web only) ----------
    def namespaces(self) -> dict[str, dict]:
        """Every namespace this store knows, with what it holds.

        A namespace is not an object, only a word on each record, so it is collected
        from everything that mentions one: records, history (what was deleted can be
        brought back), agents' own names and permissions set by hand."""
        with self._lock:
            return self._namespaces()

    def _namespaces(self) -> dict[str, dict]:  # caller holds the lock
        out: dict[str, dict] = {}

        def entry(ns):
            return out.setdefault(ns, {"records": 0, "history": 0, "own": [], "set": []})

        for ns, n in self.db.execute(
                "SELECT namespace, count(*) FROM memories GROUP BY namespace"):
            entry(ns)["records"] = n
        for ns, n in self.db.execute(
                "SELECT namespace, count(DISTINCT name_idx) FROM history GROUP BY namespace"):
            entry(ns)["history"] = n
        entry("shared")
        for name, nonce, ct in self.db.execute("SELECT name, nonce, ct FROM agents"):
            entry(slugify(name))["own"].append(name)
            for ns in normalize_permissions(self.cipher.decrypt(nonce, ct).get("permissions")):
                if ns != "*":
                    entry(ns)["set"].append(name)
        return dict(sorted(out.items()))

    def _save_permissions(self, agent: str, rec: dict, perms: dict) -> None:
        nonce, ct = self.cipher.encrypt({**rec, "permissions": perms})
        self.db.execute("UPDATE agents SET nonce=?, ct=? WHERE name=?", (nonce, ct, agent))

    def rename_namespace(self, old: str, new: str, *, agent: str = "user") -> dict:
        """Move a whole namespace to a new name, in one transaction.

        Not a plain UPDATE of the column: a record is found through a blind index over
        "namespace/name", so every row of every table needs a new index, and for that
        its name has to be read out of the encrypted payload first. A row that cannot be
        read stops the whole operation; a half-renamed namespace would be lost data.

        Everything moves: records, history (deleted records too), attachments, vectors,
        read counters, and who may do what. Records that point here by full name
        (`[[old/name]]`, a reminder's `about`) are corrected, wherever they are.
        """
        old, asked = _safe(old), "-".join(new.lower().split())
        new = _safe(new)
        if asked != new:  # "Büro" would become "b-ro", "???" the namespace "memory"
            raise ValueError("a namespace name can only have the letters a to z, digits "
                             "and single hyphens")
        if old == new:
            raise ValueError("the new name is the same as the old one")
        if "shared" in (old, new):
            raise ValueError("'shared' is built in: it cannot be renamed or replaced")
        link = re.compile(r"\[\[\s*" + re.escape(old) + "/")
        note = f"namespace {old} renamed to {new}"
        with self._lock:
            try:
                known = self._namespaces()
                if not known.get(old, {}).get("records") and not known.get(old, {}).get("history"):
                    raise FileNotFoundError(f"namespace does not exist: {old}")
                target = known.get(new, {})
                if target.get("records") or target.get("history"):
                    raise ValueError(f"'{new}' already exists (or its deleted records can still be "
                                     "restored); renaming never merges two namespaces")
                if target.get("own"):
                    raise ValueError(f"'{new}' is the own namespace of the agent "
                                     f"'{target['own'][0]}'")
                names: dict[str, str] = {}
                for table in ("history", "memories"):
                    for idx, nonce, ct in self.db.execute(
                            f"SELECT name_idx, nonce, ct FROM {table} WHERE namespace=?",
                            (old,)).fetchall():
                        if idx not in names or table == "memories":
                            names[idx] = self._whole(nonce, ct)["name"]
                for (idx,) in self.db.execute(
                        "SELECT DISTINCT name_idx FROM attachments WHERE namespace=?", (old,)):
                    if idx not in names:
                        raise ValueError("an attachment belongs to no known record; "
                                         "nothing was changed")
                for idx, name in names.items():
                    new_idx = self._idx(new, name)
                    for table in ("memories", "history", "vectors", "attachments", "reads"):
                        self.db.execute(
                            f"UPDATE {table} SET namespace=?, name_idx=?"
                            " WHERE namespace=? AND name_idx=?",
                            (new, new_idx, old, idx))
                for table in ("vectors", "reads"):  # derived data of nothing
                    self.db.execute(f"DELETE FROM {table} WHERE namespace=?", (old,))

                moved = fixed = 0
                for ns, idx, nonce, ct in self.db.execute(
                        "SELECT namespace, name_idx, nonce, ct FROM memories").fetchall():
                    p = self._whole(nonce, ct)
                    text = p.get("content") or ""
                    about = (p.get("reminder") or {}).get("about") or []
                    abouts = [f"{new}/{x.split('/', 1)[1]}" if x.startswith(old + "/") else x
                              for x in about]
                    if link.search(text) or abouts != about:
                        p["content"] = link.sub(f"[[{new}/", text)
                        if about:
                            p["reminder"] = {**p["reminder"], "about": abouts}
                        # `updated` and `verified` stay: what the record says did not change
                        nonce, ct = self.cipher.encrypt(p)
                        self.db.execute("UPDATE memories SET nonce=?, ct=?"
                                        " WHERE namespace=? AND name_idx=?", (nonce, ct, ns, idx))
                        self._log("update", agent, ns, p["name"], p, note)
                        fixed += 1
                    if ns == new:
                        # without `content`: it is an event, not a version to return to
                        self._log("rename", agent, new, p["name"],
                                  {"name": p["name"], "description": p.get("description", "")},
                                  note)
                        moved += 1

                for name, nonce, ct in self.db.execute(
                        "SELECT name, nonce, ct FROM agents").fetchall():
                    rec = self.cipher.decrypt(nonce, ct)
                    perms = normalize_permissions(rec.get("permissions"))
                    perms.pop(new, None)
                    if old in perms:
                        perms[new] = perms[old]
                        # The old name keeps a permission stricter than the default. An
                        # agent that still uses the name creates the namespace again, and
                        # that one must not be more open than this one was.
                        default = perms.get("*", "none")
                        if (slugify(name) != old
                                and PERMS.index(perms[old]) >= PERMS.index(default)):
                            del perms[old]
                    self._save_permissions(name, rec, perms)
                self.db.commit()
            except BaseException:
                self.db.rollback()
                raise
        return {"from": old, "to": new, "records": moved, "references": fixed}

    def delete_namespace(self, namespace: str, *, agent: str = "user") -> dict:
        """Delete every record of a namespace, in one transaction.

        The same as deleting them one by one: the history stays, so each can be brought
        back; attachments do not. Permissions stay as well, because they still guard
        that history. A namespace with nothing left in it at all (no records, no
        history) is only a leftover permission, and that is what is removed then."""
        ns = _safe(namespace)
        if ns == "shared":
            raise ValueError("'shared' is built in: it cannot be deleted")
        with self._lock:
            try:
                known = self._namespaces().get(ns)
                if known is None:
                    raise FileNotFoundError(f"namespace does not exist: {ns}")
                rows = self.db.execute("SELECT nonce, ct FROM memories WHERE namespace=?",
                                       (ns,)).fetchall()
                names = [self._whole(*row)["name"] for row in rows]
                files = self.db.execute("SELECT count(*) FROM attachments WHERE namespace=?",
                                        (ns,)).fetchone()[0]
                for table in ("memories", "vectors", "attachments"):
                    self.db.execute(f"DELETE FROM {table} WHERE namespace=?", (ns,))
                for name in names:
                    self._log("delete", agent, ns, name, None)
                if not known["records"] and not known["history"]:
                    for name in known["set"]:
                        rec = self._agent_rec(name)
                        perms = normalize_permissions(rec.get("permissions"))
                        if slugify(name) != ns:
                            perms.pop(ns, None)
                        self._save_permissions(name, rec, perms)
                self.db.commit()
            except BaseException:
                self.db.rollback()
                raise
        return {"namespace": ns, "records": len(names), "attachments": files}

    def purge(self, namespace: str, name: str, *, agent: str = "system",
              only_type: str | None = None, check=None) -> dict:
        """Remove a record AND its versions from history.

        delete() keeps the history on purpose, so a deleted record can be restored.
        This is for the one case where keeping it is the problem: a retention period
        (done reminders, features/reminders.py). One `purge` row with the name alone is
        left behind, so the timeline shows that something was here and when it went.

        It is the only operation in the store that destroys history, so it is fenced:

        * `only_type`: the record must be of this type NOW, checked under the lock, and
          only the versions of its current life as that type are removed. A name is
          sometimes reused: the history of an earlier record that was deleted under
          this name, or of what the record was before it became this type, stays,
          as delete() promised it would.
        * `check(payload)`: a last look at the record under the same lock (for the
          retention pass: still done, still past its date). False = nothing happens.
        """
        with self._lock:
            idx = self._idx(namespace, name)
            ns = _safe(namespace)
            p = self._get_payload(namespace, name)
            if only_type is not None and (p is None or p.get("type") != only_type):
                return {"purged": None, "reason": f"not a {only_type}"}
            if check is not None and (p is None or not check(p)):
                return {"purged": None, "reason": "no longer eligible"}
            floor = 0  # history rows with a higher id belong to the life being removed
            if only_type is not None:
                rows = self.db.execute(
                    "SELECT id, action, nonce, ct FROM history"
                    " WHERE namespace=? AND name_idx=? ORDER BY id DESC",
                    (ns, idx)).fetchall()
                for hid, action, nonce, ct in rows:
                    if action in ("delete", "purge"):
                        floor = hid
                        break
                    if action in ("write", "update", "revert"):
                        try:
                            was = self.cipher.decrypt(nonce, ct).get("type", "note")
                        except Exception:
                            was = None
                        if was != only_type:
                            floor = hid
                            break
            cur = self.db.execute("DELETE FROM memories WHERE namespace=? AND name_idx=?",
                                  (ns, idx))
            for table in ("vectors", "attachments", "reads"):
                self.db.execute(f"DELETE FROM {table} WHERE namespace=? AND name_idx=?",
                                (ns, idx))
            self.db.execute("DELETE FROM history WHERE namespace=? AND name_idx=? AND id>?",
                            (ns, idx, floor))
            share = (p or {}).get("share")  # the row still names the record
            self._log("purge", agent, namespace, name, None,
                      **({"share": share} if share is not None else {}))
            self.db.commit()
            return {"purged": f"{ns}/{_safe(name)}", "existed": cur.rowcount > 0}

    def deleted(self, namespace: str | None = None) -> list[dict]:
        """Deleted records that can be brought back, the latest deletion first.

        For the user in the admin web: nothing is hidden here by `share`. A name deleted
        twice was two records and is listed twice; `id` tells them apart. A record that
        was moved is not deleted, it lives elsewhere."""
        out = []
        with self._lock:
            # Before 1.10.0 a move left an ordinary delete behind. It shows as the same
            # record written elsewhere just before.
            written: dict[tuple, list] = {}
            for ns, idx, ts, nonce, ct in self.db.execute(
                    "SELECT namespace, name_idx, ts, nonce, ct FROM history"
                    " WHERE action='write'"):
                p = self._decrypt(nonce, ct)
                if p is None:
                    continue
                written.setdefault((p.get("created"), p.get("author"), p.get("content")),
                                   []).append((ns, idx, datetime.fromisoformat(ts)))
            for ns, idx in self.db.execute(
                    "SELECT namespace, name_idx FROM history"
                    " EXCEPT SELECT namespace, name_idx FROM memories").fetchall():
                if namespace is not None and ns != namespace:
                    continue
                for life in self._lives(ns, idx):
                    p = life["gov"]
                    if p is None or p.get("content") is None:
                        continue
                    hid, ts, _, by, last = life["rows"][-1]
                    gone = datetime.fromisoformat(ts)
                    if last.get("moved") or any(
                            (n, i) != (ns, idx) and 0 <= (gone - at).total_seconds() <= 10
                            for n, i, at in written.get(
                                (p.get("created"), p.get("author"), p["content"]), ())):
                        continue
                    out.append({"id": hid, "namespace": ns, "name": p["name"], "deleted": ts,
                                "by": by, "description": p.get("description", ""),
                                "type": p.get("type", "note"), "tags": p.get("tags") or [],
                                "share": p.get("share"), "content": p["content"]})
        out.sort(key=lambda m: m["id"], reverse=True)
        return out

    def restore_deleted(self, deleted_id: int) -> dict:
        """Bring a deleted record back as it last was (the user, admin web). `deleted_id`
        is the `id` from deleted(). A record using the name now is never replaced."""
        with self._lock:
            row = self.db.execute("SELECT namespace, name_idx FROM history WHERE id=?",
                                  (deleted_id,)).fetchone()
            p = next((life["gov"] for life in (self._lives(*row) if row else ())
                      if life["rows"] and life["rows"][-1][0] == deleted_id
                      and not life["live"]), None)
        if p is None or p.get("content") is None:
            raise FileNotFoundError("there is no such deleted record")
        return self.write(content=p["content"], description=p.get("description", ""),
                          agent="user", namespace=row[0], name=p["name"],
                          type=p.get("type", "note"), tags=p.get("tags"), _action="revert",
                          _author=p.get("author"), _created=p.get("created"),
                          _share=p.get("share"), reminder=p.get("reminder"),
                          _trusted=True, _only_new=True)

    def revert(self, namespace: str, name: str, version: int, *, agent: str,
               _trusted: bool = False, _viewer: str | None = None) -> dict:
        rec_viewer = None if _trusted else agent
        with self._lock:
            lives = self._lives(namespace, self._idx(namespace, name))
            versions = [(life, p) for life in lives
                        if life["gov"] is None or self.can_record(rec_viewer, life["gov"])
                        for _, _, _, _, p in life["rows"] if p.get("content") is not None]
        if not versions:
            raise FileNotFoundError(f"memory does not exist: {namespace}/{name}")
        try:
            life, t = versions[version]
        except IndexError:
            raise IndexError(f"version {version} does not exist (there are {len(versions)})")
        # Bringing a record back must not lift the restriction the user put on it, and
        # write() keeps the restriction of whatever lives under the name now.
        share = (life["gov"] or {}).get("share")
        if lives[-1]["live"] and life is not lives[-1] and share is not None:
            raise ValueError("this version belongs to an earlier, restricted record of the "
                             "same name; move or delete the present one first")
        return self.write(content=t["content"], description=t.get("description", ""),
                          agent=agent, namespace=namespace, name=name,
                          type=t.get("type", "note"), tags=t.get("tags"), _action="revert",
                          # approved when they were first used; the last record with a
                          # tag may be the very one that was deleted
                          new_tags=t.get("tags"),
                          _author=t.get("author"), _created=t.get("created"),
                          _share=share, reminder=t.get("reminder"),
                          _trusted=_trusted, _viewer=_viewer, _repair=True)

    # ---------- auth (agents / keys / permissions) ----------
    def _agent_rec(self, name: str):
        row = self.db.execute("SELECT nonce, ct FROM agents WHERE name=?", (name,)).fetchone()
        return self.cipher.decrypt(row[0], row[1]) if row else None

    def change_token(self) -> str:
        """A cheap fingerprint of "has anything been written since last time".

        Not a checksum of the data -- just enough to tell one state from another, so the
        scheduled export can back up BECAUSE something changed instead of on a clock
        alone. The history table gets a row for every write, update, delete, attach and
        detach, so its highest id moves whenever content does; the record count catches
        the one case it would not, a delete that history has since been trimmed around.

        Deliberately NOT including `verified` stamps or vectors: re-confirming a record
        or re-embedding it changes no claim, and a backup per embedding run would be
        noise that pushes real versions out of the retention window.
        """
        row = self.db.execute(
            "SELECT (SELECT coalesce(max(id), 0) FROM history),"
            "       (SELECT count(*) FROM memories)").fetchone()
        return f"h{row[0]}:m{row[1]}"

    def get_settings(self, key: str, default: dict | None = None) -> dict:
        with self._lock:
            row = self.db.execute("SELECT nonce, ct FROM settings WHERE k=?",
                                  (key,)).fetchone()
        if row is None:
            return dict(default or {})
        return self.cipher.decrypt(row[0], row[1])

    def set_settings(self, key: str, value: dict) -> None:
        nonce, ct = self.cipher.encrypt(value)
        with self._lock:
            self.db.execute(
                "INSERT INTO settings (k, nonce, ct) VALUES (?,?,?)"
                " ON CONFLICT(k) DO UPDATE SET nonce=excluded.nonce, ct=excluded.ct",
                (key, nonce, ct))
            self.db.commit()

    def add_agent(self, name: str, permissions: dict | None = None) -> str:
        import secrets
        with self._lock:
            if self.db.execute("SELECT 1 FROM agents WHERE name=?", (name,)).fetchone():
                raise ValueError(f"agent '{name}' already exists")
            key = KEY_PREFIX + secrets.token_hex(24)
            perms = normalize_permissions(permissions
                                          or {name: "rw", "shared": "rw", "*": "r"})
            nonce, ct = self.cipher.encrypt({"permissions": perms, "created": _now()})
            self.db.execute("INSERT INTO agents (name, key_idx, nonce, ct) VALUES (?,?,?,?)",
                            (name, self.cipher.blind_index("key:" + key), nonce, ct))
            self.db.commit()
            return key

    def rotate_key(self, name: str) -> str:
        import secrets
        with self._lock:
            if not self.db.execute("SELECT 1 FROM agents WHERE name=?", (name,)).fetchone():
                raise KeyError(name)
            key = KEY_PREFIX + secrets.token_hex(24)
            self.db.execute("UPDATE agents SET key_idx=? WHERE name=?",
                            (self.cipher.blind_index("key:" + key), name))
            self.db.commit()
            return key

    def remove_agent(self, name: str) -> None:
        with self._lock:
            self.db.execute("DELETE FROM agents WHERE name=?", (name,))
            self.db.commit()

    def verify_key(self, key: str) -> str | None:
        if not key:
            return None
        idx = self.cipher.blind_index("key:" + key)
        with self._lock:
            row = self.db.execute("SELECT name FROM agents WHERE key_idx=?", (idx,)).fetchone()
        return row[0] if row else None

    def key_of(self, agent: str) -> str | None:
        """Tells one key of an agent from the next (the blind index, not the key)."""
        with self._lock:
            row = self.db.execute("SELECT key_idx FROM agents WHERE name=?", (agent,)).fetchone()
        return row[0] if row else None

    def list_agents(self) -> list[dict]:
        with self._lock:
            rows = self.db.execute("SELECT name, nonce, ct FROM agents").fetchall()
        out = []
        for name, nonce, ct in rows:
            rec = self.cipher.decrypt(nonce, ct)
            out.append({"name": name,
                        "permissions": normalize_permissions(rec.get("permissions")),
                        "created": rec.get("created", "")})
        return out

    def set_permission(self, name: str, namespace: str, perm: str) -> None:
        if perm not in PERMS:
            raise ValueError(f"perm must be one of {PERMS}")
        with self._lock:
            rec = self._agent_rec(name)
            if rec is None:
                raise KeyError(name)
            perms = normalize_permissions(rec.get("permissions"))
            perms["*" if namespace == "*" else _safe(namespace)] = perm
            rec["permissions"] = perms
            nonce, ct = self.cipher.encrypt(rec)
            self.db.execute("UPDATE agents SET nonce=?, ct=? WHERE name=?", (nonce, ct, name))
            self.db.commit()

    # ---------- wiki links ----------
    def _visible_records_unlocked(self, viewer: str | None) -> list[tuple[str, str, dict]]:
        """All live ``(namespace, name_idx, payload)`` rows visible to ``viewer``."""
        rows = self.db.execute(
            "SELECT namespace, name_idx, nonce, ct FROM memories").fetchall()
        readable = {ns: viewer is None or self._can_unlocked(viewer, ns, "r")
                    for ns in {r[0] for r in rows}}
        out: list[tuple[str, str, dict]] = []
        for ns, idx, nonce, ct in rows:
            if not readable[ns]:
                continue
            p = self._live_payload(ns, idx, nonce, ct)
            if p is not None and self.can_record(viewer, p):
                out.append((ns, idx, p))
        return out

    @staticmethod
    def _edges(records: list[tuple[str, str, dict]]) -> list[tuple[tuple, tuple]]:
        """``(source, target)`` pairs of ``(namespace, name)``, from the record texts.

        Computed on read from records the viewer may see. Nothing is stored, so it
        cannot go stale, and hidden records cannot influence how a link resolves.
        """
        resolver = links.Resolver((ns, p["name"]) for ns, _, p in records)
        out: dict[tuple, None] = {}
        for ns, _, p in records:
            src = (ns, p["name"])
            for target in links.extract_targets(p.get("content") or ""):
                hit = resolver.resolve(target, ns)
                if hit is not None and hit != src:
                    out[(src, hit)] = None
        return list(out)

    def _neighbors(self, namespace: str, name: str, *, outgoing: bool,
                   agent: str | None = None) -> list[dict]:
        me = (_safe(namespace), _safe(name))
        with self._lock:
            records = self._visible_records_unlocked(agent)
        by_pair = {(ns, p["name"]): p for ns, _, p in records}
        if me not in by_pair:
            raise FileNotFoundError(f"memory does not exist: {namespace}/{name}")
        others = sorted((dst if outgoing else src) for src, dst in self._edges(records)
                        if (src if outgoing else dst) == me)
        return [{"namespace": ns, "name": n,
                 "description": by_pair[(ns, n)].get("description", ""),
                 "relation_type": "wiki_link"} for ns, n in others]

    def outgoing_links(self, namespace: str, name: str, *,
                       agent: str | None = None) -> list[dict]:
        """Records linked FROM ``namespace/name``, filtered by both ACL layers."""
        return self._neighbors(namespace, name, outgoing=True, agent=agent)

    def backlinks(self, namespace: str, name: str, *,
                  agent: str | None = None) -> list[dict]:
        """Records linking TO ``namespace/name``, filtered by both ACL layers."""
        return self._neighbors(namespace, name, outgoing=False, agent=agent)

    def graph(self, *, tag: str | None = None, focus_ns: str | None = None,
              focus_name: str | None = None, depth: int = 1,
              agent: str | None = None) -> dict:
        """Return wiki-link graph nodes and edges filtered by both ACL layers.

        Supports optional hierarchical tag prefix filtering (``tag`` matches ``tag``
        or ``tag/...``) and optional local undirected BFS neighborhood around
        ``(focus_ns, focus_name)`` up to ``depth`` hops (capped at 5). Hidden nodes
        are excluded before traversal, so BFS never leaks paths through restricted
        records.
        """
        from collections import deque

        focus_mode = focus_ns is not None or focus_name is not None
        if focus_mode and not (focus_ns and focus_name):
            raise ValueError("both focus_ns and focus_name are required")
        if depth < 0:
            raise ValueError("depth must be >= 0")
        depth = min(depth, 5)

        with self._lock:
            records = self._visible_records_unlocked(agent)
            rec_by_idx: dict[tuple[str, str], dict] = {}
            key_by_pair: dict[tuple[str, str], tuple[str, str]] = {}
            id_by_idx: dict[tuple[str, str], str] = {}
            for ns, idx, p in records:
                k = (ns, idx)
                rec_by_idx[k] = p
                key_by_pair[(ns, p["name"])] = k
                id_by_idx[k] = f"{ns}/{p['name']}"

        visible_edges: list[tuple[tuple[str, str], tuple[str, str], str]] = []
        adj: dict[tuple[str, str], set[tuple[str, str]]] = {}
        for src, dst in self._edges(records):
            sk, tk, rel = key_by_pair[src], key_by_pair[dst], "wiki_link"
            visible_edges.append((sk, tk, rel))
            adj.setdefault(sk, set()).add(tk)
            adj.setdefault(tk, set()).add(sk)

        visited: dict[tuple[str, str], int] = {}
        if focus_mode:
            f_ns, f_name = _safe(focus_ns or ""), _safe(focus_name or "")
            start = key_by_pair.get((f_ns, f_name))
            if start is None:
                raise FileNotFoundError(f"memory does not exist: {focus_ns}/{focus_name}")
            visited[start] = 0
            q = deque([(start, 0)])
            while q:
                cur, dist = q.popleft()
                if dist >= depth:
                    continue
                for nxt in adj.get(cur, ()):
                    if nxt not in visited:
                        visited[nxt] = dist + 1
                        q.append((nxt, dist + 1))
            active = set(visited)
        else:
            active = set(rec_by_idx)

        want_parts = [p for p in (tag or "").strip().lstrip("#").split("/") if p]
        if want_parts:
            n_parts = len(want_parts)
            active = {
                k for k in active
                if any([p for p in tg.strip().lstrip("#").split("/") if p][:n_parts] == want_parts
                       for tg in (rec_by_idx[k].get("tags") or []))
            }

        nodes = [
            {
                "id": id_by_idx[k],
                "namespace": k[0],
                "name": rec_by_idx[k]["name"],
                "label": rec_by_idx[k]["name"],
                "description": rec_by_idx[k].get("description", ""),
                "tags": rec_by_idx[k].get("tags") or [],
                "type": rec_by_idx[k].get("type", ""),
                **({"distance": visited[k]} if focus_mode else {}),
            }
            for k in sorted(active, key=lambda k: (k[0], rec_by_idx[k]["name"]))
        ]
        active_edges = sorted(
            (id_by_idx[sk], id_by_idx[tk], rel)
            for sk, tk, rel in visible_edges
            if sk in active and tk in active
        )
        links_out = [
            {"source": src, "target": dst, "type": rel}
            for src, dst, rel in active_edges
        ]
        return {"nodes": nodes, "links": links_out}

    def _can_unlocked(self, agent: str | None, namespace: str, need: str) -> bool:
        if agent is None:
            return False
        rec = self._agent_rec(agent)
        if not rec:
            return False
        perms = normalize_permissions(rec.get("permissions"))
        # Slugified exactly like the store does it when it looks the record up. The name
        # comes from the agent: compared as typed, "Work" missed the "none" on "work",
        # fell through to "*" and then opened the very same record.
        p = perms.get(slugify(namespace), perms.get("*", "none"))
        return (need == "r" and p in ("r", "rw")) or (need == "w" and p == "rw")

    def can(self, agent: str | None, namespace: str, need: str) -> bool:
        with self._lock:
            return self._can_unlocked(agent, namespace, need)
