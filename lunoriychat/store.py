"""Accounts and chats. Logins are not in here: each engine keeps its own in the folder of the account."""
import os
import sqlite3
import time
from pathlib import Path

DATA = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "lunoriy-chat"
TABLES = """
create table if not exists account(id integer primary key, kind text not null, name text not null, home text not null default '', model text not null default '', place integer not null default 0);
create table if not exists chat(id integer primary key, account integer not null, title text not null, remote text not null default '', model text not null default '', changed real not null);
create table if not exists message(id integer primary key, chat integer not null, role text not null, body text not null, files text not null default '');
create table if not exists work(id integer primary key, path text not null unique);
create index if not exists message_chat on message(chat);
"""


class Store:
    def __init__(self, folder=DATA):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        os.chmod(self.folder, 0o700)   # logins and chats are nobody else's business
        self.room = self.folder / "room"   # the empty folder the engines run in
        self.room.mkdir(exist_ok=True)
        self.db = sqlite3.connect(self.folder / "chats.db", isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("pragma journal_mode=wal; pragma synchronous=normal;" + TABLES)
        if "face" not in {r["name"] for r in self.db.execute("pragma table_info(account)")}:
            self.db.execute("alter table account add column face text not null default ''")
        for table, column in [(t, c) for t in ("account", "chat") for c in ("mode", "access", "folder")] + [("message", "steps"), ("chat", "room")]:
            if column not in {r["name"] for r in self.db.execute(f"pragma table_info({table})")}:
                self.db.execute(f"alter table {table} add column {column} text not null default ''")
        for table in ("account", "chat"):
            if "effort" not in {r["name"] for r in self.db.execute(f"pragma table_info({table})")}:
                self.db.execute(f"alter table {table} add column effort text not null default ''")

    def rows(self, sql, *a):
        return [dict(r) for r in self.db.execute(sql, a)]

    def run(self, sql, *a):
        return self.db.execute(sql, a).lastrowid

    def accounts(self):
        return self.rows("select * from account order by kind = 'chatgpt', place, id")

    def add_account(self, kind, name, own=True):
        """own=False uses the login this computer already has."""
        id = self.run("insert into account(kind, name, place) values(?,?,(select coalesce(max(place),0)+1 from account))", kind, name)
        if own:
            home = self.folder / "accounts" / str(id)
            home.mkdir(parents=True, exist_ok=True)
            os.chmod(home, 0o700)
            self.run("update account set home=? where id=?", str(home), id)
        return self.rows("select * from account where id=?", id)[0]

    def drop_account(self, id):
        self.run("delete from message where chat in (select id from chat where account=?)", id)
        self.run("delete from chat where account=?", id)
        self.run("delete from account where id=?", id)

    def chats(self, account, words=""):
        if not words:
            return self.rows("select * from chat where account=? order by changed desc", account)
        like = "%" + words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        return self.rows("select * from chat where account=? and (title like ? escape '\\' or id in (select chat from message where body like ? escape '\\')) order by changed desc", account, like, like)

    def chat(self, id):
        return next(iter(self.rows("select * from chat where id=?", id)), None)

    def new_chat(self, account, title, model="", effort="", mode="", access="", folder=""):
        return self.run("insert into chat(account, title, model, effort, mode, access, folder, changed) values(?,?,?,?,?,?,?,?)", account, title, model, effort, mode, access, folder, time.time())

    def folders(self):
        """Project folders, the last one used first"""
        return [r["folder"] for r in self.rows("select folder, max(changed) from chat where folder != '' group by folder order by 2 desc limit 6")]

    def drop_chat(self, id):
        self.run("delete from message where chat=?", id)
        self.run("delete from chat where id=?", id)

    def messages(self, chat):
        return self.rows("select * from message where chat=? order by id", chat)

    def say(self, chat, role, body, files="", steps=""):
        self.run("update chat set changed=? where id=?", time.time(), chat)
        return self.run("insert into message(chat, role, body, files, steps) values(?,?,?,?,?)", chat, role, body, files, steps)

    def transcript(self, chat, limit=60000):
        """What was said so far, for an engine that was not there."""
        said = "\n\n".join(("User: " if m["role"] == "user" else "Assistant: ") + m["body"] for m in self.messages(chat) if m["role"] != "error")
        return said[-limit:]
