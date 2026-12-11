# Ailurus Memory in Portainer

This page installs Ailurus Memory as a Portainer stack, all of it from the Portainer web
UI. If you use `docker compose` on the command line instead, read
[docker.md](docker.md). It is the same image either way, so the settings, connecting
clients, the certificate, backups and checking the image signature are described once,
in docker.md, and linked from here.

What you need:

- Portainer (CE or BE) managing a **Linux** Docker host. The image is built for
  linux/amd64 and linux/arm64, so a Raspberry Pi 4/5 with a 64-bit OS works.
- Port 8080 free on that host.
- A master passphrase, kept in a password manager. Everything is encrypted with a key
  derived from it. It is not stored anywhere and not in any backup. **If you lose it,
  the data and every backup of it are unreadable for good.**

---

## 1. Create the stack

**Stacks** → **Add stack** → **Web editor**. Name it `ailurus-memory` and paste:

```yaml
services:
  ailurus-memory:
    image: ghcr.io/tursithepanda/ailurus-memory:latest
    container_name: ailurus-memory
    restart: unless-stopped
    network_mode: host          # the app must see the real client IPs
    stdin_open: true            # so you can type the passphrase in the console
    tty: true
    init: true
    environment:
      AI_MEMORY_ALLOWED_HOSTS: "memory.example.org,localhost,127.0.0.1"
      AI_MEMORY_ADMIN_ALLOW: "127.0.0.1/32,::1/128,192.0.2.0/24"   # your LAN
      # AI_MEMORY_PORT: "8080"
      # Unattended unlock (section 5): uncomment this AND the passphrase volume line.
      # AI_MEMORY_PASSPHRASE_FILE: /run/secrets/ai_memory_passphrase
    volumes:
      - ailurus-data:/data
      # - /srv/ailurus-memory/passphrase.txt:/run/secrets/ai_memory_passphrase:ro
volumes:
  ailurus-data:
```

Change two lines before you deploy:

- `AI_MEMORY_ALLOWED_HOSTS`: the names and addresses your AI clients will put in the
  URL, such as `memory.home.lan` or `192.168.1.50`. A request for any other host name is
  refused.
- `AI_MEMORY_ADMIN_ALLOW`: the addresses allowed to open the admin web, usually your
  LAN range (`192.168.1.0/24`). The host itself always gets in.

Both only seed the first start. After that you change them in the admin web, and
editing the stack does nothing to them. The full list of these variables is in
[docker.md, section 2](docker.md#2-run-it).

Then **Deploy the stack**.

Why `network_mode: host`: the admin web lets people in by their IP address. On Docker's
default bridge network every request seems to come from the bridge gateway, so the app
could not tell your laptop from anyone else. Host networking only works on Linux hosts,
which is why Portainer on Docker Desktop is not covered here.

---

## 2. Unlock it

A new container waits for the passphrase. Until it gets one, it shows as **starting** in
the container list, and agents get errors.

**Containers** → `ailurus-memory` → **Attach** (under *Quick actions*), then
**Connect**. Type the passphrase and press Enter. On the very first start it asks twice,
because a typo would lock the new memory for good. If you see no prompt, it was printed
before you connected: type anyway. Then **Disconnect**.

Use **Attach**, not **Console**. Console starts a new shell inside the container, which
cannot answer a prompt that is waiting in the main process.

The container then shows as **healthy**. After every restart of the container or the
host it is locked again and you repeat this step, unless you set up the unattended
unlock in section 5.

---

## 3. The first agent key

**Containers** → `ailurus-memory` → **Console**, command `/bin/sh`, **Connect**. Then:

```sh
ai-memory-manage add-agent claude-code
```

It asks for the master passphrase and prints the agent's key **once**. Copy it now: it
cannot be read back later, only replaced. Further agents are easier to make in the
admin web.

---

## 4. Open the admin web and connect an agent

Open `https://<host>:8080/` from an address in `AI_MEMORY_ADMIN_ALLOW` and sign in with
the master passphrase. The browser warns about the certificate the first time, because
the container made a self-signed one on its first start. The admin web shows its
fingerprint and lets you download it, so your clients can trust it.

Connecting Claude Code, LM Studio, Gemini CLI and others, and making them trust that
certificate: [docker.md, sections 5 and 6](docker.md#5-connect-your-ai).

---

## 5. Unattended unlock (optional)

For a host that has to come back on its own after a reboot or a power cut. It costs
you something: the passphrase then sits on the same machine as the data it protects, so anyone who can
read that file and the volume has everything. Read [SECURITY.md](../../SECURITY.md)
before you choose this.

Portainer's web editor has no folder next to the stack file, so a Compose `secrets:`
entry with a relative path does not work there. Put the passphrase in a file on the host
instead. On the host, as root:

```sh
mkdir -p /srv/ailurus-memory
printf '%s' 'your passphrase' > /srv/ailurus-memory/passphrase.txt
chown 10001:10001 /srv/ailurus-memory/passphrase.txt
chmod 400 /srv/ailurus-memory/passphrase.txt
```

(The container runs as uid 10001, so the file must belong to that uid.)

Then **Stacks** → `ailurus-memory` → **Editor**, uncomment the
`AI_MEMORY_PASSPHRASE_FILE` line and the passphrase volume line, and **Update the
stack**.

Do not put the passphrase itself into the stack's environment variables. Portainer
stores them and shows them in its UI, and anyone can read them with `docker inspect`.

---

## 6. Upgrading

Make a backup first (section 7). Then **Stacks** → `ailurus-memory` → **Editor** →
**Update the stack**, with re-pulling the image switched on in the dialog that opens.
The data stays on the `ailurus-data` volume. After the restart the memory is locked
again (section 2), unless you use the unattended unlock. Agents reconnect by themselves
once it is unlocked.

On a server you do not watch, pin a version instead of `latest`
(`ghcr.io/tursithepanda/ailurus-memory:1.8.0`) and change the tag on purpose. Read the
[CHANGELOG](../../CHANGELOG.md) before you move to a new minor version.

---

## 7. Backups

The database is already encrypted, so a backup can go anywhere. The passphrase is not
in it: keep the passphrase separately, or the backups are useless.

- In the admin web, **Settings** → **Scheduled export** copies the encrypted file to a
  folder after changes and on a schedule. To land those copies on the host, add a bind
  mount to the stack, for example `- /srv/ailurus-memory/backup:/backup`
  (`chown 10001:10001` that folder), and set the destination to `/backup`.
- **Settings** → **Download a copy** gives you the file in the browser.
- **Settings** → **Import a backup…** restores one while the container runs.

More in [docker.md, section 8](docker.md#8-backups).

---

## If something goes wrong

- **The container stays "starting" and then turns "unhealthy":** it is waiting for the
  passphrase. Attach and unlock it (section 2).
- **Agents get errors after a reboot:** same cause.
- **"Access denied" in the admin web:** your IP is not in the admin allow-list. Add it in
  the admin web from an address that is allowed, or open the admin web from the host
  itself.
- **"421 Misdirected Request" or "host not allowed":** the name in the client's URL is
  not in the allowed host names. Add it in the admin web.
- **Permission denied on `/data` or on the passphrase file:** the folder or file does not
  belong to uid 10001.
