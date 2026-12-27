"""Talks to the official programs of both companies: claude (Claude Code) and codex (comes with the ChatGPT app).

Both run as pure chat: no files, no commands, only web search. Every account has its own folder with its own login.
All callbacks arrive on the main loop.
"""
import base64
import datetime
import json
import mimetypes
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import tomllib
import uuid
import zoneinfo
from pathlib import Path

from gi.repository import GLib

PROMPT = "You are {who}, a helpful assistant in a chat window. Answer in the language of the user. Use Markdown where it helps. You cannot see or change files on this computer; you can search the web."
BEFORE = "This is our conversation so far. Continue it, do not repeat it.\n\n<conversation>\n{0}\n</conversation>\n\n{1}"


def later(fn, *a):
    GLib.idle_add(lambda: fn(*a) and False)


def clean_env(**more):
    """Without what a surrounding Claude Code or an API key would change: the account decides, nothing else."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC_", "OPENAI_", "CODEX_"))}
    return env | more


def span(minutes):
    return "Weekly" if 10000 <= minutes < 11000 else "Monthly" if minutes >= 40000 else f"{round(minutes / 1440)} days" if minutes >= 1440 else f"{round(minutes / 60)} hours"


def model(id, name, about, efforts, usual=""):
    return {"id": id, "name": name, "about": about, "efforts": efforts, "usual": usual}


MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def moment(words, zone):
    """'Dec 27, 7:10am' or '7:10am' as seconds; 0 when it is something else. Not strptime: that reads months in the user's language."""
    m = re.fullmatch(r"(?:([A-Z][a-z]{2}) (\d+)(?:,| at) )?(\d+)(?::(\d+))?([ap])m", words.strip())
    try:
        now = datetime.datetime.now(zoneinfo.ZoneInfo(zone))
        t = now.replace(hour=int(m[3]) % 12 + 12 * (m[5] == "p"), minute=int(m[4] or 0), second=0, microsecond=0)
        if m[1]:
            t = t.replace(month=MONTHS.index(m[1]) + 1, day=int(m[2]))
            if t < now - datetime.timedelta(days=2):
                t = t.replace(year=t.year + 1)
        elif t < now:
            t += datetime.timedelta(days=1)
        return int(t.timestamp())
    except (ValueError, KeyError, TypeError, OSError):
        return 0


class Engine:
    who, models, usual = "", [], ""   # usual: the model of the plan when nobody chose one

    def __init__(self, account, room, changed):
        self.account, self.room, self.changed = account, str(room), changed
        self.signed, self.mail, self.plan, self.limits = None, "", "", []   # signed None = not known yet; limits: (name, % used, resets at)
        self.credits = None   # text, when the plan knows such a thing
        self.asked = 0   # when the limits were read

    def tell(self):
        later(self.changed, self)


    # ---- what a service can do; the window builds its menus from this
    modes = [{"id": "chat", "name": "Chat", "about": "Talk and search the web, no access to this computer"}]

    keeps = False   # True: a conversation can go on in another mode; otherwise it begins anew and is told what was said
    asks_plan = True   # False: a plan arrives as text, the window offers to carry it out

    def access(self, mode):
        """How much may be done without asking: [{"id", "name", "about"}], empty when the mode has no access to the computer."""
        return []

    def commands(self, folder, got):
        """got([{"name", "about", "hint", "kind"}]) with everything that can follow a slash in this folder"""
        later(got, [])

    def change(self, chat, access):
        """Another access while an answer is on its way. False: it only counts from the next message on."""
        return False

    def reply(self, chat, ask, choice, note="", answers=None):
        """What the user said to an "ask"."""
