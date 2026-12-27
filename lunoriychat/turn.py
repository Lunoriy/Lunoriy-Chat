"""One answer while it is made: words, the steps in between, the plan, and the questions that wait for the user."""
import os
import re
import time

from gi.repository import Adw, GLib, Gtk, Pango

from .view import CENTER, END, START, Answer, H, V, box, button, show, text

SIGNS = {"command": "terminal", "edit": "edit", "read": "file", "search": "find", "agent": "agent", "tool": "tool"}
COLORS = {"+": ("#7ee2a8", "#2fbf71"), "-": ("#ffa9a0", "#e5594b")}


def dot():
    """The round thing that breathes while the answer is on its way"""
    return Gtk.Box(css_classes=["dot"], valign=CENTER, halign=START)


def mono(s, *css):
    return Gtk.Label(label=s, xalign=0, yalign=0, selectable=True, can_focus=False, css_classes=["mono", *css])


def boxed(w, high=280):
    """In a frame of its own that never gets taller than that"""
    return Gtk.ScrolledWindow(child=w, propagate_natural_height=True, max_content_height=high, css_classes=["code", "framed"], overflow=Gtk.Overflow.HIDDEN)


def diff(s, high=300):
    lines = [x for x in s.splitlines() if not x.startswith(("--- ", "+++ ", "diff ", "index "))]
    out = []
    for x in lines[:1200]:
        safe = GLib.markup_escape_text(x or " ")
        if x[:1] in COLORS:
            front, back = COLORS[x[0]]
            out.append(f'<span foreground="{front}" background="{back}" background_alpha="13%">{safe}</span>')
        else:
            out.append(f'<span fgalpha="55%">{"···" if x.startswith("@@") else safe}</span>')
    if len(lines) > 1200:
        out.append(f"and {len(lines) - 1200} more lines")
    w = mono("")
    w.set_markup("\n".join(out))
    return boxed(w, high)


def counted(s):
    """'+12 −3'"""
    lines = s.splitlines()
    more = sum(x.startswith("+") and not x.startswith("+++ ") for x in lines)
    less = sum(x.startswith("-") and not x.startswith("--- ") for x in lines)
    return f"+{more} −{less}" if more or less else ""


class Step(Gtk.Box):
    def __init__(self, what):
        super().__init__(orientation=V, css_classes=["step"])
        self.sign, self.title = Gtk.Image(pixel_size=15, css_classes=["dim"]), text("", "small")
        self.detail, self.count = text("", "dim", "small", "monoline", hexpand=True, ellipsize=Pango.EllipsizeMode.MIDDLE), text("", "small", "num", "dim")
        self.state = Gtk.Stack(valign=CENTER, hhomogeneous=False)
        self.state.add_named(Gtk.Box(), "none")
        self.state.add_named(dot(), "running")
        for n, sign in (("done", "check"), ("failed", "close"), ("denied", "close")):
            self.state.add_named(Gtk.Image(icon_name=f"lun-{sign}-symbolic", pixel_size=13, css_classes=["dim"] if n == "done" else ["bad"]), n)
        head = Gtk.Button(css_classes=["line", "stephead"], child=box(H, self.sign, self.title, self.detail, self.count, self.state, gap=9))
        head.connect("clicked", lambda _b: self.toggle())
        self.more = Gtk.Revealer(transition_duration=180)
        self.append(head)
        self.append(self.more)
        self.put(what)

    def put(self, what):
        self.what = what
        self.sign.set_from_icon_name(f"lun-{SIGNS.get(what.get('kind'), 'tool')}-symbolic")
        self.title.set_label(what.get("title") or "Step")
        self.detail.set_label((what.get("detail") or "").split("\n")[0][:300])
        self.count.set_label(counted(what.get("diff") or "") or ("Not allowed" if what.get("state") == "denied" else ""))
        self.state.set_visible_child_name(what.get("state") if what.get("state") in ("running", "done", "failed", "denied") else "none")
        if self.more.get_reveal_child():
            self.fill()

    def toggle(self):
        on = not self.more.get_reveal_child()
        if on:
            self.fill()
        self.more.set_reveal_child(on)

    def fill(self):
        w, b = self.what, box(V, gap=7, css=["stepbody"])
        if w.get("detail") and (len(w["detail"]) > 60 or "\n" in w["detail"]):
            b.append(boxed(mono(w["detail"][:6000]), 160))
        if w.get("diff"):
            b.append(diff(w["diff"]))
        if (w.get("output") or "").strip():
            b.append(boxed(mono(w["output"].strip()[-6000:])))
        if w.get("files"):
            b.append(files(w["files"]))
        if not b.get_first_child():
            b.append(text("Nothing more to show", "dim", "small"))
        self.more.set_child(b)


