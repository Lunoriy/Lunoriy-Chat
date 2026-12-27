"""The pill next to the send button: which model, and how much it thinks."""
import math

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk  # noqa: E402

from .glass import Float  # noqa: E402
from .view import CENTER, H, V, box, button, text  # noqa: E402

LEVELS = {"none": "None", "minimal": "Minimal", "low": "Light", "medium": "Medium", "high": "High", "xhigh": "Extra High", "max": "Max", "ultra": "Ultra", "persistent": "Persistent"}
WORDS = {"none": "Answers right away", "minimal": "Answers right away", "low": "Fast answers", "medium": "Balanced, for everyday questions", "high": "Thinks longer, for harder questions", "xhigh": "Thinks a lot, uses your limits faster", "max": "Thinks as long as it can, uses a lot of your limits", "ultra": "Max, and sends out helpers on its own", "persistent": "Keeps working for hours, uses limits fastest"}


def rgba(s):
    c = Gdk.RGBA()
    c.parse(s)
    return c


def mix(a, b, v):
    c = Gdk.RGBA()
    c.red, c.green, c.blue, c.alpha = (x + (y - x) * v for x, y in zip((a.red, a.green, a.blue, a.alpha), (b.red, b.green, b.blue, b.alpha)))
    return c


def disc(s, x, y, size, color):
    r, shape = Graphene.Rect().init(x - size / 2, y - size / 2, size, size), Gsk.RoundedRect()
    shape.init_from_rect(r, size / 2)
    s.push_rounded_clip(shape)
    s.append_color(color, r)
    s.pop()


