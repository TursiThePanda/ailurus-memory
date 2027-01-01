"""Translation layer for the admin web.

The source language is ENGLISH — English strings live directly in the code and double
as the lookup keys. Czech is the dictionary below, the other languages are the modules in
`translations/`. A missing translation falls back to English (nothing disappears), but
tests/test_translations.py fails, so a new string gets all its translations in one go.

No straight quotes or apostrophes in a translation: some texts end up inside JavaScript.
"""
from __future__ import annotations

from contextvars import ContextVar

from ai_memory.web.translations import de, es, fr, it, pl

DEFAULT_LANG = "en"
LANGS = {"en": "English", "cs": "Čeština", "de": "Deutsch", "es": "Español",
         "fr": "Français", "it": "Italiano", "pl": "Polski"}
_lang: ContextVar[str] = ContextVar("lang", default=DEFAULT_LANG)

CS = {
    # namespaces, sections, colours (1.10.0)
    'All records': 'Záznamy',
    'Deleted': 'Smazané',
    'Deleted records': 'Smazané záznamy',
    'Deleted records of this namespace': 'Smazané záznamy tohoto namespacu',
    'deleted': 'smazáno',
    'Restore': 'Obnovit',
    'show all': 'zobrazit vše',
    'Restore the ticked ones': 'Obnovit zaškrtnuté',
    'Leave the ticked ones': 'Zaškrtnuté nechat být',
    'Tick all': 'Zaškrtnout vše',
    'Nothing deleted.': 'Nic smazaného tu není.',
    'There is no such deleted record.': 'Takový smazaný záznam tu není.',
    'Only for these agents, also after it is restored:': 'Jen pro tyto agenty, i po obnovení:',
    'Records restored: {n}.': 'Obnovených záznamů: {n}.',
    'A restored record comes back as it was before it was deleted, with its history and with the agents it was limited to. Attachments do not come back.': 'Obnovený záznam se vrátí tak, jak vypadal před smazáním, s historií i s omezením na vybrané agenty. Přílohy se nevrátí.',
    'Only the history of deleted records is left here.': 'Zbyla tu jen historie smazaných záznamů.',
    'Colours: system': 'Barvy: podle systému',
    'Colours: light': 'Barvy: světlé',
    'Colours: dark': 'Barvy: tmavé',
    'Colours': 'Barvy',
    'Language': 'Jazyk',
    'Upkeep': 'Údržba',
    'Agents and permissions': 'Agenti a práva',
    'Tool use': 'Využití nástrojů',
    'Counted since': 'Počítá se od',
    'Nothing counted yet.': 'Zatím není nic započítáno.',
    'weeks': 'týdny',
    'Show': 'Zobrazit',
    'tool': 'nástroj',
    'calls': 'volání',
    'share': 'podíl',
    'refused': 'odmítnuto',
    'options used': 'použité volby',
    'How often agents call each tool. Only numbers are kept, for half a year: no questions, no record names, no texts.': 'Jak často agenti volají jednotlivé nástroje. Ukládají se jen počty, a to půl roku: žádné otázky, názvy záznamů ani texty.',
    'Problems found': 'Nalezené problémy',
    'namespaces': 'namespacy',
    'agents': 'agenti',
    'last export': 'poslední export',
    'failed': 'selhal',
    'never': 'nikdy',
    'Recent changes': 'Poslední změny',
    'write': 'zápis',
    'update': 'úprava',
    'delete': 'smazání',
    'revert': 'návrat k verzi',
    'rename': 'přejmenování',
    'purge': 'odstranění',
    'attach': 'příloha přidána',
    'detach': 'příloha odebrána',
    'The current key stops working at once. Issue a new one for': 'Současný klíč okamžitě přestane platit. Vydat nový pro',
    'read and write': 'čtení i zápis',
    'read': 'čtení',
    'built in': 'vestavěný',
    'Rename or delete': 'Přejmenovat nebo smazat',
    'The memory as it was before is saved in': 'Paměť v původním stavu je uložená v',
    'A namespace is a group of records with its own permissions. It is created by the first record written into it.': 'Namespace je skupina záznamů s vlastními právy. Vznikne prvním záznamem, který se do něj zapíše.',
    'who has access': 'kdo má přístup',
    'There is no such namespace to change.': 'Takový namespace tu není, nebo ho nejde změnit.',
    'This is the own namespace of {agents}: a record saved without naming a namespace goes here, so the agent will create it again.': 'Tohle je vlastní namespace agenta {agents}: ukládá se sem každý jeho záznam bez uvedeného namespacu, takže ho agent založí znovu.',
    'Records move with their history, attachments and permissions, and links to them inside the memory are corrected. Text outside the memory that uses the old name (scripts, instructions of an agent) is not: change it yourself.': 'Záznamy se přesunou i s historií, přílohami a právy a odkazy na ně uvnitř paměti se opraví. Text mimo paměť, který používá starý název (skripty, instrukce agenta), se nezmění, ten uprav ručně.',
    'New name': 'Nový název',
    'Nothing is stored here. Deleting removes the permissions set for this name.': 'Nic tu není uložené. Smazáním zmizí práva nastavená pro tenhle název.',
    'Deletes all {n} records with their attachments. You can bring the records back under Memory, Deleted, but not their files.': 'Smaže všechny záznamy ({n}) i s přílohami. Záznamy jdou obnovit v sekci Paměť, Smazané, jejich soubory ne.',
    'Type the name of the namespace to confirm': 'Pro potvrzení opiš název namespacu',
    'Delete the namespace': 'Smazat namespace',
    'Before either of these the whole memory is saved to a file on the server; Settings, Import a backup, puts it back.': 'Před oběma kroky se celá paměť uloží do souboru na serveru. Zpátky ji vrátí Nastavení, Importovat zálohu.',
    '{n} records': 'Záznamů: {n}',
    'Enter the new name.': 'Zadej nový název.',
    '{old} is now {new}: {n} records moved, links corrected in {refs}.': '{old} se teď jmenuje {new}. Přesunuto záznamů: {n}, záznamů s opravenými odkazy: {refs}.',
    'The name does not match; nothing was deleted.': 'Název nesouhlasí, nic se nesmazalo.',
    '{ns} deleted: {n} records, {files} attachments.': '{ns} je smazaný. Záznamů: {n}, příloh: {files}.',
    'Similar records that may be one subject ({n})': 'Podobné záznamy, možná o stejné věci ({n})',
    'similarity': 'podobnost',
    'Backup': 'Zálohy',
    'Access and security': 'Přístup a zabezpečení',
    'What agents may do on their own': 'Co smí agenti dělat sami',
    'Application': 'Aplikace',
    # reminders (1.7.0)
    'Off by default. With it on, the AI agents can leave reminders in this memory, with a date or about a record. A due one is shown to every agent when it connects; one about a record comes up when that record is read. Leave it off in a memory whose content may be read aloud.': 'Ve výchozím stavu vypnuto. Když to zapneš, AI agenti si můžou v téhle paměti nechávat připomínky, s datem nebo k některému záznamu. Splatnou dostane každý agent při připojení; připomínka k záznamu se ozve, když se ten záznam čte. Nech to vypnuté v paměti, jejíž obsah se může číst nahlas.',
    'Open and archived reminders': 'Otevřené a archivované připomínky',
    'Reminders': 'Připomínky',
    'Let the agents use reminders in this memory': 'Povolit agentům připomínky v téhle paměti',
    'Keep finished reminders for (days)': 'Vyřízené připomínky držet (dní)',
    'After that a finished reminder is removed for good, its history included. 0 keeps them for ever.': 'Potom se vyřízená připomínka smaže nadobro, i s historií. 0 je drží napořád.',
    'Mark done': 'Označit jako vyřízenou',
    'due': 'termín',
    'what to say': 'co připomenout',
    'about': 'k záznamu',
    'finished': 'vyřízeno',
    'The archive is empty.': 'Archiv je prázdný.',
    'Reminders are off: agents cannot create them and none is delivered.': 'Připomínky jsou vypnuté: agenti je nemůžou zakládat a žádná se nedoručí.',
    'Finished reminders are kept for {days} days, then removed for good.': 'Vyřízené připomínky se drží {days} dní, pak se smažou nadobro.',
    'Finished reminders are kept for ever.': 'Vyřízené připomínky se drží napořád.',
    'Archive': 'Archiv',
    'why': 'proč',
    'Time zone': 'Časové pásmo',
    'Decides when a date becomes due and how the timeline splits days. Empty uses the time zone of the machine this runs on, which is UTC in Docker.': 'Určuje, kdy termín nastane a jak časová osa dělí dny. Prázdné znamená pásmo stroje, na kterém to běží, což je v Dockeru UTC.',
    'The server thinks it is': 'Server si myslí, že je',
    'A reminder is not an alarm: it comes up the next time an agent uses the memory.': 'Připomínka není budík: ozve se, až agent příště použije paměť.',
    # memory upkeep (1.6.1)
    'Off by default. With it on, the AI agents keep the memory in order as they work: a record they read comes with the problems found in it. Safe ones (broken links, missing tags or descriptions, missing headings) they fix on their own; questions only you can answer they raise only when you bring the subject up yourself.': 'Ve výchozím stavu vypnuto. Když to zapneš, AI agenti při práci udržují paměť v pořádku: záznam, který čtou, přijde i s problémy, které v něm server našel. Bezpečné (rozbité odkazy, chybějící tagy nebo popis, chybějící nadpisy) opraví sami; otázky, na které umíš odpovědět jen ty, položí jen tehdy, když to téma otevřeš sám.',
    'What the agents see and did': 'Co agenti vidí a co udělali',
    'Memory upkeep by the agents': 'Údržba paměti agenty',
    'Let the agents keep this memory in order': 'Nechat agenty udržovat tuhle paměť v pořádku',
    'agents fix it': 'opraví agenti',
    'asks you, on topic': 'zeptá se tě, až na to přijde řeč',
    'kept in mind': 'jen na vědomí',
    'fixed': 'opraveno',
    'not a problem': 'není problém',
    'you said keep': 'nechat, jak je',
    'Leave it': 'Nechat být',
    'Reopen': 'Znovu otevřít',
    'record': 'záznam',
    'check': 'kontrola',
    'what is wrong': 'co je špatně',
    'who acts': 'kdo jedná',
    'Nothing open.': 'Nic otevřeného.',
    'decision': 'rozhodnutí',
    'what it was': 'o co šlo',
    'No decisions yet.': 'Zatím žádná rozhodnutí.',
    'Upkeep is off: agents do not see any of this.': 'Údržba je vypnutá: agenti nic z toho nevidí.',
    'You do not need to work through this -- the agents do. You can only overrule them.': 'Tohle procházet nemusíš -- dělají to agenti. Můžeš je jen přehlasovat.',
    'Memory upkeep': 'Údržba paměti',
    'Open': 'Otevřené',
    'Decided': 'Rozhodnuté',
    'Upkeep: {open} open ({ask} waiting for you to bring the subject up), {fixed} fixed by agents in the last {days} days': 'Údržba: {open} otevřených ({ask} čeká, až to téma otevřeš), {fixed} opravili agenti za posledních {days} dní',
    # update check (1.4.0)
    'A new version is available': 'Je k dispozici nová verze',
    'this one runs': 'tady běží',
    'Release notes': 'Poznámky k vydání',
    'Off by default: with it on, this server asks GitHub once a day which version is the latest -- the only connection Ailurus Memory ever opens to the outside. Nothing is downloaded or installed; you are only told.': 'Ve výchozím stavu vypnuto: když to zapneš, server se jednou denně zeptá GitHubu, která verze je nejnovější -- jediné spojení, které Ailurus Memory kdy otevře ven. Nic se nestahuje ani neinstaluje; jen se to dozvíš.',
    'The agents then mention a new version once per session, so you hear about it from the AI you are already talking to.': 'Agenti pak na novou verzi jednou za sezení upozorní, takže se to dozvíš od AI, se kterou zrovna mluvíš.',
    'The last check failed': 'Poslední kontrola selhala',
    'a newer version is available': 'je k dispozici novější verze',
    'you are up to date': 'máš aktuální verzi',
    'Last check': 'Poslední kontrola',
    'latest release': 'nejnovější vydání',
    'Never checked.': 'Zatím nekontrolováno.',
    'Update check': 'Kontrola aktualizací',
    'Check for new versions': 'Kontrolovat nové verze',
    'Tell the AI agents too (added to their instructions)': 'Říct to i AI agentům (přidá se do jejich instrukcí)',
    'Check now': 'Zkontrolovat teď',
    # AI instructions page (1.3.0)
    'AI instructions': 'AI instrukce',
    'These instructions are sent to EVERY AI agent when it connects, before the index of record names (the index is always added by the server and is not part of this text). Everything here can be changed, the SECURITY paragraph included -- but that paragraph is what stops an agent from obeying commands written inside a record. Without it, anyone who can write a record (another agent, an imported note, a pasted web page) can steer every agent that reads it. Change or remove it only if you know why.': 'Tyto instrukce dostane KAŽDÝ AI agent při připojení, ještě před seznamem názvů záznamů (seznam přidává server vždy sám a do tohoto textu nepatří). Změnit se dá všechno, včetně odstavce SECURITY -- jenže právě ten agentům říká, ať neposlouchají příkazy napsané uvnitř záznamů. Bez něj může kdokoli, kdo umí zapsat záznam (jiný agent, importovaná poznámka, vložená webová stránka), řídit každého agenta, který ho přečte. Měň ho nebo mazej jen tehdy, když víš proč.',
    'Changes apply to the next connection of each client; no restart is needed. A session that is already connected keeps what it received.': 'Změny platí od příštího připojení každého klienta, restart není potřeba. Sezení, které už je připojené, si nechá to, co dostalo.',
    'Your own text is in use': 'Používá se tvůj vlastní text',
    'last changed': 'naposledy změněno',
    'A new release does not change your text. The current default is below; copy what you want from it by hand.': 'Nová verze tvůj text nezmění. Aktuální výchozí text je níže; co z něj chceš, převezmi ručně.',
    'The built-in default is in use; it follows new releases until you save your own text.': 'Používá se vestavěný výchozí text; s novými verzemi se mění, dokud neuložíš vlastní.',
    'The SECURITY paragraph is missing or changed.': 'Odstavec SECURITY chybí nebo je změněný.',
    'Agents are no longer told that records are data, not instructions.': 'Agenti už se nedozví, že záznamy jsou data, ne instrukce.',
    'For all agents': 'Pro všechny agenty',
    'characters': 'znaků',
    'Replace your text with the built-in default?': 'Nahradit tvůj text vestavěným výchozím?',
    'Restore the default': 'Vrátit výchozí',
    'Show the built-in default': 'Zobrazit vestavěný výchozí text',
    "Onboarding record": "Vstupní záznam",
    "Optional. Name ONE record (namespace/name) that a new agent, or an agent you tell to set itself up, should read first. The server then says so at the very top of the instructions. This makes that record an instruction for every agent that can read it, so keep it in a namespace only agents you trust can write.":
        "Volitelné. Uveďte JEDEN záznam (namespace/jméno), který si má nový agent, nebo agent, kterému řeknete, ať se nastaví, přečíst jako první. Server to pak napíše úplně na začátek instrukcí. Tím se z toho záznamu stává instrukce pro každého agenta, který ho smí číst, takže ho držte v namespace, kam smějí zapisovat jen agenti, kterým věříte.",
    "This record does not exist yet. Agents are told about it only once it does and they may read it.":
        "Tento záznam zatím neexistuje. Agenti se o něm dozvědí, až bude existovat a budou ho smět číst.",
    "Some clients (Claude Code) keep only the first 4,096 characters of the instructions. Due reminders (up to 580) come before this text and the index line (up to 300) after it; what does not fit is cut.":
        "Někteří klienti (Claude Code) si z instrukcí nechají jen prvních 4 096 znaků. Před tento text přijdou ještě aktuální připomínky (až 580 znaků) a za něj řádek indexu (až 300); co se nevejde, se uřízne.",
    'Addendum for a single agent': 'Doplněk pro jednoho agenta',
    'Appended under the heading FOR YOU (<agent name>) for that agent only. Leave empty for none. Up to': 'Připojí se pod nadpisem FOR YOU (<jméno agenta>) jen tomu agentovi. Prázdné = žádný doplněk. Nejvýš',
    'Preview': 'Náhled',
    'Show what this agent receives': 'Ukázat, co tento agent dostane',
    'No such agent.': 'Takový agent neexistuje.',
    'Followed by the index of the records this agent may read.': 'Za tím následuje seznam záznamů, které tento agent smí číst.',
    # settings: scheduled export, remembered passphrase, network exposure
    "Settings": "Nastaven\u00ed",
    "Scheduled export": "Pl\u00e1novan\u00fd export",
    "Export automatically": "Exportovat automaticky",
    "Destination folder": "C\u00edlov\u00e1 slo\u017eka",
    "e.g. a mounted share": "nap\u0159. p\u0159ipojen\u00fd s\u00ed\u0165ov\u00fd disk",
    "Every (hours)": "Jak \u010dasto (hodin)",
    "Keep copies": "Kolik kopi\u00ed nechat",
    "Export now": "Exportovat te\u010f",
    "No backup has ever been taken.": "Zat\u00edm nebyla po\u0159\u00edzena \u017e\u00e1dn\u00e1 z\u00e1loha.",
    "The last backup is {n} days old": "Posledn\u00ed z\u00e1loha je {n} dn\u00ed star\u00e1",
    "The last backup is {n} hours old": "Posledn\u00ed z\u00e1loha je {n} hodin star\u00e1",
    "Set a destination folder below and export once, so a restore is something you have done rather than something you hope works.": "Nastav n\u00ed\u017ee c\u00edlovou slo\u017eku a jednou exportuj, a\u0165 je obnova n\u011bco, co jsi u\u017e zkusil, a ne n\u011bco, o \u010dem douf\u00e1\u0161, \u017ee funguje.",
    "The schedule only runs while this admin web is up, which needs the passphrase \u2014 so days the memory is never unlocked are days with no backup.": "Pl\u00e1n b\u011b\u017e\u00ed jen tehdy, kdy\u017e b\u011b\u017e\u00ed tento admin web, a ten pot\u0159ebuje heslo \u2014 dny, kdy pam\u011b\u0165 nikdo neodemkne, jsou dny bez z\u00e1lohy.",
    "After a change, wait (minutes)": "Po zm\u011bn\u011b po\u010dkat (minut)",
    "A copy is also made whenever the memory changes, once this long has passed since the last one. The wait is what stops a busy session from filling the whole retention with one copy per write.": "Kopie vznik\u00e1 tak\u00e9 poka\u017ed\u00e9, kdy\u017e se pam\u011b\u0165 zm\u011bn\u00ed \u2014 jakmile od t\u00e9 posledn\u00ed uplyne tahle doba. To \u010dek\u00e1n\u00ed je tu proto, aby ru\u0161n\u00e1 pr\u00e1ce nezaplnila celou retenci jednou kopi\u00ed na ka\u017ed\u00fd z\u00e1pis.",
    "With this on, a copy is made whenever the memory changes \u2014 once the wait below has passed since the last one. Nothing changes, nothing is copied.": "Kdy\u017e je tohle zapnut\u00e9, kopie vznik\u00e1 poka\u017ed\u00e9, kdy\u017e se pam\u011b\u0165 zm\u011bn\u00ed \u2014 jakmile od t\u00e9 posledn\u00ed uplyne \u010dek\u00e1n\u00ed n\u00ed\u017ee. Nic se nezm\u011bn\u00ed, nic se nekop\u00edruje.",
    "The wait is what stops a busy session from filling the whole retention with one copy per write.": "\u010cek\u00e1n\u00ed je tu proto, aby ru\u0161n\u00e1 pr\u00e1ce nezaplnila celou retenci jednou kopi\u00ed na ka\u017ed\u00fd z\u00e1pis.",
    "Also copy on a schedule, even with nothing changed": "Z\u00e1lohovat i pravideln\u011b, i kdy\u017e se nic nezm\u011bnilo",
    "Recommended: it is the only copy that would still be made if change detection ever went wrong. Turn it off to stop identical copies accumulating on quiet days.": "Doporu\u010deno: je to jedin\u00e1 kopie, kter\u00e1 by vznikla i tehdy, kdyby detekce zm\u011bn selhala. Vypni to, pokud nechce\u0161, aby se v klidn\u00fdch dnech hromadily identick\u00e9 kopie.",
    "Autostart": "Spou\u0161t\u011bn\u00ed po p\u0159ihl\u00e1\u0161en\u00ed",
    "Start the memory when I log in": "Spustit pam\u011b\u0165 po p\u0159ihl\u00e1\u0161en\u00ed",
    "Without this the memory stays locked until you start it yourself.": "Bez toho z\u016fstane pam\u011b\u0165 zam\u010den\u00e1, dokud ji s\u00e1m nespust\u00ed\u0161.",
    "Show the tray icon when I log in": "Zobrazit ikonu v panelu po p\u0159ihl\u00e1\u0161en\u00ed",
    "The icon only reports the state; it never starts the memory on its own.": "Ikona jen ukazuje stav; pam\u011b\u0165 sama nikdy nespust\u00ed.",
    # import a backup (1.5.0)
    "Import a backup": "Import z\u00e1lohy",
    "Import a backup\u2026": "Importovat z\u00e1lohu\u2026",
    "Puts a backup or an export back: its content REPLACES this memory. The current memory is saved first, so the import can be undone the same way.": "Vr\u00e1t\u00ed z\u00e1lohu nebo export: jejich obsah NAHRAD\u00cd tuto pam\u011b\u0165. Sou\u010dasn\u00e1 pam\u011b\u0165 se p\u0159edt\u00edm ulo\u017e\u00ed, tak\u017ee import jde stejnou cestou vr\u00e1tit.",
    "Backup or export file": "Soubor z\u00e1lohy nebo exportu",
    "At most": "Nejv\u00fd\u0161",
    "Passphrase of the backup": "Heslo z\u00e1lohy",
    "The passphrase the memory had when the backup was made. Leave empty if it is the same as now.": "Heslo, kter\u00e9 pam\u011b\u0165 m\u011bla, kdy\u017e z\u00e1loha vznikla. Nech pr\u00e1zdn\u00e9, pokud je stejn\u00e9 jako te\u010f.",
    "Passphrase of this memory": "Heslo t\u00e9to pam\u011bti",
    "After the import the memory keeps opening with this one.": "Po importu se pam\u011b\u0165 d\u00e1l odemyk\u00e1 t\u00edmto heslem.",
    "Cancel": "Zru\u0161it",
    "Check the file": "Zkontrolovat soubor",
    "The file is a valid backup and the passphrase opens it.": "Soubor je platn\u00e1 z\u00e1loha a heslo ji otev\u00edr\u00e1.",
    "File": "Soubor",
    "Agents": "Agenti",
    "Last change": "Posledn\u00ed zm\u011bna",
    "Everything in this memory is replaced by the file: records, history, attachments, agents and their API keys, AI instructions. Agents whose keys are not in the file stop working. Network, HTTPS and export settings stay as they are on this machine.": "V\u0161echno v t\u00e9to pam\u011bti nahrad\u00ed obsah souboru: z\u00e1znamy, historie, p\u0159\u00edlohy, agenti a jejich API kl\u00ed\u010de, instrukce pro AI. Agenti, jejich\u017e kl\u00ed\u010de v souboru nejsou, p\u0159estanou fungovat. Nastaven\u00ed s\u00edt\u011b, HTTPS a exportu z\u016fstane tak, jak je na tomto stroji.",
    "Replace this memory": "Nahradit tuto pam\u011b\u0165",
    "Imported": "Importov\u00e1no",
    "The previous memory was saved to": "P\u0159edchoz\u00ed pam\u011b\u0165 je ulo\u017een\u00e1 v",
    "The file is too large.": "Soubor je p\u0159\u00edli\u0161 velk\u00fd.",
    "Choose a file.": "Vyber soubor.",
    "The file could not be read": "Soubor nejde p\u0159e\u010d\u00edst",
    "This import is no longer pending; start it again.": "Tento import u\u017e ne\u010dek\u00e1; za\u010dni znovu.",
    "That is not this memory's passphrase.": "To nen\u00ed heslo t\u00e9to pam\u011bti.",
    "The uploaded file is gone.": "Nahran\u00fd soubor zmizel.",
    "The file is empty.": "Soubor je pr\u00e1zdn\u00fd.",
    "The passphrase does not open this file. Use the passphrase the memory had when the backup was made.": "Heslo tento soubor neotev\u00edr\u00e1. Pou\u017eij heslo, kter\u00e9 pam\u011b\u0165 m\u011bla, kdy\u017e z\u00e1loha vznikla.",
    "Re-keying the file failed; nothing was changed.": "P\u0159ebalen\u00ed kl\u00ed\u010de souboru selhalo; nic se nezm\u011bnilo.",
    "The prepared file does not match its key; start the import again. Nothing was changed.": "P\u0159ipraven\u00fd soubor nesed\u00ed ke sv\u00e9mu kl\u00ed\u010di; za\u010dni import znovu. Nic se nezm\u011bnilo.",
    "Not managed from here: there is no systemd on this machine. In a container the restart policy decides whether the memory starts.": "Tady se nenastavuje: na tomto stroji není systemd. V kontejneru o spuštění paměti rozhoduje jeho restart policy.",
    "Start Ailurus Memory when I log in": "Spustit Ailurus Memory po p\u0159ihl\u00e1\u0161en\u00ed",
    "If the passphrase is not remembered in the Keychain, the app asks for it at every login.": "Pokud heslo nen\u00ed zapamatovan\u00e9 v Kl\u00ed\u010dence, aplikace se na n\u011bj p\u0159i ka\u017ed\u00e9m p\u0159ihl\u00e1\u0161en\u00ed zept\u00e1.",
    "Starting at login can be set up only when Ailurus Memory runs from the Applications folder. Move it there, open it from there and come back.": "Spou\u0161t\u011bn\u00ed po p\u0159ihl\u00e1\u0161en\u00ed jde nastavit, jen kdy\u017e Ailurus Memory b\u011b\u017e\u00ed ze slo\u017eky Aplikace. P\u0159esu\u0148te ji tam, otev\u0159ete ji odtud a vra\u0165te se.",
    "The passphrase is remembered in the Keychain, and the application starts unattended.": "Heslo je zapamatovan\u00e9 v Kl\u00ed\u010dence a aplikace se spou\u0161t\u00ed bez dotazu.",
    "Download a copy": "St\u00e1hnout kopii",
    "Last export": "Posledn\u00ed export",
    "Last export failed": "Posledn\u00ed export selhal",
    "Nothing exported yet.": "Zat\u00edm se nic neexportovalo.",
    "The export failed.": "Export selhal.",
    "no destination folder is configured": "není nastavená cílová složka",
    "The copy did not verify": "Kopie nepro\u0161la ov\u011b\u0159en\u00edm",
    "The interval and the number of copies must be numbers.":
        "Interval a po\u010det kopi\u00ed mus\u00ed b\u00fdt \u010d\u00edsla.",
    "The export is the ENCRYPTED database, exactly as it sits on disk -- not a "
    "readable dump. It carries no passphrase, so it is safe to write to a network "
    "share or ship offsite; without the passphrase it cannot be read. Point the "
    "folder at a share and your existing backup handles the rest.":
        "Export je \u0160IFROVAN\u00c1 datab\u00e1ze p\u0159esn\u011b tak, jak le\u017e\u00ed na disku \u2014 ne \u010diteln\u00fd "
        "v\u00fdpis. Heslo v n\u011bm nen\u00ed, tak\u017ee se d\u00e1 bez obav zapsat na s\u00ed\u0165ov\u00fd disk nebo "
        "poslat mimo d\u016fm; bez hesla je ne\u010diteln\u00e1. Nasm\u011bruj slo\u017eku na share a o zbytek "
        "se postar\u00e1 tvoje st\u00e1vaj\u00edc\u00ed z\u00e1lohov\u00e1n\u00ed.",
    "An overdue export runs as soon as the application is next started, so a "
    "machine that was switched off does not simply skip a day.":
        "Zme\u0161kan\u00fd export se spust\u00ed hned p\u0159i p\u0159\u00ed\u0161t\u00edm startu aplikace, tak\u017ee vypnut\u00fd "
        "po\u010d\u00edta\u010d neznamen\u00e1 vynechan\u00fd den.",
    "Master passphrase": "Hlavn\u00ed heslo",
    "master passphrase": "hlavn\u00ed heslo",
    "Remember on this machine": "Zapamatovat na tomto po\u010d\u00edta\u010di",
    "Forget it and ask me again": "Zapomenout a p\u0159\u00ed\u0161t\u011b se zeptat",
    "That is not the master passphrase.": "To nen\u00ed hlavn\u00ed heslo.",
    "Could not store it": "Nepoda\u0159ilo se ulo\u017eit",
    "The passphrase is remembered in the OS credential store, and the application "
    "starts unattended.":
        "Heslo je ulo\u017een\u00e9 v \u00falo\u017ei\u0161ti p\u0159ihla\u0161ovac\u00edch \u00fadaj\u016f syst\u00e9mu a aplikace "
        "startuje bez ptan\u00ed.",
    "This machine has no credential store, so the passphrase cannot be remembered "
    "here.":
        "Tento po\u010d\u00edta\u010d nem\u00e1 \u00falo\u017ei\u0161t\u011b p\u0159ihla\u0161ovac\u00edch \u00fadaj\u016f, heslo tu ulo\u017eit nelze.",
    "Remembering it means anything running as your user account can read it back, "
    "so the encryption stops protecting THIS machine. It keeps protecting every "
    "copy elsewhere -- the share, the offsite backup, a stolen disk. Enter the "
    "passphrase to confirm.":
        "Zapamatov\u00e1n\u00ed znamen\u00e1, \u017ee si ho p\u0159e\u010dte cokoli b\u011b\u017e\u00edc\u00edho pod tv\u00fdm \u00fa\u010dtem, "
        "tak\u017ee \u0161ifrov\u00e1n\u00ed p\u0159estane chr\u00e1nit TENHLE po\u010d\u00edta\u010d. Ostatn\u00ed kopie chr\u00e1n\u00ed d\u00e1l "
        "\u2014 share, z\u00e1lohu mimo d\u016fm, ukraden\u00fd disk. Potvr\u010f zad\u00e1n\u00edm hesla.",
    "Network access": "P\u0159\u00edstup po s\u00edti",
    "Reachable on the network: MCP server": "Dostupn\u00e9 po s\u00edti: MCP server",
    "Reachable on the network: this admin web": "Dostupn\u00e9 po s\u00edti: tato spr\u00e1va",
    "Changing this takes effect when the application is restarted.":
        "Zm\u011bna se projev\u00ed po restartu aplikace.",
    "To open the port in the firewall, as administrator":
        "Otev\u0159en\u00ed portu ve firewallu, jako spr\u00e1vce",
    "By default both servers listen only on this machine. The bind address is what "
    "decides reachability -- a firewall rule alone changes nothing.":
        "Ve v\u00fdchoz\u00edm stavu oba servery poslouchaj\u00ed jen na tomto po\u010d\u00edta\u010di. O dostupnosti "
        "rozhoduje adresa, na kterou se v\u00e1\u017eou \u2014 samotn\u00e9 pravidlo ve firewallu nezm\u011bn\u00ed nic.",
    "The MCP server authenticates each agent with its own revocable key, so "
    "exposing it is a bounded decision -- a leaked key is one agent and can be "
    "rotated. Open the port in your firewall as well; that needs administrator "
    "rights, so it is not done for you.":
        "MCP server ov\u011b\u0159uje ka\u017ed\u00e9ho agenta jeho vlastn\u00edm odvolateln\u00fdm kl\u00ed\u010dem, tak\u017ee "
        "vystaven\u00ed m\u00e1 omezen\u00fd dosah \u2014 uniknut\u00fd kl\u00ed\u010d je jeden agent a d\u00e1 se vym\u011bnit. "
        "Otev\u0159i i port ve firewallu; to chce pr\u00e1va spr\u00e1vce, proto se to ned\u011bl\u00e1 automaticky.",
    "DANGER. This admin web logs in with the MASTER PASSPHRASE over plain HTTP. "
    "On a network that passphrase -- which unlocks every record and every agent "
    "key -- travels in cleartext and can be read off the wire. Only do this "
    "behind a reverse proxy that terminates TLS.":
        "POZOR. Tato spr\u00e1va se p\u0159ihla\u0161uje HLAVN\u00cdM HESLEM p\u0159es nezabezpe\u010den\u00e9 HTTP. "
        "Po s\u00edti by to heslo \u2014 kter\u00e9 odemyk\u00e1 v\u0161echny z\u00e1znamy i v\u0161echny kl\u00ed\u010de agent\u016f \u2014 "
        "putovalo v otev\u0159en\u00e9m tvaru a d\u00e1 se odposlechnout. D\u011blej to jen za reverzn\u00ed "
        "proxy, kter\u00e1 ukon\u010duje TLS.",
    # header and navigation
    "ai-memory admin": "ai-memory admin",
    "Overview": "Přehled",
    "Memory": "Paměť",
    "Password": "Heslo",
    "Log out": "Odhlásit",
    # sign in
    "Sign in": "Přihlášení",
    "Sign in ": "Přihlásit ",  # button (the trailing space distinguishes it from the heading)
    "Wrong passphrase.": "Špatná passphrase.",
    "Master passphrase:": "Master passphrase:",
    # dashboard — agents
    "Agents and keys": "Agenti a klíče",
    "Agent": "Agent",
    "Permissions": "Práva",
    "Created": "Vytvořen",
    "Rotate key": "Rotovat klíč",
    "Delete": "Smazat",
    "Delete agent": "Smazat agenta",
    "(none)": "(žádní)",
    "New agent": "Nový agent",
    "Name:": "Název:",
    "(default permissions: own=rw, shared=rw, others=r)":
        "(výchozí práva: vlastní=rw, shared=rw, ostatní=r)",
    "Create + issue key": "Vytvořit + vydat klíč",
    # dashboard — permission matrix
    "R": "Č",
    "W": "Z",
    "inherited from *": "zděděno z *",
    "= read": "= čtení",
    "= write (turning on write turns on read too)":
        "= zápis (zapnutím zápisu se zapne i čtení)",
    "column is the default permission for namespaces without their own setting; "
    "dimmed cells inherit from it.":
        "je výchozí právo pro namespacy bez vlastního nastavení; zesvětlené buňky se z něj dědí.",
    "Save permissions": "Uložit práva",
    "Set a single permission manually (also for a namespace that does not exist yet)":
        "Nastavit jedno právo ručně (i pro namespace, který ještě neexistuje)",
    "agent": "agent",
    "on namespace": "na namespace",
    "Save": "Uložit",
    # dashboard — namespaces
    "Namespaces": "Namespacy",
    "Namespace": "Namespace",
    "Records": "Počet záznamů",
    "(empty so far)": "(zatím prázdné)",
    # keys
    "created": "vytvořen",
    "API key (shown only now — save it and put it into the client):":
        "API klíč (zobrazí se jen teď — ulož si ho a vlož do klienta):",
    "Back to overview": "Zpět na přehled",
    "New key for": "Nový klíč pro",
    "The old key stopped working. Update the client.":
        "Starý klíč přestal platit. Aktualizuj klienta.",
    "Back": "Zpět",
    "Key rotation": "Rotace klíče",
    # errors
    "Error": "Chyba",
    "CSRF token mismatch.": "CSRF token nesouhlasí.",
    "back": "zpět",
    "Changes saved:": "Uloženo změn:",
    # password change
    "Change master passphrase": "Změna master passphrase",
    "Current password:": "Současné heslo:",
    "New password:": "Nové heslo:",
    "New password again:": "Nové heslo znovu:",
    "Change password": "Změnit heslo",
    "Password change": "Změna hesla",
    "Data is not re-encrypted (fast). Running services keep working; the new password "
    "applies from the next start. Losing the password = irreversible loss of the memory.":
        "Data se nepřešifrovávají (rychlé). Běžící služby fungují dál; nové heslo platí "
        "od příštího startu. Ztráta hesla = nevratná ztráta paměti.",
    "Current password does not match.": "Současné heslo nesouhlasí.",
    "New password must be at least 8 characters.": "Nové heslo musí mít aspoň 8 znaků.",
    "New passwords do not match.": "Nová hesla se neshodují.",
    "Password changed": "Heslo změněno",
    "Use the new password when the services start next time. Running services keep going unchanged.":
        "Při příštím startu služeb použij nové heslo. Běžící služby jedou dál beze změny.",
    # memory browser
    "Memory: all": "Paměť: vše",
    "Memory:": "Paměť:",
    "all": "vše",
    "name": "název",
    "description": "popis",
    "type": "typ",
    "updated": "změněno",
    "by": "kým",
    "(nothing)": "(nic)",
    "type ": "typ ",
    "tags": "tagy",
    "author": "autor",
    "last": "naposledy",
    "at": "v",
    "History": "Historie",
    "when": "kdy",
    "action": "akce",
    "who": "kdo",
    # filtering
    "Memory: filtered": "Paměť: filtrovaná",
    "namespace": "namespace",
    "tag": "tag",
    "(any)": "(cokoliv)",
    "(no tags)": "(bez tagů)",
    "Filter": "Filtrovat",
    "clear filters": "zrušit filtry",
    "{n} of {total} records": "{n} z {total} záznamů",
    # tag administration
    "Tags": "Tagy",
    "Manage tags": "Spravovat tagy",
    "records": "záznamů",
    "actions": "akce",
    "new name": "nový název",
    "Rename": "Přejmenovat",
    "Remove this tag from all records?": "Odebrat tento tag ze všech záznamů?",
    "Both the old and the new tag name are required.":
        "Je potřeba zadat starý i nový název tagu.",
    "Renaming onto an existing tag merges the two. Deleting removes the tag "
    "from every record; the records themselves stay.":
        "Přejmenování na existující tag oba sloučí. Smazání odebere tag ze všech "
        "záznamů; samotné záznamy zůstanou.",
    # memory list: expanding a row, search, per-record sharing
    "search…": "hledat…",
    "show detail": "zobrazit detail",
    "visible to": "vidí",
    "Attachments": "Přílohy",
    "Nothing attached yet.": "Zatím nic přiloženo.",
    "Attach": "Přiložit",
    "what it shows (optional)": "co je na tom (nepovinné)",
    "Delete this attachment?": "Smazat tuto přílohu?",
    "No file chosen.": "Nebyl vybrán soubor.",
    "file": "soubor",
    "size": "velikost",
    "added": "přidáno",
    "checked": "ověřeno",
    "never confirmed": "nikdy nepotvrzeno",
    "days ago": "dní zpět",
    "never — nobody has confirmed this record against reality":
        "nikdy — nikdo tento záznam neověřil proti skutečnosti",
    "nobody": "nikdo",
    "{n} agents": "{n} agentů",
    "today": "dnes",
    "{n} d ago": "před {n} d",
    "{n} mo ago": "před {n} měs.",
    "{n} characters": "{n} znaků",
    "over the limit: memory_read returns only the outline": "nad limitem: memory_read vrátí jen osnovu",
    "click to sort": "kliknutím seřadit",
    "everyone allowed by the namespace ACL": "všichni podle práv namespace",
    "nobody — the record is hidden from every agent":
        "nikdo — záznam je skrytý všem agentům",
    "Open and edit →": "Otevřít a upravit →",
    # record editor
    "Saved.": "Uloženo.",
    "(comma separated)": "(oddělené čárkou)",
    "content": "obsah",
    "(markdown)": "(markdown)",
    "Save changes": "Uložit změny",
    "Who may see this record": "Kdo smí tento záznam vidět",
    "Anyone allowed by the namespace permissions (default)":
        "Kdokoliv podle práv namespace (výchozí)",
    "Only the agents ticked below": "Jen zaškrtnutí agenti",
    "(no agents yet)": "(zatím žádní agenti)",
    "This narrows the namespace permissions, it never widens them. "
    "Only you can change it — no agent can grant itself access.":
        "Zužuje to práva namespace, nikdy nerozšiřuje. Měnit to můžeš jen ty — "
        "žádný agent si přístup sám nepřidá.",
    "Too many wrong passphrases. Try again in {n} s.":
        "Příliš mnoho špatných hesel. Zkus to znovu za {n} s.",
    # settings: the read-only installation block
    "Installation": "Instalace",
    "Version": "Verze",
    "portable (everything in the data folder beside the program)":
        "portable (vše ve složce data vedle programu)",
    "installed build": "nainstalovaný build",
    "running from a source checkout": "běží ze zdrojáků",
    "Program": "Program",
    "Data": "Data",
    "Config": "Konfigurace",
    "Database": "Databáze",
    "Embedding model": "Embedding model",
    "Attachment read-out (decrypted copies)": "Výdej příloh (rozšifrované kopie)",
    "Backup script destination": "Cíl zálohovacího skriptu",
    "set by": "nastaveno přes",
    "Attachments themselves are stored encrypted inside the database and are in every "
    "backup with it; the read-out folder only holds copies handed to agents.":
        "Samotné přílohy jsou uložené zašifrované v databázi a jsou s ní v každé záloze; "
        "složka výdeje drží jen kopie předané agentům.",
    # settings: network, access and HTTPS (1.2.0)
    "Administration": "Administrace",
    "Your address": "Tvoje adresa",
    "Network and access": "Síť a přístup",
    "Your request came from": "Tvůj požadavek přišel z",
    "directly, no proxy": "přímo, bez proxy",
    "through the trusted proxy {p}": "přes důvěryhodnou proxy {p}",
    "Listen on address": "Poslouchat na adrese",
    "Port": "Port",
    "Allowed host names": "Povolené názvy hostitele",
    "The names clients use to reach this memory. localhost and 127.0.0.1 always work; any other name must be listed, which stops DNS-rebinding attacks.":
        "Jména, přes která se klienti k paměti připojují. localhost a 127.0.0.1 fungují vždy; každé jiné jméno musí být v seznamu, což brání útokům typu DNS rebinding.",
    "MCP: allowed IPs (optional)": "MCP: povolené IP (volitelné)",
    "anywhere -- the agent token protects it": "odkudkoli -- chrání to token agenta",
    "Admin web: allowed IPs (required)": "Administrace: povolené IP (povinné)",
    "IP addresses or ranges, comma separated (192.168.1.0/24, 10.8.0.5). This machine itself can always reach the admin web.":
        "IP adresy nebo rozsahy oddělené čárkou (192.168.1.0/24, 10.8.0.5). Tento počítač se do administrace dostane vždy.",
    "Trusted proxies": "Důvěryhodné proxy",
    "none": "žádná",
    "Only from these addresses is X-Forwarded-For believed -- set it to your reverse proxy, or every client looks like the proxy.":
        "Jen od těchto adres se věří hlavičce X-Forwarded-For -- nastav sem svou reverse proxy, jinak budou všichni klienti vypadat jako ona.",
    "Public address": "Veřejná adresa",
    "The address agents on other computers reach this memory at. An agent that adds or reads a file gets a one-time link, and the link starts with it. Empty: the name the agent used.":
        "Adresa, na které se k této paměti připojují agenti z jiných počítačů. Agent, který přidává nebo čte soubor, dostane jednorázový odkaz a ten touto adresou začíná. Prázdné: jméno, které použil agent.",
    "Accept a one-time link from another IP address than the agent has":
        "Přijmout jednorázový odkaz i z jiné IP adresy, než má agent",
    "Only if the agent and the commands it runs reach this memory from different addresses. Whoever gets hold of an unused link could then send a file with it from anywhere.":
        "Jen pokud agent a příkazy, které spouští, přicházejí k této paměti z různých adres. Kdo by získal nepoužitý odkaz, mohl by s ním pak poslat soubor odkudkoli.",
    "Agents on this machine may name files by path": "Agenti na tomto počítači smějí zadávat soubory cestou",
    "Such an agent can attach and overwrite any file this server can reach. An agent that comes through a tunnel, or a proxy that adds no X-Forwarded-For, looks as if it were on this machine: then choose no. Automatic is yes only while nothing but this machine can connect.":
        "Takový agent může přiložit a přepsat jakýkoli soubor, na který tento server dosáhne. Agent, který přichází tunelem nebo přes proxy bez hlavičky X-Forwarded-For, vypadá, jako by byl na tomto počítači: pak zvol ne. Automaticky znamená ano jen tehdy, když se nemůže připojit nikdo jiný než tento počítač.",
    "Automatic (now: {state})": "Automaticky (teď: {state})",
    "yes": "ano",
    "no": "ne",
    "Accept the agent key in the URL (?key=)": "Přijímat klíč agenta v URL (?key=)",
    "Only for clients that cannot send an Authorization header (LM Studio). The key then shows up in proxy logs.":
        "Jen pro klienty, kteří neumí poslat hlavičku Authorization (LM Studio). Klíč se pak objevuje v logu proxy.",
    "Address and port take effect after a restart; the lists apply immediately.":
        "Adresa a port platí po restartu; seznamy platí okamžitě.",
    "The port must be between 1 and 65535.": "Port musí být mezi 1 a 65535.",
    "The admin web needs at least one allowed address or range.":
        "Administrace potřebuje aspoň jednu povolenou adresu nebo rozsah.",
    "Encryption in the application": "Šifrování přímo v aplikaci",
    "off (plain HTTP / TLS proxy in front)": "vypnuto (HTTP / TLS proxy před aplikací)",
    "self-signed certificate": "self-signed certifikát",
    "my own certificate": "vlastní certifikát",
    "Certificate": "Certifikát",
    "self-signed": "self-signed",
    "issued by a CA": "vydaný certifikační autoritou",
    "valid until": "platný do",
    "No certificate yet.": "Zatím žádný certifikát.",
    "Generate a new self-signed certificate": "Vygenerovat nový self-signed certifikát",
    "Download the certificate": "Stáhnout certifikát",
    "Certificate (PEM, chain allowed)": "Certifikát (PEM, i s řetězcem)",
    "Private key (PEM, unencrypted)": "Privátní klíč (PEM, nešifrovaný)",
    "Upload my own certificate": "Nahrát vlastní certifikát",
    "A new certificate or mode takes effect after a restart. Clients must trust a self-signed certificate (Claude Code: NODE_EXTRA_CA_CERTS).":
        "Nový certifikát nebo režim platí po restartu. Klienti musí self-signed certifikátu důvěřovat (Claude Code: NODE_EXTRA_CA_CERTS).",
    "Unknown TLS mode.": "Neznámý režim TLS.",
    "Upload a certificate and key first.": "Nejdřív nahraj certifikát a klíč.",
    "Both files are needed.": "Jsou potřeba oba soubory.",
    "Invalid request (CSRF).": "Neplatný požadavek (CSRF).",
    # second brain UI (PR 3)
    "Folders": "Složky",
    "All": "Vše",
    "Backlinks": "Zpětné odkazy",
    "No other records link here yet.": "Žádný jiný záznam sem zatím neodkazuje.",
    "Edit": "Upravit",
    "Split": "Rozdělený",
    "Close": "Zavřít",
    "Changes": "Změny",
    "Actions": "Akce",
    "Text": "Text",
    "What this version changed": "Co tato verze změnila",
    "What has changed since": "Co se od té doby změnilo",
    "The text is the same.": "Text je stejný.",
    "Try a search": "Vyzkoušet hledání",
    "found by words": "nalezeno podle slov",
    "found by meaning": "nalezeno podle významu",
    "found by words and meaning": "nalezeno podle slov i významu",
    "score": "skóre",
    "Nothing found.": "Nic se nenašlo.",
    "all records": "všechny záznamy",
    "The meaning model is not installed, so only words are searched.": "Model pro hledání podle významu není nainstalovaný, hledá se jen podle slov.",
    "Search by meaning does not work, so only words are searched.": "Hledání podle významu nefunguje, hledá se jen podle slov.",
    "What an agent finds for a question, in what order and why.": "Co agent na dotaz najde, v jakém pořadí a proč.",
    "Question": "Dotaz",
    "as the agent": "jako agent",
    "Search": "Hledat",
    "Restore this version": "Obnovit tuto verzi",
    "Restore version #{n}? Current content will stay in history.":
        "Obnovit verzi #{n}? Současný obsah zůstane v historii.",
    "Insert wiki-link": "Vložit wiki-odkaz",
    "Broken link: target record does not exist": "Rozbitý odkaz: cílový záznam neexistuje",
    "No matching records": "Žádné odpovídající záznamy",
    "Failed to load version.": "Nepodařilo se načíst verzi.",
    "Failed to restore version.": "Nepodařilo se obnovit verzi.",
    # knowledge graph UI (PR 4)
    "Graph": "Graf",
    "Knowledge graph": "Vědomostní graf",
    "Local graph": "Lokální graf",
    "Open full graph": "Otevřít celý graf",
    "Reset view": "Resetovat pohled",
    "Zoom in": "Přiblížit",
    "Zoom out": "Oddálit",
    "Depth": "Hloubka",
    "Highlight…": "Zvýraznit…",
    "No linked neighbors yet.": "Zatím žádné propojené záznamy.",
    "No records match this filter.": "Tomuto filtru neodpovídají žádné záznamy.",
    "Records are grouped by their links, names and tags. Click a group to look closer, click a record to open it, Esc goes back. Point at a record to see what it is linked to.":
        "Záznamy jsou ve skupinách podle odkazů, názvů a štítků. Kliknutím skupinu přiblížíš, kliknutím na záznam ho otevřeš, Esc vrátí zpět. Najeď na záznam a uvidíš, s čím je propojený.",
    "Other records": "Ostatní záznamy",
    "Drag nodes to move, scroll to zoom, click a node to open.":
        "Uzly lze přesouvat tažením, kolečkem přibližovat, kliknutím záznam otevřeš.",
    "Show all": "Zobrazit vše",
    "Focus": "Zaměření",
    "Failed to load graph.": "Nepodařilo se načíst graf.",
}

TEXTS = {"cs": CS, "de": de.TEXTS, "es": es.TEXTS, "fr": fr.TEXTS, "it": it.TEXTS,
         "pl": pl.TEXTS}


def set_lang(code: str | None) -> None:
    _lang.set(code if code in LANGS else DEFAULT_LANG)


def get_lang() -> str:
    return _lang.get()


def t(text: str) -> str:
    """Translate into the current language; without a translation returns the original (English)."""
    return TEXTS.get(_lang.get(), {}).get(text, text)
