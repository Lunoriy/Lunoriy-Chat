"""What only exists on the pages of the companies: the Dot of a ChatGPT account and the cloud of both. Shown without a background, each account with its own sign-in."""
import os

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("WebKit", "6.0")
from gi.repository import Gdk, Gio, GLib, Gtk, WebKit  # noqa: E402

PAGES = {("dot", "chatgpt"): "https://chatgpt.com/dots", ("cloud", "chatgpt"): "https://chatgpt.com/codex/cloud", ("cloud", "claude"): "https://claude.ai/code",
         ("web", "chatgpt"): "https://chatgpt.com/", ("web", "claude"): "https://claude.ai/new"}
WHERE = ["https://chatgpt.com/*", "https://claude.ai/*"]
OURS = ("claude.ai", "claude.com", "anthropic.com", "chatgpt.com", "openai.com", "accounts.google.com", "appleid.apple.com", "login.microsoftonline.com", "login.live.com")
# Large dark areas, bars along the edges and dark fades become see-through, so that the glass of the window shows; bubbles, buttons and
# the message box (they have round corners) stay as they are. Bars that lie above the text blur it instead of covering it.
CLEAR = """(() => {
  const dark = s => { const all = [...s.matchAll(/rgba?\\(([^)]+)\\)/g)].map(m => m[1].split(/[ ,\\/]+/).map(Number)).filter(c => c.length < 4 || c[3] > 0);
    return all.length > 0 && all.every(c => Math.max(c[0], c[1], c[2]) <= 48) };
  let wait = 0, left = 0;
  const walk = (e, deep) => {
    if (deep > 40 || !(e instanceof HTMLElement) || left-- < 0 || e.matches('dialog,[role=dialog],[role=menu],img,video,canvas,iframe,p,pre,ul,ol,table,button,form')) return;
    const r = e.getBoundingClientRect(), W = innerWidth, H = innerHeight, none = r.width * r.height < 1;   // a wrapper without a size of its own can hold everything
    const big = r.width * r.height > W * H * .16, bar = r.width > W * .4 && r.height > 8 || r.height > H * .4 && r.width > 24 || r.height > 24 && r.width > 150 && (r.left < 2 || r.right > W - 2);
    if (deep > 1 && !big && !bar && !none) return;
    if (!none && !e.classList.contains('lun-clear')) {
      const c = getComputedStyle(e), round = parseFloat(c.borderTopLeftRadius) > 4 && !big;
      let hit = !round && (dark(c.backgroundColor) || c.backgroundImage.includes('gradient') && dark(c.backgroundImage));
      for (const p of ['::before', '::after']) { const s = getComputedStyle(e, p); hit = hit || !round && s.content !== 'none' && (dark(s.backgroundColor) || s.backgroundImage.includes('gradient') && dark(s.backgroundImage)) }
      if (hit) {
        e.classList.add('lun-clear');
        if (!big && r.width > r.height && /sticky|absolute|fixed/.test(c.position)) e.classList.add('lun-frost');
      }
    }
    for (const k of e.children) walk(k, deep + 1);
  };
  const run = () => { wait = 0; left = 2500; document.documentElement.classList.toggle('lun-dots', location.pathname.startsWith('/dots')); walk(document.documentElement, 0) };
  const soon = () => { wait = wait || setTimeout(run, 200) };
  new MutationObserver(soon).observe(document, {childList: true, subtree: true, attributes: true, attributeFilter: ['class']});
  addEventListener('resize', soon); addEventListener('load', soon); soon();
})()"""
# Puts a text into the message box as if it was pasted; the user sends it. Without a sign-in it waits.
GIVE = """const seen = e => e.getClientRects().length;
if ([...document.querySelectorAll('button, a')].some(e => seen(e) && /^(log in|sign in|anmelden|einloggen)$/i.test(e.textContent.trim()))) return false;
const e = [...document.querySelectorAll('[contenteditable=true], textarea')].filter(seen).pop();
if (!e) return false;
e.focus();
const d = new DataTransfer(); d.setData('text/plain', words);
if (e.dispatchEvent(new ClipboardEvent('paste', {clipboardData: d, bubbles: true, cancelable: true}))) document.execCommand('insertText', false, words);
return true;"""
STYLE = """html, body { background: transparent !important; }
.lun-clear, .lun-clear::before, .lun-clear::after { background-color: transparent !important; background-image: none !important; }
.lun-frost { -webkit-backdrop-filter: blur(12px) !important; backdrop-filter: blur(12px) !important; }
html.lun-dots :is(#ds-sidebar, #stage-slideover-sidebar, #stage-sidebar-tiny-bar) { display: none !important; }
::-webkit-scrollbar { width: 9px; } ::-webkit-scrollbar-thumb { background: rgba(255,255,255,.35); border-radius: 9px; border: 2px solid transparent; background-clip: content-box; } ::-webkit-scrollbar-track { background: none; }"""


def ours(url):
    host = (GLib.Uri.parse(url, GLib.UriFlags.NONE).get_host() or "") if url.startswith("https://") else ""
    return any(host == h or host.endswith("." + h) for h in OURS)


def outside(url):
    if url.startswith(("https://", "http://", "mailto:")):
        Gio.AppInfo.launch_default_for_uri_async(url, None, None, None)


SESSIONS = {}   # folder -> the sign-in, shared by all pages of an account


