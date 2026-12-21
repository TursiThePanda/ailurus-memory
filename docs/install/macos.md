# Ailurus Memory on a Mac

A private, encrypted memory that several AI assistants can share, living in the menu bar.
Everything in it is encrypted with a passphrase only you know. The program listens on
your own computer (`127.0.0.1`) and makes no outbound connection. The only exceptions
are the optional update check of the admin web (off by default) and **Check for
Updates…** in the menu, which runs only when you click it.

**Requirements:** a Mac with Apple Silicon (M1 or newer) and macOS 13 Ventura or later.
Tested on macOS 27. Intel Macs are not supported.

---

## 1. Download and check

Download `ailurus-memory-<version>-macos.dmg` and `SHA256SUMS` from the
[latest release](https://github.com/TursiThePanda/ailurus-memory/releases/latest). In the
folder with both files:

```bash
shasum -a 256 -c SHA256SUMS --ignore-missing
```

The line for the `.dmg` must say `OK`. If it does not, do not open the file.

## 2. Install

1. Double-click the `.dmg`. A window opens with **Ailurus Memory**, an **Applications**
   shortcut and a short note, `First launch.txt`.
2. Drag **Ailurus Memory** onto **Applications**.
3. Eject the disk image (the eject button next to it in the Finder sidebar).

Run the app from Applications. "Start at login" and updates need it there.

## 3. The first start: "Open Anyway"

Ailurus Memory is free software. It is signed with its own certificate, not with a paid
Apple Developer ID, and it is not notarised by Apple. So the first time you open it,
macOS refuses. This is expected, and it happens once.

1. Open **Ailurus Memory** from Applications. macOS says it did not open the app (the
   wording differs between macOS versions) and offers **Done** or **Move to Bin**.
   Choose **Done**.
2. Open **System Settings → Privacy & Security**.
3. Scroll down to the **Security** section. It says that *"Ailurus Memory" was blocked
   to protect your Mac* (or similar) and has a button **Open Anyway**. Click it.
4. Confirm with your password or Touch ID, then choose **Open** in the next dialog.

macOS shows the button only for about an hour after a blocked attempt. If it is gone,
open the app once more and look again.

Updates installed from the menu do not need **Open Anyway** again. If you saved the
passphrase in the Keychain, macOS has one other question after an update, see
[Updates](#6-updates).

If you prefer Terminal, this removes the mark that makes macOS check the app, which is
what the button does:

```bash
xattr -dr com.apple.quarantine "/Applications/Ailurus Memory.app"
```

## 4. First run

1. A window asks for a **master passphrase**. Choose one and confirm it.
2. **Put that passphrase in a password manager before you go further.** It is never
   stored anywhere, not by the program and not in any backup. If you lose it, every copy
   of your memory is unreadable for good. There is no recovery, by design.
3. A window shows the settings to paste into your AI client. Use **Copy everything**.
   The agent key in it is shown **once**.
4. An icon appears in the menu bar (there is no Dock icon). That is the program running.

Your memory lives in `~/Library/Application Support/ai-memory/`: the encrypted database
`memory.db` and a `logs` folder. Back that folder up and you have backed up the lot.

## 5. The menu bar

| Item | What it does |
|---|---|
| **Open admin web** | opens <http://127.0.0.1:8080> in your browser; sign in with the passphrase |
| **Open log folder** | opens the folder with the logs |
| **Check for Updates…** | see [Updates](#6-updates) |
| **Start at login** | off by default; writes a login item in `~/Library/LaunchAgents`, and only when the app is in Applications |
| **Remember passphrase in Keychain** | the app unlocks the memory by itself when it starts. Anything running as your user can read the passphrase back, so this is a convenience, not extra protection. **Forget passphrase in Keychain** undoes it |
| **Quit (stops the memory)** | the key exists only in RAM, so after Quit nothing is left unlocked |

Connecting Claude Code, Gemini CLI, LM Studio and others works as on any other system:
see [Connect an agent](../../README.md#connect-an-agent). The URL is
`http://127.0.0.1:8080/mcp`.

## 6. Updates

**Check for Updates…** fetches the update feed of the latest release
(`https://github.com/TursiThePanda/ailurus-memory/releases/latest/download/appcast.xml`).
If there is a newer version, Sparkle downloads it, checks its signature against the key
inside the app, and replaces the app. The app never checks by itself.

If you saved the passphrase in the Keychain, macOS asks once after every update whether
Ailurus Memory may use it. Choose **Always Allow**. The app is signed with our own
certificate and not with a paid Apple one, so macOS does not carry the permission over to
the new version.

## 7. Removing it

Quit the app from the menu, drag **Ailurus Memory** from Applications to the Bin. That
**leaves your memory alone**, on purpose. Before that, use **Start at login** to turn off
the login item and **Forget passphrase in Keychain** if you had saved it.

To delete the memory too, remove `~/Library/Application Support/ai-memory/`, and know
that no backup of it can be read without your passphrase either.

## Problems

- **"Ailurus Memory is damaged and can't be opened."** The download is incomplete or has
  been changed. Check it against `SHA256SUMS` and download it again.
- **No "Open Anyway" button.** Open the app first, then go to the settings page; macOS
  shows the button only after a blocked attempt, and only for a while.
- **"Port 8080 on 127.0.0.1 is already in use".** Another program has the port. Quit it,
  or change the port (see the [user guide](../user-guide.md#configuration-env)).
- **Nothing in the menu bar.** Look in `~/Library/Application Support/ai-memory/logs`.
  A failure at start also opens a dialog with the error.
- Problems and ideas: [issues](https://github.com/TursiThePanda/ailurus-memory/issues).
  Report security problems privately, as [SECURITY.md](../../SECURITY.md) describes.
