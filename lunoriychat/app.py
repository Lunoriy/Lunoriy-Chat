"""Lunoriy Chat: several Claude and ChatGPT accounts in one window."""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time

import gi

for name, version in (("Gtk", "4.0"), ("Adw", "1")):
    gi.require_version(name, version)
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GioUnix, GLib, Graphene, Gtk, Pango  # noqa: E402

from . import APP_ID, docs, view  # noqa: E402
from .docs import PICTURES  # noqa: E402
from .engines import KINDS, present  # noqa: E402
from .glass import Float, Stage  # noqa: E402
from .picker import LEVELS, Picker, fit  # noqa: E402
from .slash import Slash, found, project_files  # noqa: E402
from .store import Store  # noqa: E402
from .turn import Turn, dot, sent  # noqa: E402
from .usage import Ring, Usage, short  # noqa: E402
from .workspace import Workspace  # noqa: E402
from .view import CENTER, END, START, Answer, H, V, box, button, copy, face, picture, text  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def clear(b):
    while k := b.get_first_child():
        b.remove(k)


def when(t):
    days = (GLib.DateTime.new_now_local().to_unix() - time.mktime(time.localtime(t)[:3] + (0,) * 6)) // 86400
    return "Today" if days < 1 else "Yesterday" if days < 2 else "Last 7 days" if days < 7 else "{} {}".format("January February March April May June July August September October November December".split()[time.localtime(t).tm_mon - 1], time.localtime(t).tm_year)


def until(t):
    """'Resets 07:10, in 2 h 25 min'"""
    left = int(t - time.time())
    if not t or left < 0:
        return ""
    there = time.localtime(t)
    day = "" if there[:3] == time.localtime()[:3] else "Mon Tue Wed Thu Fri Sat Sun".split()[there.tm_wday] + " "
    wait = f"{left // 86400} d {left % 86400 // 3600} h" if left >= 86400 else f"{left // 3600} h {left % 3600 // 60} min" if left >= 3600 else f"{left // 60 + 1} min"
    return f"Resets {day}{time.strftime('%H:%M', there)}, in {wait}"


def lasted(s):
    """7.4 -> 7s, 75 -> 1m 15s"""
    s = int(s)
    return f"{s}s" if s < 60 else f"{s // 60}m {s % 60:02}s" if s < 3600 else f"{s // 3600}h {s % 3600 // 60:02}m"


class Clock:
    """How long the model works; it stands still while it waits for the user."""

    def __init__(self):
        self.sum, self.since = 0.0, time.monotonic()

    def run(self, on):
        if self.since:
            self.sum += time.monotonic() - self.since
        self.since = time.monotonic() if on else 0

    def now(self):
        return self.sum + (time.monotonic() - self.since if self.since else 0)


def tone(left):
    return "bad" if left <= 5 else "warn" if left <= 20 else ""