def session(folder, toast):
    if folder not in SESSIONS:
        os.makedirs(folder, 0o700, exist_ok=True)
        os.chmod(folder, 0o700)
        net = SESSIONS[folder] = WebKit.NetworkSession.new(folder + "/data", folder + "/cache")
        net.get_cookie_manager().set_persistent_storage(folder + "/cookies.db", WebKit.CookiePersistentStorage.SQLITE)
        net.connect("download-started", lambda _n, d: download(d, toast))
    return SESSIONS[folder]


def download(d, toast):
    def where(d, name):
        folder = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD) or os.path.expanduser("~")
        stem, end = os.path.splitext(os.path.basename(name) or "download")
        path, n = os.path.join(folder, stem + end), 1
        while os.path.exists(path):
            path, n = os.path.join(folder, f"{stem} ({n}){end}"), n + 1
        d.set_destination(path)
        return True
    d.connect("decide-destination", where)
    d.connect("finished", lambda d: toast("Saved in Downloads") if d.get_destination() else None)


class Page(Gtk.Box):
    REST = 180   # seconds out of sight until the page is closed; the work itself goes on in the cloud

    def __init__(self, home, folder, sure, toast):
        """folder: keeps the sign-in of this account; sure(title, words, yes, act) asks the user"""
        super().__init__(css_classes=["dotpage"], hexpand=True, vexpand=True)
        self.home, self.gift = home, ""
        self.folder, self.sure, self.toast, self.view, self.rest, self.signing = folder, sure, toast, None, 0, False
        self.connect("map", lambda _w: self.wake())
        self.connect("unmap", lambda _w: self.sleep())

    def wake(self):
        if self.rest:
            GLib.source_remove(self.rest)
            self.rest = 0
        if self.view:
            return
        net = session(self.folder, self.toast)
        put = WebKit.UserContentManager()
        put.add_style_sheet(WebKit.UserStyleSheet.new(STYLE, WebKit.UserContentInjectedFrames.TOP_FRAME, WebKit.UserStyleLevel.USER, WHERE, None))
        put.add_script(WebKit.UserScript.new(CLEAR, WebKit.UserContentInjectedFrames.TOP_FRAME, WebKit.UserScriptInjectionTime.END, WHERE, None))
        v = self.view = WebKit.WebView(network_session=net, user_content_manager=put, hexpand=True, vexpand=True)
        nothing = Gdk.RGBA()
        nothing.parse("rgba(0,0,0,0)")
        v.set_background_color(nothing)
        v.connect("decide-policy", self.policy)
        v.connect("create", lambda _v, a: self.window(a.get_request().get_uri()))
        v.connect("load-changed", self.loaded)
        v.connect("permission-request", self.permission)
        v.connect("web-process-terminated", lambda *_: self.toast("The page was closed, press reload"))
        v.load_uri(self.home)
        self.append(v)

    def give(self, words):
        """For the message box of the page, as soon as there is one"""
        on, self.gift = bool(self.gift), words
        if not on:
            GLib.timeout_add(1500, self.hand_over)

    def hand_over(self):
        if not self.gift or not self.view or not self.get_mapped():
            self.gift = ""
            return False
        url = self.view.get_uri() or ""
        if self.view.is_loading() or self.signing or not url.startswith("/".join(self.home.split("/")[:3]) + "/"):
            return True
        words = self.gift

        def done(v, r):
            try:
                if v.call_async_javascript_function_finish(r).to_boolean() and self.gift == words:
                    self.gift = ""
                    self.toast("The chat is in the message box, press send there", 6)
            except GLib.Error:
                pass   # the page changed meanwhile, the next round tries again
        self.view.call_async_javascript_function(GIVE, -1, GLib.Variant("a{sv}", {"words": GLib.Variant("s", words)}), None, None, None, done)
        return True

    def sleep(self):
        def now():
            self.rest = 0
            self.close()
            return False
        if self.view and not self.rest:
            self.rest = GLib.timeout_add_seconds(self.REST, now)

    def close(self):
        if self.view:
            self.view.try_close()
            self.remove(self.view)
            self.view = None

    def reload(self):
        if self.view:
            self.view.load_uri(self.home)

    def loaded(self, v, event):
        url = v.get_uri() or ""
        site = "/".join(self.home.split("/")[:3]) + "/"
        if not url.startswith(site) or any(p in url for p in ("/login", "/auth", "/magic-link")):
            self.signing = self.signing or ours(url)
        elif self.signing and event == WebKit.LoadEvent.FINISHED:   # signed in: the site shows its start page, what is wanted is one further
            self.signing = False
            if not url.startswith(self.home):
                v.load_uri(self.home)

    def window(self, url):
        """Something wants a window of its own: sign-ins stay here, everything else goes to the browser."""
        self.view.load_uri(url) if ours(url) else outside(url)
        return None

    def policy(self, _v, decision, kind):
        if kind == WebKit.PolicyDecisionType.NAVIGATION_ACTION:
            a = decision.get_navigation_action()
            url = a.get_request().get_uri()
            if a.get_navigation_type() == WebKit.NavigationType.LINK_CLICKED and not ours(url) and not url.startswith(("blob:", "about:")):
                decision.ignore()
                outside(url)
                return True
        return False

    def permission(self, _v, ask):
        if isinstance(ask, WebKit.UserMediaPermissionRequest):
            answered = []
            s = self.sure("Allow the microphone?", "This page wants to use the microphone or camera.", "Allow", lambda: (answered.append(1), ask.allow()))
            s.connect("closed", lambda _s: GLib.idle_add(lambda: answered or ask.deny()) and None)
        else:
            ask.deny()
        return True
