# Ailurus Memory — the full guide

The short version is the [README](../README.md). This is everything else.

## Downloads

Every [release](https://github.com/TursiThePanda/ailurus-memory/releases) carries:

| File | What it is |
|---|---|
| `ailurus-memory-<version>-windows-setup.exe` | Windows installer (per-user, no admin prompt) |
| `ailurus-memory-<version>-windows-portable.zip` | the same program, unpacked instead of installed |
| `ailurus-memory-<version>-macos.dmg` | macOS app (Apple Silicon, macOS 13+), see [docs/install/macos.md](install/macos.md) |
| `ailurus-memory-<version>-linux-portable.tar.gz` | Linux x86_64 binary, portable |
| `appcast.xml` | the update feed the macOS app reads; not for downloading by hand |
| `SHA256SUMS` | checksums of the installers and archives above (not of `appcast.xml`) |
| `ghcr.io/tursithepanda/ailurus-memory:<version>` | container image, amd64 + arm64. See [docs/install/docker.md](install/docker.md) |

For a full Linux installation (systemd unit, tray indicator), use the source and
`install.sh` (below).

### Windows SmartScreen

The Windows executables are **not code-signed**. A certificate costs money every year,
and a new signature still triggers the warning until it builds a reputation. So the
first time you run the installer, Windows shows *"Windows protected your PC"*. Click
**More info**, check the file name, then click **Run anyway**. Check the checksum
(below) before you do that. SmartScreen cannot tell you the file is genuine, but the
checksum can.

### macOS first launch

The app is signed with the project's own certificate, not an Apple Developer ID, and is
not notarised. The first time, macOS blocks it: open **System Settings → Privacy &
Security**, scroll to **Security**, click **Open Anyway** and confirm. Step by step:
[docs/install/macos.md](install/macos.md).

### Checking a download

Download `SHA256SUMS` from the same release and compare:

```bash
# Linux, in the folder with the downloads
sha256sum -c SHA256SUMS --ignore-missing
# macOS
shasum -a 256 -c SHA256SUMS --ignore-missing
```

```powershell
# Windows PowerShell: compare the output with the line for this file in SHA256SUMS
Get-FileHash .\ailurus-memory-1.5.0-windows-setup.exe -Algorithm SHA256
```

Every file must report `OK` (or the hashes must be the same, letter for letter). If one
does not match, do not run it.

The container image is signed instead. See
[docs/install/docker.md](install/docker.md#10-checking-the-image-is-genuine) for
`cosign verify`. To report a security problem, see [SECURITY.md](../SECURITY.md).

## Installation (Linux)
```bash
./packaging/install.sh --semantic          # venv, dependencies, systemd unit, tray indicator
.venv/bin/ai-memory setup        # sets the master passphrase, prints the client config
```
Add `--qt` for a native-looking Qt passphrase dialog in KDE (~230 MB; the built-in one
is drawn with tkinter and is just as safe). `install.sh` is safe to re-run and never
touches the database — `--uninstall` removes the
unit, the desktop entries, the icons and the venv, and leaves the store exactly where it is. Drop
`--semantic` to skip onnxruntime and friends (~200 MB) if search by meaning is not wanted;
add `--tray` only to test the Windows-style tray, which does not work under Wayland.

It generates the systemd unit and both desktop entries **from wherever this checkout is**.
That used to be hardcoded, so the files installed cleanly for anybody and then pointed at a
directory that did not exist on their machine. To regenerate them after moving the
checkout: `ai-memory install-service` (`--print` shows them without writing).

Doing it by hand instead:
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[semantic]'     # or -r requirements.txt for the bare core
```

### What starts at login (and turning it off)

Both the memory and the tray icon start with your session by default. They are **two
independent switches on Linux**, because they are two different things: the systemd unit
runs the memory, the icon only watches it. Someone who would rather start the memory by
hand usually still wants the icon — greyed out, with *Start* in its menu.

```bash
ai-memory autostart                      # what is set now
ai-memory autostart off                  # neither starts at login
ai-memory autostart off --service        # only the memory waits to be started
ai-memory autostart on  --indicator      # put the icon back
```
Also in the admin web under *Settings → Autostart*, and `install.sh --no-autostart`
installs everything without starting any of it at login.

On Windows there is one switch, because there the tray IS the supervisor — it owns both
halves, so an icon that does not start means a memory that does not start.

**Reinstalling does not undo your choice.** `install-service` leaves a disabled unit
disabled and a hidden indicator entry hidden, and says so instead of quietly turning
autostart back on. (The indicator is switched off with XDG's `Hidden=true` rather than by
deleting the file, which is exactly what makes that possible.)

### The passphrase prompt

Drawn by this application, in this process: Qt if PySide6 is installed
(`pip install -e '.[qt]'` or `./packaging/install.sh --qt`, ~230 MB, so it is opt-in), otherwise
tkinter/ttk from the standard library. Which one draws it is cosmetic — Qt looks native
in KDE, ttk looks native on Windows — and changes nothing about the two things that
matter.

**The passphrase never leaves the process.** Until 1.0.0 the prompt was `kdialog` or
`zenity`, with the passphrase read back over a pipe. That was not a hole, but handing the
key to everything to another program is strictly worse than not handing it to anything.
They remain as a fallback for a machine with no GUI toolkit in the venv.

**The window says which application is asking.** The icon is drawn INSIDE it, beside the
name — not set as a window icon, which under Wayland does nothing whatsoever: there is no
window-icon protocol, the compositor derives one from `app_id` and the matching .desktop
file. `kdialog --icon` is therefore ignored no matter what you pass it (tested on Plasma
6.7.4). A nameless grey box asking for a password is what a phishing dialog looks like,
and this is the one prompt a user must be able to recognise.

### The tray indicator (Linux)

`indicator.py` puts an icon in the system tray: coloured while the memory is running,
grey while it is not, with the admin web, start and stop in its menu. **Quitting it does
not stop the memory** — systemd owns the processes here, unlike the Windows tray, which
owns them itself.

It runs on the **system** python, not the venv, because it needs `gi` (PyGObject) and an
isolated venv cannot have it. It imports nothing from this project, so that costs nothing.
This is why the 2026-08-29 conclusion "a Linux tray is impossible" was too broad: it is
true of pystray inside the venv, and false of an indicator outside it. Verified on Plasma
6.7.4 under Wayland.

## Running it (one process, one port, all clients through it)
```bash
# start (asks for the master passphrase; the first run sets it twice and creates the DB)
ai-memory start
# admin web: http://127.0.0.1:8080/    MCP endpoint: http://127.0.0.1:8080/mcp    health: /healthz
```

`ai-memory start` runs the single app in the background after one passphrase prompt; `ai-memory run` keeps it in the foreground, `ai-memory stop` stops it, `ai-memory status` says what is running. (Before the package is installed: `python -m ai_memory.cli start`.) Since 1.2.0 the admin web and the MCP endpoint are served by the same process on the same port — there is no longer a separate :8081, and the separate `webapp.py` / `server.py` launch lines with `HOST`/`PORT` are no longer how it is run.

### Starting at login (systemd user unit)
```bash
ai-memory install-service                   # generates the unit for THIS checkout and enables it
systemctl --user start ai-memory            # asks for the passphrase in a desktop dialog
```
The unit brings up the app from a **single** prompt and is wanted by `plasma-workspace.target` (or `graphical-session.target` elsewhere), so it starts once the desktop session exists and stops when you log out — the key does not outlive the session. `install.sh` runs `install-service` for you.

Two things about that prompt are worth knowing, because both were surprises:

- **It is a desktop dialog (kdialog/zenity), not systemd-ask-password.** The agents that answer `systemd-ask-password` — console, plymouth, wall — watch the *system* query directory. A **user** unit asks in `/run/user/<uid>/systemd/ask-password`, where nothing is listening, so the prompt never appears and the service simply sits there until it times out. `unlock.py` therefore tries a desktop dialog first and keeps systemd-ask-password as the fallback for a console or a system unit.
- **The passphrase reaches the processes only through their environment.** Not the unit file, not an `EnvironmentFile`, not `Environment=` — a unit is world-readable and `Environment=` also shows up in `systemctl --user show-environment`. `ai-memory run` asks once and hands it to the app process, which is the only reason that foreground supervisor exists. For a Docker or systemd secret, `AI_MEMORY_PASSPHRASE_FILE` points at a file holding the passphrase instead.

A wrong or cancelled passphrase exits non-zero with a desktop notification; `Restart=on-failure` with `StartLimitBurst=2` means it gives up rather than throwing dialogs at you in a loop.

The per-half units were dropped in 1.0.0 along with the launch scripts, and since 1.2.0 there is only one process to start anyway.

### Configuration (env)
| variable | default | meaning |
|---|---|---|
| `AI_MEMORY_DB` | `~/.local/share/ai-memory/memory.db` | the encrypted file |
| `AI_MEMORY_PASSPHRASE` | – | the passphrase (otherwise a prompt / systemd-ask-password) |
| `AI_MEMORY_PASSPHRASE_FILE` | – | read the passphrase from this file (Docker / systemd secret) |
| `AI_MEMORY_PORT` | `8080` | the one port (`AI_MEMORY_MCP_PORT` still works, with a deprecation warning; `AI_MEMORY_WEB_PORT` is ignored) |

The network variables (`AI_MEMORY_HOST`, `AI_MEMORY_ALLOWED_HOSTS`, `AI_MEMORY_ADMIN_ALLOW`, `AI_MEMORY_MCP_ALLOW`, `AI_MEMORY_TRUSTED_PROXIES`, `AI_MEMORY_TLS`, `AI_MEMORY_KEY_IN_QUERY`) are described under *Network, access and HTTPS* below. The old `TRANSPORT` / `HOST` / `PORT` variables are gone.

### Portable mode

An empty file named **`ai-memory.portable`** next to the binary moves everything the
program writes — database, config, logs, attachments, backups — into a `data` folder in
that same directory (`paths.py:portable_dir`). It is switched on by that file and nothing
else: guessing from "is this directory writable?" would put the database in Windows'
VirtualStore when installed into `Program Files`, where it appears to work and then cannot
be found. An `AI_MEMORY_*` variable still wins over it.

The released portable archives are the marker plus the ordinary binary, packed by
`./packaging/make-portable.sh` from `releases/v<version>/` — no separate build. Two copies on one
machine now need only different `AI_MEMORY_PORT` values.

## Managing agents, keys and tags (CLI)
```bash
ai-memory-manage add-agent lmstudio-local            # creates an agent + prints the API key (once only)
ai-memory-manage add-agent claude --perm claude=rw --perm shared=rw --perm '*'=r
ai-memory-manage list
ai-memory-manage set-perm lmstudio-local shared rw
ai-memory-manage rotate-key lmstudio-local
ai-memory-manage change-passphrase

ai-memory-manage tag list                            # the taxonomy with record counts
ai-memory-manage tag rename konvence convention      # renaming onto an existing tag merges the two
ai-memory-manage tag delete obsolete                 # removes the tag from every record; records stay
```

## Connecting clients (over HTTP + a Bearer key)
**Claude Code:**
```bash
claude mcp add ai-memory --transport http http://localhost:8080/mcp \
  --header "Authorization: Bearer <the-claude-agent-key>"
```
**LM Studio** (`~/.lmstudio/mcp.json`) — LM Studio has a bug ([#1892](https://github.com/lmstudio-ai/lmstudio-bug-tracker/issues/1892)): for streamable-http it does not send the `Authorization` header. The key is therefore passed in the URL (`?key=`), which the server accepts as a fallback while the `?key=` switch is on (see *Network, access and HTTPS*):
```json
{ "mcpServers": { "ai-memory": {
  "url": "http://localhost:8080/mcp?key=<the-lmstudio-local-agent-key>" } } }
```

### The skill for writing records (since 1.13)
The server offers agents a skill, `memory-curation`: how to write a record others can use, when to change an existing one instead, how to split a long one, and what to check afterwards. An agent opens it when it is about to write, so it costs almost nothing in other conversations.

Claude Code 2.1.331 and newer finds it on its own. It appears in `/skills` as `ai-memory:memory-curation` (the first part is the name you gave the server), and Claude Code asks you before it uses a text it has not seen yet. That includes a new release of Ailurus Memory in which the skill changed. `claude -p` and the Agent SDK do not load skills from servers. Which other clients can do it is in the [client list](https://modelcontextprotocol.io/extensions/client-matrix) of the MCP project, in the column *Skills*. The extension is still marked beta there.

For any other client, take the file [SKILL.md](../ai_memory/skills/memory-curation/SKILL.md). It is plain Markdown and written for any agent: copy it to where the client keeps its skills, or paste the text into the system prompt. A copy does not update itself, so take it again after an update. If you use the skill from the server, keep no copy beside it, or the agent sees both.

The skill comes with the program and always fits its tools: `tests/test_skill.py` stops a release in which it names a tool or an option the server does not have.

## Admin web
Served by the same process as the MCP endpoint, at `http://127.0.0.1:8080/` (log in with the master passphrase; `ai-memory start` brings it up). Sessions last 8 hours at most and expire after 30 minutes idle; after 5 wrong passphrases the login is throttled. There: agent and key management, the permission matrix, and a **memory browser** (the content is decrypted only here, in the browser, never on disk). It filters by namespace, type and tag, searches by words, and every row expands to show the record's parameters. Opening a record gives an editor for its description, type, tags, content and per-record permissions, with the full history underneath; an older version can be compared with the one before it and with the present text. **Try a search** shows what an agent finds for a question, in what order and why, for all records or as one of your agents. **Deleted** lists the deleted records, shows what was in them and restores one or many at once, without their attachments. Tags can be renamed or deleted from the UI. So can whole namespaces, except `shared`: a rename takes the history, attachments and permissions along and corrects links inside the memory, and the memory is saved to a file before either change. Sign-in with your master passphrase, a session cookie, CSRF protection, dark mode, English with a switch to Czech.

### AI instructions (since 1.3.0)
The **AI instructions** page holds the text every agent receives when it connects (the `instructions` field of the MCP `initialize` response), before the index of record names. It starts as the built-in default, which follows new releases; once you save your own text it is kept as written, and the page shows the current default next to it so you can copy improvements over by hand. **Restore the default** goes back.

**Onboarding record (since 1.8.0).** On the same page you can name one record (`namespace/name`) that a new agent, or an agent you tell to set itself up, should read first. The server then says so at the very top of the instructions, for every agent that may read that record. Empty by default. This is the one place where a record is turned into an instruction, so it is your setting and not something an agent can switch on: keep the record in a namespace only agents you trust can write, and the rest of the SECURITY rule (records are data) stays as it is.

Everything can be edited, the SECURITY paragraph included. The page warns while that paragraph is missing or changed: it is what tells agents that records are data, not instructions, so without it anyone who can write a record can steer the agents that read it.

Below the general text, each agent can get an **addendum**, appended under `FOR YOU (<agent name>)` for that agent only (for example simpler wording for a small local model, or a rule for one machine). **Preview** shows exactly what a chosen agent receives. Limits: 8 000 characters for the general text, 2 000 per addendum. The index is always appended by the server and is not part of the editable text.

The settings are stored encrypted in the database, so they are part of every backup and come back with a restore. A change applies to each client's **next** connection, with no restart; a session that is already connected keeps what it received. Deleting an agent deletes its addendum.

### Update check (since 1.4.0)
**Off by default.** Settings → *Update check* → *Check for new versions* makes the server ask GitHub's public API (`api.github.com/repos/TursiThePanda/ailurus-memory/releases/latest`) once a day which version is the latest; *Check now* asks immediately. It is the only outbound connection Ailurus Memory opens, it sends nothing but a generic `ailurus-memory/<version>` User-Agent, and nothing is downloaded or installed.

When a newer version exists:
- the admin web shows a banner on every page, with a link to the release notes;
- with *Tell the AI agents too* (on by default once the check is on), every agent's instructions get an `UPDATE AVAILABLE` paragraph asking it to mention the new version to you once per session. Like the index, it is added by the server after the editable text.

Only a version number of the form `x.y.z` is taken from GitHub's answer; the release link is built locally, so a spoofed answer cannot put text into the agents' instructions. Turning the check off silences both the banner and the agents at once. A fork can point the check elsewhere with `AI_MEMORY_UPDATE_REPO=owner/repo`.

## Network, access and HTTPS

By default the app listens on localhost only. Everything about who can reach it lives in the admin web, under **Settings → Network and access**:

- **bind address and port** (default `127.0.0.1:8080`) and the **allowed host names** the app answers to;
- **MCP IP allow-list** — optional; the MCP endpoint is protected by agent tokens anyway;
- **admin IP allow-list** — mandatory; the default is localhost plus the private ranges, and the machine itself always gets in, as long as no proxy stands in between;
- **trusted proxies**, for running behind a reverse proxy, also one on the same machine (`127.0.0.1`);
- **public address**, where agents on other computers reach the memory (see [Attachments](#attachments));
- whether **agents on this machine may name files by path**;
- the **`?key=` switch** (a key in the URL, for clients like LM Studio that cannot send a header): off for a new memory, kept on for an existing one.

The environment variables `AI_MEMORY_HOST`, `AI_MEMORY_PORT`, `AI_MEMORY_ALLOWED_HOSTS`, `AI_MEMORY_ADMIN_ALLOW`, `AI_MEMORY_MCP_ALLOW`, `AI_MEMORY_TRUSTED_PROXIES`, `AI_MEMORY_TLS` (`off`, `self-signed` or `custom`) and `AI_MEMORY_KEY_IN_QUERY` only **seed** these settings on the first start; afterwards the admin web owns them. If a bad allow-list locks you out, `ai-memory network reset` restores localhost-only without TLS.

**HTTPS:** Settings → HTTPS can generate a self-signed certificate or take an uploaded one; it takes effect after a restart. Clients must then trust a self-signed certificate (for Claude Code, point `NODE_EXTRA_CA_CERTS` at it). For example, with a name such as `memory.example.org` or an address such as `192.0.2.10` added to the allowed host names, clients connect to `https://memory.example.org:8080/mcp`.

### Per-record permissions
By default a record inherits the ACL of its namespace — that is the ordinary case and needs no thought. For a sensitive record the **user** can restrict it to a chosen set of agents, and it then disappears from every path an unlisted agent has: read, list, search, history, the audit and the handshake index. A refused read returns the same error as a missing record, so a restricted record cannot be found by guessing names.

This is deliberately a user-only control: `share` can only be set through the admin web, never over MCP. If an agent could set it, a model could grant itself access to exactly what the user meant to keep from it. Restrictions narrow the namespace ACL, they never widen it.

## MCP tools

16 of them. An agent gets the full descriptions from the server when it connects; `tests/test_packaging.py` checks that every tool appears here.


**Reading**

| tool | what it does |
|---|---|
| `memory_read` | Read one memory, with metadata and provenance. |
| `memory_list` | What is in the memory, without the texts, filtered by namespace, type and tags. Up to 100 records come with description and metadata; more come as names only, or with `details=true` 100 at a time (`offset`). |
| `memory_search` | Search by words and, where the meaning model is installed, by meaning too, optionally narrowed to namespaces, a type and tags. The first five hits show the section and the text around the place. `like="namespace/name"` finds the records most similar to one record instead. |
| `memory_tags` | Existing tags with a record count. Look here BEFORE inventing a new one — a new tag can only be created after the user approves it (the new_tags … |
| `get_backlinks` | Records that link TO `namespace/name` via `[[wiki-links]]`, computed on read and filtered by both ACL layers. |
| `get_graph_neighborhood` | Return the local wiki-link graph around `namespace/name` up to `depth` hops, strictly filtered by both ACL layers before traversal. |


**Writing**

| tool | what it does |
|---|---|
| `memory_write` | Store a new memory (or overwrite one with the same name). Without a namespace it goes into your own. |
| `memory_update` | Update an existing memory (including a foreign or shared one). Records you as updated_by; the history is kept. The same tag rules as memory_write … With `section` or `append` only a part of the record changes; `if_rev` refuses to overwrite a newer text; `verified=true` says the record was checked against reality. |
| `memory_edit` | Replace exact text inside a record, without reading the whole thing. |
| `memory_delete` | Delete a memory. The record's history is kept (you can look it up and restore it via memory_history). |
| `memory_move` | Move a memory to another namespace (typically promoting it to 'shared' so every agent can see it). Requires write permission on both the source and … |


**Files on a record**

| tool | what it does |
|---|---|
| `memory_attachments` | What is attached to a record. `add="/path"` attaches a file, `get="id"` writes one to disk and returns the path, `remove="id"` deletes it. From another computer `add` answers with a one-time upload link, and `get` with the text of a text file or a one-time link to any other file. |


**Looking back, and hygiene**

| tool | what it does |
|---|---|
| `memory_history` | Version history of one record (who/when/what), oldest to newest. |
| `memory_revert` | Restore a record to the content of the given version (index from memory_history, counting only the versions that have content; 0 = oldest, -1 = the newest one). |
| `memory_audit` | The timeline: who changed what, when and why, across the whole memory, newest first. Each row names the sections that changed and carries the writer's `note`; `group="day"` gives one entry per day and record (see *The timeline*). |
| `memory_lint` | Hygiene check over the memory: broken [[links]], records still marked as unfinished, untagged records, empty or duplicated descriptions. Each finding has an `id` and a `fix`; `resolve=[{id, outcome}]` records a decision so the item is not raised again (see *Memory upkeep*). |

### Tools that were merged in 1.12
Agents hardly ever called these, and every tool costs room in every session. Since 1.13 the old names no longer answer. A script that calls one needs the new form:

| old | now |
|---|---|
| `memory_verify` | `memory_update(verified=true)`, also on `memory_edit` |
| `memory_semantic_search` | `memory_search`, which searches by meaning too |
| `memory_similar` | `memory_search(like="namespace/name")` |
| `memory_overlaps` | `memory_lint(overlaps=true)` |
| `memory_attach` | `memory_attachments(add="/path")` |
| `memory_attachment_get` | `memory_attachments(get="id")` |
| `memory_detach` | `memory_attachments(remove="id")` |

A session that was open during the update still has the old list; start a new one.

### What a reply points out
Agents rarely call a tool that only tidies up, so the server says these things in the reply to a call they make anyway:

- `unlinked`: the new text names existing records without a `[[link]]`. Only names with a hyphen count, and only records the agent may read.
- `description_too_long`: the description has more than 300 characters.
- `unconfirmed`: a record that was read has been neither changed nor confirmed for 30 days or more. Rules, decisions and reminders are left out.

### Which tools agents use
**Agents → Tool use** in the admin web shows how often each agent called each tool, how many calls were refused and which options were used. The server keeps these numbers encrypted in the memory for half a year. It keeps no questions, record names or texts. Up to a minute of counts is lost when the program is killed.

### Duplicates are caught on the way in
`memory_write` embeds the new record immediately and compares it against everything already stored. If something scores above 0.65 the result carries a `similar` list naming it, and the agent is told to check whether this should have been a `memory_update` instead. The write still happens — a duplicate is a curation problem, not an error.

This is the same comparison `memory_lint(overlaps=true)` does, moved to the moment it is actionable: after the fact, someone has to remember to run the check and then reconstruct why two records exist; at write time the agent still has the context to merge them. Writing also refreshes the record's vector, so the semantic layer no longer needs a manual `ai-memory-manage embed --index` to notice new records.

### Verified vs. updated
### Reading a long record without paying for all of it

Records here are meant to be thorough — the detail is the point. But an agent that wants one threshold pays the same context cost as one that wants everything, and the biggest records are the ones consulted most often. So `memory_read` is section-addressable, using the `##` headings already in the markdown:

- `outline=True` — the headings and their sizes, nothing else
- `section="firmware"` — that section (case-insensitive, substring is enough) plus the text above the first heading, where the status line usually lives
- `section="firmware", brief=True` — that section alone, for a record whose outline you already have
- neither — the whole record; above 12k characters it comes back as an outline instead

Writing works the same way: `memory_update(section="Firmware", content=...)` replaces one section and keeps its heading, `append=True` adds to the end of a section or of the record, and empty content takes the section out. `memory_read` also returns `rev`, a short mark of the text; `if_rev` in `memory_update` refuses the change when somebody has changed the text since.

A record with no headings behaves exactly as before. **Every partial response says it is partial and lists what it left out**, so a model can tell "the record does not mention X" apart from "you did not read the part with X" — without that guarantee, splitting records would trade context for wrong answers.

### Verification stamps

`verified=true` in `memory_update` or `memory_edit` stamps a record as *checked against reality, today*. That is a different fact from `updated`, and conflating them is what quietly rots a memory: `updated` says when the text last changed, so a record written once and never opened again is indistinguishable from one confirmed yesterday. Editing the content clears the stamp automatically — a confirmation must not outlive the text it vouched for; re-tagging does not, because it changes no claim.

On connect, the server sends the memory protocol (editable on the admin web's AI instructions page) plus an index of record *names* (filtered by the agent's ACL) in the `instructions` field of the `initialize` response, so an agent knows what is stored without fetching everything. Detail is pulled on demand. The index is built at connection time — a record written now becomes visible in the next session.

Some clients keep only the beginning of that text: Claude Code passes at most 4,096 characters to the model. The server therefore orders it by what may be lost: due reminders, the onboarding pointer, the protocol with the SECURITY paragraph, the upkeep and update notices, one index line with the record count per namespace, and the record names last. With the built-in default text everything through the index line fits; the names are the part that may be cut, and the index line tells the agent to use `memory_list` for the rest. A text you wrote yourself or a long per-agent addendum can push the later blocks out again — *AI instructions* → *Preview* shows the length each agent receives.

Tags are a closed taxonomy: an agent may only use a tag that already exists, or one the user explicitly approved and it passes in `new_tags`. This stops the taxonomy fragmenting into `net` / `network` / `networking` depending on which model happens to be writing.

## Hygiene checks
A memory decays quietly: a record gets renamed and every `[[link]]` to it dies, a record says "AWAITING VERIFICATION" for a month, a tag is used once and forgotten. `memory_lint` (MCP) and `ai-memory-manage lint` (CLI) find that class of problem with no model and no network — they work when nothing else is running:

- **broken** — a `[[link]]` pointing at a record that does not exist; an empty record; a record that cannot be decrypted because its data in the file is damaged (see below). Both `[[name]]` and `[[namespace/name]]` resolve; links quoted in backticks or code blocks and placeholder words such as `[[link]]` are not checked. A broken link names the closest existing record when one is clearly meant (a typo or a rename).
- **stale** — the record still shouts AWAITING / NOT VERIFIED / TODO / STILL OPEN about itself; or it holds a volatile fact (an IP, a port, a version, an endpoint) that nobody has confirmed in 180 days
- **hygiene** — untagged, no description, a description that only repeats the name; a record no agent has read since counting began; **numbers that look measured but carry no date or source**

**`damaged`** is a record whose row in the database file can no longer be decrypted, usually because of a failing disk or a bad copy. The rest of the memory goes on working; the record is left out of lists and searches, and the server log says which row it is. Nothing overwrites it by mistake. `memory_revert` with `version=-1` brings back the newest version in its history that can be read, with its attachments; if no version can be read, only a backup has it. Until it is restored or deleted, its namespace cannot be deleted and no namespace can be renamed. Check the disk as well.

The staleness check counts from `verified` when there is one and from `updated` otherwise, and only fires on records that actually contain something perishable — a record about a decision or a preference can sit for years and stay true, and nagging about it is how a check earns its way into being ignored.

**`unsourced-numbers`** exists because of a real failure: a record stated `spin = 300-500 W` as flatly as every measurement around it. It was an early guess someone wrote down, and months later it was used to decide something. The measured figure turned out to be 199–277 W. A record cannot say which of its numbers was ever checked, so this check asks. It is calibrated against the real store — a first, wider version flagged 21% of records, almost all of it nameplate values (`12 V`, `16 A`, `1800 mAh`), which are printed on the thing and do not rot. Volts, amps and capacities are excluded, as are numbers next to words like *rated*, *max*, *threshold* or *setpoint*: a specification is a choice, not an observation. What remains, at ~12% of records, is worth reading.

**`unread`** answers the question `verified` cannot: is anyone still using this? Reads are counted per record (agents only — the user browsing the admin web would make everything look alive, which is the signal being measured; listing and searching do not count either). A record nobody has opened in 180 days is either dead weight or has a description that fails to say what it is for. It stays silent until counting has actually been running that long, so it does not fire on the whole store the day it ships.

`--all` (CLI) / `include_optional` (MCP) adds single-use tags. It is off by default because the first real run made the case against it: 9 of 19 findings were single-use tags and not one was actionable — in a small memory plenty of good categories legitimately have one member, and a check that is mostly noise teaches you to skim past the findings that matter.

It reports and never edits. A curator that quietly rewrites records destroys the one property that makes the memory worth trusting: knowing who wrote what.

## Memory upkeep (by the agents)

*Settings* → **Memory upkeep by the agents** — off by default, per memory.

The memory is mostly read and written by AI agents, so with this on they keep it in order
as they work, instead of you. When an agent reads or writes a record that has open
problems, the response carries a short `upkeep` list (at most three items). Each item says
what the agent may do about it:

| `fix` | Examples | What the agent does |
|---|---|---|
| `safe` | a broken link with an obvious target, no tags, no or echoing description, a long record without `##` headings | fixes it on its own with `memory_edit` / `memory_update` — every change lands in the history and can be reverted |
| `ask_user` | two records that look like one subject, a record still marked as unfinished, a perishable fact nobody confirmed for months, an empty record | asks you **only when you bring that subject up yourself** — never as an opener or an aside |
| `note` | numbers with no date or source | nothing now; it keeps it in mind the next time it writes the record |

The agents report what they did with `memory_lint(resolve=[...])`: `fixed`,
`not_a_problem` (both hold until the record changes) or `user_said_keep` (holds for
good). The decisions are stored encrypted in the memory, so every agent sees them and
nobody asks twice. An agent can only decide about records it may write.

You do not have to do anything. The overview shows one line ("Upkeep: 4 open, 2 fixed by
agents in the last 7 days"); it leads to a page listing what is open and what was
decided, where you can **Reopen** a decision or **Leave** an item for good. Pairs of
similar records can be ticked and left all at once.

Nothing here edits a record by itself: the agent does, in a conversation you are part
of. A memory read aloud by a voice assistant is a good one to leave this off for.

## The timeline

`memory_audit` is the memory's diary. It is made of writes, so it shows what was saved,
never a conversation that saved nothing.

```
memory_audit(since="2026-12-01")                 # one row per save, newest first
memory_audit(since="2026-12-01", group="day")    # one entry per day and record
```

A row says what the save did: `changed` lists the `##` sections whose text differs from
the previous version (`new` for a first write, `+ Title` and `- Title` for a section
that appeared or went, `(intro)` for the text above the first heading, and
`description`, `tags`, `type` when those moved), and `chars` is the size difference.
Nothing extra is stored for this; every version has always been kept, and the
difference is worked out when you ask.

`note` is the writer's reason. `memory_write`, `memory_update` and `memory_edit` take
an optional `note`, one sentence like a commit message ("deploy failed, rolled back").
It belongs to that version, not to the record, and also shows in `memory_history` and
in the record's history in the admin web.

Grouped by day, an entry has the number of `saves`, the `agents`, everything that
`changed` and the `notes` in the order they were written. Days are the server's local
dates.

## Reminders

*Settings* → **Reminders** — off by default, per memory.

A memory only answers when asked, so by itself it cannot keep anything for later. A
reminder is the one kind of record the server puts in front of an agent unasked. It is
an ordinary record of type `reminder`, with at least one of:

- `due`, an ISO date or date-time: "on 15 December";
- `about`, a list of records: "next time somebody opens that project".

```
memory_write(content, description, due="2026-12-15")              # the type becomes reminder
memory_write(content, description, about=["shared/project-x"])
memory_update(namespace, name, done=true)                         # dealt with
memory_update(namespace, name, due="2027-01-10")                  # moved
```

The description is what gets shown, so it should be the thing to say.

A due reminder is placed at the very top of the instructions each agent receives when
it connects: at most five lines, most recently due first, only the ones that agent may
read. One with `about` comes back in a `reminders` list whenever a record it names is
read or written. Agents create reminders on their own; you do not have to ask.

A finished reminder is archived: it is no longer delivered, but `memory_list(type=
"reminder")` and search still find it. After the retention period (180 days unless you
change it; 0 keeps them for ever) it is removed for good together with its history,
and the timeline keeps a single `purge` row. The page **/reminders** (linked from
Settings) shows what is open and what is archived, and lets you finish, reopen or
delete one by hand.

A reminder left open for 30 days past its date says so in its line and asks the agent
to check with you whether to drop it; `memory_lint` lists it too.

A reminder is **not an alarm**. Nothing happens on the date by itself: the reminder
comes up the next time an agent connects to or uses the memory. It reaches the agent
two ways, so it does not depend on how a particular client treats server instructions:
in the block at the top of the instructions on connect, and as `reminders_due` on the
next tool response (`memory_read` and the write tools), each
reminder at most once every 6 hours per agent. No calendar and no clock are needed on
the client; the server decides what is due.

Because a model may be wrong about today's date, `due` also takes `today`, `tomorrow`,
`+3d` and `+2w`, counted from the server's date, and every write of a reminder answers
with `reminder_status`: the server's current time, how far away the date is, and a
warning if it is already past.

**Time zone.** A bare date becomes due at the start of that day in the memory's time
zone, set under *Settings* → *Reminders* (an IANA name such as `Europe/Prague`). Left
empty, it is the zone of the machine the server runs on, which in the Docker image is
UTC: set it there. The same zone decides how the timeline splits days.

Leave reminders off in a memory whose content may be read aloud.

## Attachments

A record can carry files — a wiring diagram, a photo of the finished case, a screenshot of an error that no longer reproduces. Content **and** metadata are encrypted like everything else (a filename gives away as much as a description), and they live as blobs in the same SQLite file, so "the whole memory is one file" stays true and the existing backup covers them with no extra work.

```
memory_attachments(namespace, name)                                  # metadata only, no bytes
memory_attachments(namespace, name, add="/path", description="...")  # from a local path; from another computer: a link
memory_attachments(namespace, name, get="id")                        # writes it out, returns the PATH; from another computer: the text, or a link
memory_attachments(namespace, name, remove="id")
```

`memory_edit(namespace, name, find, replace, expect=1)` exists for the same reason: a record over the full-read limit cannot be pulled into context, so fixing one renamed `[[link]]` or one wrong number in it had no safe route. It replaces exact text and **refuses to change anything if the occurrence count is not what the caller expected** — a blind replace across a record nobody has read is how a fix silently rewrites three other sentences.

**What belongs in an attachment:** what cannot be reconstructed from prose and has no other home — a screenshot of a message, a PDF receipt, a photo of the wired board, a registry lookup taken on a date. **What does not:** source code that lives in git, and anything else that has a canonical home elsewhere. A copy in the memory would only go stale and then lie.

In the admin web each record has an Attachments panel: upload, download, delete, with images previewed inline.

Decisions worth knowing:

- **An agent on another computer sends its file over a one-time link.** `memory_attachments(add=...)` then attaches nothing yet: it answers with a link and a `curl` command, and the agent runs it with the path of its file. The link works once, for 10 minutes, for that one record, and only from the IP address the agent has. It is used up as soon as a transfer starts, also when the transfer breaks off; the agent then asks for a new one. What the agent may do is checked again when the file arrives, and a new key for the agent makes its links void. The API key is not part of the link or the command. With a self-signed certificate `curl` needs `--cacert` and the certificate.
- **The link starts with the public address** (Settings, Network and access). Left empty, it is the name the agent used, if it is allowed. Behind a proxy that replaces the `Host` header the memory takes the only allowed host name, and asks for the public address when there is none or more than one.
- **Paths are on the computer that runs the memory, and only an agent there may name them.** It can attach any file the server can reach and choose where an attachment is written. Whether an agent is there can only be told from its connection, and a tunnel or a proxy that adds no `X-Forwarded-For` looks the same. So this is on by itself only while nothing but that computer can connect: bound to localhost, no trusted proxy, no allowed host name. In any other setup such an agent gets a link too, unless you allow paths in Settings, Network and access. An agent elsewhere can still attach a file you put into the `inbox` folder inside the attachments folder on the server (Settings, Installation, shows where that is), by naming it `inbox/file.pdf`.
- **Agents get a path, or plain text, never the bytes.** An image base64-encoded into a conversation can cost more context than every record in the store put together, and usually the agent only needs to know the file exists. `memory_attachments(get=...)` writes it to `~/.cache/ai-memory/attachments` and hands back the path. That copy is not encrypted, so only the account running the memory can read it, and it is removed after a day (at the next start or the next read-out). An agent on another computer has no use for that path: it gets the text of a text file up to 100,000 characters in the answer, and no copy is written on the server.
- **An agent on another computer fetches any other file over a one-time link.** For a picture, a PDF or a longer text `memory_attachments(get=...)` answers with a link and a `curl` command that saves the file on the agent's computer, under a name the memory chose: the name of an attachment comes from whoever added it and has no place in a command. The rules are those of the upload link: once, 10 minutes, this one attachment, and the right to read is checked again when the link is used. It works only from the IP address the agent has; the switch that loosens this for uploads does not apply. Whoever has the link before the agent uses it, and comes from the same address, gets the file, so it does not belong in a chat or a ticket. The file comes as plain bytes, so a browser shows or runs nothing. An agent that cannot run commands cannot use the link; for it there is the admin web.
- **Attachments inherit the record's visibility.** There is no separate ACL: a file that outlived its record's `share` restriction, or the record's deletion, would be a hole in the per-record permissions. Deleting a record deletes its files; **a move re-points them first**, or promoting a record to `shared` would silently throw its diagram away.
- **Downloads are always `Content-Disposition: attachment` with `nosniff`.** An attachment is arbitrary user-supplied content; rendering an uploaded `.html` or `.svg` inline would run script in the admin session's origin.

Default cap is 25 MB per file (`AI_MEMORY_MAX_ATTACHMENT_MB`), for agents and for the admin web. Remember the store is copied whole by every backup, 14 copies deep, over SMB — a few hundred MB of photos is fine, a video library is not.

## Backup

The whole memory is one encrypted file, so a backup is a copy of that file — and because it is encrypted, **the destination does not have to be trusted**. No passphrase is needed to make one, which is what lets it run unattended from a timer while the server holds the key in RAM.

```bash
python -m ai_memory.features.backup --dest /mnt/backup/ai-memory --keep 14
python -m ai_memory.features.backup --json          # machine-readable, for a UI or a status check
```

Two things it does that a `cp` does not:

- **A consistent snapshot of a live database.** The store runs in WAL mode; a plain copy can capture a torn state that looks fine and refuses to open later. This uses SQLite's backup API. The source is opened read-write on purpose — a read-only connection cannot attach to the WAL index and would silently produce a backup **missing the newest records**.
- **Verify before publishing.** The copy is made and checked locally (opens, `PRAGMA integrity_check`, has records, and still carries the wrapped master key), then moved to the destination under a temporary name and renamed. An interrupted transfer leaves a `.part` file, never a truncated backup that looks legitimate. If the destination is missing or read-only — usually an unmounted NAS — it fails loudly instead of writing to the local disk under the mount point.

**Scheduling it is in the admin web, not in systemd** (since 1.0.0): *Settings* →
destination folder, interval, how many copies to keep, plus a button to export now. It runs
identically on Linux and Windows, which a systemd timer plus Task Scheduler never would —
one job done by two mechanisms differs exactly where a user can least cope with it.

One behavioural difference worth knowing, because it is a real trade: the schedule lives
inside the admin web, which only exists once the passphrase has been typed. A missed window
is caught up (it measures from the last successful export, not a wall-clock slot) but only
after the memory is next unlocked. A day the memory is never started is a day with no
backup. The old systemd timer needed no passphrase and did not have that property.

**A backup that stopped is warned about, not waited for.** Every page of the admin web
carries a banner once the last successful export is older than twice the configured
interval (never less than two days), and `memory_lint` returns the same state in a
`backup` field, so an agent asked to check the memory's health sees it too. Silent when no
export is configured — warning about a backup nobody asked for is how a real warning gets
ignored later.

**The passphrase is not in the backup.** That is the design — the file is unreadable without it — but it means a lost passphrase makes every copy permanently useless. Keep it somewhere that is not this machine.

### Importing a backup (since 1.5.0)

*Settings* → **Import a backup…** opens a dialog: choose the file (a scheduled export, a
copy made by `ai_memory.features.backup`, or `memory.db` from another installation), type the passphrase that
memory had when the copy was made (leave it empty if it is the same as now) and this
memory's passphrase. The file is checked on a staged copy — integrity, the wrapped key,
the passphrase — and the dialog shows what is inside: records, attachments, namespaces,
agents, last change. Nothing has changed at that point. **Replace this memory** does it.

- **It replaces, it does not merge.** Records, history, attachments, vectors, tags,
  agents with their API keys and the AI instructions all come from the file. Agents whose
  keys exist only in the current memory stop working.
- **The passphrase stays the same.** The file's data key is re-wrapped with this memory's
  passphrase, so a Docker secret or a passphrase remembered in the OS credential store
  keeps working after the import.
- **Network, HTTPS and export settings stay as they are on this machine** — they describe
  the machine, and a file from another one could lock the admin web out.
- **The current memory is saved first**, to `backups/before-restore-<time>.db` in the data
  folder. That file can be imported the same way to undo the import.
- **No restart.** The running server switches to the imported memory at once; files up to
  512 MB.

Without the admin web, with the memory stopped:

```bash
ai-memory stop
ai-memory-manage restore /path/to/memory-20261114-0300.db
ai-memory start
```

## Semantic layer (optional)
Duplicate detection and search-by-meaning run a small embedding model
(**paraphrase-multilingual-MiniLM-L12-v2**, ONNX) **inside this application** — no LM
Studio, no cloud, no GPU. One forward pass per record, not token-by-token generation, so
it is fast on weak hardware.

**Multilingual since 1.1.0, and the reason was a measurement.** The previous model was
English-only, while the case that actually arises here is asking in one language about
records written in another. Five queries against real record texts: the old model got 4/5
with Czech scores of 0.144–0.421, the new one 5/5 with 0.487–0.610 — and scores a Czech
question against its English answer at 0.821. Search was quietly useless in the language
it was being used in, and a wrong hit looks exactly like a right one. The cost is size:
**449 MB against 87 MB**, downloaded once.

**Changing the model invalidates the index, deliberately.** Every stored vector records
which model produced it, and search REFUSES vectors from any other model rather than
ranking them: two models give 384 numbers each with no shared meaning, so comparing them
returns confident nonsense. `ai-memory-manage embed` reports how many are waiting; `--index`
rebuilds them, no `--force` needed.

```bash
pip install -e '.[semantic]'
ai-memory-manage embed --setup     # downloads the model — the ONLY command here that uses the network
ai-memory-manage embed --index     # embed new and changed records
ai-memory-manage embed --overlaps  # records that cover the same ground (default threshold 0.65)
ai-memory-manage embed             # status: model present, and does it work? how much is indexed?
```

The download is a deliberate, user-run step. **Nothing else in this project opens an outbound connection, except the update check if you turn it on** (see *Update check*) — the server only listens on `127.0.0.1`, and with the model absent the semantic tools return an instruction instead of failing, while everything else keeps working.

**The whole record is searched (since 1.12).** Each record has one vector for its beginning, used for look-alikes, and one for each piece of its text of up to 900 characters, cut at headings and paragraphs. A record counts as its best piece, minus a little for having many: without that, long records push out the right ones. The server renews the vectors in the background after every change and computes only the pieces that changed. After an update to 1.12 it goes through all records once; on a slow machine that can take a while, and searching works meanwhile.

**Both searches as one.** `memory_search` gives a record points for its place in the word search and in the meaning search and adds them up. The word search counts for as much as there are words of the question in the records, because a question in another language matches only words that happen to look the same. On 44 questions in Czech and English over 66 public texts, the right record was among the first ten for 39 of them, against 5 for the word search and 36 for the meaning search of 1.11. A single word, an address, a path or an entity id is looked up by words only.

**Very long records (since 1.13).** The word search counts a record as its best section, and a longer section in pieces of 400 words. A rare word that stands in a record, such as the name of a product, gives that record more points even when the rest of the question is in another language. The same 44 questions were asked over 615 records made from the same texts, the three longest of them with 58,000 to 154,000 characters: the right record was among the first ten for 34 of them, against 15 in 1.12.0. With records of ordinary length the results stayed about the same.

**Asking in another language.** The records do not have to be in the language of the question. Its authors trained the model on more than 50 languages. Measured with the same 16 questions in seven languages over 66 texts in English, the right record came up this often:

| Language of the question | First | Among the first ten |
| --- | --- | --- |
| English | 10 | 15 |
| French | 12 | 15 |
| German | 10 | 15 |
| Spanish | 10 | 16 |
| Italian | 8 | 15 |
| Czech | 6 | 13 |
| Polish | 6 | 15 |

This is a small test, good for seeing that a language works, not for ranking the languages. Records written in other languages than English were not measured. Without the model only the word search is left, and that does not translate.

Three design points worth knowing:
- **The word index lives in memory only.** A list of words beside an encrypted store would give the content away. It is built after unlocking, and it counts only the records the asking agent may read, so a score does not tell how many hidden records use a word.
- **Vectors are encrypted like the payloads.** An embedding is partially invertible, so a plaintext vector table beside an encrypted store would quietly undo the encryption. Per-record `share` restrictions reach the vectors too — a hidden record must not reappear as a similarity hit.
- **Staleness is a hash of the embedded text, not a timestamp.** Timestamps here have second resolution, so an edit landing in the same second as the indexing pass used to slip through and leave a vector describing text that no longer existed.

MCP tools: `memory_search`, `memory_search(like=...)` for what else covers the ground of one record, `memory_lint(overlaps=true)` for pairs.

## Tests
```bash
python tests/test_store.py   # the encrypted store: CRUD, cross-agent, history/revert, auth/ACL, no plaintext on disk
python tests/test_tags.py    # the tag taxonomy: registry, enforced approval, filtering, rename/delete
python tests/test_share.py   # per-record permissions: hidden from read/list/search/history/audit, user-only
python tests/test_lint.py    # hygiene checks: finds real problems, invents none, never writes
python tests/test_verify.py  # the verification stamp: cleared by an edit, and the staleness check built on it
python tests/test_semantic.py # embeddings: encrypted vectors, incremental indexing, share respected
                        # (skips itself when the optional model is absent)
python tests/test_download.py # model download: resume, a server ignoring Range, a dead server
python tests/test_index.py   # the handshake index, ACL on the index and the audit, delete/move/audit
python tests/test_instructions.py   # editable AI instructions: defaults, limits, per-agent addendum, live change
python tests/test_handshake_budget.py   # what a client keeps of the handshake: order, the 4,096 limit, the index
python tests/test_updates.py        # update check: off by default, banner, agent notice, hostile answers
python tests/test_skill.py   # the served skill: fits the tools, reaches a client over HTTP
python tests/test_http.py    # e2e over HTTP: 401 without a key, ACL enforced
python tests/test_web.py     # the admin web: login, permission matrix, filtering, editing, tag admin, CSRF
```

## Roadmap
- **A curator that judges, not just measures** — summarising records that have grown unwieldy, and spotting two records that contradict each other. Needs a generative model; the deterministic and embedding layers deliberately do not.
