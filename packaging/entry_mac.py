"""PyInstaller entry point of the macOS app.

Nothing is preset here: the port, the host, the data folder and the Keychain entry are
the same defaults as on Windows and Linux (127.0.0.1:8080, platformdirs' folders,
"ai-memory"). The server halves are this same executable run again as `_serve-app`
(cli.child_command), so they see the same defaults.
"""
import os
import sys

if len(sys.argv) == 1:
    # Started from Finder: the menu-bar app. Any argument (setup, status, _serve-app...)
    # is the ordinary command line.
    os.umask(0o077)
    from ai_memory.desktop import mac
    sys.exit(mac.run())

from ai_memory.cli import main

sys.exit(main())