class Power(Gtk.Widget):
    """A thick slider that rests on steps. Drag, click, scroll or arrow keys.

    The knob hangs on a spring that is never restarted: a new goal only bends the way it is on, so it keeps its speed.
    The steps are magnets: the knob always sits on the nearest one, leans a little towards the hand and then snaps over."""
    __gtype_name__ = "LunPower"
    TALL, KNOB = 38, 30
    HAND, REST = (23, .9), (21, .86)   # how hard the magnets pull and how fast it calms down: glides over, hardly swings
    LEAN, GRIP = .24, .54   # how far the knob gives way to the hand, and how far the hand has to go to tear it off; both in steps
    TRACK, WHITE, SHADOW = rgba("rgba(255,255,255,.11)"), rgba("#ffffff"), rgba("rgba(0,8,30,.38)")
    DOT, DOT_IN = rgba("rgba(255,255,255,.38)"), rgba("rgba(255,255,255,.80)")
    BLUE = [rgba(c) for c in ("#4f8fe6", "#7cb2f4", "#99cbff")]
    MOST = [rgba(c) for c in ("#6a7dff", "#b07cff", "#f29ad8")]   # the last step has a colour of its own

    def __init__(self, moved, settled):
        """moved(step) whenever another step is nearest, settled() once when the hand is off."""
        super().__init__(focusable=True, hexpand=True, accessible_role=Gtk.AccessibleRole.SLIDER, css_classes=["power"], cursor=Gdk.Cursor.new_from_name("pointer"))
        self.moved, self.settled, self.count, self.at = moved, settled, 1, 0
        self.pos = self.goal = self.speed = self.glow = self.catch = 0.0
        self.held, self.ticking, self.then, self.rolled = False, 0, 0, 0.0
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", lambda _g, x, _y: (self.grab_focus(), self.touch(x)))
        drag.connect("drag-update", lambda g, dx, _dy: self.touch(g.get_start_point()[1] + dx))
        drag.connect("drag-end", lambda *_: self.let_go())
        drag.connect("cancel", lambda *_: self.let_go())
        self.add_controller(drag)
        roll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.BOTH_AXES)
        roll.connect("scroll", self.roll)
        self.add_controller(roll)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.key)
        self.add_controller(keys)

    def do_measure(self, way, _size):
        return (self.TALL, self.TALL, -1, -1) if way == V else (160, 260, -1, -1)

    def show(self, count, at, name):
        self.update_property([Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.VALUE_TEXT], ["Effort", name])
        fresh, self.count, self.at = count != self.count, max(1, count), at
        if self.held:
            return
        self.goal = float(at)
        if fresh or not self.get_mapped():
            self.pos, self.speed, self.glow = self.goal, 0.0, self.shine()
            self.queue_draw()
        else:
            self.run()

    # ---- motion
    def shine(self):
        return min(1.0, max(0.0, (self.pos - self.count + 2) * 1.6 - .6)) if self.count > 1 else 0.0

    def run(self):
        if not self.ticking:
            self.last = 0
            self.ticking = self.add_tick_callback(self.tick)

    def tick(self, _w, clock):
        now = clock.get_frame_time() / 1e6
        dt, self.last = min(.034, now - self.last) if self.last else 1 / 60, now
        # a damped spring, solved exactly: the same way at 60 and at 165 Hz
        w, calm = self.HAND if self.held else self.REST
        off, e = self.pos - self.goal, math.exp(-w * calm * dt)
        if calm >= 1:
            k = (self.speed + w * off) * dt
            self.pos, self.speed = self.goal + (off + k) * e, (self.speed - w * k) * e
        else:
            f = w * math.sqrt(1 - calm * calm)
            b = (self.speed + calm * w * off) / f
            c, s = math.cos(f * dt), math.sin(f * dt)
            self.pos, self.speed = self.goal + e * (off * c + b * s), e * ((b * f - calm * w * off) * c - (off * f + calm * w * b) * s)
        self.catch *= math.exp(-9 * dt)
        done = not self.held and abs(self.pos - self.goal) < .002 and abs(self.speed) < .02 and self.catch < .02
        if done:
            self.pos, self.speed, self.catch, self.ticking = self.goal, 0.0, 0.0, 0
        self.glow = self.shine()
        self.queue_draw()
        return not done

    # ---- hand
    def pick(self, at):
        at = max(0, min(self.count - 1, at))
        if at != self.at:
            self.at, self.catch = at, 1.0
            self.moved(at)

    def touch(self, x):
        fresh, self.held = not self.held, True
        hand = min(self.count - 1, max(0, (x - self.TALL / 2) / max(1, self.get_width() - self.TALL) * (self.count - 1)))
        # it holds on a bit longer than half way, so that a shaky hand between two steps does not make it flutter
        near = self.at if fresh is False and abs(hand - self.at) < self.GRIP else min(self.count - 1, math.floor(hand + .5))
        off = max(-1, min(1, (hand - near) / self.GRIP))
        self.goal = near + self.LEAN * math.copysign(abs(off) ** 1.5, off)
        self.pick(near)
        self.run()

    def let_go(self):
        if self.held:
            self.held, self.goal = False, float(self.at)
            self.run()
            self.soon(60)

    def soon(self, wait):
        """Tells the app only when things are calm: it has more to redraw than this slider."""
        if self.then:
            GLib.source_remove(self.then)

        def now():
            self.then = 0
            self.settled()
        self.then = GLib.timeout_add(wait, now)

    def flush(self):
        if self.held:
            self.held, self.goal = False, float(self.at)
        if self.then:
            GLib.source_remove(self.then)
            self.then = 0
        self.settled()

    def step(self, by):
        self.pick(self.at + by)
        self.goal = float(self.at)
        self.run()
        self.soon(300)

    def roll(self, _c, dx, dy):
        self.rolled += dx - dy
        if abs(self.rolled) >= 1:
            self.step(1 if self.rolled > 0 else -1)
            self.rolled = 0
        return True

    def key(self, _c, key, _code, _mods):
        way = {Gdk.KEY_Left: -1, Gdk.KEY_Down: -1, Gdk.KEY_Right: 1, Gdk.KEY_Up: 1, Gdk.KEY_Home: -99, Gdk.KEY_End: 99}.get(key)
        if way:
            self.step(way)
        return bool(way)

    def do_snapshot(self, s):
        w, tall = self.get_width(), self.TALL
        top, half = (self.get_height() - tall) / 2, tall / 2
        mid, gap = top + half, (w - tall) / max(1, self.count - 1)
        knob = half + gap * min(max(self.pos, 0), self.count - 1)

        def pill(width):
            r = Gsk.RoundedRect()
            r.init_from_rect(Graphene.Rect().init(0, top, width, tall), half)
            return r
        track = Graphene.Rect().init(0, top, w, tall)
        s.push_rounded_clip(pill(w))
        s.append_color(self.TRACK, track)
        s.pop()
        stops = []
        for at, a, b in zip((0, .6, 1), self.BLUE, self.MOST):
            c = Gsk.ColorStop()
            c.offset, c.color = at, mix(a, b, self.glow)
            stops.append(c)
        s.push_rounded_clip(pill(knob + half))
        s.append_linear_gradient(track, Graphene.Point().init(0, 0), Graphene.Point().init(w, 0), stops)
        s.pop()
        for i in range(self.count):   # the dots grow out of the knob's way instead of popping up
            far = min(1, max(0, (abs(half + gap * i - knob) - 14) / 14))
            if far:
                disc(s, half + gap * i, mid, 5 * far, self.DOT_IN if half + gap * i < knob else self.DOT)
        size, ring = self.KNOB + 2 * self.catch, Gsk.RoundedRect()   # swells for a moment when a step catches it
        ring.init_from_rect(Graphene.Rect().init(knob - size / 2, mid - size / 2, size, size), size / 2)
        s.append_outset_shadow(ring, self.SHADOW, 0, 2, 0, 8)
        disc(s, knob, mid, size, self.WHITE)


