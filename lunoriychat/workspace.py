"""The panel on the right: looks at pictures, documents, code, videos and folders next to the chat."""
import hashlib
import math
import os
import shutil

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("GtkSource", "5")
from gi.repository import Gdk, Gio, GLib, Graphene, Gtk, GtkSource, Pango  # noqa: E402

from . import docs  # noqa: E402
from .view import CENTER, H, START, V, Answer, box, button, text  # noqa: E402

ENDS = {"python": "py", "py": "py", "javascript": "js", "js": "js", "typescript": "ts", "ts": "ts", "bash": "sh", "sh": "sh", "shell": "sh", "zsh": "sh", "html": "html", "css": "css", "json": "json", "yaml": "yaml", "yml": "yaml", "toml": "toml", "xml": "xml", "svg": "svg", "markdown": "md", "md": "md", "sql": "sql", "java": "java", "kotlin": "kt", "c": "c", "cpp": "cpp", "c++": "cpp", "csharp": "cs", "cs": "cs", "go": "go", "rust": "rs", "ruby": "rb", "php": "php", "lua": "lua", "swift": "swift", "csv": "csv", "diff": "diff", "jsx": "jsx", "tsx": "tsx"}
SIGNS = {"picture": "picture", "folder": "folder", "film": "film"}


class Sheet(Gtk.Widget):
    """One page or picture. It is only drawn when it is near what can be seen."""
    __gtype_name__ = "LunSheet"

    def __init__(self, wide, high, paint, paper):
        super().__init__(halign=CENTER, css_classes=["page"] if paper else [], overflow=Gtk.Overflow.HIDDEN)
        self.size, self.paint, self.paper, self.texture, self.sharp = (wide, high), paint, paper, None, 0

    def do_snapshot(self, s):
        r = Graphene.Rect().init(0, 0, self.get_width(), self.get_height())
        if self.paper:
            white = Gdk.RGBA()
            white.parse("#ffffff")
            s.append_color(white, r)
        if self.texture:
            s.append_texture(self.texture, r)


class Pages(Gtk.ScrolledWindow):
    """Sheets below each other, as wide as the panel; Ctrl+scroll or pinch makes them larger."""

    def __init__(self, sheets, whole=False):
        super().__init__(vexpand=True, hexpand=True)
        self.sheets, self.whole, self.zoom, self.wait = sheets, whole, 1.0, 0
        self.set_child(box(V, *sheets, gap=12, valign=CENTER if whole else START, css=["pages"]))
        for a in (self.get_hadjustment(), self.get_vadjustment()):
            a.connect("notify::page-size", lambda *_: self.soon())
        self.get_vadjustment().connect("value-changed", lambda _a: self.soon())
        self.connect("map", lambda _w: self.soon())
        roll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        roll.connect("scroll", lambda c, _x, y: bool(c.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK) and (self.scale(1.1 ** -y) or True))
        self.add_controller(roll)
        pinch = Gtk.GestureZoom()
        pinch.connect("begin", lambda *_: setattr(self, "start", self.zoom))
        pinch.connect("scale-changed", lambda _g, by: self.scale(self.start * by / self.zoom))
        self.add_controller(pinch)

    def scale(self, by):
        a = self.get_vadjustment()
        at = (a.get_value() + a.get_page_size() / 2) / max(1, a.get_upper())
        self.zoom = min(6, max(.25, self.zoom * by))
        self.soon()
        GLib.timeout_add(40, lambda: a.set_value(at * a.get_upper() - a.get_page_size() / 2) and False)

    def soon(self):
        if not self.wait:
            self.wait = GLib.idle_add(self.lay)

    def lay(self):
        self.wait = 0
        wide, high = self.get_width() - 28, self.get_height() - 28
        if wide < 40 or high < 40 or not self.get_mapped():
            return False
        a, y, late = self.get_vadjustment(), 14, None
        top, end = a.get_value() - high, a.get_value() + 2 * high
        for s in self.sheets:
            w, h = s.size
            fit = min(wide, w, high * w / h) if self.whole else min(wide, w * 1.6)
            fit = max(24, fit * self.zoom)
            s.set_size_request(round(fit), max(1, round(fit * h / w)))
            tall = fit * h / w
            near = y < end and y + tall > top
            y += tall + 12
            sharp = min(4096, math.ceil(fit * self.get_scale_factor()))
            if not near:
                s.texture, s.sharp = None, 0
            elif s.sharp != sharp and late is None:
                late = (s, sharp)
        if late:   # one page at a time, so scrolling stays smooth
            s, sharp = late
            s.texture, s.sharp = s.paint(sharp), sharp
            s.queue_draw()
            self.soon()
        return False


