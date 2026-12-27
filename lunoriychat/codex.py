"""ChatGPT, through the engine of the official app: codex app-server.

Two programs per account: a closed one for chat and research, where everything that reaches this computer is switched off
at its start, and one for code with the tools and the settings of the user. A chat can never get at the tools of the other.
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
import tomllib
from pathlib import Path

from gi.repository import GLib

from .engine import BEFORE, Engine, PROMPT, clean_env, later, model, span

# There is no Deep Research in the app-server (the app asks a service of its own for it): this is a long web search with a plan
RESEARCH = PROMPT + """

The user asked for deep research. Work on it for as long as it takes, not just for one quick answer:
1. When the question is too open to be researched well, ask at most three short questions first and stop there. Otherwise begin at once.
2. Split the question into parts and say in one or two sentences how you will go about it.
3. Search the web many times, with different words and in other languages where that helps. Open the pages themselves and do not rely on the short texts of the search. Prefer original sources: studies, official figures, documentation, the maker.
4. Check every important claim with a second, independent source. Follow up contradictions and gaps with more searches. Look at the date of what you find.
5. Then write a report in Markdown: first the answer in a few sentences, then sections with headings, tables for comparisons, and at the end what is uncertain or could not be found.
Put the source behind every claim that comes from the web, as a Markdown link to the page you really opened. Never invent a source or a figure. Finish with a list of the sources."""
# Only for a conversation that began as a chat and when the real instructions are not in the cache of the program
CODEX = "You are Codex, a coding agent. You and the user share one project folder. Work on the task with your tools until it is done, keep changes small and in the style of the project, check your work and say briefly what you did. Answer in the language of the user."
INIT = "Look at this project and write a file named AGENTS.md in its top folder, a short guide for people and agents who work on it: how it is organised, the commands to build, run and test it, its style, how to test, and rules for commits as its history shows them. Keep it under 400 words, and only write what you found here. If the file already exists, improve it instead of starting over."
OWN = [{"name": "review", "about": "Look for bugs in the changes that are not committed yet", "hint": "branch <name>, commit <id> or what to look at", "kind": "command"},
       {"name": "compact", "about": "Shorten the conversation so far, so that more fits in", "hint": "", "kind": "command"},
       {"name": "init", "about": "Write an AGENTS.md that explains this project to agents", "hint": "", "kind": "command"}]
LONG = ("ultra", "persistent")   # efforts that send out helpers and run for hours: nothing for a chat
MOST = 60000   # characters of output that are kept of one step
NO = {"code": -32601, "message": "Not available in this chat"}


def short(path):
    return os.path.basename(str(path).rstrip("/")) or str(path)


def bare(command):
    """Without the shell around it: /usr/bin/zsh -lc 'ls' is ls for the user."""
    try:
        parts = shlex.split(command)
    except ValueError:
        return command
    return parts[2] if len(parts) == 3 and parts[1] in ("-c", "-lc") else command


def patch(changes, folder):
    """All changes of one step as a unified diff. New and deleted files come as their plain text."""
    out = []
    for c in changes:
        path, kind, body = c["path"], c["kind"]["type"], c.get("diff") or ""
        name = os.path.relpath(path, folder) if os.path.isabs(path) and (path + "/").startswith(folder.rstrip("/") + "/") else path.lstrip("/")
        to = c["kind"].get("move_path") or path
        to = os.path.relpath(to, folder) if os.path.isabs(to) and (to + "/").startswith(folder.rstrip("/") + "/") else to.lstrip("/")
        if kind != "update":
            lines = body.splitlines()
            size = f"{1 if lines else 0},{len(lines)}"
            body = (f"@@ -0,0 +{size} @@\n" if kind == "add" else f"@@ -{size} +0,0 @@\n") + "".join(("+" if kind == "add" else "-") + line + "\n" for line in lines) if lines else ""
        out.append(f"--- {'/dev/null' if kind == 'add' else 'a/' + name}\n+++ {'/dev/null' if kind == 'delete' else 'b/' + to}\n{body}")
    return "\n".join(x.rstrip("\n") for x in out) + "\n" if out else ""


def wishes(p):
    """What a request for more rights is about, in lines the user can read"""
    files, net = p.get("fileSystem") or {}, p.get("network") or {}

    def place(x):
        v = x.get("value") or {}
        return x.get("path") or x.get("pattern") or {"root": "every file of this computer", "project_roots": "the project folder", "tmpdir": "the temporary folder", "slash_tmp": "/tmp"}.get(v.get("kind")) or v.get("path") or v.get("kind") or "?"
    out = [f"Write: {x}" for x in files.get("write") or []] + [f"Read: {x}" for x in files.get("read") or []]
    out += [f"{ {'write': 'Write', 'read': 'Read', 'deny': 'No access'}.get(e['access'], e['access'])}: {place(e['path'])}" for e in files.get("entries") or []]
    return "\n".join(dict.fromkeys(out + (["Network"] if net.get("enabled") else [])))


def fields(schema):
    """The form of a tool server as questions, and for each how the answer goes back"""
    out, back = [], {}
    for key, f in (schema.get("properties") or {}).items():
        inner = f.get("items") or f
        names = [(o["title"], o["const"]) for o in inner.get("oneOf") or inner.get("anyOf") or []] or list(zip(inner.get("enumNames") or inner.get("enum") or [], inner.get("enum") or []))
        if f.get("type") == "boolean":
            names = [("Yes", True), ("No", False)]
        out.append({"id": key, "title": f.get("title") or key, "text": f.get("description") or f.get("title") or key, "many": f.get("type") == "array", "options": [{"name": n, "about": ""} for n, _v in names]})
        back[key] = (f.get("type"), dict(names))
    return out, back


def filled(back, answers, need):
    """The answers as the form wants them; None when something is missing or does not fit"""
    out = {}
    for key, (kind, names) in back.items():
        said = [names.get(a, a) for a in answers.get(key) or [] if a != ""]
        if not said:
            if key in need:
                return None
            continue
        try:
            out[key] = said if kind == "array" else int(said[0]) if kind == "integer" else float(said[0]) if kind == "number" else said[0]
        except ValueError:
            return None
        if kind == "boolean" and not isinstance(out[key], bool):
            return None
    return out


class Line:
    """One running app-server and what is going on in it"""

    def __init__(self, owner, code):
        self.owner, self.code = owner, code
        self.p, self.waiting, self.count, self.lock, self.idle, self.tmp = None, {}, 0, threading.RLock(), 0, None
        self.threads, self.turns = {}, {}   # thread -> (mode, rights, folder) of its last turn; thread -> turn
        self.parents, self.names, self.busy, self.old = {}, {}, {}, set()   # helper -> who sent it out; -> its name; -> its turn while it works; ids of turns that are over

    def start(self):
        with self.lock:
            if self.p and self.p.poll() is None:
                return
            home = {"CODEX_HOME": self.owner.account["home"]} if self.owner.account["home"] else {}
            if self.code:
                # its own temporary folder: /tmp belongs to all programs, so it is not free to write
                self.tmp = tempfile.mkdtemp(prefix="lunoriy-code-")
                line, env = [self.owner.program(), "app-server"], clean_env(TMPDIR=self.tmp, **home)
            else:
                line = [self.owner.program(), "app-server", "-c", 'web_search="live"'] + [x for f in self.owner.switches() for x in ("-c", f"features.{f}=false")]
                line += [x for name in self.owner.tools() for x in ("-c", f"mcp_servers.{name if name.replace('-', '_').isidentifier() else json.dumps(name)}.enabled=false")]
                env = clean_env(**home)
            self.threads, self.turns, self.waiting, self.parents, self.names, self.busy, self.old = {}, {}, {}, {}, {}, {}, set()
            try:
                self.p = subprocess.Popen(line, env=env, cwd=self.owner.room, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            except OSError:
                self.clean(self.tmp)
                raise
            threading.Thread(target=self.read, args=(self.p,), daemon=True).start()
            self.call("initialize", {"clientInfo": {"name": "lunoriy_chat", "title": "Lunoriy Chat", "version": "1.0"}, "capabilities": {"experimentalApi": True}})
            self.write({"method": "initialized"})

    @staticmethod
    def clean(tmp):
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)

    def write(self, d):
        with self.lock:
            try:
                self.p.stdin.write(json.dumps(d) + "\n")
                self.p.stdin.flush()
            except (AttributeError, OSError, ValueError):
                pass   # read() tells everybody that it is over

    def call(self, method, params=None, got=None):
        """got(result, error) on the main loop"""
        with self.lock:
            self.count += 1
            self.waiting[self.count] = got
            self.write({"id": self.count, "method": method, "params": params or {}})

    def read(self, p):
        for raw in p.stdout:
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            if "method" in d and "id" in d:
                if self.code:
                    later(self.owner.wanted, self, d["id"], d["method"], d.get("params") or {})
                else:   # it wants a permission: a chat never gives one
                    self.write({"id": d["id"], "error": NO})
            elif "method" in d:
                later(self.owner.heard, self, d["method"], d.get("params") or {})
            elif "id" in d:
                got = self.waiting.pop(d["id"], None)
                if got:
                    later(got, d.get("result"), (d.get("error") or {}).get("message"))
        later(self.gone, p)

    def gone(self, p):
        if self.p is not p:
            return
        self.p = None
        self.clean(self.tmp)
        waiting, turns, self.waiting, self.turns, self.threads = self.waiting, self.turns, {}, {}, {}
        for got in waiting.values():
            if got:
                got(None, "The ChatGPT engine stopped.")
        for t in turns.values():
            self.owner.end(t, "The ChatGPT engine stopped.")

    def rest(self):
        """Closes the engine when nobody asked anything for a while: it costs memory."""
        if self.idle:
            GLib.source_remove(self.idle)

        def close():
            self.idle = 0
            if not self.turns and not (self.owner.login_id and not self.code):
                self.quit()
            return False
        self.idle = GLib.timeout_add_seconds(self.owner.REST, close)

    def forget(self):
        """Ends the program and what is going on in it: the account is another one now."""
        for t in list(self.turns.values()):
            self.owner.end(t, "Stopped, because the account has changed.")
        self.quit()

    def root(self, thread):
        """The conversation a helper works for"""
        seen = set()
        while thread in self.parents and thread not in seen:
            seen.add(thread)
            thread = self.parents[thread]
        return thread

    def team(self, thread):
        """All helpers of a conversation, also those of earlier turns"""
        return [x for x in self.parents if self.root(x) == thread]

    def quit(self):
        p, tmp, self.p, self.tmp = self.p, self.tmp, None, None
        if self.idle:
            GLib.source_remove(self.idle)
            self.idle = 0
        if p:
            p.terminate()

            def wait():
                try:
                    p.wait(5)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
                self.clean(tmp)
            threading.Thread(target=wait).start()   # no daemon: the app only ends when this has ended


class ChatGPT(Engine):
    who = "ChatGPT"
    keeps, asks_plan = True, False
    OFF = ("shell_tool", "unified_exec", "apps", "plugins", "computer_use", "browser_use", "browser_use_external", "in_app_browser", "multi_agent", "view_image", "image_generation", "memories", "shell_snapshot", "tool_suggest", "skill_mcp_dependency_install", "goals", "sleep_tool", "hooks", "collaboration_modes", "in_app_chat", "in_app_local_automation", "daemon_auto_start", "daemon_updates")
    known = None
    REST = 300   # seconds without a question until the engine is closed again

    def __init__(self, *a):
        super().__init__(*a)
        self.models = [model("", "ChatGPT", "The usual model of your plan", [])]
        self.closed, self.open = Line(self, False), Line(self, True)
        self.now, self.slash, self.number = {}, {}, 0   # chat -> its turn; folder -> (time, commands); number of the last ask
        self.logged = self.login_id = None

    @staticmethod
    def program():
        return os.environ.get("LUNORIY_CODEX") or next((c for c in ("/usr/lib/chatgpt/resources/codex", shutil.which("codex")) if c and os.path.exists(c)), "codex")

    def tools(self):
        """Extra tools somebody set up for Codex could run code. They stay out of the chat."""
        try:
            with open(Path(self.account["home"] or Path.home() / ".codex") / "config.toml", "rb") as f:
                return [k for k in tomllib.load(f).get("mcp_servers", {})]
        except (OSError, ValueError):
            return []

    def switches(self):
        """What of OFF this version knows: it does not start with a name it has never heard of."""
        if ChatGPT.known is None:
            try:
                said = subprocess.run([self.program(), "features", "list"], env=clean_env(), cwd=self.room, capture_output=True, text=True, timeout=10).stdout
                ChatGPT.known = {line.split()[0] for line in said.splitlines() if line.split() and "removed" not in line}
            except (OSError, subprocess.TimeoutExpired):
                ChatGPT.known = set()
        return [f for f in self.OFF if f in ChatGPT.known]

    def check(self, done=None):
        try:
            self.closed.start()
        except OSError:
            self.signed = False
            self.tell()
            return done and later(done, False)

        def account(r, error):
            a = (r or {}).get("account") or {}
            self.signed, self.mail, self.plan = bool(a), a.get("email") or "", a.get("planType") or ""
            if a:
                self.usage()
                self.closed.call("model/list", None, models)
            self.tell()
            if done:
                done(self.signed)

        def models(r, error):
            if r:
                shown = [m for m in r["data"] if not m.get("hidden")]
                # "more": the efforts that only code offers on top
                self.models = [model(m["model"], m["displayName"].replace("-", " ").replace("GPT ", "GPT-", 1), m.get("description") or "", [e["reasoningEffort"] for e in m.get("supportedReasoningEfforts") or [] if e["reasoningEffort"] not in LONG], m.get("defaultReasoningEffort") or "") | {"more": [e["reasoningEffort"] for e in m.get("supportedReasoningEfforts") or [] if e["reasoningEffort"] in LONG]} for m in shown] or self.models
                self.usual = next((m["model"] for m in shown if m.get("isDefault")), self.models[0]["id"])
                self.tell()
        self.closed.call("account/read", {}, account)
        self.closed.rest()

    def usage(self):
        self.asked = time.time()
        self.closed.start()
        self.closed.call("account/rateLimits/read", None, lambda r, _e: r and self.limit(r.get("rateLimits") or {}))
        self.closed.rest()

    def limit(self, r):
        found = [(span(w.get("windowDurationMins") or 0), round(w.get("usedPercent") or 0), w.get("resetsAt") or 0) for w in (r.get("primary"), r.get("secondary")) if w]
        if c := r.get("credits"):
            n = str(c.get("balance") or "0")
            self.credits = "Unlimited" if c.get("unlimited") else f"{n.removesuffix('.0')} credits"
        if found:
            self.limits = found
            self.tell()

    def sign_in(self, link, done):
        try:
            self.closed.start()
        except OSError as e:
            return later(done, str(e))
        self.logged = done

        def got(r, error):
            if error:
                self.logged = None
                return done(error)
            self.login_id = r["loginId"]
            if r["authUrl"].startswith("https://"):
                link(r["authUrl"])
        self.closed.call("account/login/start", {"type": "chatgpt"}, got)

    def cancel_login(self):
        if self.login_id:
            self.closed.call("account/login/cancel", {"loginId": self.login_id})
        self.login_id = self.logged = None

    def sign_out(self, done):
        self.closed.start()
        self.closed.call("account/logout", None, lambda _r, _e: (self.open.forget(), self.check(lambda _ok: done())))

    # ---- what it can do
    modes = [{"id": "chat", "name": "Chat", "about": "Talk and search the web, no access to this computer"},
             {"id": "code", "name": "Codex", "about": "Works in a project folder: reads, writes and runs commands"},
             {"id": "research", "name": "Deep research", "about": "Searches the web for a while and writes a report with sources"}]
    INSIDE = {"type": "workspaceWrite", "writableRoots": [], "networkAccess": False, "excludeSlashTmp": True, "excludeTmpdirEnvVar": False}
    READ = {"type": "readOnly", "networkAccess": False}
    # Sent whole with every turn, so nothing of the turn before or of config.toml is left. Only "full" takes the sandbox away.
    RIGHTS = {"ask": {"approvalPolicy": "on-request", "approvalsReviewer": "user", "sandboxPolicy": INSIDE},
              # no way out of the sandbox, not even with a question; tools of MCP servers know no sandbox, so they ask
              "plan": {"approvalPolicy": {"granular": {"sandbox_approval": False, "rules": False, "request_permissions": False, "skill_approval": False, "mcp_elicitations": True}}, "approvalsReviewer": "user", "sandboxPolicy": READ},
              "auto": {"approvalPolicy": "on-request", "approvalsReviewer": "auto_review", "sandboxPolicy": INSIDE},
              "full": {"approvalPolicy": "never", "approvalsReviewer": "user", "sandboxPolicy": {"type": "dangerFullAccess"}}}

    def access(self, mode):
        return [{"id": "ask", "name": "Ask first", "about": "Works in the folder and asks before anything beyond it"},
                {"id": "plan", "name": "Plan only", "about": "Reads and makes a plan, changes nothing"},
                {"id": "auto", "name": "Auto", "about": "Works in the folder; a second model checks everything beyond it instead of you"},
                {"id": "full", "name": "Full access", "about": "May do everything on this computer and never asks"}] if mode == "code" else []

    def commands(self, folder, got):
        folder = folder or self.room
        when, known = self.slash.get(folder, (0, None))
        if known and time.time() - when < 300:
            return later(got, [{k: v for k, v in c.items() if k != "path"} for c in known])

        def skills(r, error):
            found = [{"name": s["name"], "about": s.get("shortDescription") or (s.get("interface") or {}).get("shortDescription") or s.get("description") or "", "hint": "", "kind": "skill", "path": s["path"]}
                     for x in (r or {}).get("data") or [] for s in x.get("skills") or [] if s.get("enabled")]
            own = {c["name"] for c in OWN}
            every = OWN + sorted({c["name"]: c for c in found if c["name"] not in own}.values(), key=lambda c: c["name"].lower())
            if r:
                self.slash[folder] = time.time(), every
            got([{k: v for k, v in c.items() if k != "path"} for c in every])
        try:
            self.open.start()
        except OSError:
            return later(got, [dict(c) for c in OWN])
        self.open.call("skills/list", {"cwds": [folder]}, skills)
        self.open.rest()

    # ---- one turn
    def send(self, chat, words, files, before, on):
        chat = dict(chat)
        mode = chat.get("mode") if chat.get("mode") in ("code", "research") else "chat"
        code, folder = mode == "code", (chat.get("folder") or self.room) if mode == "code" else self.room
        rights = self.RIGHTS.get(chat.get("access"), self.RIGHTS["ask"]) if code else {"approvalPolicy": "never", "approvalsReviewer": "user", "sandboxPolicy": self.READ}
        if not os.path.isdir(folder):
            return later(on, "done", f"The folder {folder} does not exist.")
        line, other = (self.open, self.closed) if code else (self.closed, self.open)
        line.start()
        t = self.now[chat["id"]] = {"on": on, "chat": chat["id"], "line": line, "thread": None, "turn": None, "folder": folder, "parts": {}, "steps": {}, "asks": {}, "why": {}, "agents": {}, "late": {}, "error": None, "stop": False, "over": False}
        effort = chat["effort"] if code or chat["effort"] not in LONG else next((m["efforts"][-1] for m in self.models if m["id"] == chat["model"] and m["efforts"]), "")
        slash = re.fullmatch(r"/(\S+)(?:\s+(.*))?", words.strip(), re.S) if code else None
        name, rest = (slash[1], (slash[2] or "").strip()) if slash else ("", "")
        # the thread itself always begins read only: a wider one makes the engine write the folder into config.toml as trusted
        how = {"cwd": folder, "approvalPolicy": "on-request" if code else "never", "approvalsReviewer": "user", "sandbox": "read-only"}
        if not code:
            how["baseInstructions"] = (RESEARCH if mode == "research" else PROMPT).format(who=self.who)
        if chat["model"]:
            how["model"] = chat["model"]
        as_now = (mode, json.dumps(rights), folder)

        def failed(error, kind="done"):
            self.end(t, error, kind)

        def go(thread, usual):
            """Everything counts for this turn: rights, folder and model may have changed since the last one."""
            if t["over"]:
                return
            if t["stop"]:
                return failed(None)
            t["thread"] = thread
            line.threads[thread], line.turns[thread] = as_now, t
            now = rights | {"cwd": folder, "environments": [{"environmentId": "local", "cwd": folder, "runtimeWorkspaceRoots": [folder]}] if code else []}
            if chat["model"]:
                now["model"] = chat["model"]
            if effort:
                now["effort"] = effort
            # said every time, otherwise the plan mode of an earlier turn would stay
            now["collaborationMode"] = {"mode": "plan" if code and chat.get("access") == "plan" else "default", "settings": {"model": chat["model"] or usual, "reasoning_effort": effort or None, "developer_instructions": None if code else ""}}

            def begun(r, error):
                if error:
                    return failed(error)
                if (r or {}).get("turn"):   # a review tells another id when it begins, only this one can be stopped
                    t["turn"] = r["turn"]["id"]
                    if t["stop"] and not t["over"]:
                        line.call("turn/interrupt", {"threadId": thread, "turnId": t["turn"]})
            if code and name in ("review", "compact"):   # these take no rights of their own: they use those of the thread
                def ready(_r, error):
                    if error or t["stop"]:
                        return failed(error)
                    if name == "review":
                        line.call("review/start", {"threadId": thread, "target": self.target(rest), "delivery": "inline"}, begun)
                    else:
                        t["compact"] = True
                        line.call("thread/compact/start", {"threadId": thread}, begun)
                return line.call("thread/settings/update", {"threadId": thread} | now, ready)
            text, more = words, []
            if name == "init" and code:
                text = INIT + (f"\n\n{rest}" if rest else "")
            elif t.get("skill"):
                text, more = f"${name} {rest}".strip(), [{"type": "skill", "name": name, "path": t["skill"]}]
            input = [{"type": "text", "text": BEFORE.format(before, text) if before else text}] + more + [{"type": "localImage", "path": f} for f in files]
            line.call("turn/start", {"threadId": thread, "input": input} | now, begun)

        def ready(r, error):
            if t["over"]:
                return
            if error or not (r or {}).get("thread"):
                return failed(error or "ChatGPT could not open the conversation.", "lost" if chat["remote"] else "done")
            on("remote", r["thread"]["id"])
            go(r["thread"]["id"], r.get("model") or self.usual)

        def resume(fork=False):
            what = {"threadId": chat["remote"], "excludeTurns": True} | how

            def opened(r, error):
                if error and "active writer" in error and not fork:
                    return resume(True)
                ready(r, error)
            # only one program may write a conversation; when another one still holds it, it goes on in a copy with a new id
            line.call("thread/fork" if fork else "thread/resume", what, opened)

        def origin(fork):
            def got(r, _error):
                base = self.instructions(((r or {}).get("thread") or {}).get("path"), chat["model"] or self.usual)
                how.update({"baseInstructions": base} if base else {})
                resume(fork)
            return got

        def begin():
            thread = chat["remote"]
            if name == "compact" and code and not thread:
                on("text", "There is nothing to shorten yet.")
                return failed(None)
            if not thread:
                return line.call("thread/start", how | ({} if code else {"environments": []}), ready)
            opened, team = line.threads.get(thread), line.team(thread)
            if opened and opened[0] == mode and (opened == as_now or not team):
                return go(thread, self.usual)
            if line.threads.pop(thread, None) and not team:   # new instructions are only read when it is opened again
                return line.call("thread/unsubscribe", {"threadId": thread}, lambda _r, _e: resume())
            # Helpers keep the rights they were sent out with and could be woken again, so other rights need a copy that does not know them.
            for helper in team:
                if helper in line.busy:
                    line.call("turn/interrupt", {"threadId": helper, "turnId": line.busy[helper]})
            held = other.p and other.threads.pop(thread, None)
            if held:
                other.call("thread/unsubscribe", {"threadId": thread})
            if code:
                return line.call("thread/read", {"threadId": thread}, origin(bool(held or team)))
            resume(bool(held or team))

        def look(_commands):
            t["skill"] = next((c["path"] for c in self.slash.get(folder, (0, []))[1] if c["name"] == name and c.get("path")), None)
            if not t["over"]:
                begin()
        if name and name not in {c["name"] for c in OWN} and "/" not in name:
            self.commands(folder, look)
        else:
            begin()

    def instructions(self, path, name):
        """A conversation keeps the instructions it began with. One that began as a chat needs those of Codex to work."""
        try:
            with open(path) as f:
                if json.loads(f.readline())["payload"]["base_instructions"]["provenance"]["type"] != "custom":
                    return None
        except (OSError, ValueError, KeyError, TypeError):
            return None
        try:
            with open(Path(self.account["home"] or Path.home() / ".codex") / "models_cache.json") as f:
                return next(m["model_messages"]["instructions_template"] for m in json.load(f)["models"] if m["slug"] == name) or CODEX
        except (OSError, ValueError, KeyError, TypeError, StopIteration):
            return CODEX

    @staticmethod
    def target(words):
        """What /review looks at"""
        m = re.fullmatch(r"(branch|commit)\s+(\S+)", words)
        if m:
            return {"type": "baseBranch", "branch": m[2]} if m[1] == "branch" else {"type": "commit", "sha": m[2]}
        return {"type": "custom", "instructions": words} if words else {"type": "uncommittedChanges"}

    def end(self, t, error, kind="done"):
        """The one way out of a turn: nothing stays open behind it."""
        if t["over"]:
            return
        t["over"] = True
        if self.now.get(t["chat"]) is t:
            del self.now[t["chat"]]
        if t["line"].turns.get(t["thread"]) is t:
            del t["line"].turns[t["thread"]]
        for source in t["late"].values():
            GLib.source_remove(source)
        t["line"].old.add(t["turn"])
        self.withdraw(t)
        for s in t["steps"].values():
            if s["state"] == "running":
                s["state"] = "failed" if error or t["stop"] else "done"
                if s["kind"] == "agent" and s["state"] == "done" and not s["output"]:
                    s["output"] = "Still at work in the background."
                t["on"]("step", dict(s))
        t["on"](kind, None if t["stop"] and kind == "done" else error)
        t["line"].rest()

    def withdraw(self, t):
        for id, a in list(t["asks"].items()):
            del t["asks"][id]
            a["send"]("no", "", {})
            t["on"]("asked", id)

    def stop(self, chat):
        t = self.now.get(chat)
        if not t or t["stop"]:
            return
        t["stop"] = True
        if t["turn"]:
            t["line"].call("turn/interrupt", {"threadId": t["thread"], "turnId": t["turn"]})
        for thread, turn in t["line"].busy.items():
            if t["line"].root(thread) == t["thread"]:
                t["line"].call("turn/interrupt", {"threadId": thread, "turnId": turn})
        if t["thread"] and t["line"].code:   # what still runs in the background belongs to this turn
            for thread in [t["thread"]] + t["line"].team(t["thread"]):
                t["line"].call("thread/backgroundTerminals/clean", {"threadId": thread})
        self.withdraw(t)

    def quit(self):
        self.closed.quit()
        self.open.quit()

    # ---- what the engine tells
    def heard(self, line, method, d):
        if method == "account/login/completed" and self.logged and d.get("loginId") in (None, self.login_id):
            done, self.logged, self.login_id = self.logged, None, None
            error = None if d["success"] else d.get("error") or "The sign-in did not finish."
            self.open.forget()   # it still knows the old account
            return self.check(lambda ok: done(error if error or ok else "Not signed in."))
        if method == "account/rateLimits/updated":
            return self.limit(d.get("rateLimits") or {})
        if method == "skills/changed":
            return self.slash.clear()
        if method == "thread/started":
            if d["thread"].get("parentThreadId"):
                line.parents[d["thread"]["id"]] = d["thread"]["parentThreadId"]
                line.names[d["thread"]["id"]] = d["thread"].get("agentNickname") or d["thread"].get("agentRole") or ""
            return
        thread, item = d.get("threadId"), d.get("item") or {}
        if thread in line.parents and method in ("turn/started", "turn/completed"):   # also when nobody is asking anything right now
            line.busy.pop(thread, None)
            if method == "turn/started":
                line.busy[thread] = d["turn"]["id"]
        t = line.turns.get(line.root(thread))
        if not t or t["over"]:
            return
        own = thread == t["thread"]   # a helper reports to the one who sent it: its words are not for the user, its deeds are
        if method in ("item/agentMessage/delta", "item/plan/delta"):
            if own:
                t["parts"][d["itemId"]] = t["parts"].get(d["itemId"], "") + d["delta"]
                self.words(t)
        elif method in ("item/started", "item/completed"):
            if d.get("turnId") not in line.old:   # that is a command an earlier turn left in the background
                self.item(t, thread, item, method == "item/completed")
        elif method == "item/commandExecution/outputDelta":
            s = t["steps"].get(d["itemId"])
            if s:
                s["output"] = (s["output"] + d["delta"])[-MOST:]
                self.soon(t, d["itemId"])
        elif method == "item/fileChange/patchUpdated":
            s = t["steps"].get(d["itemId"])
            if s:
                self.edit(t, s, d["changes"])
                t["on"]("step", dict(s))
        elif method == "item/autoApprovalReview/started":
            t["on"]("note", "Checking whether this is safe…")
        elif method == "item/autoApprovalReview/completed":
            self.reviewed(t, d)
        elif method == "turn/plan/updated" and own:
            t["on"]("todo", [{"text": x["step"], "state": {"inProgress": "now", "completed": "done"}.get(x["status"], "open")} for x in d["plan"]])
        elif method == "thread/tokenUsage/updated" and own:
            use = d["tokenUsage"]
            if use.get("modelContextWindow") and use["last"]["totalTokens"]:
                t["on"]("room", (use["last"]["totalTokens"], use["modelContextWindow"]))
        elif method == "serverRequest/resolved":
            for id, a in list(t["asks"].items()):
                if a["rid"] == d["requestId"]:
                    del t["asks"][id]
                    t["on"]("asked", id)
        elif method == "error" and own and not d.get("willRetry"):
            t["error"] = (d.get("error") or {}).get("message")
        elif method == "turn/started":
            if own:
                t["turn"] = t["turn"] or d["turn"]["id"]
            else:
                self.agent(t, thread, state="running")
            if t["stop"]:
                line.call("turn/interrupt", {"threadId": thread, "turnId": d["turn"]["id"]})
        elif method == "turn/completed" and not own:
            turn = d["turn"]
            self.agent(t, thread, state="done" if turn.get("status") == "completed" else "failed", output=(turn.get("error") or {}).get("message") or "")
        elif method == "turn/completed":
            turn = d["turn"]
            line.old.add(turn["id"])
            error = t["error"] or (turn.get("error") or {}).get("message") or ("ChatGPT could not answer." if turn.get("status") == "failed" else None)
            if t.get("compact") and not error and not t["stop"]:
                t["on"]("text", "The conversation is shortened. What matters of it is kept.")
            self.end(t, error)

    def words(self, t):
        t["on"]("text", "\n\n".join(x.strip("\n") for x in t["parts"].values() if x.strip()))

    def soon(self, t, id):
        """A command can talk a lot: the window hears of it ten times a second at most."""
        def tell():
            t["late"].pop(id, None)
            t["on"]("step", dict(t["steps"][id]))
            return False
        if id not in t["late"]:
            t["late"][id] = GLib.timeout_add(100, tell)

    def agent(self, t, thread, id=None, by=None, **news):
        """A helper is one step from its start to its report; what it does hangs below it."""
        if thread not in t["agents"]:
            name = t["line"].names.get(thread) or ""
            id = t["agents"][thread] = id or f"agent-{thread}"
            t["steps"][id] = {"id": id, "kind": "agent", "title": name.replace("_", " ").strip().capitalize() or "Helper", "name": name, "detail": "", "state": "running", "output": "", "diff": "", "files": [],
                              "parent": t["agents"].get(by or t["line"].parents.get(thread), ""), "fresh": True}
        s = t["steps"][t["agents"][thread]]
        before = None if s.pop("fresh", None) else dict(s)
        s.update({k: v for k, v in news.items() if v})
        if s != before:
            t["on"]("step", dict(s))
        return s["id"]

    def helpers(self, t, thread, i, over):
        """What is told about helpers themselves. Waiting for them and talking to them is no news for the user."""
        line = t["line"]
        if i["type"] == "subAgentActivity":
            helper = i["agentThreadId"]
            line.parents.setdefault(helper, thread)
            line.names[helper] = line.names.get(helper) or short(i.get("agentPath") or "")
            if i["kind"] in ("started", "interrupted") and not over:
                self.agent(t, helper, i["id"], thread, state="running" if i["kind"] == "started" else "failed")
        elif i["tool"] == "spawnAgent":
            for n, helper in enumerate(i.get("receiverThreadIds") or []):
                line.parents.setdefault(helper, thread)
                self.agent(t, helper, i["id"] + (f"-{n}" if n else ""), thread, detail=i.get("prompt") or "")
            if over and i.get("status") == "failed":
                t["on"]("step", t["steps"].setdefault(i["id"], {"id": i["id"], "kind": "agent", "title": "A helper could not start", "name": "", "detail": i.get("prompt") or "", "state": "failed", "output": "", "diff": "", "files": [], "parent": t["agents"].get(thread, "")}))

    def item(self, t, thread, i, over):
        kind, id, own = i.get("type"), i.get("id"), thread == t["thread"]
        if kind in ("agentMessage", "plan"):
            asked = "\n".join("- " + q["title"] + "".join(f"\n  - {o if isinstance(o, str) else o.get('label') or o.get('title') or ''}" for o in q.get("options") or []) for q in i.get("questions") or [])
            text = "\n\n".join(x for x in (i.get("text"), asked) if x)
            if not own and over and text:
                self.agent(t, thread, output=text)   # its last word is its report
            if own and over and text and text != t["parts"].get(id):
                twice = kind == "agentMessage" and t["steps"] and text.strip() in (x.strip() for x in t["parts"].values())   # a review says its result two times
                t["parts"][id] = "" if twice else text
                self.words(t)
            return
        if kind == "exitedReviewMode":
            if own and over and i.get("review") and i["review"].strip() not in "\n".join(t["parts"].values()):
                t["parts"][id] = i["review"]
                self.words(t)
            return
        if kind == "reasoning":
            return over or t["on"]("note", "Thinking…")
        if kind in ("collabAgentToolCall", "subAgentActivity"):
            return self.helpers(t, thread, i, over)
        what = self.describe(t, i)
        if not what:
            return
        if kind == "webSearch" and not over:
            t["on"]("note", "Searching the web…")
        state = {"inProgress": "running", "failed": "failed", "declined": "denied", "interrupted": "failed", "errored": "failed"}.get(i.get("status"), "done" if over else "running")
        if id not in t["steps"]:
            t["steps"][id] = {"id": id, "kind": "tool", "title": "", "detail": "", "state": "running", "output": "", "diff": "", "files": [], "parent": "" if own else t["agents"].get(thread) or self.agent(t, thread)}
        s = t["steps"][id]
        s.update({k: v for k, v in what.items() if v or k not in ("output", "detail")}, state=state)
        if kind == "fileChange":
            self.edit(t, s, i["changes"])
        s["output"] = s["output"][-MOST:]
        if id in t["why"]:
            s.update(state="denied", output=t["why"][id])
        if s["state"] == "denied" and s["kind"] in ("command", "edit"):
            s["title"] = "Command not allowed" if s["kind"] == "command" else "Change not allowed"
        if id in t["late"]:
            GLib.source_remove(t["late"].pop(id))
        t["on"]("step", dict(s))

    @staticmethod
    def edit(t, s, changes):
        """Files are only named as written when they are."""
        does = {"add": "Created", "delete": "Deleted"}.get(changes[0]["kind"]["type"], "Edited") if len({c["kind"]["type"] for c in changes}) == 1 else "Edited"
        s["title"] = f"{does} {short(changes[0]['path']) if len(changes) == 1 else f'{len(changes)} files'}" if changes else "Edited files"
        s["detail"], s["diff"] = "\n".join(c["path"] for c in changes), patch(changes, t["folder"])
        s["files"] = [os.path.join(t["folder"], c["kind"].get("move_path") or c["path"]) for c in changes if c["kind"]["type"] != "delete"] if s["state"] == "done" else []

    @staticmethod
    def describe(t, i):
        """An item of the engine as a line for the user"""
        kind = i.get("type")
        if kind == "commandExecution":
            acts, out = i.get("commandActions") or [], {"kind": "command", "title": "Ran a command", "detail": bare(i["command"]), "output": i.get("aggregatedOutput") or ""}
            sorts = {a["type"] for a in acts}
            if sorts == {"read"}:
                names = list(dict.fromkeys(short(a.get("name") or a["path"]) for a in acts))
                return out | {"kind": "read", "title": f"Read {names[0]}" if len(names) == 1 else f"Read {len(names)} files"}
            if sorts and sorts <= {"read", "listFiles", "search"}:
                a = next((a for a in acts if a["type"] == "search" and a.get("query")), None)
                return out | {"kind": "search", "title": f"Searched for “{a['query']}”" if a else "Looked through the files"}
            return out
        if kind == "fileChange":
            return {"kind": "edit"}
        if kind == "webSearch":
            a = i.get("action") or {}
            if a.get("type") == "openPage":
                return {"kind": "search", "title": "Opened a page", "detail": a.get("url") or i.get("query") or ""}
            if a.get("type") == "findInPage":
                return {"kind": "search", "title": "Looked for something in a page", "detail": " ".join(x for x in (a.get("pattern"), a.get("url")) if x)}
            return {"kind": "search", "title": "Searched the web", "detail": "\n".join(a.get("queries") or []) or a.get("query") or i.get("query") or ""}
        if kind in ("mcpToolCall", "dynamicToolCall"):
            r = i.get("result") or {}
            said = "\n".join(c.get("text") or "" for c in (r.get("content") or i.get("contentItems") or []) if isinstance(c, dict))
            server = i.get("server") or i.get("namespace")
            return {"kind": "tool", "title": f"Used {i['tool']}" + (f" ({server})" if server else ""), "detail": json.dumps(i.get("arguments"), ensure_ascii=False)[:2000] if i.get("arguments") else "", "output": (i.get("error") or {}).get("message") or said}
        if kind == "imageView":
            return {"kind": "read", "title": f"Looked at {short(i['path'])}", "detail": i["path"]}
        if kind == "imageGeneration":
            return {"kind": "tool", "title": "Made a picture", "detail": i.get("revisedPrompt") or "", "files": [i["savedPath"]] if i.get("savedPath") else []}
        if kind == "contextCompaction":
            return {"kind": "tool", "title": "Shortened the conversation"}
        if kind == "enteredReviewMode":
            return {"kind": "tool", "title": "Started a review", "detail": i.get("review") or ""}
        return None

    def reviewed(self, t, d):
        """Auto: what the second model refused is shown, with its reason."""
        r = d["review"]
        if r["status"] not in ("denied", "timedOut"):
            return
        why = "Refused by the automatic check" + (f": {r['rationale']}" if r.get("rationale") else ".")
        id, a = d.get("targetItemId") or d["reviewId"], d["action"]
        t["why"][id] = why
        s = t["steps"].setdefault(id, {"id": id, "kind": "command" if a["type"] in ("command", "execve") else "edit" if a["type"] == "applyPatch" else "tool", "title": "",
                                       "detail": bare(a.get("command") or "") or "\n".join(a.get("files") or []) or a.get("target") or a.get("toolName") or "", "state": "denied", "output": "", "diff": "", "files": [], "parent": t["agents"].get(d["threadId"], "")})
        s.update(state="denied", output=why, title="Not allowed")
        t["on"]("step", dict(s))

    # ---- questions of the engine
    def wanted(self, line, rid, method, d):
        """Everything is either shown to the user or refused. What is not known here is refused."""
        def answer(result):
            line.write({"id": rid, "result": result} if result is not None else {"id": rid, "error": NO})
        t = line.turns.get(line.root(d.get("threadId")))
        make = {"item/commandExecution/requestApproval": self.ask_command, "item/fileChange/requestApproval": self.ask_edit, "item/permissions/requestApproval": self.ask_rights,
                "item/tool/requestUserInput": self.ask_user, "mcpServer/elicitation/request": self.ask_form}.get(method)
        try:
            ask, back = make(t, d) if make and t else (None, None)
        except (KeyError, TypeError, AttributeError, IndexError):   # looks different than known: better no than a wrong picture of it
            ask = back = None
        if not ask or t["over"] or t["stop"]:
            return answer(self.REFUSE.get(method))
        self.number += 1
        ask = {"id": f"ask{self.number}", "kind": "tool", "title": "", "detail": "", "diff": "", "reason": d.get("reason") or "", "choices": [], "questions": []} | ask
        offered = {c["id"] for c in ask["choices"]}

        def send(choice, note, answers):
            answer(back(choice if choice in offered else "no", answers))
            if note and t["turn"] and not t["over"] and not t["stop"]:
                line.call("turn/steer", {"threadId": t["thread"], "expectedTurnId": t["turn"], "input": [{"type": "text", "text": note}]})
        easy = method.endswith("/requestApproval")   # a yes or no about access, not a question
        if easy and t.get("free"):
            return send("yes", "", {})
        t["asks"][ask["id"]] = {"rid": rid, "send": send, "easy": easy}
        t["on"]("ask", ask)

    REFUSE = {"item/commandExecution/requestApproval": {"decision": "decline"}, "item/fileChange/requestApproval": {"decision": "decline"}, "item/permissions/requestApproval": {"permissions": {}},
              "item/tool/requestUserInput": {"answers": {}}, "mcpServer/elicitation/request": {"action": "decline"}, "applyPatchApproval": {"decision": "denied"}, "execCommandApproval": {"decision": "denied"}}
    YES, ALWAYS, NOT = {"id": "yes", "name": "Yes", "look": "yes"}, {"id": "always", "name": "Yes, for this session", "look": "always"}, {"id": "no", "name": "No", "look": "no"}

    def change(self, chat, access):
        """Codex keeps the access of a turn until it ends. Only full access works at once: the app says yes to everything it asks for."""
        t = self.now.get(chat)
        if not t:
            return False
        t["free"] = access == "full"
        for id, a in list(t["asks"].items()) if t["free"] else []:
            if a["easy"]:
                self.reply(chat, id, "yes")
        return t["free"]

    def reply(self, chat, ask, choice, note="", answers=None):
        t = self.now.get(chat)
        a = t and t["asks"].pop(ask, None)
        if a:
            a["send"](choice, (note or "").strip(), answers or {})
            t["on"]("asked", ask)

    def ask_command(self, t, d):
        offer = d.get("availableDecisions")
        always = offer is None or "acceptForSession" in offer
        net, command = d.get("networkApprovalContext"), bare(d.get("command") or "")
        if net:
            title, detail = f"Connect to {net['host']}?", "\n".join(x for x in (f"{net['protocol']}://{net['host']}", command) if x)
        elif d.get("kind") == "writeStdin":
            title, detail = "Type into a running command?", command
        else:
            title, detail = "Run this command?", command
        if not detail:
            return None, None   # nobody can say yes to something they cannot see
        more = wishes(d.get("additionalPermissions") or {})
        ask = {"kind": "command", "title": title, "detail": detail + (f"\n\n{more}" if more else ""), "choices": [self.YES] + [self.ALWAYS] * always + [self.NOT]}
        return ask, lambda choice, _a: {"decision": {"yes": "accept", "always": "acceptForSession"}.get(choice, "decline")}

    def ask_edit(self, t, d):
        s = t["steps"].get(d["itemId"])
        if not s or not s["detail"]:
            return None, None
        names = s["detail"].split("\n")
        ask = {"kind": "edit", "title": f"Change {short(names[0]) if len(names) == 1 else f'{len(names)} files'}?", "diff": s["diff"], "choices": [self.YES, self.ALWAYS, self.NOT],
               "detail": s["detail"] + (f"\n\nAlso allows changes to everything in {d['grantRoot']} for this session" if d.get("grantRoot") else "")}
        return ask, lambda choice, _a: {"decision": {"yes": "accept", "always": "acceptForSession"}.get(choice, "decline")}

    def ask_rights(self, t, d):
        want = {k: v for k, v in d["permissions"].items() if k in ("fileSystem", "network") and v}
        if not wishes(want):
            return None, None
        ask = {"title": "Allow more access?", "detail": wishes(want), "choices": [self.YES, self.ALWAYS, self.NOT]}
        return ask, lambda choice, _a: {"permissions": {} if choice == "no" else want, "scope": "session" if choice == "always" else "turn"}

    def ask_user(self, t, d):
        ask = {"kind": "question", "title": "A question for you", "choices": [self.YES | {"name": "Send"}, self.NOT | {"name": "Skip"}],
               "questions": [{"id": q["id"], "title": q.get("header") or "", "text": q["question"], "many": False, "options": [{"name": o["label"], "about": o.get("description") or ""} for o in q.get("options") or []]} for q in d["questions"]]}
        return ask, lambda choice, answers: {"answers": {} if choice == "no" else {q["id"]: {"answers": [str(a) for a in answers.get(q["id"]) or []]} for q in d["questions"]}}

    def ask_form(self, t, d):
        """A tool server wants something: a yes, a form or a visit to a page"""
        meta, server = d.get("_meta") or {}, d.get("serverName") or "a tool"
        if d["mode"] == "url":
            return {"title": f"{server} wants you to open a page", "detail": d["url"], "reason": d.get("message") or "", "choices": [self.YES | {"name": "Done"}, self.NOT]}, lambda choice, _a: {"action": "decline" if choice == "no" else "accept"}
        if d["mode"] != "form" or meta.get("codex_approval_kind") not in (None, "mcp_tool_call"):
            return None, None
        schema = d["requestedSchema"]
        questions, back = fields(schema)
        if questions:
            def form(choice, answers):
                content = filled(back, answers, schema.get("required") or []) if choice != "no" else None
                return {"action": "decline"} if content is None else {"action": "accept", "content": content}
            return {"kind": "question", "title": f"{server} asks", "reason": d.get("message") or "", "questions": questions, "choices": [self.YES | {"name": "Send"}, self.NOT]}, form
        keep = meta.get("persist") or []
        always = "session" in ([keep] if isinstance(keep, str) else keep)
        given = meta.get("tool_params")
        ask = {"title": f"Use a tool of {server}?", "detail": json.dumps(given, ensure_ascii=False, indent=1)[:4000] if given else "", "reason": d.get("message") or "", "choices": [self.YES] + [self.ALWAYS] * always + [self.NOT]}
        return ask, lambda choice, _a: {"action": "decline"} if choice == "no" else {"action": "accept", "content": {}} | ({"_meta": {"persist": "session"}} if choice == "always" else {})