class Picker(Float):
    def __init__(self, chosen):
        """chosen(model, effort)"""
        super().__init__("picker", side="end")
        self.chosen, self.models, self.model, self.effort = chosen, [], None, ""
        self.name, self.level, self.hint = text("", "name", xalign=0), text("", "level", hexpand=True, xalign=1), text("", "dim", "small", xalign=.5, width_chars=44, max_width_chars=44)
        self.arrow = Gtk.Image(icon_name="lun-down-symbolic", pixel_size=13)
        top = Gtk.Button(css_classes=["line", "models"], child=box(H, self.name, self.arrow, self.level, gap=6))
        top.connect("clicked", lambda _b: self.stack.set_visible_child_name("list"))
        self.told = None
        self.power = Power(self.step, self.tell)
        ends = box(H, text("Faster", "dim", "small", hexpand=True), text("Smarter", "dim", "small"), css=["ends"])
        self.list = box(V, gap=1)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=140, vhomogeneous=False, hhomogeneous=True, width_request=330)
        self.stack.add_named(box(V, top, box(V, self.power, ends, self.hint, css=["powerbox"], gap=5), gap=5), "power")
        head = box(H, button("", "round tiny", lambda: self.stack.set_visible_child_name("power"), "left", "Back"), text("Select model", "name"), gap=6, css=["listhead"])
        self.stack.add_named(box(V, head, Gtk.ScrolledWindow(child=self.list, hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True, max_content_height=380), gap=2), "list")
        self.append(self.stack)
        self.connect("closed", lambda _p: (self.power.flush(), self.stack.set_visible_child_name("power")))

    def step(self, at):
        self.effort = self.model["efforts"][at]
        self.draw()

    def tell(self):
        if self.model and self.told != (now := (self.model["id"], self.effort)):
            self.told = now
            self.chosen(*now)

    def pick(self, m):
        self.model, self.effort = m, fit(m, self.effort)
        self.fill()
        self.draw()
        self.stack.set_visible_child_name("power")
        self.tell()

    def put(self, models, model, effort):
        if self.power.held or self.power.then:
            return   # a hand is on it: news can wait, tell() brings everything together
        fresh = models != self.models or model != self.model
        self.told = (model["id"], effort)
        self.models, self.model, self.effort = models, model, effort
        if fresh:
            self.fill()
        self.draw()

    def fill(self):
        while k := self.list.get_first_child():
            self.list.remove(k)
        for m in self.models:
            b = Gtk.Button(css_classes=["line"], child=box(H, box(V, text(m["name"], "name"), text(m["about"], "dim", "small", wrap=True, lines=2, max_width_chars=36), hexpand=True), Gtk.Image(icon_name="lun-check-symbolic", pixel_size=16, opacity=float(m == self.model), valign=CENTER), gap=10))
            b.connect("clicked", lambda _b, m=m: self.pick(m))
            self.list.append(b)

    def draw(self):
        steps, m = self.model["efforts"], self.model
        self.name.set_label(m["name"])
        self.level.set_label(LEVELS.get(self.effort, self.effort))
        last = bool(steps) and self.effort == steps[-1]
        (self.level.add_css_class if last else self.level.remove_css_class)("most")
        self.hint.set_label(WORDS.get(self.effort, ""))
        self.power.get_parent().set_visible(len(steps) > 1)
        if self.effort in steps:
            self.power.show(len(steps), steps.index(self.effort), LEVELS.get(self.effort, self.effort))


def fit(model, effort):
    """The wanted effort, or what comes closest for this model."""
    steps = model["efforts"]
    if effort in steps or not steps:
        return effort if steps else ""
    order = list(LEVELS)
    if effort in order:
        return min(steps, key=lambda s: abs(order.index(s) - order.index(effort)) if s in order else 99)
    return model["usual"] if model["usual"] in steps else steps[len(steps) // 2]