def pdf_pages(path):
    gi.require_version("Poppler", "0.18")
    import cairo
    from gi.repository import Poppler
    try:
        d = Poppler.Document.new_from_gfile(Gio.File.new_for_path(path), None, None)
    except GLib.Error:
        raise docs.Unreadable("This document is damaged or protected with a password")

    def sheet(i):
        w, h = d.get_page(i).get_size()

        def paint(sharp):
            to = cairo.ImageSurface(cairo.FORMAT_ARGB32, sharp, max(1, round(sharp * h / w)))
            c = cairo.Context(to)
            c.set_source_rgb(1, 1, 1)
            c.paint()
            c.scale(sharp / w, sharp / w)
            d.get_page(i).render(c)
            to.flush()
            return Gdk.MemoryTexture.new(to.get_width(), to.get_height(), Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED, GLib.Bytes.new(bytes(to.get_data())), to.get_stride())
        return Sheet(w, h, paint, True)
    return Pages([sheet(i) for i in range(d.get_n_pages())])


def code(path):
    if os.path.getsize(path) > 3_000_000:
        raise docs.Unreadable("This file is too large to look at here")
    b = GtkSource.Buffer(highlight_matching_brackets=False)
    b.set_text(docs.words(path).replace("\0", ""))
    b.set_language(GtkSource.LanguageManager.get_default().guess_language(os.path.basename(path), None))
    b.set_style_scheme(GtkSource.StyleSchemeManager.get_default().get_scheme("Adwaita-dark"))
    return Gtk.ScrolledWindow(child=GtkSource.View(buffer=b, editable=False, cursor_visible=False, monospace=True, show_line_numbers=True, wrap_mode=Gtk.WrapMode.WORD_CHAR, css_classes=["source"], top_margin=10, bottom_margin=14, right_margin=12), vexpand=True)


def paper(path):
    said = docs.words(path, 200)
    a = Answer(said[:200_000])
    return Gtk.ScrolledWindow(child=box(V, a, css=["paper"]), vexpand=True)