def files(paths):
    """Chips that open in the workspace"""
    row = Adw.WrapBox(child_spacing=6, line_spacing=6, halign=START)
    for p in list(dict.fromkeys(paths))[:24]:
        b = Gtk.Button(css_classes=["chip", "filechip"], child=box(H, Gtk.Image(icon_name="lun-file-symbolic", pixel_size=14), text(os.path.basename(p), "small", max_width_chars=26, ellipsize=Pango.EllipsizeMode.MIDDLE), gap=6), tooltip_text=p)
        b.connect("clicked", lambda _b, p=p: show["file"](p))
        row.append(b)
    return row


class Steps(Gtk.Box):
    """Steps that follow each other; a long row of them folds up when it is over."""

    def __init__(self):
        super().__init__(orientation=V, css_classes=["steps"])
        self.of, self.open = {}, True
        self.label = text("", "small", "dim", hexpand=True)
        self.head = Gtk.Button(css_classes=["line", "stephead"], child=box(H, Gtk.Image(icon_name="lun-tool-symbolic", pixel_size=15, css_classes=["dim"]), self.label, Gtk.Image(icon_name="lun-down-symbolic", pixel_size=13), gap=9), visible=False)
        self.head.connect("clicked", lambda _b: self.fold(self.open))
        self.list = box(V)
        self.body = Gtk.Revealer(child=self.list, reveal_child=True, transition_duration=200)
        self.append(self.head)
        self.append(self.body)

    def put(self, what):
        if what["id"] in self.of:
            self.of[what["id"]].put(what)
        else:
            self.of[what["id"]] = w = Step(what)
            self.list.append(w)

    def fold(self, shut):
        self.open = not shut
        self.body.set_reveal_child(self.open)

    def over(self):
        n = len(self.of)
        if n > 3:
            bad = sum(s.what.get("state") == "failed" for s in self.of.values())
            self.label.set_label(f"{n} steps" + (f", {bad} failed" if bad else ""))
            self.head.set_visible(True)
            self.fold(True)


