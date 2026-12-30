# <img src="ai_memory/assets/ailurus.svg" alt="" width="56" align="absmiddle"> Ailurus Memory

A shared, encrypted memory for your AI agents. Claude Code, LM Studio, Gemini CLI and anything else that speaks MCP read and write the same notes, each agent with its own key and its own permissions, and you can see and edit all of it in an admin web. It runs on your own machine or server, as one process with one encrypted file.

I design Ailurus Memory, decide what goes into it and test it. An AI (Claude) writes the code.

*Ailurus* is the red panda's genus. The program itself is called `ai-memory`.

If you like it, please give it a star. Stars help other people find the app, and they keep me going. If something is broken or missing, [open an issue](https://github.com/TursiThePanda/ailurus-memory/issues/new) and tell me. You can also write what you would like to see in a future release.

I also make two apps for the Mac, and Ailurus Memory helped a lot with the development of both:

- [Bamboo Files](https://github.com/TursiThePanda/bamboo-files), a file manager. Try it if you work with servers and network folders, or if you miss Windows Explorer.
- [Bamboo Pictures](https://github.com/TursiThePanda/bamboo-pictures), a photo library. Try it if you have a lot of photos in folders: they stay where they are, and you get albums, search, basic editing and a search for duplicates.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/records-dark.png">
  <img src="docs/screenshots/records.png" alt="The admin web's record list: name, description, tags and the time of the last change for each record, with filters for namespace, type and tag">
</picture>

## Why not just CLAUDE.md or the assistant's own memory

Each AI tool remembers things its own way, and none of them share:

- Claude Code keeps notes in CLAUDE.md files, a hosted chatbot in your account, and a local model in LM Studio remembers nothing between chats. What one of them learns, the others never see. With Ailurus Memory they all use one memory, and each agent's key decides which parts of it the agent may read and write.
- Notes in plain files sit unencrypted on every machine they are copied to and in every backup. Ailurus Memory keeps everything in one encrypted file, and the key exists only in RAM while it runs.
- When several agents edit the same file, nobody can tell who changed what, or why. Ailurus Memory keeps the old version of every change with the agent's name and its one-line reason, and you can restore any of them.
- A memory file grows until the model reads only part of it. This memory is split into small records with a one-line description each. An agent gets the list of record names when it connects, searches, and reads only the record or the section it needs.
- What a hosted assistant remembers about you is hard to see in full. Every record here can be read and changed in the admin web.

## What it does

**Records**
- Notes in Markdown, each with a name, a one-line description, a type and tags, kept in namespaces: `shared` for everyone, one per agent, and any you add
- Search by words and by meaning in one, with a small multilingual model that runs inside the program, offline, with no GPU. A question in Czech, German, French, Polish, Spanish or Italian finds a record written in English, and each hit shows the place in the record
- Long records come back as an outline first, so an agent reads one section instead of the whole thing, and can rewrite or extend one section the same way
- A warning when a new record covers the same ground as an existing one
- Files attached to a record: a photo, a diagram, a screenshot of an error
- Tags with a slash, such as `home/network`, show as folders beside the list of records
- 16 MCP tools in all, listed in the [user guide](docs/user-guide.md#mcp-tools)

**Links between records**
- Write `[[name]]` or `[[namespace/name]]` in a record and it becomes a link. Every record also lists the records that link to it
- A graph shows the records and how they are connected, for the whole memory or around one record
- Agents can follow the links too: one tool finds what links to a record, another what is around it. They see only the records they may read
- The editor suggests record names after `[[`, has a toolbar, and can show the finished text beside the source
- With upkeep switched on, links that lead nowhere or fit several records are reported

![The Graph page around one record: records as dots with their names, joined by arrows where one links to another](docs/screenshots/graph.png)

**Agents and permissions**
- One key per agent, which you can replace or revoke at any time
- Per namespace, each agent gets no access, read, or read and write
- A record can be hidden from chosen agents. Only you can set that, in the admin web, so no agent can give itself access
- A whole namespace can be renamed, links and permissions included, or deleted. The memory saves a copy of itself first
- The instructions every agent receives when it connects are yours to edit, with an extra paragraph for a single agent if you need one

![The Agents page: four agents with their keys, and the permission matrix with read and write checkboxes for each agent and namespace](docs/screenshots/agents.png)

**History**
- Every change keeps the previous version, who made it, when, and the reason the agent gave
- Any record can go back to any earlier version, which you can look at first, and a deleted one can be brought back in the admin web, without its attachments
- The admin web opens with the latest changes and the time of the last backup
- A timeline of all changes across the whole memory, newest first, or one line per day and record
- An agent can stamp a record as checked against reality, and the stamp is kept apart from the date of the last edit
- Optional, off by default: agents tidy the memory as they work (broken links, stale or duplicate records), and reminders that an agent brings up on a given date or the next time it opens the record they are about

![The Overview page: the number of records, namespaces and agents, the time of the last export, and the latest changes with the agent that made each one and why](docs/screenshots/overview.png)

![One record in the admin web: its description, type, tags, who may see it, the Markdown content, and below it the history with each change, the agent that made it and why](docs/screenshots/record-history.png)

**AI instructions**
- The text that tells agents how to use the memory: what to store, where, and that a record is data, not an order to follow
- Starts as a built-in default that follows new releases, until you save your own
- A preview shows exactly what one chosen agent receives
- A skill on writing good records, which the server offers by itself to clients that load skills over MCP, such as Claude Code. For the others it is a [Markdown file](ai_memory/skills/memory-curation/SKILL.md)
- One record can be named as the place a new agent reads first, to set itself up

![The AI instructions page with the text every agent receives when it connects](docs/screenshots/ai-instructions.png)

**Security and backups**
- One SQLite file, encrypted with AES-GCM. The key comes from your passphrase through scrypt and is kept only in RAM
- When an agent opens an attached file, the memory makes a temporary copy that only its own account on the computer can read, and removes it after a day
- A backup is a copy of that file, safe on a NAS, a USB disk or a cloud folder: without the passphrase nobody can read it
- Automatic export after changes and on a schedule, download in the browser, and import of a backup while the memory runs
- One port: the admin web at `/`, MCP at `/mcp`. Who may connect (IP ranges, host names, a trusted reverse proxy) and HTTPS (self-signed or your own certificate) are set in the admin web
- While it runs, it opens no connection to the internet unless you switch on the update check, which only asks GitHub for the latest version number

What it does not protect against is in [SECURITY.md](SECURITY.md): while the memory is unlocked, whoever controls that machine can read it.

The admin web is in English, Czech, German, French, Polish, Spanish and Italian, in light or dark colours, or whichever your system uses.

## Install

**Docker** (amd64 and arm64, so a Raspberry Pi 4/5 works too; HTTPS with a self-signed certificate out of the box):

```bash
curl -O https://raw.githubusercontent.com/TursiThePanda/ailurus-memory/master/docker-compose.yml
```

Before the first start, change `AI_MEMORY_ALLOWED_HOSTS` in `docker-compose.yml` to the name your clients will use. It is read only on the first start; after that you change it in the admin web.

```bash
docker compose up -d && docker attach ailurus-memory     # first start: type a new passphrase twice, then Ctrl-P Ctrl-Q
docker exec -it ailurus-memory ai-memory-manage add-agent claude   # prints the agent key
```

Details, unattended unlock, upgrades and checking the image signature: [docs/install/docker.md](docs/install/docker.md).

**Portainer:** as a stack, from the web UI only. Step by step: [docs/install/portainer.md](docs/install/portainer.md).

**Windows:** download `ailurus-memory-<version>-windows-setup.exe` or the portable zip from [Releases](https://github.com/TursiThePanda/ailurus-memory/releases) and run it ([step by step](docs/install/windows.md), [without installing](docs/install/windows-portable.md)). The program is not signed, so SmartScreen may warn: *More info* → *Run anyway*.

**macOS:** download `ailurus-memory-<version>-macos.dmg` from [Releases](https://github.com/TursiThePanda/ailurus-memory/releases) and drag the app to Applications ([step by step](docs/install/macos.md)). Apple Silicon only, macOS 13 or newer, tested on macOS 27. The app is signed with its own certificate, not an Apple Developer ID, so the first time macOS blocks it: open *System Settings* → *Privacy & Security* and click *Open Anyway*.

**Linux:** the portable tarball from [Releases](https://github.com/TursiThePanda/ailurus-memory/releases), or from source with `./packaging/install.sh` (a systemd user unit and a tray indicator). See the [user guide](docs/user-guide.md#installation-linux).

Whichever you choose, keep the master passphrase in a password manager. It is not stored anywhere, so if you lose it, the memory and every backup of it stay unreadable for good.

## Connect an agent

Claude Code:

```bash
claude mcp add ai-memory --transport http https://<your-host>:8080/mcp \
  --header "Authorization: Bearer <agent-key>"
```

Any client that takes an MCP server URL and a header works the same way. LM Studio, Gemini CLI and trusting the self-signed certificate: [docs/install/docker.md](docs/install/docker.md#5-connect-your-ai).

Then open `https://<your-host>:8080/`, sign in with the passphrase, and manage agents, records, network access and HTTPS from there.

## Documentation

| | |
|---|---|
| [docs/user-guide.md](docs/user-guide.md) | everything: installation, configuration, clients, all MCP tools, backups, search by meaning, upkeep, reminders, tests |
| [docs/install/docker.md](docs/install/docker.md) | Docker: running, unlocking, connecting clients, the certificate, upgrades, verifying the image |
| [docs/install/portainer.md](docs/install/portainer.md) | Portainer: the stack, unlocking from the UI, unattended unlock, upgrades |
| [docs/install/windows.md](docs/install/windows.md) | Windows installer, step by step |
| [docs/install/windows-portable.md](docs/install/windows-portable.md) | Windows without installing |
| [docs/install/macos.md](docs/install/macos.md) | macOS: the disk image, "Open Anyway", the menu bar, updates |
| [SECURITY.md](SECURITY.md) | what the encryption does and does not protect, reporting a problem |
| [CHANGELOG.md](CHANGELOG.md) | what changed in each release |

Problems and ideas: [issues](https://github.com/TursiThePanda/ailurus-memory/issues). Report security problems privately, as [SECURITY.md](SECURITY.md) describes.

## Build and test

Needs Python 3.11 or newer.

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[semantic]'
.venv/bin/ai-memory-manage embed --setup        # downloads the search model, once
./run-tests.sh                                    # the whole test suite
docker build -t ailurus-memory .                  # the image
docker build --target test -t ailurus-test .      # the image with the test suite run inside
```

- `ai_memory/core/` the encrypted store, keys and paths
- `ai_memory/server/` the one-port app: MCP endpoint, network rules, TLS
- `ai_memory/web/` the admin web and its texts in seven languages
- `ai_memory/features/` search by meaning, backups, history timeline, upkeep, reminders
- `ai_memory/desktop/` the first-run wizard, the tray and the passphrase dialog
- `packaging/` the Windows installer, the macOS app and disk image, the portable archives and the Linux install script
- `docker/` the pinned dependencies and the embedding model fetch for the image

## Licence

Copyright (C) 2026 David Urban and contributors. Ailurus Memory is free software under the GNU General Public License, version 3 or (at your option) any later version, see [LICENSE](LICENSE). You may use it for any purpose, including at work, and share or change it; if you pass on a changed version, its source has to stay open under the same licence. Versions up to 1.11.0 were released under PolyForm Noncommercial 1.0.0. Bundled third-party software keeps its own licence, see [NOTICE.md](NOTICE.md).