class Window(Adw.ApplicationWindow):
    def __init__(self, app, store):
        super().__init__(application=app, title="Lunoriy Chat", default_width=1120, default_height=780, css_classes=["chat"])
        self.set_size_request(420, 420)
        source = Gio.SettingsSchemaSource.get_default()
        shell = source and source.lookup("org.gnome.shell", True)
        if not (shell and any(x.startswith(("glas@", "liquid-glass@")) for x in Gio.Settings.new("org.gnome.shell").get_strv("enabled-extensions"))):
            self.add_css_class("solid")   # nothing blurs behind the window
        self.store, self.engines, self.account, self.chat = store, {}, None, None
        self.live, self.files, self.draft = {}, [], ("", "")
        self.way = {"mode": "", "access": "", "folder": ""}   # the same for a chat that has not begun
        self.known = {}   # (account, folder) -> its slash commands; ("files", folder) -> its files
          # live: chat -> the answer that is coming in

        self.people = box(V, gap=2)
        self.find = Gtk.Entry(placeholder_text="Search chats", primary_icon_name="lun-find-symbolic", css_classes=["field"])
        self.find.connect("changed", lambda _e: self.list_chats())
        self.chats = box(V, gap=1, css=["chats"])
        self.usage = Usage(lambda: self.look(60))
        self.me = box(H, gap=9, hexpand=True)
        side = box(V, Gtk.WindowHandle(child=box(H, Gtk.Image(file=os.path.join(os.path.dirname(__file__), "icon.svg"), pixel_size=28, valign=CENTER), text("Lunoriy Chat", "brand", hexpand=True, margin_start=9), button("", "round", self.fresh, "new", "New chat (Ctrl+N)"), css=["sidehead"])),
                   box(V, self.people, css=["accounts"]), box(V, self.find, css=["findbox"]), Gtk.ScrolledWindow(child=self.chats, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER), box(H, self.me, self.usage, gap=8, css=["sidefoot"]), css=["side"])

        self.name = text("", "title", xalign=.5)
        self.tabs = box(H, css=["segments"], valign=CENTER)
        self.picker = Picker(self.set_model)   # tells when the slider is at rest
        self.picker.connect("closed", lambda _p: self.fill_menus())
        self.model_name, self.model_level = text("", "name", max_width_chars=16), text("", "level")
        self.model = Gtk.Button(css_classes=["model"], valign=END, tooltip_text="Model and effort (Ctrl+M)", child=box(H, self.model_name, self.model_level, Gtk.Image(icon_name="lun-down-symbolic", pixel_size=12), gap=6))
        self.more = Gtk.Button(icon_name="lun-more-symbolic", css_classes=["round"], valign=CENTER, tooltip_text="More")
        self.split = Adw.OverlaySplitView(sidebar=side, min_sidebar_width=250, max_sidebar_width=290, sidebar_width_fraction=.26)
        show = button("", "round", lambda: self.split.set_show_sidebar(not self.split.get_show_sidebar()), "side", "Sidebar (F9)")
        panel = button("", "round", self.toggle_work, "work", "Workspace (Ctrl+P)")
        head = Gtk.WindowHandle(child=Gtk.CenterBox(css_classes=["head"], start_widget=show, center_widget=self.name,
                                                    end_widget=box(H, self.more, panel, Gtk.WindowControls(side=Gtk.PackType.END, valign=CENTER), gap=6)))
        self.talk = box(V, gap=20, css=["talk"], valign=END)
        self.scroll = Gtk.ScrolledWindow(child=Adw.Clamp(child=self.talk, maximum_size=780, tightening_threshold=600), vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.scroll.get_child().set_vscroll_policy(Gtk.ScrollablePolicy.NATURAL)   # otherwise every frame with a scrollbar shrinks to nothing
        self.stay = True   # keeps to the end as long as nobody scrolls up
        a = self.scroll.get_vadjustment()
        a.connect("value-changed", lambda a: setattr(self, "stay", a.get_value() > a.get_upper() - a.get_page_size() - 60))
        a.connect("changed", lambda a: self.stay and GLib.idle_add(lambda: a.set_value(a.get_upper()) and False))
        self.input = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, css_classes=["input"], hexpand=True, accepts_tab=False, top_margin=8, bottom_margin=8, left_margin=4, right_margin=4)
        self.hint = text("", "hint", can_target=False, margin_start=5, margin_top=8, valign=START)
        self.input.get_buffer().connect("changed", lambda _b: self.typed())
        field = Gtk.Overlay(css_classes=["field-box"], valign=CENTER, child=Gtk.ScrolledWindow(child=self.input, propagate_natural_height=True, max_content_height=210, hscrollbar_policy=Gtk.PolicyType.NEVER))
        field.add_overlay(self.hint)
        self.pinned = box(H, gap=8, css=["pinned"], visible=False)
        self.go = button("", "round main", self.press, "up", "Send (Enter)", valign=END)
        self.place = Gtk.Button(css_classes=["model", "tool"], tooltip_text="Project folder")
        self.allow = Gtk.Button(css_classes=["model", "tool"], tooltip_text="What may be done without asking")
        self.tools = Adw.WrapBox(child_spacing=6, line_spacing=6, css_classes=["tools"], visible=False)
        self.where = box(H, css=["segments"], valign=CENTER)
        for name, about in (("Local", "Works in a folder on this computer"), ("Cloud", "Works on a computer of the company, also when this one is off")):
            b = Gtk.Button(label=name, css_classes=["segment", *(["on"] if name == "Local" else [])], tooltip_text=about)
            if name == "Cloud":
                b.connect("clicked", lambda _b: self.show_page("cloud"))
            self.where.append(b)
        self.fill = Ring(15, False)
        self.filled = text("", "small", "num")
        self.context = box(H, self.fill, self.filled, gap=7, css=["contextchip"], visible=False)
        for w in (self.tabs, self.where, self.place, self.allow, self.context):
            self.tools.append(w)
        self.composer = box(V, self.pinned, box(H, button("", "round", self.pick, "plus", "Add pictures or documents", valign=END), field, self.model, self.go, gap=6), self.tools, css=["composer"])
        self.slash = Slash(self.took)
        self.work = Workspace(store, self.pin, self.toast, lambda: self.desk.set_show_sidebar(False))
        view.show.update(file=lambda p: self.show_work(lambda: self.work.open(p)), code=lambda lang, words: self.show_work(lambda: self.work.open_code(lang, words)), text=lambda name, words: self.show_work(lambda: self.work.open_text(name, words)))
        grip = Gtk.Box(halign=START, width_request=8, css_classes=["grip"], cursor=Gdk.Cursor.new_from_name("col-resize"))
        pane = Gtk.Overlay(child=self.work)
        pane.add_overlay(grip)
        self.desk = Adw.OverlaySplitView(content=box(V, head, self.scroll, Adw.Clamp(child=self.composer, maximum_size=800, tightening_threshold=620, css_classes=["below"])), sidebar=pane, sidebar_position=Gtk.PackType.END, show_sidebar=False, min_sidebar_width=320, max_sidebar_width=1600, sidebar_width_fraction=.48)
        pull = Gtk.GestureDrag()

        def wider(g, dx, _dy):
            ok, p = grip.compute_point(self.desk, Graphene.Point().init(g.get_start_point()[1] + dx, 0))
            if ok:
                self.desk.set_sidebar_width_fraction(min(.72, max(.25, 1 - p.x / max(1, self.desk.get_width()))))
        pull.connect("drag-update", wider)
        grip.add_controller(pull)
        self.dots, self.sites = {}, Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=160)
        self.dotname, self.page = box(H, gap=10, valign=CENTER), ""
        self.dotopen = button("", "round", self.open_dot, "open", "Open in the ChatGPT app")
        self.dotplace = Gtk.Box(hexpand=True, vexpand=True)
        bar = Gtk.WindowHandle(child=Gtk.CenterBox(css_classes=["head"], start_widget=button("", "round", lambda: self.split.set_show_sidebar(not self.split.get_show_sidebar()), "side", "Sidebar (F9)"), center_widget=self.dotname,
                                                   end_widget=box(H, button("", "round", lambda: self.dotplace.get_first_child().reload(), "again", "Reload"), self.dotopen, Gtk.WindowControls(side=Gtk.PackType.END, valign=CENTER), gap=6)))
        self.sites.add_named(self.desk, "chat")
        self.sites.add_named(box(V, bar, self.dotplace), "dot")
        self.split.set_content(self.sites)
        self.toasts = Adw.ToastOverlay(child=self.split)
        self.stage = Stage(self.toasts)
        self.set_content(self.stage)
        self.slash.belong(self.stage, self.composer)
        self.usage.pop.belong(self.stage, self.usage.ring)
        self.menus = {self.model: self.picker.belong(self.stage, self.model)}
        for b in (self.model, self.more, self.place, self.allow):
            b.connect("clicked", lambda b: self.menus[b].toggle())
        small = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 760sp"))
        middle = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 1000sp"))
        middle.add_setter(self.desk, "collapsed", True)
        self.add_breakpoint(middle)
        small.add_setter(self.split, "collapsed", True)
        small.add_setter(self.desk, "collapsed", True)
        self.add_breakpoint(small)

        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self.key)
        self.input.add_controller(keys)
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", lambda _d, files, _x, _y: [self.pin(f.get_path()) for f in files.get_files()] and True)
        self.add_controller(drop)
        for name, act, *accels in (("new", self.fresh, "<Control>n"), ("search", self.find.grab_focus, "<Control>f"), ("side", show.activate, "F9"), ("close", self.close, "<Control>w"), ("model", self.picker.toggle, "<Control>m"), ("work", self.toggle_work, "<Control>p")):
            self.action(name, act, *accels)
        for i in range(1, 10):
            self.action(f"account{i}", lambda i=i: self.nth(i - 1), f"<Control>{i}")

        if not store.accounts():
            for kind in present():
                store.add_account(kind, KINDS[kind].who, own=False)
        for a in store.accounts():
            self.engine(a)
        first = next(iter(store.accounts()), None)
        self.choose(first["id"] if first else None)

        self.connect("notify::is-active", lambda *_: self.is_active() and self.look())
        GLib.timeout_add_seconds(60, self.minute)

    def minute(self):
        if self.is_active():
            self.look()
            self.show_meters()   # the time until the reset goes on
        return True

    def look(self, old=300):
        """Reads the limits again when they are older than that."""
        for e in self.engines.values():
            if e.signed and time.time() - e.asked > old:
                e.usage()

    def show_meters(self):
        """Who is talking, and what is left of the plan."""
        clear(self.me)
        a = next((a for a in self.store.accounts() if a["id"] == self.account), None)
        e = self.engines.get(self.account)
        self.me.get_parent().set_visible(bool(a))
        if a:
            self.me.append(self.face(a, size=26))
            self.me.append(text(a["name"], "small", "strong"))
        url = {"claude": "https://claude.ai/settings/usage", "chatgpt": "https://chatgpt.com/codex/settings/usage"}
        self.usage.put(e, tone, until, lambda: (self.usage.pop.popdown(), Gio.AppInfo.launch_default_for_uri_async(url[a["kind"]], None, None, None)), self.room())

    def toggle_work(self):
        self.desk.set_show_sidebar(not self.desk.get_show_sidebar())

    def show_work(self, act):
        act()
        self.desk.set_show_sidebar(True)

    def action(self, name, act, *accels):
        a = Gio.SimpleAction.new(name, None)
        a.connect("activate", lambda *_: act())
        self.add_action(a)
        if accels:
            self.get_application().set_accels_for_action("win." + name, list(accels))

    # ---- accounts
    def engine(self, a):
        e = self.engines[a["id"]] = KINDS[a["kind"]](a, self.store.room, self.heard)
        e.check()
        return e

    def heard(self, e):
        """Something about an account changed: sign-in, limits, models."""
        if e.account["id"] in self.engines:
            self.list_people()
            if e.account["id"] == self.account:
                self.fill_menus()
                if not self.chat:
                    self.welcome()

    def list_people(self):
        clear(self.people)
        for kind, engine in KINDS.items():
            mine = [a for a in self.store.accounts() if a["kind"] == kind]
            self.people.append(box(H, text(engine.who, "small", "strong", "dim", hexpand=True), button("", "round tiny", lambda kind=kind: self.add_account(kind), "plus", f"Add a {engine.who} account"), css=["group"]))
            for a in mine:
                self.people.append(self.person(a))
            if kind == "chatgpt" and mine:
                face_ = Gtk.Image(icon_name="lun-dot-symbolic", pixel_size=26, width_request=36, height_request=36, valign=CENTER, css_classes=["face", "dotface"])
                b = Gtk.Button(css_classes=["line", *(["on"] if self.sites.get_visible_child_name() == "dot" and self.page == "dot" else [])], child=box(H, face_, box(V, text("Your Dot", "name"), text("Always on, in the cloud", "dim", "small"), valign=CENTER, hexpand=True), gap=11))
                b.connect("clicked", lambda _b: self.show_dot())
                self.people.append(b)
            if not mine:
                self.people.append(button("Add account", "line add", lambda kind=kind: self.add_account(kind), None, valign=Gtk.Align.FILL))
        self.show_meters()

    @staticmethod
    def official():
        """The ChatGPT app, when it is installed"""
        try:
            return GioUnix.DesktopAppInfo.new("chatgpt.desktop")
        except TypeError:
            return None

    def show_dot(self):
        """Every ChatGPT account has its own; the open one counts, otherwise the first."""
        mine = [a for a in self.store.accounts() if a["kind"] == "chatgpt"]
        self.show_page("dot", next((a for a in mine if a["id"] == self.account), mine[0]))

    def show_page(self, what, a=None):
        """dot or cloud: these run at the company, so their own page is shown in here"""
        from . import dot   # the web engine is only loaded for this
        a = a or next(a for a in self.store.accounts() if a["id"] == self.account)
        key = (what, a["id"])
        if key not in self.dots:
            self.dots[key] = dot.Page(dot.PAGES[what, a["kind"]], str(self.store.folder / "web" / str(a["id"])), self.sure, self.toast)
        clear(self.dotplace)
        self.dotplace.append(self.dots[key])
        clear(self.dotname)
        if what != "dot":
            seg = box(H, css=["segments"], valign=CENTER)
            for name in ("Local", "Cloud"):
                b = Gtk.Button(label=name, css_classes=["segment", *(["on"] if name == "Cloud" else [])])
                if name == "Local":
                    b.connect("clicked", lambda _b: self.show_chat())
                seg.append(b)
            self.dotname.append(seg)
        self.dotname.append(text("Your Dot" if what == "dot" else a["name"], "title"))
        self.dotopen.set_visible(what == "dot" and bool(self.official()))
        self.page = what
        self.sites.set_visible_child_name("dot")
        self.list_people()
        if self.split.get_collapsed():
            self.split.set_show_sidebar(False)

    def show_chat(self):
        if self.sites.get_visible_child_name() != "chat":
            self.sites.set_visible_child_name("chat")
            self.list_people()

    def open_dot(self):
        try:
            self.official().launch_uris(["codex://dots"], self.get_display().get_app_launch_context())
            self.toast("Opening your Dot in the ChatGPT app")
        except (GLib.Error, AttributeError):
            self.toast("The ChatGPT app did not start")

    def person(self, a):
        e = self.engines[a["id"]]
        if e.signed is None:
            state = "Checking…"
        elif not e.signed:
            state = "Not signed in"
        else:
            state = (" · ".join(f"{ {'5 hours': '5 h', 'Weekly': 'Week'}.get(n, n)} {max(0, 100 - p)} %" for n, p, _r in e.limits[:2]) + " left" if e.limits else "") or (e.plan.replace("_", " ").title() if e.plan else "Ready")
        line = text(state, "dim", "small", *(["bad"] if e.signed is False else [t for t in [tone(100 - max((p for _n, p, _r in e.limits), default=0))] if t]))
        b = Gtk.Button(css_classes=["line", *(["on"] if a["id"] == self.account and (self.sites.get_visible_child_name() == "chat" or self.page != "dot") else [])], child=box(H, self.face(a), box(V, box(H, text(a["name"], "name"), text(e.plan.replace("_", " ").title(), "plan", visible=bool(e.signed and e.plan), valign=CENTER), gap=7), line, valign=CENTER, hexpand=True), gap=11))
        tip = [e.mail] if e.mail else []
        tip += [f"{n}: {max(0, 100 - p)} % left. {until(r)}" for n, p, r in e.limits]
        b.set_tooltip_text("\n".join(tip) or None)
        b.connect("clicked", lambda _b, id=a["id"]: self.choose(id))
        self.menu_on(b, lambda a=a: self.account_menu(a))
        return b

    def face(self, a, big=False, size=0):
        same = [x["id"] for x in self.store.accounts() if x["kind"] == a["kind"]]
        return face(a["kind"], same.index(a["id"]) if a["id"] in same else 0, a["face"], size or (68 if big else 36))

    def new_face(self, a):
        def got(d, r):
            try:
                self.set_face(a, d.open_finish(r).get_path())
            except GLib.Error as e:
                if not e.matches(Gtk.DialogError.quark(), Gtk.DialogError.DISMISSED):
                    self.toast("This picture cannot be read")
        shots = Gtk.FileFilter(name="Pictures")
        shots.add_pixbuf_formats()
        Gtk.FileDialog(title="Choose a picture", default_filter=shots).open(self, None, got)

    def set_face(self, a, path=""):
        """Keeps a small square copy, so the original can go."""
        new = ""
        if path:
            p = GdkPixbuf.Pixbuf.new_from_file(path).apply_embedded_orientation()
            n = min(p.get_width(), p.get_height())
            p = p.new_subpixbuf((p.get_width() - n) // 2, (p.get_height() - n) // 2, n, n).scale_simple(192, 192, GdkPixbuf.InterpType.HYPER)
            folder = self.store.folder / "faces"
            folder.mkdir(exist_ok=True)
            new = str(folder / f"{a['id']}-{time.time_ns()}.png")
            p.savev(new, "png", [], [])
        self.drop_face(a)
        self.store.run("update account set face=? where id=?", new, a["id"])
        self.list_people()
        if not self.chat:
            self.welcome()

    def drop_face(self, a):
        old = next((x["face"] for x in self.store.accounts() if x["id"] == a["id"]), "")
        if old and os.path.dirname(old) == str(self.store.folder / "faces") and os.path.exists(old):
            os.remove(old)

    def account_menu(self, a):
        e = self.engines[a["id"]]
        return [("Rename", lambda: self.ask_words("Rename account", a["name"], lambda s: (self.store.run("update account set name=? where id=?", s, a["id"]), self.list_people(), self.fill_menus()))),
                ("Choose picture…", lambda: self.new_face(a)),
                a["face"] and ("Remove picture", lambda: self.set_face(a)),
                not e.signed and ("Sign in", lambda: self.sign_in(a)),
                e.signed and a["home"] and ("Sign out", lambda: e.sign_out(lambda: self.toast(f"{a['name']} is signed out"))),
                ("Remove from this app", lambda: self.remove(a))]

    def remove(self, a):
        n = len(self.store.chats(a["id"]))

        def go():
            e = self.engines.pop(a["id"])
            for c in [c for c in self.live if self.store.chat(c)["account"] == a["id"]]:
                e.stop(c)
                del self.live[c]
            e.quit()
            self.drop_face(a)
            for what in ("dot", "cloud", "web"):
                if d := self.dots.pop((what, a["id"]), None):
                    d.close()
            shutil.rmtree(self.store.folder / "web" / str(a["id"]), True)
            self.store.drop_account(a["id"])
            if a["home"] and os.path.realpath(a["home"]).startswith(os.path.realpath(self.store.folder / "accounts") + os.sep):
                shutil.rmtree(a["home"], True)
            left = self.store.accounts()
            self.choose(left[0]["id"] if left else None)
        self.sure(f"Remove {a['name']}?", f"Its {n} chats in this app are deleted. " + ("Its sign-in on this computer is deleted too." if a["home"] else "The sign-in of this computer stays as it is."), "Remove", go)

    def choose(self, id):
        self.account = id
        self.list_people()
        self.fresh()

    def nth(self, i):
        a = self.store.accounts()
        if i < len(a):
            self.choose(a[i]["id"])

    def add_account(self, only=None):
        body = box(V, gap=8)
        s = self.open_sheet(f"Add {KINDS[only].who} account" if only else "Add account", body)
        used = {a["kind"] for a in self.store.accounts() if not a["home"]}
        for kind, engine in KINDS.items():
            if only and kind != only:
                continue

            def new(own, kind=kind, engine=engine):
                n = sum(x["kind"] == kind for x in self.store.accounts()) + 1
                a = self.store.add_account(kind, engine.who + (f" {n}" if n > 1 else ""), own)
                s.close()
                self.engine(a)
                self.choose(a["id"])
                if own:
                    self.sign_in(a)
            if kind in present() and kind not in used:
                body.append(button(f"{engine.who}, the login of this computer", "chip tall", lambda new=new: new(False), halign=Gtk.Align.FILL))
            body.append(button(f"Another {engine.who} account" if kind in {a["kind"] for a in self.store.accounts()} else f"{engine.who} account", "chip tall", lambda new=new: new(True), halign=Gtk.Align.FILL))

    def sign_in(self, a):
        e = self.engines[a["id"]]
        word = text("Getting the sign-in page…", "dim", wrap=True, ellipsize=Pango.EllipsizeMode.NONE)
        body = box(V, word, gap=12)
        s = self.open_sheet(f"Sign in to {a['name']}", body)
        over = [False]

        def link(url):
            if over[0]:
                return
            word.set_label(f"Sign in with the account you want to use here. A private window is best: there {e.who} does not already know another account.")
            fox = shutil.which("firefox")

            def private():
                subprocess.Popen([fox, "--private-window", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            if fox:
                body.append(button("Open in a private window", "go", private, "globe", halign=Gtk.Align.FILL))
            body.append(button("Open in the browser", "chip tall", lambda: Gio.AppInfo.launch_default_for_uri_async(url, None, None, None), halign=Gtk.Align.FILL))
            body.append(button("Copy the link", "chip tall", lambda: (copy(url), self.toast("Link copied")), halign=Gtk.Align.FILL))
            if hasattr(e, "code"):
                f = Gtk.Entry(placeholder_text="Got a code? Paste it here and press Enter", css_classes=["field"])
                f.connect("activate", lambda f: e.code(f.get_text()))
                body.append(f)

        def done(error):
            if over[0]:
                return
            over[0] = True
            s.close()
            self.list_people()
            if error:
                return self.toast(error)
            twin = next((x for i, x in self.engines.items() if i != a["id"] and type(x) is type(e) and x.mail and x.mail == e.mail), None)
            self.toast(f"This is the same account as {twin.account['name']}. Sign out and use a private window." if twin else f"{a['name']} is ready", 9 if twin else 3)

        def closed(_s):
            if not over[0]:
                over[0] = True
                e.cancel_login()
        s.connect("closed", closed)
        e.sign_in(link, done)

    # ---- list of chats
    def list_chats(self):
        clear(self.chats)
        last = None
        for c in self.store.chats(self.account, self.find.get_text().strip()) if self.account else []:
            day = when(c["changed"])
            if day != last:
                self.chats.append(text(day, "dim", "small", "day"))
                last = day
            b = Gtk.Button(css_classes=["line", *(["on"] if self.chat == c["id"] else [])], child=box(H, text(c["title"], hexpand=True), (text("Needs you", "plan", "wait") if self.live[c["id"]]["row"].view.asks else dot()) if c["id"] in self.live else None, gap=8))
            b.connect("clicked", lambda _b, id=c["id"]: self.open(id))
            self.menu_on(b, lambda c=c: self.chat_menu(c))
            self.chats.append(b)

    def chat_menu(self, c):
        others = [a for a in self.store.accounts() if a["id"] != c["account"] and self.engines[a["id"]].signed]
        said = self.store.messages(c["id"])
        return [("Upload to the cloud", lambda: self.upload(c)) if said and c["id"] not in self.live else None, *[(f"Continue with {a['name']}", lambda a=a: self.move(c, a)) for a in others],
                ("Rename", lambda: self.ask_words("Rename chat", c["title"], lambda s: (self.store.run("update chat set title=? where id=?", s, c["id"]), self.list_chats(), self.fill_menus()))),
                ("Copy the whole chat", lambda: (copy(self.store.transcript(c["id"], 10 ** 7)), self.toast("Copied"))),
                ("Delete", lambda: self.sure("Delete this chat?", c["title"], "Delete", lambda: self.drop(c["id"])))]

    def upload(self, c):
        """There is no way to import a chat, so all of it goes into the message box of the site, as the first message of a chat there."""
        a = next(a for a in self.store.accounts() if a["id"] == c["account"])
        code = c["mode"] == "code"
        words = ("This is a chat I had on my computer. Continue it from here, do not repeat it."
                 + (f" The files stayed on my computer, in {os.path.basename(c['folder'])}." if code and c["folder"] else "") + "\n\n" + self.store.transcript(c["id"], 10 ** 6))
        self.show_page("cloud" if code else "web", a)
        self.dots["cloud" if code else "web", a["id"]].give(words)
        self.toast("Sign in there once if it asks you to. The chat then goes into the message box.", 6)

    def drop(self, id):
        if id in self.live:
            self.engines[self.store.chat(id)["account"]].stop(id)
            del self.live[id]
        self.store.drop_chat(id)
        self.fresh() if self.chat == id else self.list_chats()

    def move(self, c, a):
        """The same chat goes on with another account, which gets to read what was said."""
        new = self.store.new_chat(a["id"], c["title"], a["model"], a["effort"], c["mode"], "", c["folder"])
        for m in self.store.messages(c["id"]):
            if m["role"] != "error":
                self.store.say(new, m["role"], m["body"], m["files"], m["steps"])
        self.account = a["id"]
        self.list_people()
        self.open(new)

    # ---- one chat
    def fresh(self):
        self.show_chat()
        self.chat, self.draft, self.way = None, self.saved_model(), self.saved_way()
        clear(self.talk)
        self.welcome()
        self.show_state()
        self.input.grab_focus()

    def saved_model(self):
        return next(((a["model"], a["effort"]) for a in self.store.accounts() if a["id"] == self.account), ("", ""))

    def saved_way(self):
        a = next((a for a in self.store.accounts() if a["id"] == self.account), None)
        return {k: a[k] for k in ("mode", "access", "folder")} if a else {"mode": "", "access": "", "folder": ""}

    def welcome(self):
        clear(self.talk)
        self.talk.set_valign(CENTER)
        a = next((a for a in self.store.accounts() if a["id"] == self.account), None)
        if not a:
            return self.talk.append(box(V, text("Welcome", "huge", xalign=.5), text("Add your Claude and ChatGPT accounts to start.", "dim", xalign=.5), button("Add account", "go", self.add_account, "plus", halign=CENTER, margin_top=12), gap=8))
        out = self.engines[a["id"]].signed is False
        self.talk.append(box(V, self.face(a, True), text({"code": "What are we building?", "research": "What should I look into?"}.get(self.how()["mode"], "What is on your mind?") if not out else f"{a['name']} is not signed in", "huge", xalign=.5, margin_top=8), out and button("Sign in", "go", lambda: self.sign_in(a), halign=CENTER, margin_top=10), gap=6))

    def open(self, id):
        self.show_chat()
        self.chat, self.stay = id, True
        clear(self.talk)
        self.talk.set_valign(END)
        for m in self.store.messages(id):
            self.put(m["role"], m["body"], m["files"], m["steps"])
        if id in self.live:
            self.talk.append(self.live[id]["row"])
        self.show_state()
        self.input.grab_focus()
        if self.split.get_collapsed():
            self.split.set_show_sidebar(False)

    def put(self, role, words, files="", steps=""):
        if role == "user":
            words, texts = sent(words)
            w = Gtk.Label(label=words, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=True, can_focus=False, css_classes=["mine"], halign=END, visible=bool(words))
            shots = box(V, *[Adw.Clamp(child=picture(f), maximum_size=300, tightening_threshold=300) for f in files.split("\n")], gap=8, halign=END) if files else None
            chips = Adw.WrapBox(child_spacing=6, line_spacing=6, halign=END, visible=bool(texts))
            for name, inside in texts:
                b = Gtk.Button(css_classes=["chip", "filechip"], child=box(H, Gtk.Image(icon_name="lun-file-symbolic", pixel_size=14), text(name, "small", max_width_chars=26), gap=6), tooltip_text="Show what was sent")
                b.connect("clicked", lambda _b, name=name, inside=inside: view.show["text"](name, inside))
                chips.append(b)
            row = box(V, shots, chips, w, gap=8, margin_start=60)
        elif role == "error":
            c = self.store.chat(self.chat)
            others = [a for a in self.store.accounts() if a["id"] != self.account and self.engines[a["id"]].signed]
            row = box(V, text(words, wrap=True, ellipsize=Pango.EllipsizeMode.NONE, selectable=True, can_focus=False), others and box(H, *[button(f"Continue with {a['name']}", "chip", lambda a=a: self.move(c, a)) for a in others[:3]], gap=8), css=["error"], gap=10)
        else:
            row = self.answer(words, json.loads(steps) if steps else None)
        self.talk.append(row)
        return row

    def answer(self, words, kept=None):
        view = Turn(words, kept)
        b = button("", "round tiny quiet", lambda: copy(view.words, b), "copy", "Copy the answer", halign=START)
        took = text("", "dim", "small", "num")
        row = box(V, view, box(H, b, took, gap=6), gap=4, css=["answer"])
        row.view, row.tool, row.took = view, b.get_parent(), took
        if kept and kept.get("took") is not None:
            took.set_label(f"Worked for {lasted(kept['took'])}")
        return row

    def show_state(self):
        """Everything around the messages: list, title, menus, button."""
        self.list_chats()
        self.fill_menus()
        self.typed()

    def fill_menus(self):
        c = self.store.chat(self.chat) if self.chat else None
        self.name.set_label(c["title"] if c else "")
        e = self.engines.get(self.account)
        self.model.set_visible(bool(e))
        self.name.set_tooltip_text(c["title"] if c else None)
        self.show_way(e)
        self.more.set_visible(bool(c))
        if e:
            m, effort = self.now(e, c)
            if not self.picker.open:   # a button that grows would push the open menu around
                self.model_name.set_label(m["name"])
                self.model_level.set_label(LEVELS.get(effort, effort))
                (self.model_level.add_css_class if m["efforts"] and effort == m["efforts"][-1] else self.model_level.remove_css_class)("most")
            self.picker.put(self.models(e, c), m, effort)
        if c:
            self.menu(self.more, self.popover(lambda: self.chat_menu(c)))
        self.hint.set_label(f"Message {e.account['name'] if e else ''}".strip())

    # ---- chat, code or research; folder; how much is allowed
    def how(self):
        """Mode, access and folder that count for the open chat, as its service knows them."""
        e, c = self.engines.get(self.account), self.store.chat(self.chat) if self.chat else None
        if not e:
            return {"mode": "chat", "access": "", "folder": ""}
        w = {k: (c or self.way)[k] for k in ("mode", "access", "folder")}
        modes = [m["id"] for m in e.modes]
        w["mode"] = w["mode"] if w["mode"] in modes else modes[0]
        levels = [x["id"] for x in e.access(w["mode"])]
        w["access"] = w["access"] if w["access"] in levels else (levels or [""])[0]
        return w

    def set_way(self, **new):
        """Full access counts for one chat only: the next one starts by asking again."""
        if self.chat and new.get("mode") and new["mode"] != self.how()["mode"]:
            if self.chat in self.live:
                return self.toast("Wait until the answer is finished")
            # a conversation keeps the rules it began with: in another mode it begins anew and gets told what was said
            if not self.engines[self.account].keeps:
                self.store.run("update chat set remote='' where id=?", self.chat)
        self.way |= new
        for k, v in new.items():
            if self.chat:
                self.store.run(f"update chat set {k}=? where id=?", v, self.chat)
            if v != "full":
                self.store.run(f"update account set {k}=? where id=?", v, self.account)
        if "access" in new and self.chat in self.live:
            self.toast("The new access counts right away" if self.engines[self.account].change(self.chat, new["access"]) else "The new access counts from your next message on")
        self.fill_menus()
        if not self.chat:
            self.welcome()
        self.input.grab_focus()

    def show_way(self, e):
        clear(self.tabs)
        self.tabs.set_visible(bool(e) and len(e.modes) > 1)
        w = self.how()
        self.tools.set_visible(bool(e) and len(e.modes) > 1)
        self.place.set_visible(w["mode"] == "code")
        self.where.set_visible(w["mode"] == "code")
        self.allow.set_visible(False)
        self.show_room()
        if not e:
            return
        for m in e.modes:
            b = Gtk.Button(label=m["name"], css_classes=["segment", *(["on"] if m["id"] == w["mode"] else [])], tooltip_text=m["about"])
            b.connect("clicked", lambda _b, m=m: self.set_way(mode=m["id"]))
            self.tabs.append(b)
        if w["mode"] != "code":
            return
        self.place.set_child(box(H, Gtk.Image(icon_name="lun-folder-symbolic", pixel_size=15), text(w["folder"].replace(os.path.expanduser("~"), "~", 1) or "Choose folder", "small", max_width_chars=34, ellipsize=Pango.EllipsizeMode.START), gap=7))
        self.place.set_tooltip_text(w["folder"] or "Project folder")
        self.menu(self.place, self.popover(lambda: [*[(f.replace(os.path.expanduser("~"), "~", 1), lambda f=f: self.set_way(folder=f), f == w["folder"]) for f in self.store.folders() if os.path.isdir(f)], ("Choose folder…", self.pick_folder)]))
        level = next((x for x in e.access("code") if x["id"] == w["access"]), None)
        self.allow.set_visible(bool(level))
        if level:
            self.allow.set_child(box(H, Gtk.Image(icon_name="lun-shield-symbolic", pixel_size=15), text(level["name"], "small"), gap=7))
            (self.allow.add_css_class if w["access"] == "full" else self.allow.remove_css_class)("danger")
            p, rows = Float(side="start"), box(V, gap=1)
            for x in e.access("code"):
                b = Gtk.Button(css_classes=["line"], child=box(H, box(V, text(x["name"], "name", *(["warn"] if x["id"] == "full" else [])), text(x["about"], "dim", "small", wrap=True, ellipsize=Pango.EllipsizeMode.NONE, max_width_chars=42), hexpand=True), Gtk.Image(icon_name="lun-check-symbolic", pixel_size=16, opacity=float(x["id"] == w["access"]), valign=CENTER), gap=12))
                b.connect("clicked", lambda _b, x=x, p=p: (p.popdown(), self.set_access(x["id"])))
                rows.append(b)
            p.append(rows)
            self.menu(self.allow, p)

    def room(self):
        """(tokens used, tokens that fit) of the open chat, None as long as nobody knows"""
        said = (self.store.chat(self.chat) or {}).get("room") if self.chat else ""
        used, _, fits = (said or "").partition("/")
        return (int(used), int(fits)) if fits.isdigit() and int(fits) else None

    def show_room(self):
        now = self.room()
        self.context.set_visible(bool(now))
        if now:
            part = min(1, now[0] / now[1])
            self.fill.show([(part, tone(100 - part * 100))], "Context window used")
            self.filled.set_label(f"{round(part * 100)}%")
            self.context.set_tooltip_text(f"Context window: {short(now[0])} of {short(now[1])} tokens used")
        self.show_meters()

    def set_access(self, id):
        if id != "full":
            return self.set_way(access=id)
        self.sure("Give full access?", "In this chat it can then run every command and change or delete every file you can, on the whole computer and without asking. Web pages or files it reads could mislead it. New chats ask again.", "Give full access", lambda: self.set_way(access="full"))

    def pick_folder(self, then=None):
        def got(d, r):
            try:
                path = d.select_folder_finish(r).get_path()
            except GLib.Error:
                return
            if path:
                self.set_way(folder=path)
                if then:
                    then()
        d, now = Gtk.FileDialog(title="Choose the project folder"), self.how()["folder"]
        if now:
            d.set_initial_folder(Gio.File.new_for_path(now))
        d.select_folder(self, None, got)

    # ---- / and @
    def own_commands(self):
        e = self.engines.get(self.account)
        signs = {"new": "new", "model": "tool", "workspace": "work", "open": "folder", "attach": "plus", "usage": "again", "folder": "folder", "access": "shield", "dot": "dot"}
        out = [("new", "Start a new chat with this account.", self.fresh), ("model", "Choose the model and how long it thinks.", self.picker.popup), ("workspace", "Open or close the panel that shows files.", self.toggle_work),
               ("open", "Open files in the workspace.", lambda: self.show_work(self.work.choose)), ("attach", "Add pictures or documents to the message.", self.pick), ("usage", "Read again how much of your limits is left.", lambda: (self.split.set_show_sidebar(True), self.look(0), GLib.timeout_add(350, lambda: self.usage.show() and False)))]
        out += [({"chat": "chat", "code": "code", "research": "research"}.get(m["id"], m["id"]), f"{m['name']}: {m['about']}", lambda m=m: self.set_way(mode=m["id"])) for m in (e.modes if e else []) if len(e.modes) > 1]
        if self.how()["mode"] == "code":
            out += [("folder", "Choose the project folder.", self.pick_folder), ("access", "Choose what may be done without asking.", lambda: self.menus[self.allow].popup())]
        if e and e.account["kind"] == "chatgpt":
            out.append(("dot", "Talk to your Dot, the agent that is always on.", self.show_dot))
        return [{"name": n, "about": a, "kind": "app", "act": act, "sign": signs.get(n, "spark")} for n, a, act in out]

    def offer(self):
        """Shows what fits to the / or @ that is being typed."""
        b = self.input.get_buffer()
        end = b.get_iter_at_mark(b.get_insert())
        before, w, e = b.get_text(b.get_start_iter(), end, False), self.how(), self.engines.get(self.account)
        if (m := re.fullmatch(r"/(\S*)", before)) and e:
            own = self.own_commands()
            more = []
            if w["mode"] == "code":
                key = (self.account, w["folder"])
                if key not in self.known:
                    self.known[key] = []

                    def got(items):
                        self.known[key] = items
                        self.offer()
                    e.commands(w["folder"], got)
                names = {o["name"] for o in own}
                more = [i for i in self.known[key] if i["name"] not in names]
            return self.slash.put(found(own + more, m[1]), not m[1])
        if (m := re.search(r"(?:^|\s)@(\S*)$", before)) and w["mode"] == "code" and w["folder"]:
            key = ("files", w["folder"])
            if key not in self.known or time.time() - self.known[key][0] > 30:
                self.known[key] = (time.time(), [{"name": f, "about": os.path.join(w["folder"], f), "kind": "file"} for f in project_files(w["folder"])])
            return self.slash.put(found(self.known[key][1], m[1]))
        self.slash.popdown()

    def took(self, item):
        b = self.input.get_buffer()
        end = b.get_iter_at_mark(b.get_insert())
        if item["kind"] == "file":
            start = b.get_iter_at_offset(end.get_offset() - len(re.search(r"@\S*$", b.get_text(b.get_start_iter(), end, False))[0]))
            b.delete(start, end)
            b.insert_at_cursor(f"@{item['name']} ")
        elif item["kind"] == "app":
            b.set_text("")
            item["act"]()
        else:
            b.set_text(f"/{item['name']} ")
        if item["kind"] != "app":
            self.input.grab_focus()

    def now(self, e, c):
        """Model and effort that count here: what was chosen, or what is usual."""
        id, effort = (c["model"], c["effort"]) if c else self.draft
        models = self.models(e, c)
        by = {m["id"]: m for m in models}
        m = by.get(id) or by.get(e.usual) or models[0]
        return m, fit(m, effort)

    def models(self, e, c):
        """Some models can work longer in code mode than in a chat."""
        code = (c or self.way)["mode"] == "code"
        return [m | {"efforts": m["efforts"] + m["more"]} if code and m.get("more") else m for m in e.models]

    def set_model(self, m, effort):
        self.draft = (m, effort)
        self.store.run("update account set model=?, effort=? where id=?", m, effort, self.account)
        if self.chat:
            self.store.run("update chat set model=?, effort=? where id=?", m, effort, self.chat)
        self.fill_menus()

    # ---- writing
    def words(self):
        b = self.input.get_buffer()
        return b.get_text(b.get_start_iter(), b.get_end_iter(), False)

    def typed(self):
        words, busy = self.words(), self.chat in self.live
        self.hint.set_visible(not words)
        self.go.get_child().set_from_icon_name("lun-stop-symbolic" if busy else "lun-up-symbolic")
        self.go.set_tooltip_text("Stop (Esc)" if busy else "Send (Enter)")
        self.go.set_sensitive(busy or bool(words.strip() or self.files) and bool(self.account))
        self.offer()

    def key(self, _c, key, _code, mods):
        if not mods & (Gdk.ModifierType.SHIFT_MASK | Gdk.ModifierType.CONTROL_MASK) and self.slash.key(key):
            return True
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and not mods & (Gdk.ModifierType.SHIFT_MASK | Gdk.ModifierType.CONTROL_MASK):
            if self.chat not in self.live:
                self.press()
            return True
        if key == Gdk.KEY_Escape and self.chat in self.live:
            self.press()
            return True
        if key == Gdk.KEY_v and mods & Gdk.ModifierType.CONTROL_MASK:
            board = self.get_clipboard()
            if board.get_formats().contain_gtype(Gdk.Texture) and not board.get_formats().contain_gtype(str):
                board.read_texture_async(None, self.pasted)
                return True
        return False

    def keep(self):
        folder = self.store.folder / "files"
        folder.mkdir(exist_ok=True)
        return folder

    def pasted(self, board, r):
        try:
            t = board.read_texture_finish(r)
        except GLib.Error:
            return
        path = str(self.keep() / f"{time.time_ns()}.png")
        t.save_to_png(path)
        self.pin(path)

    def pick(self):
        def got(d, r):
            try:
                for f in d.open_multiple_finish(r):
                    self.pin(f.get_path())
            except GLib.Error:
                pass
        Gtk.FileDialog(title="Add pictures or documents").open_multiple(self, None, got)

    def pin(self, path):
        if not path or not os.path.isfile(path):
            return
        if path in self.files:
            return
        if path.lower().endswith(PICTURES):
            if os.path.getsize(path) > 5_000_000:
                return self.toast("Pictures can have up to 5 MB")
        else:
            try:
                if os.path.getsize(path) > 60_000_000 or len(docs.words(path)) > 400_000:
                    return self.toast("This file has too much text for one message")
            except docs.Unreadable as e:
                return self.toast(str(e))
        self.files.append(path)
        self.show_pins()

    def show_pins(self):
        clear(self.pinned)
        for f in self.files:
            def off(f=f):
                self.files.remove(f)
                self.show_pins()
            self.pinned.append(box(H, picture(f, 44) if f.lower().endswith(PICTURES) else None, text(os.path.basename(f), "small", max_width_chars=18), button("", "round tiny", off, "close", "Remove"), gap=8, css=["pin"]))
        self.pinned.set_visible(bool(self.files))
        self.typed()

    def press(self):
        if self.chat in self.live:
            id = self.chat
            self.live[id]["stopped"] = True
            return self.engines[self.account].stop(id)
        words = self.words().strip()
        if not self.account or not (words or self.files):
            return
        a = next(a for a in self.store.accounts() if a["id"] == self.account)
        if self.engines[self.account].signed is False:
            return self.sign_in(a)
        way = self.how()
        if way["mode"] == "code" and not os.path.isdir(way["folder"]):
            return self.pick_folder(self.press)
        shots = []
        full = words
        for f in self.files:
            if f.lower().endswith(PICTURES):
                mine = str(self.keep() / f"{time.time_ns()}{os.path.splitext(f)[1].lower()}") if os.path.dirname(f) != str(self.keep()) else f
                if mine != f:   # the chat still shows it when the original is gone
                    shutil.copyfile(f, mine)
                shots.append(mine)
            else:
                try:
                    full += f"\n\n{os.path.basename(f)}:\n````\n{docs.words(f)}\n````"
                except docs.Unreadable as e:   # changed since it was added
                    self.toast(f"{os.path.basename(f)}: {e}")
        self.files = []
        self.show_pins()
        self.input.get_buffer().set_text("")
        if not self.chat:
            title = " ".join((words or "Picture").split())
            self.chat = self.store.new_chat(self.account, title[:60] + ("…" if len(title) > 60 else ""), *self.draft, way["mode"], way["access"], way["folder"])
            clear(self.talk)
            self.talk.set_valign(END)
        before = self.store.transcript(self.chat) if not self.store.chat(self.chat)["remote"] else ""
        self.store.say(self.chat, "user", full, "\n".join(shots))
        self.stay = True
        self.put("user", full, "\n".join(shots))
        self.ask(self.chat, full, shots, before)

    def ask(self, id, words, shots, before, again=False):
        row = self.answer("")
        row.tool.set_visible(False)
        hint = text("", "dim", visible=False)
        clock, ticker = Clock(), text("0s", "dim", "small", "num")

        def tick():
            if self.live.get(id) is not one or not clock.since:
                return self.live.get(id) is one
            ticker.set_label(lasted(clock.now()))
            return True
        note = box(H, dot(), ticker, hint, gap=10, css=["note"])
        row.insert_child_after(note, row.view)
        one = self.live[id] = {"row": row, "text": "", "timer": 0, "stopped": False}
        GLib.timeout_add(1000, tick)
        if self.chat == id:
            self.talk.append(row)
        self.show_state()
        account = self.store.chat(id)["account"]

        def reply(ask, *what):
            w = row.view.asks.get(ask)
            self.engines[account].reply(id, ask, *what)
            row.view.asked(ask)
            next_ = {"yes": "ask", "always": "edit"}.get(what[0])
            if w and w.what.get("kind") == "plan" and next_ and self.store.chat(id)["access"] == "plan":   # the plan is approved, now it gets done
                self.store.run("update chat set access=? where id=?", next_, id)
                if self.chat == id:
                    self.fill_menus()
            waiting()

        def waiting():
            note.set_visible(not row.view.asks)
            clock.run(not row.view.asks)
            self.list_chats()

        def tell(title, words):
            n = Gio.Notification.new(title)
            n.set_body(words[:140])
            self.get_application().send_notification(f"chat{id}", n)

        def draw():
            if one["timer"]:
                GLib.source_remove(one["timer"])
                one["timer"] = 0
            row.view.put(one["text"])
            return False

        def on(kind, value):
            if self.live.get(id) is not one:
                return   # deleted meanwhile
            if kind == "text":
                one["text"] = value
                hint.set_visible(False)
                one["timer"] = one["timer"] or GLib.timeout_add(60, lambda: (one.update(timer=0), draw()) and False)
            elif kind == "note":
                hint.set_label(value)
                hint.set_visible(value != "Thinking…")
            elif kind == "step":
                draw()   # the words before it belong above it
                row.view.step(value)
                hint.set_visible(False)
                if value.get("state") == "done" and value.get("files") and self.chat == id and self.desk.get_show_sidebar():
                    self.work.open(*[f for f in value["files"] if os.path.isfile(f)][:1])
            elif kind == "todo":
                row.view.todo(value)
            elif kind == "ask":
                draw()
                row.view.ask(value, reply)
                waiting()
                if not self.is_active() or self.chat != id:
                    tell(f"{self.engines[account].who} needs you", value.get("title") or "")
            elif kind == "asked":
                row.view.asked(value)
                waiting()
            elif kind == "room":
                self.store.run("update chat set room=? where id=?", "%d/%d" % value, id)
                if self.chat == id:
                    self.show_room()
            elif kind == "remote":
                self.store.run("update chat set remote=? where id=?", value, id)
            elif kind == "lost" and not again:
                self.store.run("update chat set remote='' where id=?", id)
                if self.chat == id:
                    self.talk.remove(row)
                said = self.store.messages(id)
                self.store.run("delete from message where id=?", said[-1]["id"])   # so that the question is not in there twice
                old = self.store.transcript(id)
                self.store.say(id, "user", words, "\n".join(shots))
                self.ask(id, words, shots, old, True)
            elif kind in ("done", "lost"):
                draw()
                row.view.over()
                note.set_visible(False)
                del self.live[id]
                clock.run(False)
                kept = (row.view.kept() or {"steps": []}) | {"took": round(clock.now(), 1)}
                row.took.set_label(f"Worked for {lasted(clock.now())}")
                if one["text"] or len(kept) > 2 or kept["steps"]:
                    self.store.say(id, "assistant", one["text"], "", json.dumps(kept) if kept else "")
                    row.tool.set_visible(True)
                elif self.chat == id:
                    self.talk.remove(row)
                if value and not one["stopped"]:
                    self.store.say(id, "error", value)
                    if self.chat == id:
                        self.put("error", value)
                elif not one["stopped"] and one["text"] and c["mode"] == "code" and c["access"] == "plan" and not self.engines[account].asks_plan:
                    row.append(button("Carry out this plan", "go small-go", lambda: self.carry_out(id), halign=START, margin_top=6))
                if not value and not self.is_active() and not one["stopped"]:
                    tell(self.store.chat(id)["title"], one["text"])
                self.show_state()
        c = self.store.chat(id)
        m, c["effort"] = self.now(self.engines[c["account"]], c)
        c["model"] = m["id"]
        e = self.engines[c["account"]]
        c["mode"] = c["mode"] if c["mode"] in {x["id"] for x in e.modes} else e.modes[0]["id"]
        levels = [x["id"] for x in e.access(c["mode"])]
        c["access"] = c["access"] if c["access"] in levels else (levels or [""])[0]
        try:
            self.engines[c["account"]].send(c, words, shots, before, on)
        except OSError as e:
            on("done", f"The program for this account did not start: {e.strerror or e}")

    def carry_out(self, id):
        if self.chat == id and id not in self.live:
            self.set_way(access="ask")
            self.input.get_buffer().set_text("Carry out this plan.")
            self.press()

    # ---- small windows
    def menu(self, b, p):
        """Gives a button a new menu. One that is open right now stays until it is closed."""
        old = self.menus.get(b)
        if old and old.open:
            return
        if old:
            self.forget(old)
        self.menus[b] = p.belong(self.stage, b)

    def forget(self, p):
        if p in self.stage.floats:
            self.stage.floats.remove(p)
            p.unparent()

    def popover(self, items, side="start"):
        p = Float(side=side)
        b = box(V, gap=1)
        for item in items():
            if item:
                label, act, *on = item
                k = Gtk.Button(css_classes=["line"], child=box(H, text(label, hexpand=True), Gtk.Image(icon_name="lun-check-symbolic", opacity=1 if on[0] else 0) if on else None, gap=22))
                k.connect("clicked", lambda _b, act=act: (p.popdown(), act()))
                b.append(k)
        p.append(b)
        return p

    def menu_on(self, w, items):
        click = Gtk.GestureClick(button=3)

        def pressed(_g, _n, x, y):
            p = self.popover(items).belong(self.stage, w, (x, y))
            p.connect("closed", lambda p: GLib.timeout_add(200, lambda: self.forget(p) and False))
            p.popup()
        click.connect("pressed", pressed)
        w.add_controller(click)

    def open_sheet(self, title, body):
        d = Adw.Dialog(title=title, content_width=390, css_classes=["sheet"], child=box(V, box(H, text(title, "title", hexpand=True), button("", "round", lambda: d.close(), "close", "Close")), body, gap=14, css=["sheetbody"]))
        d.present(self)
        return d

    def ask_words(self, title, words, act):
        f = Gtk.Entry(text=words, css_classes=["field"])
        s = self.open_sheet(title, box(V, f, button("Save", "go", lambda: save(), halign=END), gap=14))

        def save():
            if f.get_text().strip():
                act(f.get_text().strip()[:80])
                s.close()
        f.connect("activate", lambda _f: save())
        f.grab_focus()

    def sure(self, title, words, yes, act):
        s = self.open_sheet(title, box(V, text(words, "dim", wrap=True, ellipsize=Pango.EllipsizeMode.NONE), box(H, button("Cancel", "chip", lambda: s.close()), button(yes, "chip bad", lambda: (s.close(), act())), gap=8, halign=END), gap=16))

    def toast(self, words, secs=3):
        self.toasts.dismiss_all()
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(words), timeout=secs))


class App(Adw.Application):
    def __init__(self, **kw):
        super().__init__(application_id=APP_ID, **kw)
        self.window = None

    def do_startup(self):
        Adw.Application.do_startup(self)
        self.get_style_manager().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(os.path.join(HERE, "icons"))
        css = Gtk.CssProvider()
        css.load_from_path(os.path.join(HERE, "style.css"))
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)
        for sign in (signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sign, self.quit)

    def do_activate(self):
        self.window = self.window or Window(self, Store())
        self.window.present()

    def do_shutdown(self):
        for e in self.window.engines.values() if self.window else []:
            e.quit()
        Adw.Application.do_shutdown(self)


def main():
    GLib.set_prgname(APP_ID)
    GLib.set_application_name("Lunoriy Chat")
    sys.exit(App().run(sys.argv[:1]))