class Workspace(Gtk.Box):
    def __init__(self, store, attach, toast, hide):
        """attach(path) puts a file into the message that is being written."""
        super().__init__(orientation=V, css_classes=["work"])
        self.store, self.attach, self.toast, self.now, self.watch, self.wait = store, attach, toast, None, None, 0
        self.tabs = box(H, gap=5, css=["tabs"])
        self.strip = Gtk.ScrolledWindow(child=self.tabs, vscrollbar_policy=Gtk.PolicyType.NEVER, hscrollbar_policy=Gtk.PolicyType.EXTERNAL)
        side = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        side.connect("scroll", lambda _c, _x, y: self.strip.get_hadjustment().set_value(self.strip.get_hadjustment().get_value() + y * 60) or True)
        self.strip.add_controller(side)
        self.stage = box(V, vexpand=True, css=["stage"])
        self.about = text("", "dim", "small", hexpand=True, ellipsize=Pango.EllipsizeMode.MIDDLE)
        self.small = button("", "round tiny", lambda: self.scale(1 / 1.25), "minus", "Smaller")
        self.large = button("", "round tiny", lambda: self.scale(1.25), "plus", "Larger")
        self.add = button("Add to message", "chip", lambda: self.attach(self.now), tip="Send this file along with your next message")
        self.foot = box(H, self.about, self.small, self.large, button("", "round tiny", self.save, "save", "Save a copy"), button("", "round tiny", self.outside, "open", "Open in its own app"), self.add, gap=4, css=["workfoot"])
        self.append(Gtk.WindowHandle(child=box(H, text("Workspace", "title", hexpand=True), button("", "round", self.choose, "folder", "Open files"), button("", "round", hide, "close", "Close the workspace (Ctrl+P)"), gap=2, css=["workhead"])))
        for w in (self.strip, self.stage, self.foot):
            self.append(w)
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", lambda _d, files, _x, _y: self.open(*[f.get_path() for f in files.get_files()]) or True)
        self.add_controller(drop)
        last = self.files()
        self.show_file(last[-1]["path"] if last else None)

    def files(self):
        return self.store.rows("select * from work order by id")

    def open(self, *paths):
        paths = [os.path.realpath(p) for p in paths if p]
        for p in paths:
            if p not in {f["path"] for f in self.files()}:
                self.store.run("insert into work(path) values(?)", p)
        if paths:
            self.show_file(paths[-1])

    def open_code(self, lang, words):
        """A piece of code from an answer becomes a file of the app."""
        folder = self.store.folder / "files"
        folder.mkdir(exist_ok=True)
        path = folder / f"{ENDS.get(lang.lower(), 'txt') if lang else 'txt'}-{hashlib.sha256(words.encode()).hexdigest()[:8]}.{ENDS.get(lang.lower(), 'txt') if lang else 'txt'}"
        path.write_text(words, encoding="utf-8")
        self.open(str(path))

    def open_text(self, name, words):
        """What was sent along with a message; the original may be gone or different by now."""
        folder = self.store.folder / "files" / hashlib.sha256(words.encode()).hexdigest()[:10]
        folder.mkdir(parents=True, exist_ok=True)
        end = os.path.splitext(name)[1].lower()
        path = folder / (os.path.basename(name) + (".md" if end == ".pdf" or end in docs.PAPERS else ""))   # only its text was sent
        path.write_text(words, encoding="utf-8")
        self.open(str(path))

    def shut(self, path):
        """Only takes it out of the panel, the file stays."""
        all = [f["path"] for f in self.files()]
        self.store.run("delete from work where path=?", path)
        if path == self.now:
            i = all.index(path)
            left = all[:i] + all[i + 1:]
            self.show_file(left[min(i, len(left) - 1)] if left else None)
        else:
            self.list_tabs()

    def list_tabs(self):
        while k := self.tabs.get_first_child():
            self.tabs.remove(k)
        files = self.files()
        self.strip.set_visible(bool(files))
        for f in files:
            p = f["path"]
            sign = Gtk.Image(icon_name=f"lun-{SIGNS.get(docs.kind(p), 'file')}-symbolic", pixel_size=15)
            b = Gtk.Button(child=box(H, sign, text(os.path.basename(p) or p, "small", width_chars=min(18, len(os.path.basename(p)) + 1), max_width_chars=20, ellipsize=Pango.EllipsizeMode.MIDDLE), gap=7), css_classes=["tabname"], tooltip_text=p)
            b.connect("clicked", lambda _b, p=p: self.show_file(p))
            tab = box(H, b, button("", "round tiny", lambda p=p: self.shut(p), "close", "Close"), css=["tab", *(["on"] if p == self.now else [])])
            self.tabs.append(tab)
            if p == self.now:
                GLib.idle_add(self.reveal, tab)

    def reveal(self, tab):
        ok, b = tab.compute_bounds(self.tabs)
        a = self.strip.get_hadjustment()
        if ok:
            a.clamp_page(b.get_x(), b.get_x() + b.get_width())
        return False

    def show_file(self, path, again=False):
        self.now = path
        if self.watch:
            self.watch.cancel()
            self.watch = None
        while k := self.stage.get_first_child():
            self.stage.remove(k)
        self.list_tabs()
        self.foot.set_visible(bool(path))
        if not path:
            return self.stage.append(box(V, Gtk.Image(icon_name="lun-file-symbolic", pixel_size=44, css_classes=["dim"]), text("Nothing open", "name", xalign=.5), text("Drop pictures, PDFs, documents, code, videos or a folder here.", "dim", "small", xalign=.5, wrap=True, justify=Gtk.Justification.CENTER), button("Open files", "go", self.choose, halign=CENTER, margin_top=8), gap=8, valign=CENTER, vexpand=True, css=["empty"]))
        kind = docs.kind(path)
        try:
            if not os.path.exists(path):
                raise docs.Unreadable("This file is not there any more")
            w = {"picture": self.picture, "pdf": pdf_pages, "film": self.film, "paper": paper, "note": paper, "text": code, "folder": self.folder}.get(kind, self.other)(path)
        except (docs.Unreadable, OSError) as e:
            kind, w = "other", self.other(path, str(e) if isinstance(e, docs.Unreadable) else "This file cannot be opened")
        self.stage.append(w)
        for b in (self.small, self.large):
            b.set_visible(kind in ("picture", "pdf"))
        self.add.set_visible(kind in ("pdf", "paper", "note", "text") or path.lower().endswith(docs.PICTURES))
        about = f"{len(w.sheets)} page{'s' * (len(w.sheets) != 1)}" if kind == "pdf" else f"{w.sheets[0].size[0]} × {w.sheets[0].size[1]}" if kind == "picture" else ""
        size = GLib.format_size(os.path.getsize(path)) if os.path.isfile(path) else ""
        self.about.set_label(" · ".join(x for x in (about, size) if x))
        if os.path.isfile(path):   # shows the new state when another program saves the file
            self.watch = Gio.File.new_for_path(path).monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
            self.watch.connect("changed", lambda *_: self.changed(path))

    def changed(self, path):
        if self.wait:
            GLib.source_remove(self.wait)

        def now():
            self.wait = 0
            if self.now == path and os.path.exists(path):
                self.show_file(path)
            return False
        self.wait = GLib.timeout_add(350, now)

    def scale(self, by):
        w = self.stage.get_first_child()
        if isinstance(w, Pages):
            w.scale(by)

    # ---- what a file looks like
    def picture(self, path):
        try:
            t = Gdk.Texture.new_from_filename(path)
        except GLib.Error:
            raise docs.Unreadable("This picture cannot be shown")
        return Pages([Sheet(t.get_width(), t.get_height(), lambda _sharp: t, False)], True)

    def film(self, path):
        v = Gtk.Video(file=Gio.File.new_for_path(path), autoplay=False, vexpand=True, css_classes=["film"], overflow=Gtk.Overflow.HIDDEN)
        v.connect("unmap", lambda v: v.get_media_stream() and v.get_media_stream().pause())
        return v

    def folder(self, path):
        rows = box(V, gap=1, css=["files"])
        names = sorted((n for n in os.listdir(path) if not n.startswith(".")), key=lambda n: (not os.path.isdir(os.path.join(path, n)), n.lower()))
        for n in names[:500]:
            p = os.path.join(path, n)
            b = Gtk.Button(css_classes=["line"], child=box(H, Gtk.Image(icon_name=f"lun-{'folder' if os.path.isdir(p) else 'file'}-symbolic", pixel_size=16), text(n, hexpand=True), gap=10))
            b.connect("clicked", lambda _b, p=p: self.open(p))
            rows.append(b)
        if len(names) > 500 or not names:
            rows.append(text(f"and {len(names) - 500} more" if names else "This folder is empty", "dim", "small", margin_start=12, margin_top=8))
        return Gtk.ScrolledWindow(child=rows, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)

    def other(self, path, why="There is no preview for this kind of file"):
        there = os.path.exists(path)
        return box(V, Gtk.Image(icon_name="lun-file-symbolic", pixel_size=44, css_classes=["dim"]), text(os.path.basename(path), "name", xalign=.5), text(why, "dim", "small", xalign=.5, wrap=True, justify=Gtk.Justification.CENTER), there and button("Open in its own app", "go", self.outside, halign=CENTER, margin_top=8), gap=8, valign=CENTER, vexpand=True, css=["empty"])

    # ---- buttons
    def choose(self):
        def got(d, r):
            try:
                self.open(*[f.get_path() for f in d.open_multiple_finish(r)])
            except GLib.Error:
                pass   # closed without choosing
        Gtk.FileDialog(title="Open files").open_multiple(self.get_root(), None, got)

    def save(self):
        path = self.now
        if not path or not os.path.isfile(path):
            return

        def got(d, r):
            try:
                to = d.save_finish(r).get_path()
            except GLib.Error:
                return
            try:
                if to and os.path.realpath(to) != path:
                    shutil.copyfile(path, to)
                    self.toast("Saved")
            except OSError as e:
                self.toast(e.strerror or "It could not be saved")
        Gtk.FileDialog(title="Save a copy", initial_name=os.path.basename(path)).save(self.get_root(), None, got)

    def outside(self):
        def got(_a, r):
            try:
                Gio.AppInfo.launch_default_for_uri_finish(r)
            except GLib.Error:
                self.toast("No app is set for this kind of file")
        Gio.AppInfo.launch_default_for_uri_async(Gio.File.new_for_path(self.now).get_uri(), None, None, got)
