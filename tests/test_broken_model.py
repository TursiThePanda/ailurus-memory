"""An embedding model that is installed but does not work: the search goes on by words, and
the log, the status and the admin web say why. Runs without the model.

    python tests/test_broken_model.py
"""
import contextlib
import io
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    import numpy  # noqa: F401
except ImportError:
    print("SKIPPED -- numpy is not installed (it comes with the semantic extra)")
    sys.exit(0)

from starlette.testclient import TestClient  # noqa: E402

from ai_memory.core.store import SecureStore  # noqa: E402
from ai_memory.features import embed, semantic  # noqa: E402
from ai_memory.server import server  # noqa: E402
from ai_memory.web import webapp  # noqa: E402

PW = "broken-model-passphrase"
REASON = "AttributeError: no enable_padding"
ok = True


def check(label: str, cond) -> None:
    global ok
    ok = ok and bool(cond)
    print(f"  {'OK  ' if cond else 'FAIL'} {label}")


calls = 0


def broken():
    global calls
    calls += 1
    raise AttributeError("no enable_padding")


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    embed.MODEL_DIR = Path(tmp)
    for f in embed._FILES:
        (Path(tmp) / f).write_bytes(b"")
    embed._deps = lambda: True
    embed._load = broken
    s = server.STORE = webapp.STORE = SecureStore(os.path.join(tmp, "memory.db"), PW)
    s.write(content="The kettle boils at noon.", description="kettle in the kitchen",
            agent="claude", namespace="shared", name="kettle")
    # without a vector the search would not ask the model at all
    s.set_vector("shared", "kettle", [1.0] + [0.0] * (embed.DIM - 1), "fp", model=embed.MODEL_ID)

    check("no error before the model is used", embed.status()["last_error"] == "")
    c = TestClient(webapp.app)
    csrf = lambda page: re.search(r'name=csrf value="([0-9a-f]+)"', page.text).group(1)  # noqa: E731
    c.post("/login", data={"password": PW, "csrf": csrf(c.get("/login"))})
    check("the overview is quiet too", "Search by meaning does not work" not in c.get("/").text)

    log = io.StringIO()
    with contextlib.redirect_stderr(log):
        hits = [server.memory_search("kettle in the kitchen") for _ in range(3)]
    check("the model was really asked, every time", calls == 3)
    check("the search still finds by words",
          all([(h["name"], h["found_by"]) for h in x] == [("kettle", "words")] for x in hits))
    check("...with the excerpt", "match" in hits[0][0])
    check("the log has the reason once", log.getvalue().count(REASON) == 1)
    check("the status has it", embed.status()["last_error"] == REASON)
    check("the files are there, so it still counts as installed", embed.is_ready())

    page = c.get("/search", params={"q": "kettle in the kitchen"})
    check("the search page works and says so", page.status_code == 200 and "kettle" in page.text
          and "Search by meaning does not work" in page.text and REASON in page.text)
    check("the overview says so", REASON in c.get("/").text)

    # --- it works again ---
    embed._load = lambda: None
    embed._embed = lambda texts: numpy.array([[1.0] + [0.0] * (embed.DIM - 1)] * len(texts),
                                             dtype=numpy.float32)
    check("a model that works again finds by meaning",
          server.memory_search("kettle in the kitchen")[0]["found_by"] == "both")
    check("...and the error is gone", embed.status()["last_error"] == ""
          and "Search by meaning does not work" not in c.get("/").text)
    s.close()

print("\n" + ("BROKEN MODEL OK" if ok else "BROKEN MODEL FAILED"))
sys.exit(0 if ok else 1)
