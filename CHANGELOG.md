# Changelog

All notable changes to Ailurus Memory (`ai-memory`). Versions follow
[semantic versioning](https://semver.org/). Releases before 1.2.0 were published from a
private repository; their entries are summaries of its history.

## [Unreleased]

## [1.15.0] — 2027-01-01

### Added
- An agent on another computer can read any attachment: for a picture, a PDF or a text over
  100,000 characters `get` answers with a one-time link and the command that fetches the file.
  The link is valid for 10 minutes, for that one attachment, and only from the agent's own
  address; the right to read is checked again when it is used.

### Changed
- One agent can run two transfers of attachments at once, all together four. It was two for all,
  so one agent could hold up the others.
- `$` and the backtick in the names of new attachments become `_`: a shell runs what they start
  even inside double quotes.

## [1.14.0] — 2027-01-01

### Security
- The admin web behind a reverse proxy on the SAME machine was open to every visitor of that
  proxy: the connection comes from 127.0.0.1, and that got in before the list of allowed
  addresses was looked at. The master passphrase was still needed. The list now applies to
  them. If the proxy is not among the trusted proxies, the admin web refuses and says what to
  set. A proxy that sends no forwarding header at all cannot be recognised: check that yours
  sends `X-Forwarded-For` (nginx does not by itself). A memory without a proxy, or with one on
  another machine, was not affected. The list of addresses for MCP had the same gap.
- An agent counted as running on the memory's own machine, and could attach and overwrite files
  by path, when it came through a tunnel or a proxy that adds no forwarding header. Paths are
  now accepted by themselves only while nothing but that machine can connect. For any other
  setup there is a switch in Settings, Network and access. **If an agent on the server uses
  paths and the memory is reachable from the network, turn it on after the update**; without it
  the agent gets an upload link.

### Added
- An agent on another computer can attach a file: `memory_attachments(add=...)` answers with a
  one-time link and the command that sends the file. The link is valid for 10 minutes, for one
  file and one record, and from the agent's own address. The agent's key is not in it.
- An agent on another computer can read a text attachment: `get` returns its text, up to
  100,000 characters, and no longer leaves a decrypted copy on the server for it.
- Settings, Network and access: the public address those links start with.

### Changed
- A file in the `inbox` folder on the server is attached as `inbox/file.pdf` or by its full path.
  A bare `file.pdf` is now a file on the agent's own computer.
- The names of new attachments are cleaned: no path, no invisible characters, none that Windows
  refuses.

### Fixed
- The upload form of the admin web keeps to the size limit for attachments
  (`AI_MEMORY_MAX_ATTACHMENT_MB`, 25 MB). It took a file of any size.
- An attachment with a letter outside Latin-1 in its name, such as "ř", can be downloaded from the
  admin web. It ended in an error 500.
- The folders beside the list of records show an arrow instead of "b8".
- Search by meaning works again in a new installation from source (`install.sh --semantic` or
  pip). It installed `tokenizers` 1.0, which has another interface, and search went by words only
  without saying so. The version is now held below 1.0. To repair an existing installation:
  `pip install 'tokenizers<1'`. The container is not affected.
- A model for search by meaning that is installed but does not work is no longer silent. The
  search still goes on by words; the reason is now in the log (once), on the overview and the
  search page of the admin web, and `ai-memory-manage embed` tries the model and says whether it
  works. The search page ended in an error 500 in that case.
- Saving a record in the admin web keeps its line ends. The browser sends CR LF and it was stored
  like that, so `memory_edit` did not find text over several lines. It now finds it in records
  saved by an older version too, and an edit stores them with plain line ends again. Saving
  without a change makes no new version.
- "Export now" without a folder says that no folder is set.
- One record whose data in the file is damaged no longer takes the whole memory down.
  `memory_list`, `memory_search`, `memory_lint`, `memory_tags`, writing a record with a tag and
  most pages of the admin web failed without saying why. The record is now left out, the server
  log says which row it is (once), and `memory_lint`, `ai-memory-manage lint` and the upkeep page
  have a finding `damaged` for it. Reading the record says that it cannot be decrypted, and
  `memory_revert` brings back the newest version in its history that can be read. It is not
  overwritten by mistake, and agents that may not see it learn nothing about it. Renaming or
  deleting a whole namespace still stops at such a record and now says so.
- Error pages of the admin web that showed only a name in quotes say what is wrong, and each one
  after an expired form has a link back.

## [1.13.0] — 2026-12-31

### Added
- **The server offers a skill, `memory-curation`:** how to write a record other agents can use.
  Clients that load skills over MCP, such as Claude Code, find it on their own; for the others it
  is a plain Markdown file. A test keeps it in step with the tools of each version.

### Changed
- The `mcp` library must be 2.4 or newer. With an older one the server still starts and offers
  no skill.

### Removed
- The seven tool names merged into other tools in 1.12 (`memory_verify`,
  `memory_semantic_search`, `memory_similar`, `memory_overlaps`, `memory_attach`,
  `memory_attachment_get`, `memory_detach`) no longer answer. The user guide has a table of
  what replaces them. Start a new session of your agent after the update.

### Fixed
- **Search finds the answer in very long records again.** 1.12.0 scored a record as a whole, so
  one of 100,000 characters lost to short ones even when it was the only one with the answer. A
  record now counts as its best section. Measured on 44 questions over 615 records, three of
  them very long: the right one is among the first ten for 34 instead of 15.
- A rare word of the question that stands in a record, such as the name of a product, counts for
  more in `memory_search`, also when the rest of the question is in another language than the
  records.

## [1.12.0] — 2026-12-30

### Added
- The admin web speaks German, French, Polish, Spanish and Italian besides English and Czech.
  Choose the language in the header. The new translations were made with AI and no native
  speaker has checked them yet; corrections are welcome in Issues.
- **`memory_update` can change a part of a record.** `section="Status"` replaces one section,
  `append=true` adds to a section or to the end. An agent no longer sends the whole record
  back to change one paragraph.
- `memory_read` returns `rev`, a short mark of the text. Passed back as `if_rev`, it stops an
  update from overwriting what somebody else changed in the meantime.
- The first five search hits say where in the record they were found: the section and the text
  around the place (`match`; `excerpt` sets its length, 0 turns it off).
- `memory_read(section=..., brief=true)` leaves out the list of headings and the text above the
  first one, for the second and later sections of the same record.
- **Try a search** in the admin web shows what an agent finds for a question, in what order and
  why, for all records or as one of your agents.
- The preview of an older version can show what that version changed and what has changed since.
- Tools that only read are marked as such, so a client can stop asking before each search.
- **Agents, Tool use** in the admin web shows how often each agent calls each tool. Only numbers
  are kept, no questions and no record names.
- `memory_update` and `memory_edit` take `verified=true` for a record that was checked against
  reality. `memory_read` points out records nobody has changed or confirmed for 30 days.
- The reply to a write names existing records the text mentions without a link, and says when
  the description is longer than 300 characters.

### Changed
- **Ailurus Memory is now free software under the GNU General Public License, version 3 or
  later.** Commercial use no longer needs a permission. Versions up to 1.11.0 stay under
  PolyForm Noncommercial 1.0.0. The licences of bundled software are listed in `NOTICE.md`.
- **Word search ranks properly.** Accents do not matter, a long record no longer wins because it
  is long, and an address, a path or an entity id is matched as a whole. The index is kept in
  memory only; nothing about it is written to disk.
- **Search by meaning covers the whole record**, not just its beginning. After the update the
  program computes the missing vectors in the background; until it is done, long records are
  found by their beginning as before.
- **The graph of more than 60 records is sorted into groups** by links, names and tags. Each
  group has a box with a title; a click zooms in, Esc goes back. Links between groups show only
  for the record under the pointer. The colour of a dot is the type of the record.
- **16 MCP tools instead of 23.** `memory_verify`, `memory_semantic_search`, `memory_similar`,
  `memory_overlaps`, `memory_attach`, `memory_attachment_get` and `memory_detach` became options
  of other tools (table in the user guide). They still answer when called by name and will be
  removed in 1.13.
- `memory_list` returns only names, per namespace, when more than 100 records fit. With
  `details=true` it returns the descriptions, 100 records at a time.
- `memory_search` joins both searches when the meaning model is installed. `found_by` in a hit
  says which one found it. `score` has a different scale than before.
- A question may be in another language than the records. Checked for English, Czech, German,
  French, Polish, Spanish and Italian; the numbers are in the user guide.

### Fixed
- Search by meaning used the old text of a record after `memory_edit`, `memory_revert` and
  changes in the admin web, and did not know a moved record at all. Vectors are now renewed
  after every change.
- Records an agent may not read no longer use up the `limit` of its search.
- The graph no longer shrinks into a small clump in the middle after it opens, and the names of
  records do not cover each other.
- The menu and the headings of the admin web no longer jump sideways between pages, for example
  from All records to Namespaces.

## [1.11.0] — 2026-12-30

### Added
- **Records link to each other in the admin web.** `[[name]]`, `[[namespace/name]]` and
  `[[name|other text]]` in a record are clickable, and every record lists the records that
  link to it.
- **A graph of the records and their links** (Memory, Graph), and a small one on the page of
  each record.
- **A better editor:** a toolbar, a preview beside the text, and suggestions of record names
  after typing `[[`.
- An older version of a record can be looked at before it is restored.
- Tags with a slash (`home/network`) are shown as folders beside the list of records.
- Two MCP tools, 23 in total: `get_backlinks` (what links to a record) and
  `get_graph_neighborhood` (what is around it). They show only records the agent may read.
- Upkeep reports a link that fits records in several namespaces, apart from links that lead
  nowhere.

Links are worked out when they are needed; nothing about them is stored in clear text.

### Changed
- Container: `filelock` 4.3.0 and `opentelemetry-api` 1.45.2, which fix published
  vulnerabilities.

### Security
- **Attachments that agents read out no longer stay on the disk.** `memory_attachment_get`
  wrote a decrypted copy that nothing removed, and other accounts on the computer could
  read it. The copy is now readable only by the account running the memory and is removed
  after a day, at the next start or read-out. Copies left by older versions go the same way.
  A program running under another account has to use `save_to`.
- An agent that lost access to a namespace could see names from it in upkeep hints for up
  to five minutes.
- The clear-text table `memory_links`, written by development builds of the link graph, is
  removed when the memory is opened.

## [1.10.0] — 2026-12-24

### Added
- **Namespaces can be renamed and deleted in the admin web** (Memory, Namespaces). A rename
  moves the records with their history, attachments, permissions and read counters, and
  corrects `[[namespace/name]]` links, reminders and the onboarding record. It never merges
  two namespaces. Deleting asks for the name to be typed. The whole memory is saved to a
  file first in both cases. `shared` cannot be renamed or deleted, and agents have no tool
  for either.
- **Deleted records can be looked at and restored in the admin web** (Memory, Deleted), one
  or many at once. A restored record keeps its history and the agents it was limited to;
  attachments do not come back.
- Several pairs of similar records can be ticked and left as they are in one step.
- Light, dark or system colours, chosen in the header. The choice and the language are now
  remembered for a year instead of until the end of the session.

### Changed
- The admin web is arranged in five sections: Overview, Memory (records, namespaces, tags),
  Agents (keys and permissions, AI instructions), Upkeep (problems found, reminders) and
  Settings, which is grouped. The overview shows the state of the memory and recent changes.
- A neutral grey palette, and only the main button of a form is filled.
- Upkeep lists two similar records once instead of once from each side, and one decision
  closes both. Decisions already made about similar records may have to be made again.
- Upkeep asks about two similar records from a similarity of 0.80, up from 0.70, which on a
  memory of 300 records meant hundreds of pairs about related but different things.
  `memory_overlaps` still looks from 0.65.
- Restoring an older version keeps the record's original author and creation date, and no
  longer fails when the record was the last one with its tag.
- Rotating an agent's key asks first, because the old key stops working at once.

### Security
- **A namespace permission could be missed because of how the name was written.** Records
  are stored under a simplified name (`Claude - MAC` becomes `claude-mac`), but
  permissions were compared as typed. An agent with `none` on `work` could still read, and
  with a writable default also write, by asking for `Work`; a permission set on a name
  with capitals, spaces or accents had no effect at all. Names are now compared in one
  form everywhere, also for permissions already stored and for restored backups. **After
  updating, permissions that were silently ignored start to apply, so check the matrix on
  the Agents page.** Where two spellings of one namespace had different permissions, the
  stricter one is kept.
- **Deleting a record restricted to some agents opened it to the others.** Its old versions
  became readable through `memory_history`, its name and description through
  `memory_audit`, and `memory_revert` brought it back without the restriction. The last
  version now decides who may see a deleted record, and a restored one keeps its
  restriction, also when somebody has used the name again in the meantime.
- `memory_move` could overwrite a restricted record the agent cannot see, and moving a
  record onto itself deleted it. A move onto any existing record is now refused; merge the
  two with `memory_update` instead.
- `memory_history` and `memory_revert` answered differently for a hidden record than for a
  name never used, the trace of a removed reminder showed its name to agents it was hidden
  from, and an agent could close an upkeep item about a record it cannot see.
- `memory_similar`, `memory_overlaps` and the look-alikes reported by `memory_write` named
  records from namespaces the agent has no access to, and `memory_tags` listed their tags.
- **An agent on another computer could copy and overwrite files on the server** through
  `memory_attach` and `memory_attachment_get`, wherever the server's account can reach.
  From another machine, files can now only be attached from the `inbox` folder inside the
  attachments folder, and `save_to` is refused. Nothing changes for agents that connect
  from the same computer directly (`127.0.0.1`). An agent that comes through a proxy or
  into a container counts as another computer, also when it runs on this one. **If a
  reverse proxy runs on the same computer as the memory, list it under Settings, Network,
  trusted proxies**, so that agents behind it are not taken for local ones.

### Fixed
- Agents were told only "Error executing tool" when a call was refused, without the reason:
  an unknown tag, no permission, a record that does not exist. They now get the message.
- The permission matrix showed an agent's own namespace twice when the agent's name had a
  capital letter or a space.
- **The backup command in the Docker guide did not work.** It called `/app/backup.py`,
  which is not in the image; it is `python -m ai_memory.features.backup`. **If you have a
  timer or a cron job built on the old line, change it and check that a copy really
  arrives: it has not been backing up.**
- **`./packaging/install.sh` stopped at the service step**, because it called `cli.py` in
  the root of the checkout. It now runs `python -m ai_memory.cli`.
- Other commands left over from before 1.2.0 in the user guide and the Windows testing
  notes.
- **A backup with `--keep 0` deleted the copy it had just made and reported success**, and
  a negative number deleted every copy. A value below 1, also from
  `AI_MEMORY_BACKUP_KEEP`, is now refused before anything is written or removed.
- **Removing old backups could delete the copy just made** when the folder held another
  `memory-*.db` file, such as `memory-before-upgrade.db`. Only files named the way the
  backup names them are now counted and deleted, the new copy is never removed, and copies
  dated later than it are left alone.
- Two backups made in the same second could delete each other's copy, with `--keep 1`
  leaving none. Removing old backups also no longer deletes your own files named like
  `memory-<time>.db-something`; only `-wal`, `-shm` and `-journal` go with a removed copy.
- **Two backups made in the same second wrote to one temporary file.** If one of them then
  failed, the other could report success for a truncated copy and remove the older ones.
  Each run now writes to its own file and gets its own name. Files ending `_00` or `_001`
  are no longer taken for backups and removed: the backup never names a file like that.
- An `AI_MEMORY_BACKUP_KEEP` that is empty or not a number ended in a traceback, also when
  starting the admin web. The backup command now says what is wrong.
- `./packaging/install.sh` run from the folder of another checkout executed that
  checkout's code; it now calls the installed `ai-memory`.
- `./packaging/install.sh --uninstall` also removes the tray indicator's autostart entry
  and the icons.
- **The service did not start from a folder whose path contains a space.** The systemd
  unit and the desktop entries now quote their paths; run `ai-memory install-service`
  again if yours is such a folder.

## [1.9.1] — 2026-12-21

Version 1.9.0 was published as a container image only: its macOS build failed at the
signature, so that version has no downloads. **1.9.1 brings the downloads: the Windows
installer, the portable archives and, for the first time, the macOS disk image.** The 1.9.0
changes below apply to it as well; the program itself is unchanged.

### Added
- **Ailurus Memory for macOS** (first available here; announced in 1.9.0). A menu-bar app
  in a disk image (`ailurus-memory-<version>-macos.dmg`, Apple Silicon, macOS 13 or newer),
  signed with a permanent self-made certificate so that every version carries the same
  designated requirement, with updates through Sparkle (`appcast.xml`) and an optional start
  at login. See [docs/install/macos.md](docs/install/macos.md).

### Fixed
- **macOS: the release signature.** The temporary keychain that holds the release
  certificate was not in the keychain search list, so `codesign` could not find the
  identity ("The specified item could not be found in the keychain"). It is now put first in
  the list for the time of the signing, and the list is put back exactly as it was
  afterwards, also after an error.
- **macOS: making the disk image survives `hdiutil: Resource busy`.** That error appears
  now and then on the GitHub runners; `hdiutil create` and `detach` are now tried up to five
  times with growing pauses, and any other error still stops at once.

### Changed
- **macOS: the signing is a script, and a trial run runs it.** The release workflow's
  signing and the update feed moved from workflow steps into `packaging/sign_release_macos.sh`
  and `packaging/make_appcast_macos.sh`; a failure names the step it happened in. A manual
  run of the workflow now signs the app with the same script, using a throw-away certificate
  of the same name made in the job, and checks the update feed with a throw-away key. It has
  no access to any secret and publishes and keeps nothing.

## [1.9.0] — 2026-12-21

### Added
- **macOS: a permanent signing certificate.** [docs/development/macos-signing.md](docs/development/macos-signing.md)
  tells how to make the self-signed code-signing certificate and put it into the release
  secrets; `build_macos.sh` signs with `AILURUS_SIGN_IDENTITY` (ad hoc without it), so
  that every version carries the same designated requirement. macOS still asks once after
  each update for access to a passphrase saved in the Keychain.
- **macOS: documentation.** [docs/install/macos.md](docs/install/macos.md) covers the
  disk image, the first start (*Privacy & Security* → *Open Anyway*), the menu bar,
  updates and removal; the README and the user guide link to it. Apple Silicon only,
  macOS 13 or newer, tested on macOS 27.
- **macOS: release build.** The release workflow builds the app on a macOS runner, runs the
  whole test suite there, signs it with the release certificate in a separate job, and
  attaches `ailurus-memory-<version>-macos.dmg` (listed in `SHA256SUMS`) and Sparkle's
  `appcast.xml` to the release. The release stops when the update
  signature does not belong to the public key built into the app.
- **macOS: start at login.** A switch in the menu-bar menu and in Settings → Autostart
  (off by default) writes a LaunchAgent in `~/Library/LaunchAgents`, and only when the
  app runs from Applications. The menu also opens the log folder.

### Fixed
- **The admin web shows every stored time in local time.** The record page printed
  `created` as a raw UTC timestamp (`2026-12-11T13:53`) right next to `last … at` in
  local time (`14:53`). The time a record was checked, and the dates an agent and an
  attachment were created, were raw UTC too, so near midnight they could show the wrong
  day.

## [1.8.0] — 2026-12-09

### Changed
- **The connection instructions fit what clients keep.** Claude Code passes at most
  4,096 characters of a server's instructions to the model and cuts the rest. Since
  1.7.0 made the instructions arrive in Claude Code at all, that cut fell in the middle
  of the upkeep notice and the index never arrived. Now the blocks go in the order of
  what may be lost: due reminders, the onboarding pointer, the general text, the upkeep
  notice, the update notice, one index line with the record count per namespace, and
  the record names last. With the built-in default text and every optional block
  switched on, everything through the index line ends inside the limit
  (`tests/test_handshake_budget.py`). The names are the part a client may cut, and the
  index line says that `memory_list` has them all.
- **The built-in default instructions are shorter** (3,479 → 2,208 characters) and the
  SECURITY paragraph moved up, directly behind the opening line. What was removed is
  what the tool descriptions already say (outline and section reads, the description
  limit, how tags are approved). The SECURITY paragraph itself is unchanged. If you
  saved your own text on the *AI instructions* page, it is kept as it is; the page
  shows the new default next to it.
- **The upkeep notice is two sentences**; the full explanation of `safe`, `ask_user` and
  `note` moved into the `memory_lint` tool description, which every client delivers
  whole.
- The index header changed from `INDEX (N records)` to
  `INDEX: N records (namespace count, ...)`.
- *AI instructions* → *Preview* shows how many characters that agent receives and
  warns near the limit. The guarantee above cannot cover a text you wrote yourself or a
  long per-agent addendum.

### Added
- **Onboarding record** (*AI instructions* → *Onboarding record*, empty by default):
  name one record, as `namespace/name`, that a new agent or an agent told to set itself
  up should read first. The server then says so at the very top of the instructions,
  for every agent that can read that record. It is a setting on purpose and no naming
  convention: a record never becomes an instruction because somebody was able to write
  it. Keep the record in a namespace only agents you trust can write.

### Fixed
- **The index dropped every namespace from the first one that was too long.** A
  namespace whose names did not fit into the index budget (6,000 characters) ended the
  list, so it and all namespaces after it were missing; on a store with a large
  `shared` namespace the index showed 16 names of 272. Each namespace now gets a fair
  share of the budget and a long one is shortened with a `(+N more)` note.

## [1.7.0] — 2026-12-09

### Added
- **The timeline: `memory_audit` says what changed and why.** Each row now carries
  `changed` (the `##` sections that differ from the previous version, `new` for a first
  write, `+ Title` / `- Title` for a section added or removed, plus `description`,
  `tags`, `type`) and `chars` (the size difference). Nothing new is stored for it: the
  history table has always kept every version, the difference is worked out on read.
- **`memory_audit(group="day")`** folds the rows into one entry per day and record, with
  the number of saves, who, what changed and the notes in order. It answers "what did
  we do last week". `limit` defaults to 500 saves when grouped.
- **`note` on `memory_write`, `memory_update` and `memory_edit`**: one optional
  sentence on why the change was made, like a commit message. It is kept with that
  version, shown by `memory_audit` and `memory_history`, and in the record's history
  in the admin web. Cut at 300 characters.
- **Reminders** (off by default, *Settings* → *Reminders*): the memory can bring
  something up later by itself. A reminder is a record of type `reminder` with a `due`
  date, an `about` list of records it concerns, or both. Agents create one with
  `memory_write(..., due=..., about=[...])` and finish it with
  `memory_update(..., done=true)`. No new tool.
  - A due reminder is put at the **head** of the instructions every agent receives on
    connect (at most 5 lines, 600 characters), filtered by what that agent may read.
    At the head because clients cut long instructions; Claude Code stops at 4,096
    characters.
  - One with `about` comes back in a `reminders` list when a record it names is read or
    written.
  - A finished reminder stays findable (`memory_list(type="reminder")`, search) and is
    removed for good, history included, after a retention period (180 days by default,
    0 keeps them for ever). The timeline keeps one `purge` row.
  - Due reminders also ride on tool responses, as `reminders_due` on `memory_read`,
    `memory_write`, `memory_update`, `memory_edit` and `memory_semantic_search`: each
    one at most once every 6 hours per agent, and again when its date changes. This is
    the route for clients that do not show server instructions to the model, and for
    what becomes due while a connection stays open. Each item names who wrote it.
  - `due` also takes `today`, `tomorrow`, `+3d`, `+2w`, counted from the server's date.
    The reply to a write carries `reminder_status`: what the server made of the date,
    its own current time, and a warning when the date is already past.
  - **Time zone setting** (*Settings* → *Reminders*): decides when a bare date becomes
    due and how the timeline splits days. Empty keeps the operating system's zone,
    which is UTC in the Docker image. New dependency: `tzdata`.
  - A reminder is not an alarm: it comes up the next time an agent uses the memory.
  - A new page `/reminders` in the admin web lists open and archived reminders.
  - `memory_lint` reports a reminder that can never be delivered (`reminder-invalid`,
    `reminder-orphan`) and one overdue for 30 days (`reminder-overdue`); a due line
    that old asks the agent to check with the user whether to drop it.

### Changed
- `memory_audit` applies the caller's readable namespaces inside the query, so a busy
  namespace the caller cannot read no longer uses up the limit. The history table has
  an index for the "previous version" lookup.
- An existing record of another type cannot be turned into a reminder: finished
  reminders are purged with their history, and a knowledge record must never get onto
  that path. Give the reminder its own name and point at the record with `about`.
- Reminders are left out of the lint checks meant for knowledge records (tags,
  verification, unread, headings).

### Fixed
- **The index and every notice now reach clients that use `server/discover`.** Newer
  clients (Claude Code 2.1.340 among them) take the server instructions from
  `server/discover` instead of the `initialize` result. Only the latter was built per
  connection, so those clients received the built-in text and nothing else: no index of
  record names, no upkeep or update notice, not the owner's edited instructions, no
  per-agent addendum. It looked like the client cutting the text. Both routes are
  dynamic now. Note that such a client then applies its own length limit (Claude Code:
  4,096 characters), so on a large memory the index is still cut.

### Compatibility
- Every new parameter is optional and every existing response field is unchanged, so
  clients that call the tools with hand-built requests keep working. A record's summary
  gains a `reminder` key only when the record is a reminder.

## [1.6.3] — 2026-12-07

### Added
- **`memory_lint` flags overgrown descriptions** (`long-description`, hygiene). A
  description comes back with every search hit and list entry, so its length is paid on
  every lookup. Agents kept appending news to it on each update until some reached
  4,000+ characters. Anything over 400 characters is now flagged, with a hint to rewrite
  it to under ~300 (what the subject is, its current state, where to read on) and move
  the history into the body under a `##` heading. With upkeep on, it is a `safe` fix the
  agent does on its own.

### Changed
- The server instructions and the `memory_write` / `memory_update` tool descriptions now
  tell agents to keep descriptions under ~300 characters and to rewrite them on an
  update instead of appending to them.

## [1.6.2] — 2026-11-17

### Changed
- **The memory list fits the page.** One long path or URL in a description used to
  push the table past the right edge. The list now has four columns — name (with its
  namespace in front), description clamped to two lines, tags, updated — and a wider
  page. Type, visibility, size and the last check moved into the row's detail (▸);
  a 🔒, ⚠ or ⏳ beside the name flags narrowed sharing, a record past the full-read
  limit and an old verification.

## [1.6.1] — 2026-11-17

### Added
- **Memory upkeep by the agents** (*Settings*, off by default). With it on, a record an
  agent reads or writes comes back with an `upkeep` list of the problems found in it,
  each marked `safe` (the agent fixes it on its own: broken links with an obvious
  target, missing tags or description, missing headings), `ask_user` (one subject or
  two, still true, delete — raised only when the user brings that subject up) or `note`.
  Agents record what they did with the new `resolve` parameter of `memory_lint`
  (`fixed`, `not_a_problem`, `user_said_keep`); decisions are stored encrypted, shared by
  all agents, and an agent can only decide about records it may write. The overview
  shows one line about it, and a page lists open items and decisions, where the owner
  can reopen or keep one. No new MCP tool.
- `memory_lint` findings carry an `id` and a `fix`, and decided items are left out
  (`dismissed` says how many).

## [1.6.0] — 2026-11-17

### Added
- **The memory list in the admin web is easier to read.** The tags column shows the
  tags themselves, each a link that filters the table. A new *size* column gives the
  length of each record and marks the ones past the full-read limit (where
  `memory_read` returns only the outline). *Checked* says how long ago a record was
  confirmed ("12 d ago"), with the date and who checked it on hover. Every column except
  the description sorts on a click on its header.

### Changed
- **Colours in the admin web follow one rule:** green = success, yellow = warning,
  red = error. Warnings that used to be red (a long-unverified record, a record hidden
  from every agent, the notice before importing a backup, the warnings on the AI
  instructions page) are now yellow.

### Fixed
- **`memory_lint` no longer reports healthy links as broken.** `[[namespace/name]]`
  links resolve, links inside backticks or code blocks are ignored, and so are
  placeholder words used when a record explains the link syntax (`[[link]]`). On a real
  memory every "broken link" it reported was one of these. A broken link now also
  carries `target` and, when one existing record is clearly meant, `suggestion`.
- **"Last export failed" was not shown in red** (it used a CSS class that did not exist).

## [1.5.0] — 2026-11-14

### Added
- **Import a backup from the admin web.** *Settings* → *Import a backup…* opens a dialog:
  choose a backup or export, type its passphrase, check what is inside, confirm. The
  file's content replaces the memory while it runs — no restart, no copying `memory.db`
  by hand. The passphrase stays the current one, network/HTTPS/export settings stay this
  machine's, and the memory as it was is saved to `backups/before-restore-<time>.db`
  first. The same from the command line: `ai-memory-manage restore <file>` (with the
  memory stopped).

## [1.4.1] — 2026-11-14

### Fixed
- **Settings was a 500 in the container image.** The Autostart section asked
  `systemctl` whether the service starts at login, and the image has no `systemctl`, so
  the whole Settings page failed. Without systemd the section now says that the
  container's restart policy decides, instead of crashing.

## [1.4.0] — 2026-11-14

### Added
- **Update check, off by default.** Settings → *Update check* asks GitHub once a day
  which version is the latest. When a newer one exists, the admin web shows a banner,
  and — unless switched off — every agent's instructions get an `UPDATE AVAILABLE`
  paragraph, so the AI you talk to mentions the new version once per session. Nothing is
  downloaded or installed. It is the only outbound connection the program opens; only a
  version number is taken from the answer, so it cannot be used to inject text into the
  agents' instructions.

## [1.3.0] — 2026-11-14

### Added
- **AI instructions in the admin web.** A new **AI instructions** page edits the text
  every agent receives on connect, which until now was fixed in the code. Everything is
  editable, the SECURITY paragraph included; the page warns while that paragraph is
  missing or changed. Each agent can also get its own **addendum**, sent to that agent
  only under `FOR YOU (<agent name>)`, and **Preview** shows exactly what an agent
  receives. Changes apply from each client's next connection, with no restart. The text
  is stored encrypted in the database, so it travels with backups. Until you save your
  own text the built-in default is used and follows new releases.

### Changed
- **The default instructions now say "one record = one subject".** Point 4 used to say
  only "prefer updating an existing record over creating a second one on the same topic",
  which one agent read as "put everything done on this machine into the machine's
  record", until that record reached 61 000 characters. It now asks for one record per
  device, project, problem or decision, a link from the machine record instead of a copy,
  a split at ~12k characters, and a short status above the first heading.

## [1.2.2] — 2026-10-26

The first release with the container image (`ghcr.io/tursithepanda/ailurus-memory`).
1.2.1's image build passed its tests but failed the workflow's last check, which still
imported the pre-package module names. No change to the program itself.

## [1.2.1] — 2026-10-26

First public release, as **Ailurus Memory**, under the PolyForm Noncommercial 1.0.0
licence. It carries everything listed under 1.2.0 below, plus: the code is one
`ai_memory` package (`core`, `server`, `web`, `features`, `desktop`) with packaging,
scripts and docs in their own folders; a one-page README with the full text in
`docs/user-guide.md`; a Portainer stack in the Docker guide; Windows test fixes.

## [1.2.0] — tagged, never released

The tag's builds failed on Windows-only test issues before a release was made; 1.2.1 is
the same work with those fixed.

The first public release, under the outside name **Ailurus Memory**. The command, the
data directories, the `AI_MEMORY_*` settings and the MCP server name stay `ai-memory`,
so existing installations and client registrations keep working without a migration.

### Changed
- **One process, one port, one origin.** The MCP server and the admin web run as one
  process on one port (default 8080): the admin web at `/`, MCP at `/mcp`. The memory is
  unlocked once, for both. The separate admin port (8081) is gone. MCP clients keep
  their `/mcp` URL and only need the port changed if it was not 8080; bookmarks of the
  admin web change to the main port.
- **New look.** The admin web has a refreshed design with the red panda logo, light and
  dark themes, and still no external fonts or scripts. The same logo is used for the
  tray, the favicon and the Windows icon.
- The release assets are named `ailurus-memory-<version>-…`.

### Added
- **Network settings in the admin web.** Bind address and port, allowed host names
  (DNS-rebinding protection for both MCP and the admin web), client IP allow-lists for
  the admin web and for MCP, and trusted reverse proxies. The admin allow-list is
  mandatory and cannot be set to "anywhere". Localhost is always allowed, so a typo
  cannot lock you out. `ai-memory network reset` returns to localhost-only.
- **Native TLS.** HTTPS without a proxy, with a generated self-signed certificate or your
  own uploaded one. Session cookies are `Secure` whenever TLS is on.
- **Docker image** for linux/amd64 and linux/arm64 on
  `ghcr.io/tursithepanda/ailurus-memory`: the embedding model built in, HTTPS by default,
  unlock from a Docker secret or interactively with `docker attach`, health check on
  `/healthz`, non-root. Signed with cosign (keyless), with an SBOM and build provenance.
  See [docs/install/docker.md](docs/install/docker.md).
- **Login throttling** in the admin web: repeated wrong passphrases are slowed down. An
  optional HTTPS-only session cookie (`AI_MEMORY_WEB_HTTPS_ONLY`).
- **Installation block** on the admin Settings page: which build is running and where
  its data lives.
- **Every release is built in CI**: Windows installer, Windows portable zip, Linux
  portable tar and `SHA256SUMS`, all attached to the GitHub Release.
- `SECURITY.md` (threat model, private vulnerability reporting), this changelog, and a
  `LICENSE` file: PolyForm Noncommercial 1.0.0 (free for personal and non-commercial use; commercial use only with the author's written permission).

## [1.1.1] — 2026-09-22

### Fixed
- Saving the autostart switch in the admin web returned a server error on every
  platform.
- The Windows CI workflow failed on its first run (test paths, the `status` exit code).

### Changed
- The README lists and describes all 21 MCP tools (it named 16).
- Test files moved into `tests/`.

## [1.1.0] — 2026-08-30

### Changed
- **Multilingual embedding model** (`paraphrase-multilingual-MiniLM-L12-v2`). Search by
  meaning now works across languages, for example a Czech query against English records.
  Existing vectors are marked stale and rebuilt with `ai-memory-manage embed --index`.
- Backups run when something changed, not only on a timer. The scheduled copy is
  optional, and a backup that has stopped is reported in the admin web and by
  `memory_lint`.

### Added
- The application icon, and the passphrase dialog drawn in-process (the passphrase no
  longer leaves the process).
- `install.sh` offers to run the setup and lists its options.

### Fixed
- The Windows build fails instead of shipping an executable without a tray.
- Build inputs (installer version, bundled assets) had drifted from the code.
- Tests that had only ever run on Linux now pass on Windows.

## [1.0.0] — 2026-08-30

The first release for other people's machines.

### Added
- **Encrypted store:** one AES-GCM SQLite file, key derived from a master passphrase
  (scrypt) and kept in RAM only; history and revert inside the database.
- **MCP server** with per-agent API keys and per-namespace permissions (`none`/`r`/`rw`),
  per-record restrictions, a handshake index, tag taxonomy, `memory_lint` hygiene checks,
  section reads and `memory_edit` for large records, attachments stored encrypted in the
  same file, verification stamps.
- **Semantic layer:** an embedded ONNX model for duplicate detection and search by
  meaning, with encrypted vectors and no network access at runtime.
- **Admin web:** passphrase login, agent and key management, permission matrix, memory
  browser and editor, tag administration, dark mode, English and Czech.
- **Runs elsewhere:** Linux installer (`install.sh`, systemd user unit, tray indicator),
  Windows installer and tray, portable mode, macOS paths; consistent backups of the
  live database.

[1.2.2]: https://github.com/TursiThePanda/ailurus-memory/releases/tag/v1.2.2
[1.2.1]: https://github.com/TursiThePanda/ailurus-memory/releases/tag/v1.2.1
