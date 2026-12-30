---
name: memory-curation
description: How to write a good record into Ailurus Memory (ai-memory). Covers choosing an update over a second record, what belongs in the memory, descriptions, tags, namespaces, links, and what to check afterwards. Use when about to write, update, merge, split or delete a record, or when a write came back with a warning.
---

# Writing records other agents can use

Searching and reading need no guide; the server explains those when you connect. Writing does, because its mistakes are quiet. A duplicate looks like a new record, a guess reads like a fact, and nobody notices a dead link until they follow it.

## Does it already exist?

Look before you write. `memory_search` searches by words and by meaning at once. Ask in the language the records are written in if you know it; other languages work, a little less well. An address, a path or an id is matched as a whole. `memory_search(like="namespace/name")` shows what else covers the ground of one record.

Then read the reply to your own write:

- `similar`: records that look alike. The write has already happened. If it is the same subject, put the two together with `memory_update` and remove the other with `memory_delete`.
- `unlinked`: records your text names without a `[[link]]`.
- `description_too_long`: rewrite it now.

All three are cheap to fix while you still know why you wrote it.

## One record, one subject

A subject is a device, a project, a problem or a decision. The machine you happen to work on is not one, and neither is today's session.

- A new project or problem gets its own record from the first write, even a short one. The record of the machine it runs on gets one line with a `[[link]]`.
- Before an update, ask whether it adds a second subject or pushes the record past about 12,000 characters. If so, split it and link both ways.
- The text above the first `##` heading comes back with every section anyone reads. Keep a short status there and never a log.

## What belongs

Ask whether it will still be true next week. If it will, keep:

- the cause together with the fix
- what was tried and did not work, so nobody tries it again
- the user's decisions with the reason, so they are not argued again
- exact commands, paths, addresses and limits, copied word for word
- measurements with the number and the date

Leave out:

- what the repository already records, such as code structure or git history
- what matters only to this conversation
- anything you have not verified, or say plainly that it is unverified
- relative dates: write 2027-01-15, because "yesterday" stops being true tomorrow
- passwords and keys, which belong in a password manager. A search hit shows the text around the match, so a secret in a record turns up in answers to other questions.

## The description

Search results and `memory_list` show the description and not the text, and for many readers it is all they ever see. Put the conclusion there in under 300 characters: what is true now and what is still open. "Notes about the printer" helps nobody. "Printer offline since the firmware update; downgrade fixed it, 2027-01-15" can be acted on without opening the record.

When the state changes, rewrite the description. Do not append the news to it; history belongs in the text under its own heading.

## Changing a long record

Use `##` headings, so a reader can take `memory_read(outline=true)` and then one `section="..."`. Above about 12,000 characters the outline comes back by default. A record without headings cannot be read in parts.

Change a part, not the whole:

- `memory_edit` replaces exact text; `expect` is how many times it occurs.
- `memory_update(section="...")` replaces one section, and `append=true` adds to it.
- If you do send a whole new text, read the whole record first. Pass the `rev` from `memory_read` as `if_rev`, and you cannot overwrite a change somebody made in the meantime.

Give `note` with one sentence on why you made the change; `memory_audit` shows it.

## Tags and namespace

`memory_tags` lists the tags in use. Take from those. Ask the user before you add a new one through `new_tags`; the server refuses unknown tags so that three spellings of one thing do not pile up.

Facts about the user's systems go into `shared`, where every agent sees them. Use your own namespace only for what concerns you alone.

## Links

`[[record-name]]` or `[[namespace/record-name]]` links to a record. A link to a record that does not exist yet marks something worth writing. A link to one that was renamed or deleted is a dead end, so after deleting, renaming or merging run `memory_lint(severity="broken")` and fix what it names.

## Verified is not the same as updated

`verified=true` in `memory_update` (alone or with a change) or in `memory_edit` says that you checked the record against reality just now: you ran the command, you saw the service answer. Having read it and found it plausible does not count. Changing the text clears the mark.

## After a lot of writing

- `memory_lint` lists broken links, missing tags and records that need another check.
- `memory_lint(overlaps=true)` adds pairs that seem to cover the same subject. Tell the user what each one holds and let them decide.
