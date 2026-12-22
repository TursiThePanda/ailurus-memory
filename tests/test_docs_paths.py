"""Every script, module and file that the documentation says to run exists.

The sources moved into the ai_memory package in 1.2.0, and commands naming the old
top-level files stayed behind: the backup line in the Docker guide pointed at a file the
image does not have, so whoever scheduled it had no backup, and install.sh died calling a
cli.py that was gone. Nothing runs the documentation, so this reads it and checks what it
names. CHANGELOG.md is history and is left out.
"""

import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ok = True


def check(label: str, cond: bool) -> None:
    global ok
    ok = ok and cond
    print(f"  {'OK  ' if cond else 'FAIL'} {label}")


def sources() -> list[Path]:
    found = [ROOT / n for n in ("README.md", "SECURITY.md", "Dockerfile",
                                "docker-compose.yml", "run-tests.sh")]
    for folder in ("docs", "docker", "packaging", "scripts"):
        found += [p for p in (ROOT / folder).rglob("*")
                  if p.suffix in (".md", ".txt", ".sh", ".yml", ".py")]
    return found


# What runs a script: python, python3, a venv's python, "$PY" in the shell scripts.
PYTHON = r'(?:\bpython3?(?:\.exe)?|\$\{?PY(?:THON)?\}?"?)\s+(?:-[IBu]\s+)*'
PATTERNS = {
    "script": [PYTHON + r'"?(?:\$\{?REPO\}?/|/app/)?([\w./\\-]+\.py)\b',
               # `cli.py status`: a command written without its interpreter
               r"`([\w./\\-]+\.py) +[a-z-][^`]*`"],
    "module": [r"(?:\bpython3?(?:\.exe)?|\$\{?PY(?:THON)?\}?\"?)\s+(?:-[IBu]\s+)*-m\s+([A-Za-z_][\w.]*)",
               r'\s-c\s+"(?:from|import)\s+([\w.]+(?:\s+import\s+\w+)?)'],
    "file": [r"(?<![\w.])/app/([\w./-]*\w)",
             r"(?<![\w.])\./([\w./-]+\.sh)\b",
             r"(?:pyinstaller|ISCC\.exe\")\s+(?:--?[\w-]+\s+)*([\w.\\/-]+\.(?:spec|iss))",
             r"\bin \(([\w\\/.-]*\*\.py)\)"],
}


# Run with `-m` in the documentation and installed with pip, so not in this checkout.
THIRD_PARTY = {"pip", "PyInstaller"}


def module_exists(name: str) -> bool:
    """`ai_memory.x.y`, or `package import module` as it stands after -c "from ...."""
    package, _, member = re.sub(r"\s+import\s+", " ", name).partition(" ")
    if package.split(".")[0] != "ai_memory":
        top = package.split(".")[0]
        return top in sys.stdlib_module_names or top in THIRD_PARTY

    def is_module(dotted: str) -> bool:
        path = ROOT.joinpath(*dotted.split("."))
        return path.with_suffix(".py").is_file() or (path / "__init__.py").is_file()

    if not is_module(package):
        return False
    # `from ai_memory.core import paths` -- a submodule; a lower-case name that is not
    # one is a typo or a module that moved.
    return not member or not member.islower() or is_module(f"{package}.{member}")


def exists(kind: str, target: str, folder: Path = ROOT) -> bool:
    """`folder` is where the naming file sits: a script may run its neighbour."""
    if kind == "module":
        return module_exists(target)
    target = target.replace("\\", "/")
    if "*" in target:
        return any(ROOT.glob(target))
    if target.startswith("/"):
        # An absolute path in the image build: what the Dockerfile copied there.
        copies = re.findall(r"^COPY (\S+) (\S+)\s*$",
                            (ROOT / "Dockerfile").read_text(encoding="utf-8"), re.MULTILINE)
        return any(dst == target and (ROOT / src).is_file() for src, dst in copies)
    return (ROOT / target).exists() or (folder / target).exists()


def references(text: str):
    for kind, patterns in PATTERNS.items():
        for pattern in patterns:
            for m in re.finditer(pattern, text):
                yield kind, m.group(1), text.count("\n", 0, m.start()) + 1


# --- the reader itself: a pattern that matches nothing would pass everything ------
SAMPLES = {
    "docker exec ailurus-memory python /app/backup.py --dest /backup": ("script", "backup.py"),
    '"$PY" "$REPO/cli.py" install-service': ("script", "cli.py"),
    "check with `cli.py status` afterwards": ("script", "cli.py"),
    r".venv\Scripts\python -m ai_memory.backup": ("module", "ai_memory.backup"),
    "python3 -m backup --dest /mnt/nas": ("module", "backup"),
    r'.venv\Scripts\python -c "import paths; print()"': ("module", "paths"),
    r"pyinstaller --clean --noconfirm ai-memory.spec": ("file", "ai-memory.spec"),
    "./packaging/setup.sh --semantic": ("file", "packaging/setup.sh"),
}
for line, (kind, target) in SAMPLES.items():
    found = [(k, t) for k, t, _ in references(line)]
    check(f"a stale reference is caught: {line}",
          (kind, target) in found and not exists(kind, target))

# --- the documentation ------------------------------------------------------------
seen = {"script": 0, "module": 0, "file": 0}
missing = []
for source in sources():
    for kind, target, line in references(source.read_text(encoding="utf-8")):
        seen[kind] += 1
        if not exists(kind, target, source.parent):
            missing.append(f"{source.relative_to(ROOT).as_posix()}:{line}: {kind} {target}")

check(f"the documentation was actually read ({seen})", all(seen.values()))
check("every script, module and file it runs exists" +
      "".join(f"\n         {m}" for m in missing), not missing)

# The image has only what the Dockerfile copies, not the whole checkout.
docker_docs = [ROOT / "docs/install/docker.md", ROOT / "docs/install/portainer.md",
               ROOT / "docker-compose.yml"]
inside = [t for p in docker_docs for t in
          re.findall(r"docker exec[^\n`]*?-m (ai_memory[\w.]*)", p.read_text(encoding="utf-8"))]
check("the Docker backup command names a module the image ships",
      "ai_memory.features.backup" in inside
      and "COPY ai_memory/ /app/ai_memory/" in (ROOT / "Dockerfile").read_text(encoding="utf-8"))

print("\nALL PASSED" if ok else "\nFAILURES")
sys.exit(0 if ok else 1)
