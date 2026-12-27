"""What opens above the message after typing / or @: commands with a preview, files of the project."""
import os
import re
import subprocess

from gi.repository import Gdk, Gtk, Pango

from .glass import Float
from .view import CENTER, H, START, V, box, text

def found(items, word):
    """Best first: starts like it, has a word that starts like it, has it somewhere, only the description has it."""
    word = word.lower()

    def rank(i):
        n = i["name"].lower()
        return 0 if n.startswith(word) else 1 if re.search(r"[-_:/. ]" + re.escape(word), n) else 2 if word in n else 3 if len(word) > 2 and word in i.get("about", "").lower() else 9
    return [i for i in sorted(items, key=rank) if rank(i) < 9] if word else items


def project_files(folder):
    """Paths below the folder; git knows best which ones matter."""
    try:
        r = subprocess.run(["git", "-C", folder, "ls-files", "-co", "--exclude-standard"], capture_output=True, text=True, timeout=4)
        if r.returncode == 0:
            return r.stdout.splitlines()[:20000]
    except (OSError, subprocess.TimeoutExpired):
        pass
    out = []
    for at, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in ("node_modules", "__pycache__", "target", "venv"))
        out += [os.path.relpath(os.path.join(at, n), folder) for n in sorted(names) if not n.startswith(".")]
        if len(out) > 5000:
            break
    return out[:5000]


# what a command is about -> its icon and color; the first match counts
LOOKS = [(re.compile(rx), icon, color) for rx, icon, color in (
    (r"docx|documents|^docs$|word", "words", "blue"), (r"xlsx|spreadsheet|excel|csv", "table", "green"), (r"pptx|presentation|slides", "slides", "orange"), (r"pdf", "file", "red"),
    (r"security|approval|permission", "shield", "red"), (r"ultrareview|review|verify|bugs", "review", "violet"), (r"google-workspace|drive", "cloud", "blue"), (r"deep-research|research", "globe", "teal"),
    (r"data-?viz|visuali[sz]e|chart|insights", "chart", "green"), (r"image", "picture", "pink"), (r"design|artifact|template|statusline", "brush", "pink"), (r"computer", "mouse", "teal"), (r"browser|chrome", "browser", "blue"),
    (r"widget|iphone|android|ios", "phone", "teal"), (r"config|settings", "gear", "gray"), (r"doctor", "heart", "red"), (r"schedule|loop", "calendar", "orange"), (r"morning", "sun", "orange"), (r"memory", "memory", "violet"),
    (r"skill-creator|skill-generator|skill-installer|plugin|authoring", "puzzle", "violet"), (r"api|openai-docs", "braces", "gray"), (r"^run", "play", "green"), (r"batch|agents", "layers", "blue"), (r"eval", "check2", "green"),
    (r"simplify", "spark", "teal"), (r"compact", "squeeze", "gray"), (r"goal|big-bets", "target", "orange"), (r"usage|context", "gauge", "teal"), (r"init", "edit", "blue"), (r"recap|plan", "bulb", "orange"), (r"team|onboarding", "people", "blue"),
    (r"mail", "mail", "blue"), (r"hook", "hook", "gray"), (r"tools|download", "save", "teal"))]


def look(item):
    """Icon and color; commands nobody knows get a fixed color made from their name."""
    if item["kind"] in ("app", "file"):
        return item.get("sign") or "file", "plain"
    for rx, icon, color in LOOKS:
        if rx.search(item["name"].rsplit(":", 1)[-1].lower()):
            return icon, color
    return ("spark" if item["kind"] == "skill" else "terminal"), ("violet", "blue", "teal", "pink", "orange", "green")[sum(map(ord, item["name"])) % 6]


def title(item):
    """'anthropic-skills:code-review' -> 'Code review'"""
    n = item["name"]
    if item["kind"] == "file":
        return os.path.basename(n)
    n = n.rsplit(":", 1)[-1].replace("-", " ").replace("_", " ").strip()
    return n.upper() if n in ("pdf", "docx", "xlsx", "pptx") else n[:1].upper() + n[1:]