class Agent(Gtk.Box):
    """A helper with a task of its own: who it is, what it is doing right now, for how long, and what it found."""

    def __init__(self, what, nth):
        super().__init__(orientation=V, css_classes=["agent"])
        self.of, self.begun, self.clock = {}, time.monotonic(), 0
        self.title, self.now = text("", "name"), text("", "dim", "small")
        self.meta = text("", "dim", "small", "num")
        self.state = Gtk.Stack(valign=CENTER, hhomogeneous=False)
        for n, w in (("running", dot()), ("done", Gtk.Image(icon_name="lun-check-symbolic", pixel_size=14)), ("failed", Gtk.Image(icon_name="lun-close-symbolic", pixel_size=14, css_classes=["bad"]))):
            self.state.add_named(w, n)
        face = Gtk.Image(icon_name="lun-agent-symbolic", pixel_size=19, width_request=34, height_request=34, valign=CENTER, css_classes=["face", f"agent{nth % 5}"])
        head = Gtk.Button(css_classes=["line", "agenthead"], child=box(H, face, box(V, self.title, self.now, hexpand=True, valign=CENTER), self.meta, self.state, gap=11))
        head.connect("clicked", lambda _b: self.more.set_reveal_child(not self.more.get_reveal_child()))
        self.task, self.list, self.report = box(V), box(V, css=["steps"], visible=False), box(V)
        self.more = Gtk.Revealer(transition_duration=200, child=box(V, self.task, self.list, self.report, gap=9, css=["agentbody"]))
        self.append(head)
        self.append(self.more)
        self.connect("unmap", lambda _w: self.tick(False))
        self.connect("map", lambda _w: self.tick(True))
        self.put(what)

    def put(self, what):
        old, self.what = getattr(self, "what", {}), what
        state = what.get("state") if what.get("state") in ("running", "done") else "failed"
        self.title.set_label(what.get("title") or "Helper agent")
        self.state.set_visible_child_name(state)
        if "took" not in what and state != "running":
            what["took"] = round(time.monotonic() - self.begun)
        if what.get("detail") != old.get("detail"):
            self.fresh(self.task, text(what["detail"], "dim", "small", wrap=True, ellipsize=Pango.EllipsizeMode.NONE, selectable=True, can_focus=False) if what.get("detail") else None)
        if what.get("output") != old.get("output"):
            self.fresh(self.report, Answer(what["output"][:60000]) if what.get("output") else None)
        self.tick(self.get_mapped())
        self.tell()

    def fresh(self, where, w):
        while k := where.get_first_child():
            where.remove(k)
        if w:
            where.append(w)

    def step(self, what):
        if what["id"] in self.of:
            self.of[what["id"]].put(what)
        else:
            self.of[what["id"]] = w = Step(what)
            self.list.append(w)
            self.list.set_visible(True)
        self.tell()

    def tell(self):
        last = next((s.what for s in reversed(self.of.values())), None)
        busy = self.what.get("state") == "running"
        self.now.set_label(" · ".join(x for x in (self.what.get("name"), (f"{last['title']}  {os.path.basename((last.get('detail') or '').split(chr(10))[0])[:60]}".strip() if last else "Starting…") if busy else {"done": "Finished", "denied": "Not allowed"}.get(self.what.get("state"), "Stopped")) if x))
        s = round(time.monotonic() - self.begun) if busy else self.what.get("took", 0)
        self.meta.set_label(" · ".join(x for x in (f"{len(self.of)} step{'s' * (len(self.of) != 1)}" if self.of else "", f"{s // 60}:{s % 60:02d}" if s else "") if x))

    def tick(self, on):
        """The clock only runs while somebody can see it."""
        on = on and self.what.get("state") == "running" if hasattr(self, "what") else False
        if on and not self.clock:
            self.clock = GLib.timeout_add(1000, lambda: self.tell() or True)
        elif not on and self.clock:
            GLib.source_remove(self.clock)
            self.clock = 0


class Agents(Gtk.Box):
    """Helpers that were sent out together"""

    def __init__(self):
        super().__init__(orientation=V, spacing=6, css_classes=["agents"])
        self.of = {}
        self.head = text("", "small", "strong", margin_start=6)
        self.append(self.head)

    def put(self, what):
        if what["id"] in self.of:
            self.of[what["id"]].put(what)
        else:
            self.of[what["id"]] = a = Agent(what, len(self.of))
            self.append(a)
        n, busy = len(self.of), sum(a.what.get("state") == "running" for a in self.of.values())
        self.head.set_label(f"{busy} of {n} agents working" if busy and n > 1 else f"{n} agents finished" if not busy else "")
        self.head.set_visible(n > 1)

    def over(self):
        pass


