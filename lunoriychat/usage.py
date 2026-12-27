"""The small ring at the bottom: how much is left. Hovering over it opens the details."""
import math

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk  # noqa: E402

from .glass import Float  # noqa: E402
from .view import CENTER, H, V, box, button, text  # noqa: E402


def rgba(s):
    c = Gdk.RGBA()
    c.parse(s)
    return c


def short(n):
    """84200 -> 84k"""
    return f"{n / 1e6:.1f}M".replace(".0M", "M") if n >= 999500 else f"{round(n / 1000)}k" if n >= 1000 else str(n)


class Ring(Gtk.Widget):
    """Right half: the 5 hours, left half: the week; both get shorter from the top down."""
    __gtype_name__ = "LunRing"
    SIZE, THICK = 26, 2.6
    TONES = {"": rgba("#ffffff"), "warn": rgba("#ffd48a"), "bad": rgba("#ffa298")}
    TRACK, HEART = rgba("rgba(255,255,255,.22)"), rgba("rgba(255,255,255,.55)")

    def __init__(self, size=26, heart=True):
        super().__init__(css_classes=["ringbutton"] if heart else [], valign=CENTER, accessible_role=Gtk.AccessibleRole.IMG)
        self.SIZE, self.heart, self.parts = size, heart, []
        if heart:
            self.set_cursor(Gdk.Cursor.new_from_name("pointer"))

    def do_measure(self, _way, _size):
        return self.SIZE, self.SIZE, -1, -1

    def show(self, parts, what="Usage left"):
        """[(share that is drawn, tone)], at most two"""
        self.parts = parts[:2]
        self.update_property([Gtk.AccessibleProperty.LABEL], [what + ": " + ", ".join(f"{round(p * 100)} %" for p, _t in self.parts)])
        self.queue_draw()

    def arc(self, s, a, b, color):
        """a and b in turns, clockwise from the top"""
        if b - a < .004:
            return
        m, r, p = self.SIZE / 2, (self.SIZE - self.THICK) / 2 - 1, Gsk.PathBuilder()
        n = max(1, math.ceil((b - a) * 24))
        for i in range(n + 1):
            t = (a + (b - a) * i / n) * 2 * math.pi
            x, y = m + r * math.sin(t), m - r * math.cos(t)
            p.move_to(x, y) if i == 0 else p.svg_arc_to(r, r, 0, False, True, x, y)
        line = Gsk.Stroke.new(self.THICK)
        line.set_line_cap(Gsk.LineCap.ROUND)
        s.append_stroke(p.to_path(), line, color)

    def do_snapshot(self, s):
        gap = .035
        spans = [(gap, .5 - gap), (.5 + gap, 1 - gap)] if len(self.parts) > 1 else [(0, 1)]
        for n, ((a, b), (left, tone)) in enumerate(zip(spans, self.parts)):
            self.arc(s, a, b, self.TRACK)
            full = (b - a) * min(1, max(0, left))
            self.arc(s, *((b - full, b) if n == 0 and len(self.parts) > 1 else (a, a + full)), self.TONES[tone])
        if not self.heart:
            return
        m, d, p = self.SIZE / 2, 3.6, Gsk.PathBuilder()
        p.move_to(m, m - d)
        for x, y in ((m + d, m), (m, m + d), (m - d, m)):
            p.line_to(x, y)
        p.close()
        s.append_fill(p.to_path(), Gsk.FillRule.WINDING, self.HEART)


class Usage(Gtk.Box):
    """The ring with its card. Opens by itself under the mouse and goes away when the mouse is gone."""

    def __init__(self, opened):
        """opened() before the card is shown, to read fresh numbers"""
        super().__init__(valign=CENTER)
        self.opened, self.wait = opened, 0
        self.ring, self.card = Ring(), box(V, gap=9, css=["usagecard"])
        self.append(self.ring)
        self.pop = Float("usage", autohide=False)
        self.pop.append(self.card)
        for w in (self.ring, self.pop):
            over = Gtk.EventControllerMotion()
            over.connect("enter", lambda *_: self.hover(True))
            over.connect("leave", lambda *_: self.hover(False))
            w.add_controller(over)
        click = Gtk.GestureClick()
        click.connect("released", lambda *_: self.show())
        self.ring.add_controller(click)
        self.connect("unmap", lambda _w: self.pop.popdown())

    def hover(self, on):
        if self.wait:
            GLib.source_remove(self.wait)

        def now():
            self.wait = 0
            self.show() if on else self.pop.popdown()
            return False
        self.wait = GLib.timeout_add(90 if on else 260, now)   # long enough to get from the ring to the card

    def show(self):
        if not self.pop.open:
            self.opened()
            self.pop.popup()

    def put(self, engine, tone, until, manage, room=None):
        """room: (tokens used, tokens that fit) of the open chat"""
        while k := self.card.get_first_child():
            self.card.remove(k)
        there = bool(engine and engine.signed and engine.limits)
        self.set_visible(there)
        if not there:
            return self.pop.popdown()
        self.ring.show([(max(0, 100 - used) / 100, tone(100 - used)) for _n, used, _r in engine.limits[:2]])
        self.card.append(text(f"Usage source: Your {engine.plan.replace('_', ' ').title()} plan" if engine.plan else "Usage left", "dim", "small"))
        self.card.append(Gtk.Separator(css_classes=["rule"]))
        for name, used, reset in engine.limits:
            left = max(0, 100 - used)
            name = {"5 hours": "5-hour limit", "Weekly": "Weekly limit"}.get(name, name)
            bar = Gtk.ProgressBar(fraction=left / 100, css_classes=[tone(left) or "fine"])
            bar.update_property([Gtk.AccessibleProperty.LABEL], [f"{name}: {left} % left"])
            self.card.append(box(V, box(H, text(name, hexpand=True), text(f"{left}% left", "num", "strong", *([tone(left)] if tone(left) else [])), gap=30), bar, text(until(reset), "dim", "tiny-text", visible=bool(until(reset))), gap=5))
        if room:
            used, fits = room
            part = min(1, used / fits)
            bar = Gtk.ProgressBar(fraction=part, css_classes=[tone(100 - part * 100) or "fine"])
            bar.update_property([Gtk.AccessibleProperty.LABEL], [f"Context window: {round(part * 100)} % used"])
            self.card.append(Gtk.Separator(css_classes=["rule"]))
            self.card.append(box(V, box(H, text("Context window", hexpand=True), text(f"{round(part * 100)}% used", "num", "strong"), gap=30), bar, text(f"{short(used)} of {short(fits)} tokens in this chat", "dim", "tiny-text"), gap=5))
        if engine.credits is not None:
            self.card.append(box(H, text("Credits", hexpand=True), text(engine.credits, "num", "strong")))
        self.card.append(Gtk.Separator(css_classes=["rule"]))
        self.card.append(button("Manage usage", "line manage", manage, valign=Gtk.Align.FILL, halign=Gtk.Align.FILL))
