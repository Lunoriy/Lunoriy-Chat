"""Menus made of glass. A popover is a surface of its own and cannot blur what is below it, so these live inside the window."""
import gi

gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GObject, Graphene, Gsk, Gtk  # noqa: E402

GAP, EDGE = 8, 10


class Float(Gtk.Box):
    """A menu. Behaves like a popover: popup(), popdown(), "closed"."""
    __gtype_name__ = "LunFloat"
    __gsignals__ = {"closed": (GObject.SignalFlags.RUN_LAST, None, ())}

    def __init__(self, *css, side="center", autohide=True, radius=22):
        """side: which edge it shares with what it belongs to: start, center, end or fill"""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, css_classes=["float", *css], overflow=Gtk.Overflow.HIDDEN, visible=False)
        self.side, self.autohide, self.radius, self.anchor, self.spot, self.stage = side, autohide, radius, None, None, None
        self.part, self.open, self.anim, self.above = 0.0, False, None, True   # part: 0 closed, 1 open

    def belong(self, stage, anchor, spot=None):
        """spot: a point inside anchor, for menus of the right mouse button"""
        self.stage, self.anchor, self.spot = stage, anchor, spot
        if not self.get_parent():
            stage.floats.append(self)
            self.set_parent(stage)
        return self

    def popup(self):
        if self.open:
            return
        self.open = True
        self.set_visible(True)
        self.move(1)

    def popdown(self):
        if self.open:
            self.open = False
            self.move(0)
            self.emit("closed")

    def move(self, to):
        if self.anim:
            self.anim.pause()

        def step(v):
            self.part = v
            self.stage.queue_draw()

        def over(_a):
            if not self.open:
                self.set_visible(False)
        self.anim = Adw.TimedAnimation.new(self, self.part, to, 190 if to else 120, Adw.CallbackAnimationTarget.new(step))
        self.anim.set_easing(Adw.Easing.EASE_OUT_CUBIC)
        self.anim.connect("done", over)
        self.anim.play()

    def toggle(self):
        self.popdown() if self.open else self.popup()


class Stage(Gtk.Widget):
    """The content of the window and the menus above it. Below a menu the content is cut out and drawn again, blurred."""
    __gtype_name__ = "LunStage"
    BLUR = 26

    def __init__(self, child):
        super().__init__(hexpand=True, vexpand=True)
        self.child, self.floats = child, []
        child.set_parent(self)
        click = Gtk.GestureClick(button=0, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        click.connect("pressed", self.pressed)
        self.add_controller(click)
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self.key)
        self.add_controller(keys)

    def pressed(self, _g, _n, x, y):
        for f in [f for f in self.floats if f.open and f.autohide]:
            for w in (f, None if f.spot else f.anchor):   # its button closes it by itself
                ok, b = w.compute_bounds(self) if w else (False, None)
                if ok and b.contains_point(Graphene.Point().init(x, y)):
                    break
            else:
                f.popdown()

    def key(self, _c, key, _code, _mods):
        up = [f for f in self.floats if f.open and f.autohide]
        if key == Gdk.KEY_Escape and up:
            up[-1].popdown()
            return True
        return False

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.CONSTANT_SIZE

    def do_measure(self, way, size):
        for f in self.floats:
            f.measure(way, -1)
        least, usual, _a, _b = self.child.measure(way, size)
        return least, usual, -1, -1

    def do_size_allocate(self, wide, high, base):
        self.child.allocate(wide, high, base, None)
        for f in [f for f in self.floats if f.get_visible()]:
            ok, a = f.anchor.compute_bounds(self)
            if not ok or not f.anchor.get_mapped():
                a = Graphene.Rect().init(wide / 2, high / 2, 0, 0)
            H, V = Gtk.Orientation.HORIZONTAL, Gtk.Orientation.VERTICAL
            w = a.get_width() if f.side == "fill" else f.measure(H, -1)[1]
            w = int(max(f.measure(H, -1)[0], min(w, wide - 2 * EDGE)))
            low, tall = f.measure(V, w)[:2]
            if f.spot:
                x, y = a.get_x() + f.spot[0], a.get_y() + f.spot[1]
                h = int(max(low, min(tall, high - 2 * EDGE)))
                f.above = y + h > high - EDGE
                y = max(EDGE, y - h if f.above else y)
            else:
                x = a.get_x() + {"end": a.get_width() - w, "center": (a.get_width() - w) / 2}.get(f.side, 0)
                over, below = a.get_y() - GAP - EDGE, high - a.get_y() - a.get_height() - GAP - EDGE
                f.above = over >= min(tall, below)
                h = int(max(low, min(tall, over if f.above else below)))
                y = a.get_y() - GAP - h if f.above else a.get_y() + a.get_height() + GAP
            f.box = (round(max(EDGE, min(x, wide - EDGE - w))), round(y), w, h)
            f.allocate(w, h, -1, Gsk.Transform.new().translate(Graphene.Point().init(*f.box[:2])))

    def do_snapshot(self, s):
        up = [f for f in self.floats if f.get_visible() and f.part > 0 and hasattr(f, "box")]
        if not up:
            return self.snapshot_child(self.child, s)
        inner = Gtk.Snapshot()
        self.snapshot_child(self.child, inner)
        node = inner.to_node()
        shapes = []
        for f in up:   # it grows out of what it belongs to
            x, y, w, h = f.box
            k = .95 + .05 * f.part
            r = Gsk.RoundedRect()
            r.init_from_rect(Graphene.Rect().init(x + w * (1 - k) / 2, y + (h * (1 - k) if f.above else 0), w * k, h * k), f.radius * k)
            shapes.append((f, k, r))
        if node:
            black = Gdk.RGBA()
            black.parse("#000")
            s.push_mask(Gsk.MaskMode.INVERTED_ALPHA)
            for f, _k, r in shapes:
                black.alpha = f.part
                s.push_rounded_clip(r)
                s.append_color(black, r.bounds)
                s.pop()
            s.pop()
            s.append_node(node)
            s.pop()
            for f, _k, r in shapes:
                s.push_opacity(f.part)
                s.push_rounded_clip(r)
                s.push_blur(self.BLUR)
                s.append_node(node)
                s.pop()
                s.pop()
                s.pop()
        for f, k, r in shapes:
            x, y, w, h = f.box
            s.push_opacity(f.part)
            s.save()
            s.translate(Graphene.Point().init(r.bounds.get_x() - x * k, r.bounds.get_y() - y * k))
            s.scale(k, k)
            self.snapshot_child(f, s)
            s.restore()
            s.pop()