class Plan(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=V, spacing=5, css_classes=["card"])

    def put(self, items):
        while k := self.get_first_child():
            self.remove(k)
        self.append(text(f"Plan, {sum(i['state'] == 'done' for i in items)} of {len(items)} done", "small", "strong"))
        for i in items:
            sign = dot() if i["state"] == "now" else Gtk.Image(icon_name="lun-check-symbolic", pixel_size=13) if i["state"] == "done" else Gtk.Box(css_classes=["ring"], valign=CENTER, halign=CENTER)
            sign.set_size_request(13, 13)
            self.append(box(H, sign, text(i["text"], "small", *([] if i["state"] == "now" else ["dim"]), wrap=True, ellipsize=Pango.EllipsizeMode.NONE), gap=10))


class Ask(Gtk.Box):
    """Waits for a yes or a no. Nothing is chosen beforehand, so no key pressed by chance can allow anything."""

    def __init__(self, what, reply):
        super().__init__(orientation=V, spacing=11, css_classes=["card", "ask"])
        self.what, self.reply = what, reply
        kind = what.get("kind")
        self.append(box(H, Gtk.Image(icon_name=f"lun-{'help' if kind == 'question' else 'check' if kind == 'plan' else SIGNS.get(kind, 'tool')}-symbolic", pixel_size=17), text(what.get("title") or "May I go on?", "name", wrap=True, ellipsize=Pango.EllipsizeMode.NONE, hexpand=True), gap=10))
        if what.get("reason"):
            self.append(text(what["reason"], "dim", "small", wrap=True, ellipsize=Pango.EllipsizeMode.NONE))
        if what.get("detail"):
            self.append(Answer(what["detail"]) if kind == "plan" else boxed(mono(what["detail"][:20000]), 200))
        if what.get("diff"):
            self.append(diff(what["diff"]))
        if kind == "question":
            return self.questions(what.get("questions") or [])
        self.note = Gtk.Entry(placeholder_text="What should be different? (optional)", css_classes=["field"], hexpand=True)
        self.note.connect("activate", lambda _e: self.done(no))
        row = Adw.WrapBox(child_spacing=7, line_spacing=7, halign=START)
        choices = what.get("choices") or [{"id": "no", "name": "Do not allow", "look": "no"}]
        no = next((c["id"] for c in choices if c.get("look") == "no"), "no")
        for c in choices:
            row.append(button(c["name"], "go small-go" if c.get("look") == "yes" else "chip bad" if c.get("look") == "no" else "chip", lambda c=c: self.done(c["id"])))
        self.append(row)
        if any(c.get("look") == "no" for c in choices):
            self.append(self.note)

    def done(self, choice, answers=None):
        self.set_sensitive(False)
        self.reply(self.what["id"], choice, "" if answers is not None else self.note.get_text().strip(), answers)

    def questions(self, qs):
        self.fields = []
        for q in qs:
            on, own = [], Gtk.Entry(placeholder_text="Something else", css_classes=["field"])
            self.append(text(q["text"], wrap=True, ellipsize=Pango.EllipsizeMode.NONE))
            first = None
            for o in q.get("options") or []:
                b = Gtk.CheckButton(css_classes=["option"], child=box(V, text(o["name"], "small", "strong", wrap=True, ellipsize=Pango.EllipsizeMode.NONE), text(o.get("about") or "", "small", "dim", wrap=True, ellipsize=Pango.EllipsizeMode.NONE, visible=bool(o.get("about")))))
                if not q.get("many"):
                    b.set_group(first)
                    first = first or b
                b.connect("toggled", lambda _b: self.ready())
                on.append((o["name"], b))
                self.append(b)
            own.connect("changed", lambda _e: self.ready())
            self.append(own)
            self.fields.append((q["id"], on, own))
        self.send = button("Answer", "go small-go", self.answer, halign=START)
        self.append(box(H, self.send, button("Skip", "chip", lambda: self.done("no", {})), gap=8))
        self.ready()

    def picked(self):
        return {id: [n for n, b in on if b.get_active()] + ([own.get_text().strip()] if own.get_text().strip() else []) for id, on, own in self.fields}

    def ready(self):
        if hasattr(self, "send"):
            self.send.set_sensitive(all(self.picked().values()))

    def answer(self):
        self.done("yes", self.picked())


