"""The services this app knows."""
from pathlib import Path

from .claude import Claude
from .codex import ChatGPT
from .engine import moment  # noqa: F401

KINDS = {"claude": Claude, "chatgpt": ChatGPT}


def present():
    """Logins this computer already has."""
    home = Path.home()
    return [k for k, f in (("claude", home / ".claude/.credentials.json"), ("chatgpt", home / ".codex/auth.json")) if f.exists()]
