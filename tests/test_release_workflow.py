"""The release workflow's own promises, checked from its text.

A workflow cannot be run here, so what can be checked is what it was written to guarantee:
every action pinned to a commit, the macOS job that runs outside code holding no secret,
the secrets confined to the one job that signs, the Windows and Linux jobs and the assets
they produce still there, the DMG in SHA256SUMS. Plain text matching, deliberately: the
suite has no YAML library, and a parser would also hide the one thing that matters, which
is what the file literally says.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(os.path.abspath(__file__)).parent.parent
sys.path.insert(0, str(HERE))

checks = []


def check(label, ok, detail=""):
    checks.append((label, bool(ok)))
    print(("  ok   " if ok else "  FAIL ") + label + (f"  -- {detail}" if detail and not ok else ""))


def jobs(text: str) -> dict[str, str]:
    """job name -> its text, from the `jobs:` key to the end."""
    body = text.split("\njobs:\n", 1)[1]
    parts = re.split(r"^  ([A-Za-z0-9_-]+):\n", body, flags=re.M)
    return {parts[i]: parts[i + 1] for i in range(1, len(parts), 2)}


def main():
    wf = HERE / ".github" / "workflows" / "release.yml"
    text = wf.read_text(encoding="utf-8")
    code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
    j = jobs(code)

    check("the jobs are there",
          set(j) == {"version", "windows", "linux", "macos-build", "macos-sign", "macos-trial", "release"},
          str(sorted(j)))

    # ---- pins
    loose = [l.strip() for l in code.splitlines()
             if re.match(r"\s*-?\s*uses:", l) and not re.search(r"@[0-9a-f]{40}\b", l)]
    check("every action is pinned to a full commit SHA", not loose, str(loose))
    check("workflow-level permissions are empty", re.search(r"^permissions: \{\}$", code, re.M))

    # ---- secrets
    holders = {name for name, body in j.items() if "secrets." in body.replace("secrets.GITHUB_TOKEN", "")}
    check("the signing secrets appear in macos-sign only", holders == {"macos-sign"}, str(holders))
    for s in ("AILURUS_SIGN_P12", "AILURUS_SIGN_P12_PASSWORD", "SPARKLE_ED_PRIVATE_KEY"):
        check(f"macos-sign uses {s}", f"secrets.{s}" in j["macos-sign"])
    build = j["macos-build"]
    check("macos-build has no secret of any kind (not even the token by name)", "secrets." not in build)
    check("macos-build has a read-only token", "contents: read" in build and "write" not in build)
    check("macos-build signs ad hoc (no identity given)", "AILURUS_SIGN_IDENTITY" not in build)
    check("macos-build runs the whole suite and requires PyObjC",
          "./run-tests.sh" in build and "import objc, AppKit" in build)
    check("macos-build is not what the signing job runs: sign job never executes the built app",
          "./packaging/build_macos.sh" not in j["macos-sign"] and "run-tests" not in j["macos-sign"])
    check("macos-sign checks the DMG against the build's checksum",
          "needs.macos-build.outputs.sha256" in j["macos-sign"])
    check("macos-sign publishes nothing (read-only token)",
          "contents: read" in j["macos-sign"] and "gh release" not in j["macos-sign"])
    check("only a tag signs", re.search(r"if: github\.ref_type == 'tag'", j["macos-sign"]))
    check("the secret-holding steps name the secret in their own env only",
          all("env:" in j["macos-sign"].split("secrets." + s)[0].rsplit("- name:", 1)[1]
              for s in ("AILURUS_SIGN_P12", "SPARKLE_ED_PRIVATE_KEY")))

    # ---- publishing
    rel = j["release"]
    check("release waits for every platform",
          re.search(r"needs: \[version, windows, linux, macos-sign\]", rel))
    check("release is for a tag only", "github.ref_type == 'tag'" in rel)
    check("the DMG goes into SHA256SUMS (copied before the sums are written)",
          rel.index("macos.dmg") < rel.index("sha256sum -- *"))
    check("the appcast is attached but not summed",
          rel.index("appcast.xml") > rel.index("sha256sum -- *"))
    check("Windows and Linux assets are still collected",
          all(n in rel for n in ("windows-setup.exe", "windows-portable.zip", "linux-portable.tar.gz")))
    check("a manual run publishes nothing: no job but `release` has write permission",
          [n for n, b in j.items() if "write" in b] == ["release"])
    check("the on: block still has the tag trigger and the manual trial",
          "tags: ['v*']" in code and "workflow_dispatch:" in code)

    # ---- the update key gate
    sign_job = j["macos-sign"]
    trial = j["macos-trial"]
    pk = HERE / "packaging"
    sign_sh = (pk / "sign_release_macos.sh").read_text(encoding="utf-8")
    appcast_sh = (pk / "make_appcast_macos.sh").read_text(encoding="utf-8")
    feed_step = sign_job.split("- name: Signed update feed", 1)[1].split("\n      - ", 1)[0]
    check("the feed step checks the feed against the repository's public key",
          "./packaging/make_appcast_macos.sh" in feed_step and "packaging/sparkle-public-key.txt" in feed_step)
    check("make_appcast_macos.sh verifies the signature after generate_appcast",
          appcast_sh.index("generate_appcast") < appcast_sh.index("packaging/verify_update_signature.py"))
    check("the feed is checked before anything is uploaded",
          sign_job.index("make_appcast_macos.sh") < sign_job.index("actions/upload-artifact"))
    check("nothing relies on sign_update --verify (it derives the key from the private one)",
          "sign_update" not in code and "sign_update" not in appcast_sh)
    check("the private update key comes in on stdin, not as an argument",
          "--ed-key-file -" in appcast_sh and "printf '%s' \"$SPARKLE_ED_PRIVATE_KEY\" | ./packaging/make_appcast_macos.sh" in feed_step)
    check("the certificate import goes through import_signing_cert.sh",
          "import_signing_cert.sh" in sign_sh and "security import" not in sign_job + sign_sh)

    # ---- one signing script, two callers (a tag and the trial)
    check("macos-sign and macos-trial both call the same signing script",
          "./packaging/sign_release_macos.sh" in sign_job and "./packaging/sign_release_macos.sh" in trial)
    check("macos-sign and macos-trial both call the same feed script",
          "./packaging/make_appcast_macos.sh" in sign_job and "./packaging/make_appcast_macos.sh" in trial)
    check("neither job signs or imports by hand any more",
          not any(w in body for body in (sign_job, trial)
                  for w in ("codesign", "security ", "hdiutil", "generate_appcast")))
    check("the signing script puts its keychain in the search list and puts the list back",
          "list-keychains -d user -s \"$KC\"" in sign_sh and "list-keychains -d user -s ${SAVED" in sign_sh
          and "trap cleanup EXIT" in sign_sh)

    # ---- the trial: no secret, nothing published, nothing kept
    check("the trial runs for a manual run only", "github.event_name == 'workflow_dispatch'" in trial)
    check("the trial has no secret, no environment, a read-only token, no GitHub token",
          "secrets." not in trial and "environment:" not in trial and "contents: read" in trial
          and "write" not in trial and "github.token" not in trial and "GH_TOKEN" not in trial)
    check("only the trial swaps the update key in the app, the release scripts do not",
          "rekey_dmg_trial_macos.sh" in trial and "SUPublicEDKey" not in sign_job + trial
          and "-replace" not in sign_sh + appcast_sh and "AILURUS_PUBLIC_KEY_FILE" in trial
          and "rekeyed.dmg" in trial)
    rekey_sh = (HERE / "packaging" / "rekey_dmg_trial_macos.sh").read_text(encoding="utf-8")
    check("the trial checks the built app's own update key before it swaps it",
          0 < rekey_sh.find("-extract SUPublicEDKey") < rekey_sh.find("-replace SUPublicEDKey")
          and "packaging/sparkle-public-key.txt" in rekey_sh)
    check("the feed script keeps and shows generate_appcast's output",
          "generate_appcast.log" in appcast_sh and 'cat "$work/generate_appcast.log"' in appcast_sh)
    check("the trial uploads nothing and publishes nothing",
          "upload-artifact" not in trial and "gh release" not in trial and "gh api" not in trial)
    check("the trial uses a throw-away certificate and key",
          "make_trial_credentials_macos.sh" in trial and "AILURUS_SIGN_P12" not in trial)
    check("no job but macos-sign reads the signing environment",
          [n for n, b in j.items() if "environment:" in b] == ["macos-sign"])
    check("the release job does not wait for the trial", "macos-trial" not in rel.split("steps:")[0])

    # ---- the files the workflow calls
    for f in ("build_macos.sh", "sign_macos.sh", "make_dmg_macos.sh", "import_signing_cert.sh",
              "sign_release_macos.sh", "make_appcast_macos.sh", "make_trial_credentials_macos.sh", "rekey_dmg_trial_macos.sh"):
        p = HERE / "packaging" / f
        check(f"{f} exists and is executable", p.is_file() and os.access(p, os.X_OK))
        if sys.platform == "win32":
            print(f"  note {f} is a macOS script; the syntax check is skipped on Windows")
            continue
        r = subprocess.run(["bash", "-n", str(p)], capture_output=True, text=True)
        check(f"{f} parses", r.returncode == 0, r.stderr)
    check("the DMG's first-launch note exists", (HERE / "packaging" / "macos-first-launch.txt").is_file())
    build_sh = (HERE / "packaging" / "build_macos.sh").read_text(encoding="utf-8")
    check("build_macos.sh pins Sparkle in the two lines the sign job reads",
          re.search(r'^SPARKLE_VERSION="[0-9.]+"$', build_sh, re.M)
          and re.search(r'^SPARKLE_SHA256="[0-9a-f]{64}"$', build_sh, re.M))
    check("build_macos.sh signs through sign_macos.sh", "sign_macos.sh" in build_sh)

    key = HERE / "packaging" / "sparkle-public-key.txt"
    if key.exists():
        import base64
        raw = base64.b64decode(key.read_text(encoding="utf-8").strip(), validate=True)
        check("sparkle-public-key.txt is 32 bytes of base64", len(raw) == 32)
    else:
        print("  note sparkle-public-key.txt is not in the repository yet (a tag build fails on purpose)")

    failed = [l for l, ok in checks if not ok]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} passed")
    sys.exit(1 if failed else 0)


main()