class Turn(Gtk.Box):
    """The words come as one text that grows; every step remembers after how many letters it came."""

    def __init__(self, words="", kept=None):
        super().__init__(orientation=V, spacing=11)
        self.words, self.start, self.at, self.steps, self.asks, self.plan, self.todos = "", 0, {}, {}, {}, None, []
        kept = kept or {}
        for s in kept.get("steps", []):
            self.put(words[:s.get("at", 0)])
            self.step(s)
        if kept.get("todo"):
            self.todo(kept["todo"])
        self.put(words)
        if kept:
            self.over()

    def last(self):
        w = self.get_last_child()
        while w and (isinstance(w, Ask) or w is self.plan):
            w = w.get_prev_sibling()
        return w

    def add(self, w):
        self.insert_child_after(w, self.last()) if self.last() else self.prepend(w)

    def put(self, words):
        self.words = words
        w = self.last()
        if isinstance(w, Answer):
            w.put(words[self.start:])
        elif words[self.start:].strip():
            self.add(Answer(words[self.start:]))

    def step(self, what):
        if what["id"] in self.at:
            self.steps[what["id"]] = what | {"at": self.steps[what["id"]]["at"]}
            return self.show(what)
        w, kind = self.last(), Agents if what.get("kind") == "agent" and not what.get("parent") else Steps
        if what.get("parent") in self.steps:   # belongs into the card of a helper
            self.steps[what["id"]] = what | {"at": len(self.words)}
            self.at[what["id"]] = self.helper(what)
            return self.show(what)
        if not isinstance(w, kind):
            w = kind()
            self.add(w)
            self.start = len(self.words)
        self.steps[what["id"]] = what | {"at": len(self.words)}
        self.at[what["id"]] = w
        w.put(what)

    def helper(self, what):
        """The card a step belongs to; helpers of helpers show up in the card of the first one."""
        top = self.steps[what["parent"]]
        while top.get("parent") in self.steps:
            top = self.steps[top["parent"]]
        where = self.at[top["id"]]
        return where.of[top["id"]] if isinstance(where, Agents) else where

    def show(self, what):
        w = self.at[what["id"]]
        w.step(what) if isinstance(w, Agent) else w.put(self.steps[what["id"]])

    def todo(self, items):
        self.todos = items
        if not self.plan:
            self.plan = Plan()
            self.append(self.plan)
        self.plan.put(items)

    def ask(self, what, reply):
        self.asked(what["id"])
        self.asks[what["id"]] = w = Ask(what, reply)
        self.append(w)

    def asked(self, id):
        if w := self.asks.pop(id, None):
            self.remove(w)

    def over(self):
        for id in list(self.asks):
            self.asked(id)
        w, written = self.get_first_child(), []
        while w:
            if isinstance(w, Steps):
                w.over()
            w = w.get_next_sibling()
        for s in self.steps.values():
            if s.get("state") == "running":   # stopped in the middle
                s["state"] = "failed"
                self.show(s)
            written += s.get("files") or [] if s.get("state") == "done" else []
        if written:
            self.append(files(written))

    def kept(self):
        """What the chat has to remember besides the words"""
        if not self.steps and not self.todos:
            return None
        return {"steps": [s | {"output": (s.get("output") or "")[-6000:], "diff": (s.get("diff") or "")[:40000]} for s in self.steps.values()], "todo": self.todos}


SENT = re.compile(r"\n\n([^\n]{1,200}):\n(`{3,4})\n(.*?)\n\2(?=\n\n|\Z)", re.S)


def sent(words):
    """A message of the user without the files in it, and those files: (name, text)"""
    return SENT.sub("", words).strip(), [(m[1], m[3]) for m in SENT.finditer(words)]
