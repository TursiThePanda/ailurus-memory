"""Every language of the admin web has every text, with the same placeholders.

    python tests/test_translations.py
"""
import ast
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("PYTHON_KEYRING_BACKEND", "keyring.backends.fail.Keyring")

from ai_memory.web import i18n  # noqa: E402

PLACEHOLDER = re.compile(r"\{[a-z_]*\}")
failures = 0


def check(what: str, wrong) -> None:
    global failures
    wrong = list(wrong)
    print(("  ok   " if not wrong else "  FAIL ") + what)
    for item in wrong[:10]:
        print("         ", item)
    failures += bool(wrong)


# The texts the pages really ask for: every plain string given to t(). A dict looked up
# inside t() has keys that are not texts, so only its values count.
def texts(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.value
    elif isinstance(node, ast.IfExp):
        yield from texts(node.body)
        yield from texts(node.orelse)
    elif isinstance(node, ast.Subscript) and isinstance(node.value, ast.Dict):
        for value in node.value.values:
            yield from texts(value)


used = set()
for source in (ROOT / "ai_memory").rglob("*.py"):
    for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "t" and node.args:
            used.update(texts(node.args[0]))
check("the search for texts in the code finds them", [] if len(used) > 300 else [len(used)])

wanted = used | set(i18n.CS)
check("every offered language has its texts", set(i18n.LANGS) - {"en"} ^ set(i18n.TEXTS))
for code, table in i18n.TEXTS.items():
    check(f"{code}: no text is missing", sorted(wanted - set(table)))
    check(f"{code}: no text is left over", sorted(set(table) - wanted))
    check(f"{code}: placeholders are the same",
          [k for k, v in table.items()
           if sorted(PLACEHOLDER.findall(k)) != sorted(PLACEHOLDER.findall(v))])
    check(f"{code}: no empty text", [k for k, v in table.items() if k.strip() and not v.strip()])
    check(f"{code}: spaces at the ends are kept",
          [k for k, v in table.items()
           if (k[:1] == " ", k[-1:] == " ") != (v[:1] == " ", v[-1:] == " ")])
    if code != "cs":
        # A straight quote ends a string in the page's JavaScript.
        check(f"{code}: no straight quotes", [v for v in table.values() if "'" in v or '"' in v])

# A text given twice silently replaces the first one.
for source in (ROOT / "ai_memory" / "web" / "translations").glob("*.py"):
    for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Dict):
            keys = [ast.literal_eval(k) for k in node.keys]
            check(f"{source.stem}: no text is there twice", {k for k in keys if keys.count(k) > 1})

i18n.set_lang("de")
check("the chosen language is used", [] if i18n.t("Settings") == i18n.TEXTS["de"]["Settings"] else ["Settings"])
i18n.set_lang("xx")
check("an unknown language falls back to English", [] if i18n.t("Settings") == "Settings" else ["Settings"])

print("ALL TRANSLATIONS PASSED" if not failures else f"{failures} FAILED")
sys.exit(1 if failures else 0)
