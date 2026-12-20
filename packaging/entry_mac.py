"""PyInstaller entry point of the macOS TRIAL build.

It is not the real product and must not be mistaken for it, so everything that would
tie it to a real installation is set here, BEFORE ai_memory.cli is imported (cli reads
the port and the directories at import time). `setdefault`, so a test can still point
it at a temporary data directory.

The server halves are this same executable run again as `_serve-app` (cli.child_command);
they inherit this environment, so they land in the same trial directory and port.
"""
import os
import sys
from pathlib import Path

DATA = Path.home() / "Library" / "Application Support" / "Ailurus Memory Trial"
for key, value in {
    "AI_MEMORY_DATA_DIR": str(DATA),
    "AI_MEMORY_CONFIG_DIR": str(DATA),
    "AI_MEMORY_ATTACHMENT_DIR": str(DATA / "attachments"),   # not ~/Library/Caches/ai-memory
    "AI_MEMORY_HOST": "127.0.0.1",
    "AI_MEMORY_PORT": "18080",
    "AI_MEMORY_KEYCHAIN_SERVICE": "ailurus-memory-trial",     # not "ai-memory"
}.items():
    os.environ.setdefault(key, value)

if len(sys.argv) == 1:
    # Started from Finder: the menu-bar app. Any argument (setup, status, _serve-app...)
    # is the ordinary command line.
    os.umask(0o077)
    from ai_memory.desktop import mac
    sys.exit(mac.run())

from ai_memory.cli import main

sys.exit(main())
