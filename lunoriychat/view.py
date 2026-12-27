"""How a message looks: text, code with a copy button, tables, pictures."""
import os
import re

from gi.repository import Gdk, Gio, GLib, Gtk, Pango

from .words import blocks

V, H = Gtk.Orientation.VERTICAL, Gtk.Orientation.HORIZONTAL
START, CENTER, END = Gtk.Align.START, Gtk.Align.CENTER, Gtk.Align.END


def box(way, *kids, gap=0, css=(), **kw):
    b = Gtk.Box(orientation=way, spacing=gap, css_classes=list(css), **kw)
    for k in kids:
        if k:
            b.append(k)
    return b


def text(s="", *css, **kw):
    return Gtk.Label(label=s, css_classes=list(css), **({"xalign": 0, "ellipsize": Pango.EllipsizeMode.END} | kw))


def face(kind, nth=0, shot="", size=36):
    """The round picture of an account: its own one, or the sign of the service on a colour of its own."""
    look = {"valign": CENTER, "halign": CENTER, "overflow": Gtk.Overflow.HIDDEN}
    if shot:
        try:
            return Gtk.Image(paintable=Gdk.Texture.new_from_filename(shot), pixel_size=size, css_classes=["face"], **look)
        except GLib.Error:
            pass
    return Gtk.Image(icon_name=f"lun-{kind}-symbolic", pixel_size=round(size * .56), width_request=size, height_request=size, css_classes=["face", f"{kind}{nth % 4}"], **look)


def button(label, css, act, icon=None, tip=None, **kw):
    image = Gtk.Image(icon_name=f"lun-{icon}-symbolic", pixel_size=17) if icon else None
    b = Gtk.Button(child=box(H, image, Gtk.Label(label=label), gap=8, halign=CENTER) if icon and label else image or Gtk.Label(label=label), css_classes=css.split(), **({"valign": CENTER} | kw))
    if tip:
        b.set_tooltip_text(tip)
        b.update_property([Gtk.AccessibleProperty.LABEL], [tip])
    b.connect("clicked", lambda _b: act())
    return b


def copy(words, b=None):
    Gdk.Display.get_default().get_clipboard().set(words)
    if b:
        image = b.get_child()
        image.set_from_icon_name("lun-check-symbolic")
        GLib.timeout_add(1300, lambda: image.set_from_icon_name("lun-copy-symbolic") and False)


def opened(_label, url):
    if url.startswith(("https://", "http://")):
        Gio.AppInfo.launch_default_for_uri_async(url, None, None, None)
    return True


def prose(markup, *css):
    w = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=True, css_classes=["prose", *css], can_focus=False)
    w.connect("activate-link", opened)
    fill(w, markup)
    return w


def fill(w, markup):
    try:
        Pango.parse_markup(re.sub(r"</?a\b[^>]*>", "", markup), -1, "\0")   # links are known to the label, not to Pango
        w.set_markup(markup)
    except GLib.Error:   # half a word of an answer that is still coming
        w.set_text(markup)


show = {"file": lambda _path: None, "code": lambda _lang, _words: None, "text": lambda _name, _words: None}   # the window puts its workspace here


class Code(Gtk.Box):
    def __init__(self, lang, words):
        super().__init__(orientation=V, css_classes=["code"], overflow=Gtk.Overflow.HIDDEN)
        self.words = words
        self.lang = text(lang or "code", "dim", "small", hexpand=True)
        b = button("", "round tiny", lambda: copy(self.words, b), "copy", "Copy")
        self.label = Gtk.Label(label=words, xalign=0, selectable=True, css_classes=["mono"], can_focus=False)
        look = button("", "round tiny", lambda: show["code"](self.lang.get_label() if self.lang.get_label() != "code" else "", self.words), "work", "Open in the workspace")
        self.append(box(H, self.lang, look, b, css=["codehead"]))
        self.append(Gtk.ScrolledWindow(child=self.label, vscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True, css_classes=["codebody"]))

    def put(self, lang, words):
        self.words = words
        self.lang.set_label(lang or "code")
        self.label.set_label(words)


def table(rows):
    g = Gtk.Grid(css_classes=["table"], halign=START)
    for y, row in enumerate(rows):
        for x, cell in enumerate(row):
            w = prose(f"<b>{cell}</b>" if y == 0 else cell, "cell", *(["first"] if y == 0 else []))
            w.set_max_width_chars(38)
            w.set_wrap(len(w.get_text()) > 38)   # a short cell never needs a second line
            g.attach(w, x, y, 1, 1)
    return Gtk.ScrolledWindow(child=g, vscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True, valign=START)


SIZES = {1: "150%", 2: "128%", 3: "112%"}


class Answer(Gtk.Box):
    """Only what changed is drawn again while an answer is coming in."""

    def __init__(self, words=""):
        super().__init__(orientation=V, spacing=11)
        self.parts, self.words = [], ""
        self.put(words)

    def put(self, words):
        self.words = words
        new = blocks(words)
        for i, (kind, what) in enumerate(new):
            if i < len(self.parts):
                k, old, w = self.parts[i]
                if (k, old) == (kind, what):
                    continue
                if k == kind and kind in ("text", "quote", "code"):
                    w.put(*what) if kind == "code" else fill(w, what)
                    self.parts[i] = (kind, what, w)
                    continue
                self.cut(i)
            w = self.make(kind, what)
            self.append(w)
            self.parts.append((kind, what, w))
        self.cut(len(new))

    def cut(self, at):
        for _k, _o, w in self.parts[at:]:
            self.remove(w)
        del self.parts[at:]

    def make(self, kind, what):
        if kind == "code":
            return Code(*what)
        if kind == "table":
            return table(what)
        if kind == "rule":
            return Gtk.Separator(css_classes=["rule"])
        if kind == "head":
            return prose(f'<span size="{SIZES.get(what[0], "100%")}" weight="700">{what[1]}</span>')
        return prose(what, *(["quote"] if kind == "quote" else []))


def picture(path, size=150):
    try:
        w = Gtk.Picture(paintable=Gdk.Texture.new_from_filename(path), content_fit=Gtk.ContentFit.COVER, width_request=size, height_request=size, can_shrink=True, css_classes=["shot"], overflow=Gtk.Overflow.HIDDEN)
    except GLib.Error:
        return text(os.path.basename(path), "dim", "small")
    w.set_size_request(size, size)
    click = Gtk.GestureClick()
    click.connect("released", lambda *_: show["file"](path))
    w.add_controller(click)
    w.set_cursor(Gdk.Cursor.new_from_name("pointer"))
    return box(H, w, halign=START, valign=START)
