"""python3 -m lunoriychat.limits: what is left of every account as JSON, for other programs of this desktop. Reads only, asks no model anything."""
import json
import sqlite3

from gi.repository import GLib

from .engines import KINDS
from .store import DATA


def main():
    try:
        db = sqlite3.connect(f"file:{DATA}/chats.db?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        accounts = [dict(r) for r in db.execute("select * from account order by kind = 'chatgpt', place, id")]
        db.close()
    except sqlite3.Error:
        accounts = []
    loop, engines = GLib.MainLoop(), []

    def heard(_e):
        if engines and all(e.limits or e.signed is False for e in engines):
            GLib.timeout_add(150, loop.quit)
    for a in accounts:
        e = KINDS[a["kind"]](a, DATA / "room", heard)
        engines.append(e)
    for e in engines:
        e.check()
        e.usage()
    if engines:
        GLib.timeout_add_seconds(30, loop.quit)
        loop.run()
    for e in engines:
        e.quit()
    print(json.dumps([{"id": e.account["id"], "kind": e.account["kind"], "name": e.account["name"], "plan": e.plan, "limits": [{"name": n, "left": max(0, 100 - used), "resets": at} for n, used, at in e.limits]} for e in engines]))


if __name__ == "__main__":
    main()