class Slash(Float):
    """One line per command with its icon and what it does; the chosen one is explained in full below."""
    HEADS = {"app": "This app", "command": "Commands", "skill": "Skills", "file": "Files"}

    def __init__(self, chosen):
        """chosen(item)"""
        super().__init__("slash", side="fill", autohide=False, radius=24)
        self.chosen, self.items, self.at, self.rows, self.made = chosen, [], 0, [], {}
        self.list = box(V, css=["slashlist"])
        self.scroll = Gtk.ScrolledWindow(child=self.list, hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True, max_content_height=330)
        self.about = text("", "small", wrap=True, lines=3, yalign=0, hexpand=True, valign=START)
        self.hint = text("", "mono", "dim", max_width_chars=60)
        self.foot = box(V, self.about, self.hint, gap=4, css=["slashfoot"])
        self.append(self.scroll)
        self.append(self.foot)

    def row(self, item):
        key = (item["kind"], item["name"], item.get("about"))
        if key not in self.made:
            icon, color = look(item)
            tile = Gtk.Image(icon_name=f"lun-{icon}-symbolic", pixel_size=17, width_request=32, height_request=32, valign=CENTER, css_classes=["tile", color])
            about = os.path.dirname(item["name"]) if item["kind"] == "file" else " ".join((item.get("about") or "").split())
            words = box(V, text(title(item), "name"), text(about, "dim", "small", visible=bool(about)), valign=CENTER, hexpand=True)
            b = Gtk.Button(css_classes=["line"], can_focus=False, child=box(H, tile, words, text("/" + item["name"].rsplit(":", 1)[-1], "mono", "dim", "tiny-text", max_width_chars=24, visible=item["kind"] != "file"), gap=12))
            hover = Gtk.EventControllerMotion()
            hover.connect("motion", lambda *_: b in self.rows and self.go(self.rows.index(b), False))
            b.add_controller(hover)
            self.made[key] = b
            b.connect("clicked", lambda _b: self.take(b.item))
        self.made[key].item = item
        return self.made[key]

    def put(self, items, heads=False):
        """heads: groups with a heading, for the whole list; otherwise the best match comes first"""
        if heads:
            items = [i for k in ("skill", "command", "app") for i in items if i["kind"] == k]
        items = items[:120]
        if not items:
            return self.popdown()
        if [(i["kind"], i["name"]) for i in items] != [(i["kind"], i["name"]) for i in self.items]:
            self.items, self.rows, last = items, [], None
            while k := self.list.get_first_child():
                self.list.remove(k)
            for i in items:
                if heads and i["kind"] != last:
                    last = i["kind"]
                    self.list.append(text(self.HEADS[last], "small", "strong", "dim", "slashhead"))
                self.rows.append(self.row(i))
                self.list.append(self.rows[-1])
            self.scroll.get_vadjustment().set_value(0)
            self.go(0, False)
        self.popup()

    def go(self, n, follow=True):
        n = max(0, min(len(self.items) - 1, n))
        for i, w in enumerate(self.rows):
            (w.add_css_class if i == n else w.remove_css_class)("on")
        ok, b = self.rows[n].compute_bounds(self.list)
        if ok and follow:
            self.scroll.get_vadjustment().clamp_page(0 if n == 0 else b.get_y(), b.get_y() + b.get_height())
        self.at, one = n, self.items[n]
        self.about.set_label(" ".join((one.get("about") or one["name"]).split()))
        self.hint.set_label(f"/{one['name']} {one['hint']}" if one.get("hint") else "")
        self.hint.set_visible(bool(one.get("hint")))

    def take(self, item):
        self.popdown()
        self.chosen(item)

    def key(self, key):
        """True when the key was for the list"""
        if not self.open:
            return False
        if key in (Gdk.KEY_Up, Gdk.KEY_Down):
            self.go((self.at + (1 if key == Gdk.KEY_Down else -1)) % len(self.items))
        elif key in (Gdk.KEY_Tab, Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.take(self.items[self.at])
        elif key == Gdk.KEY_Escape:
            self.popdown()
        else:
            return False
        return True
