"""Files from an agent on another computer: a one-time link for one upload.

Such an agent cannot name a path here, and the bytes should not pass through the
conversation. So memory_attachments(add=...) hands it a link, and it sends the file with a
command of its own. What keeps that safe:

* The link is the only credential, so it can do one thing: add one file to one record, as
  the agent that asked. It works once, for TTL seconds, and by default only from the
  address it was given to. That last one is a second layer: behind NAT many share one.
* It is used up before the first byte is read and never given back, also when the transfer
  breaks off. Otherwise whoever sees it in a log could break one and use it.
* What the agent may do is looked at again when the link is used and once more before the
  file is stored. A new key for the agent makes its links void.
* No path and no file name from outside is opened here or put into a command.
"""
from __future__ import annotations

import asyncio
import hashlib
import mimetypes
import os
import secrets
import threading
import time
from dataclasses import dataclass

from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse

from ai_memory.core.store import clean_filename
from ai_memory.server import netconf

PATH = "/mcp/files/"   # under /mcp, so the MCP allow-list applies and not the admin one
TTL = 600              # seconds a link can be used
DEADLINE = 300         # seconds one transfer may take
PER_AGENT = 20         # open links of one agent
TOTAL = 200
AT_ONCE = 2            # transfers; each holds its file in memory

# How big a single attachment may be. Generous, because the owner's answer to "the database
# will grow" was that growth does not constrain him — but not unbounded, because the
# whole store is copied by every backup, 14 copies deep, over SMB.
MAX_ATTACHMENT_MB = float(os.environ.get("AI_MEMORY_MAX_ATTACHMENT_MB", "25"))


def max_bytes() -> int:
    return int(MAX_ATTACHMENT_MB * 1_048_576)


def mime_of(filename: str) -> str:
    return mimetypes.guess_type(filename)[0] or "application/octet-stream"


@dataclass(frozen=True)
class Ticket:
    agent: str
    key: str          # which key the agent had; another one now = void
    namespace: str
    name: str
    filename: str
    description: str
    ip: str | None
    expires: float


class Tickets:
    """Open links, in RAM only. Issued from worker threads, used on the event loop."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._open: dict[str, Ticket] = {}

    @staticmethod
    def _id(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()

    def _prune(self) -> None:
        now = time.monotonic()
        for k in [k for k, t in self._open.items() if t.expires <= now]:
            del self._open[k]

    def issue(self, **fields) -> str:
        token = secrets.token_urlsafe(32)
        ticket = Ticket(expires=time.monotonic() + TTL, **fields)
        with self._lock:
            self._prune()
            if (len(self._open) >= TOTAL
                    or sum(t.agent == ticket.agent for t in self._open.values()) >= PER_AGENT):
                raise ValueError("too many upload links are open; use them, or wait "
                                 f"{TTL // 60} minutes until they expire")
            self._open[self._id(token)] = ticket
        return token

    def look(self, token: str) -> Ticket | None:
        with self._lock:
            self._prune()
            return self._open.get(self._id(token))

    def take(self, token: str) -> Ticket | None:
        """The ticket, for the first who asks."""
        with self._lock:
            self._prune()
            return self._open.pop(self._id(token), None)


def _say(status: int, error: str) -> JSONResponse:
    # the body was not read, so the connection cannot be used for another request
    return _json({"error": error}, status, {"connection": "close"})


def _json(data: dict, status: int = 200, headers: dict | None = None) -> JSONResponse:
    return JSONResponse(data, status, {"cache-control": "no-store",
                                       "x-content-type-options": "nosniff", **(headers or {})})


NO_LINK = ("this link does not exist, was used already or has expired; ask for a new one with "
           "memory_attachments(add=...)")


class Endpoint:
    def __init__(self, store, tickets: Tickets) -> None:
        self.store, self.tickets = store, tickets
        self._running = 0  # only touched on the event loop

    def _refusal(self, t: Ticket) -> str | None:
        """Why the agent may not do this any more. The agent is always named: to the store,
        no agent at all means the owner."""
        if not t.agent or self.store.key_of(t.agent) != t.key:
            return "the agent this link was given to has another key now or is gone"
        if not self.store.can(t.agent, t.namespace, "w"):
            return f"access denied: '{t.agent}' has no 'w' on '{t.namespace}'"
        return None

    def _store(self, t: Ticket, data: bytes) -> dict:
        why = self._refusal(t)
        if why:
            raise PermissionError(why)
        return self.store.attach(t.namespace, t.name, data=data, filename=t.filename,
                                 agent=t.agent, mime=mime_of(t.filename),
                                 description=t.description)

    async def upload(self, request: Request) -> JSONResponse:
        token = request.path_params["ticket"]
        ticket = self.tickets.look(token)
        if ticket is None:
            return _say(404, NO_LINK)
        ip = netconf._ip(request.client.host if request.client else None)
        if not netconf.config(self.store).get("link_any_ip") and (
                ip is None or str(ip) != ticket.ip):
            return _say(403, "this link was given to an agent at another address than the one "
                             "this request comes from. If the agent and its commands really use "
                             "different addresses, the user can allow it in the admin web, "
                             "Settings, Network and access.")
        length = request.headers.get("content-length", "")
        if not (length.isascii() and length.isdigit()):
            return _say(411, "the size is missing (Content-Length); send a file, not a stream")
        size, limit = int(length), max_bytes()
        if size > limit:
            return _say(413, f"the file is larger than the limit of {MAX_ATTACHMENT_MB:g} MB")
        if self._running >= AT_ONCE:
            return _say(503, "other uploads are running; try the same link again in a moment")
        if self.tickets.take(token) is None:
            return _say(404, NO_LINK)
        self._running += 1
        try:
            why = await run_in_threadpool(self._refusal, ticket)
            if why:
                return _say(403, why)
            data = bytearray()
            async with asyncio.timeout(DEADLINE):
                async for chunk in request.stream():
                    data += chunk
                    if len(data) > size:
                        return _say(413, "more data than announced")
            if len(data) != size:
                return _say(400, "the transfer broke off; ask for a new link")
            meta = await run_in_threadpool(self._store, ticket, bytes(data))
        except TimeoutError:
            return _say(408, "the transfer took too long; ask for a new link")
        except ClientDisconnect:
            return _say(400, "the transfer broke off")
        except PermissionError as e:
            return _say(403, str(e))
        except (ValueError, LookupError, FileNotFoundError) as e:
            return _say(404, str(e))
        finally:
            self._running -= 1
        return _json({"attached": meta, "to": f"{ticket.namespace}/{ticket.name}"}, 201)


def link(tickets: Tickets, base: str, *, agent: str, key: str, namespace: str, name: str,
         filename: str, description: str, ip: str | None) -> dict:
    """What the agent gets. The command has places to fill in and no name from outside:
    nothing that is right for every shell could be written here."""
    addr = netconf._ip(ip)
    token = tickets.issue(agent=agent, key=key, namespace=namespace, name=name,
                          filename=clean_filename(filename), description=description,
                          ip=str(addr) if addr else None)
    url = f"{base}{PATH}{token}"
    return {"attached": False,
            "next": "NOTHING IS ATTACHED YET. Send the file from your own computer with the "
                    "command, with the file's path in place of FILE. In PowerShell write "
                    "curl.exe. The answer names the attachment, or the error.",
            "command": f'curl -g -sS -T "FILE" "{url}"',
            "url": url, "method": "PUT", "valid_seconds": TTL, "uses": 1,
            "max_mb": MAX_ATTACHMENT_MB}
