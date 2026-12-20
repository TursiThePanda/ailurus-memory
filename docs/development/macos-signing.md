# macOS: the signing certificate

The macOS app is signed with one self-made certificate, **"Ailurus Memory Signing"**, kept
by the maintainer. It is not a paid Apple Developer ID and does not make the app
notarised. What it buys: every version carries the same *designated requirement* (it
names the certificate), so macOS and Sparkle treat 0.0.1 and 0.0.2 as the same program.
An ad-hoc signature has no such identity: each build is a new program to macOS, and the
Keychain asks for access again after every update.

Nobody but the maintainer needs this page. The build works without a certificate (ad hoc).

## 1. Make the certificate (once, on the maintainer's Mac)

1. Open **Keychain Access**. In the menu: **Keychain Access → Certificate Assistant →
   Create a Certificate…**
2. Name: `Ailurus Memory Signing` (the release workflow checks this exact name).
   Identity Type: **Self Signed Root**. Certificate Type: **Code Signing**.
3. Tick **Let me override defaults**, then in the next steps: validity **3650** days,
   RSA, key size **2048 bits** or more. Leave the rest as it is, and keep the certificate
   in the **login** keychain.
4. The certificate and its private key appear under **My Certificates**. Do not set it to
   *Always Trust*: codesign does not need that, and the app's requirement pins the
   certificate itself.

Losing the private key means a new certificate, and installed copies cannot then update
to a build signed with it. Keep the `.p12` of step 2 below in a safe place.

## 2. Export it for GitHub (once)

1. In **Keychain Access → My Certificates**, select `Ailurus Memory Signing`
   (the certificate with its key beneath it), right-click → **Export…**
2. Format **Personal Information Exchange (.p12)**, file name e.g. `ailurus-sign.p12`.
   Choose a long random password; the export asks for it, then for the login password.
3. Put the file into the clipboard as one line of base64 and paste it into the secret:

   ```bash
   base64 -i ailurus-sign.p12 | pbcopy
   ```

   GitHub → repository **Settings → Secrets and variables → Actions** (or the
   `macos-release` environment, see `.github/workflows/release.yml`):
   - `AILURUS_SIGN_P12`: the pasted base64
   - `AILURUS_SIGN_P12_PASSWORD`: the password from step 2
4. Move `ailurus-sign.p12` to a safe place (a password manager attachment, an encrypted
   disk image) and empty the clipboard. Do not leave it in Downloads.

## 3. Build with it

```bash
export AILURUS_SIGN_IDENTITY="Ailurus Memory Signing"     # the name in the Keychain
./packaging/build_macos.sh 0.0.1
```

- Unset: ad hoc (`-`), as before.
- `AILURUS_SIGN_KEYCHAIN` names a keychain *file* when the identity is not in the default
  search list (the release workflow uses a throw-away one).
- The first signing run asks for access to the private key ("codesign wants to use
  key…"). Choose **Always Allow**, or it asks for every file of the bundle.
- Check: `codesign -d -r- "dist/macos/0.0.1/Ailurus Memory.app"` prints
  `designated => identifier "…" and certificate leaf = H"<sha1>"` (for a self-made
  certificate some macOS versions print `certificate root = H"…"`; both pin the
  certificate). An ad-hoc build prints `cdhash H"…"`, which changes with every build.

## 4. The try before a release

`./packaging/try_update_macos.sh build` builds 0.0.1 and 0.0.2 with the identity above,
checks that both carry the same designated requirement, and makes the package (old DMG,
update source, `serve.sh`, `README.txt`). Run it once with the identity and once without
it (ad hoc) to see the difference: after the update, with the certificate the Keychain
must not ask for access again; ad hoc it does.

## Nested libraries (PyInstaller) and the identity

`sign_macos.sh` signs every Mach-O file on its own, deepest first, then Sparkle's bundles
from the inside out, then the app; `--deep` is not used. These steps do not depend on the
identity: `codesign --force --sign <identity>` replaces whatever signature PyInstaller
left (`codesign_identity=None`, on arm64 PyInstaller's own ad-hoc signature), and the app
is not built with the hardened runtime, so library validation does not demand that the
libraries and the app share a signer. With a certificate the differences are only these:
the key prompt above, `--timestamp=none` (a self-made certificate cannot be time-stamped
by Apple), and the form of the designated requirement.

This was reasoned from the script and Apple's documentation; it has not been run with a
real certificate by the agent that wrote it (no certificate, by design). The first
`try_update_macos.sh build` with the identity is the test: its requirement check and
`codesign --verify --deep --strict` at the end of `sign_macos.sh` fail loudly if a nested
file is wrong.
