"""The skill the server offers to agents: how to write a good record.

Served through the MCP Skills extension (`io.modelcontextprotocol/skills`, SEP-2640), so
a client that knows it finds the skill on its own and always gets the text that fits the
tools of this version. Other clients can be given the file, it is plain Markdown.

The text is part of the program: tests/test_skill.py fails when it names a tool or an
option this server does not have. It carries no version number, because clients ask the
user again whenever the text of a skill changes, and a new number alone is no change.

The library calls its API provisional. That is why nothing else imports it, and why a
server without it (mcp older than 2.4) starts as before and only offers no skill.
"""
from __future__ import annotations

import sys
from pathlib import Path

NAME = "memory-curation"
DIR = Path(__file__).resolve().parents[1] / "skills"
FILE = DIR / NAME / "SKILL.md"


def extensions() -> dict:
    """Keyword arguments for MCPServer: the extension with the skill, or none."""
    try:
        from mcp.extensions.skills.server import Skills
        return {"extensions": [Skills(DIR / NAME)]}
    except Exception as e:  # noqa: BLE001 -- a memory without the skill beats none at all
        print(f"[ai-memory] the {NAME} skill is not offered: {type(e).__name__}: {e}",
              file=sys.stderr)
        return {}
