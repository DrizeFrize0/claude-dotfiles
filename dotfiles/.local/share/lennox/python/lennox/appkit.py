"""The shared look of the Lennox apps (Wi-Fi, Bluetooth, Files): your colors, round cards, pills and toasts.

Import this only inside a window (it loads GTK). Every app adds its own CSS on top of BASE.
"""

import threading

from . import overlay as O
from .widgets.style import load_colors

Gtk, GLib, Gdk = O.Gtk, O.GLib, O.Gdk

BASE = """
window.lennox-app {{ background: {surface}; color: {on_surface}; }}
.app-title {{ font-size: 30px; font-weight: 900; }}
.app-sub {{ color: {on_surface_variant}; }}
.section {{ font-size: 12px; font-weight: 800; letter-spacing: 2px; color: {on_surface_variant}; margin: 8px 6px 0 6px; }}
.hero {{ border-radius: 28px; padding: 22px 26px; color: {on_primary_container};
         background-image: linear-gradient(115deg, {primary_container}, {secondary_container}); }}
.hero-eyebrow {{ font-size: 11px; font-weight: 800; letter-spacing: 3px; opacity: 0.75; }}
.hero-name {{ font-size: 28px; font-weight: 900; }}
.hero-line {{ font-size: 13px; opacity: 0.85; }}
.hero button.pill {{ color: {on_primary_container}; background: alpha({on_primary_container}, 0.12); }}
list.lennox-list {{ background: {surface_container_low}; border-radius: 22px; padding: 6px; }}
list.lennox-list > row {{ border-radius: 16px; padding: 8px 10px; background: none; color: {on_surface}; }}
list.lennox-list > row:hover {{ background: {surface_container}; }}
list.lennox-list > row:selected {{ background: {secondary_container}; color: {on_secondary_container}; }}
.row-name {{ font-weight: 700; }}
.row-meta {{ font-size: 12px; color: {on_surface_variant}; }}
.row-icon {{ background: {surface_container_high}; border-radius: 14px; padding: 9px; color: {on_surface}; }}
.row-icon.on {{ background: {primary}; color: {on_primary}; }}
button.pill-primary {{ background: {primary}; color: {on_primary}; border-radius: 999px; padding: 7px 22px;
                       font-weight: 800; border: none; box-shadow: none; }}
button.pill {{ border-radius: 999px; padding: 7px 18px; background: alpha({on_surface}, 0.08); color: {on_surface};
               border: none; box-shadow: none; font-weight: 600; }}
button.round {{ border-radius: 999px; padding: 8px; min-width: 20px; min-height: 20px; background: alpha({on_surface}, 0.06);
                color: {on_surface}; border: none; box-shadow: none; }}
button.round:hover, button.pill:hover {{ background: alpha({on_surface}, 0.14); }}
entry.field {{ border-radius: 14px; min-height: 38px; padding: 0 12px; background: {surface_container_high};
               color: {on_surface}; border: none; box-shadow: none; }}
switch {{ background: {surface_container_highest}; border-radius: 999px; }}
switch:checked {{ background: {primary}; }}
switch slider {{ background: {on_surface_variant}; border-radius: 999px; }}
switch:checked slider {{ background: {on_primary}; }}
.empty {{ background: {surface_container}; border-radius: 26px; padding: 34px; }}
.empty-title {{ font-size: 18px; font-weight: 800; }}
.lennox-toast {{ background: {on_surface}; color: {surface}; border-radius: 999px; padding: 10px 24px; margin-bottom: 24px;
                 font-weight: 700; }}
"""


def style(extra=""):
    O.css((BASE + extra).format(**load_colors()))


def clear(box):
    child = box.get_first_child()
    while child:
        nxt = child.get_next_sibling()
        box.remove(child)
        child = nxt


def background(work, done=None):
    """Runs work() in a thread (nmcli, bluetoothctl, copying files are slow) and hands the result to done() on the GTK side.

    The result comes back at default priority: plain idle priority would wait behind every frame while a spinner turns."""
    def go():
        result = work()
        if done:
            GLib.idle_add(lambda: done(result) and False, priority=GLib.PRIORITY_DEFAULT)
    t = threading.Thread(target=go, daemon=True)
    t.start()
    return t


def spawn(command):
    """Starts a shell command on its own, with ~/.local/bin on the PATH (the Lennox helpers live there)."""
    import os
    path = os.path.join(os.path.expanduser("~"), ".local", "bin") + os.pathsep + os.environ.get("PATH", "")
    try:
        GLib.spawn_async(["env", f"PATH={path}", "sh", "-c", command], flags=GLib.SpawnFlags.SEARCH_PATH)
    except GLib.Error:
        pass


def pill(label, callback, primary=False, tooltip=None):
    b = Gtk.Button(label=label, css_classes=["pill-primary" if primary else "pill"], valign=Gtk.Align.CENTER)
    if tooltip:
        b.set_tooltip_text(tooltip)
    b.connect("clicked", lambda _b: callback())
    return b


def round_button(icon, callback, tooltip):
    b = Gtk.Button(icon_name=icon, css_classes=["round"], tooltip_text=tooltip, valign=Gtk.Align.CENTER)
    b.connect("clicked", lambda _b: callback())
    return b


def header(title, sub, *end):
    row = Gtk.Box(spacing=12)
    text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
    text.append(Gtk.Label(label=title, xalign=0, css_classes=["app-title"]))
    sub_label = Gtk.Label(label=sub, xalign=0, css_classes=["app-sub"], wrap=True)
    text.append(sub_label)
    row.append(text)
    for widget in end:
        row.append(widget)
    return row, sub_label


def list_row(icon, name, meta, *end, on=False):
    """An icon in a soft square, a bold name with a quiet line below, buttons on the right."""
    row = Gtk.ListBoxRow(activatable=False)
    box = Gtk.Box(spacing=12)
    image = Gtk.Image(icon_name=icon, pixel_size=20, css_classes=["row-icon"] + (["on"] if on else []), valign=Gtk.Align.CENTER)
    box.append(image)
    text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
    text.append(Gtk.Label(label=name, xalign=0, css_classes=["row-name"], wrap=True))
    meta_label = Gtk.Label(label=meta, xalign=0, css_classes=["row-meta"], wrap=True)
    meta_label.set_visible(bool(meta))
    text.append(meta_label)
    box.append(text)
    for widget in end:
        box.append(widget)
    row.set_child(box)
    row.name, row.meta = name, meta_label
    return row


def empty(title, text, *buttons):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, css_classes=["empty"])
    t = Gtk.Label(label=title, css_classes=["empty-title"])
    box.append(t)
    box.append(Gtk.Label(label=text, wrap=True, justify=Gtk.Justification.CENTER, css_classes=["app-sub"]))
    row = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER)
    for b in buttons:
        row.append(b)
    box.append(row)
    box.title = t
    return box


class Toasts:
    """A message that slides up from the bottom for a few seconds."""

    def __init__(self, content):
        self.overlay = Gtk.Overlay()
        self.overlay.set_child(content)
        self.label = Gtk.Label(css_classes=["lennox-toast"], wrap=True)
        self.box = Gtk.Revealer(child=self.label, halign=Gtk.Align.CENTER, valign=Gtk.Align.END,
                                transition_type=Gtk.RevealerTransitionType.SLIDE_UP, transition_duration=240)
        self.overlay.add_overlay(self.box)
        self.timer = 0
        self.last = ""

    def say(self, text, seconds=2.8):
        self.last = text
        self.label.set_label(text)
        self.box.set_reveal_child(True)
        if self.timer:
            GLib.source_remove(self.timer)

        def hide():
            self.timer = 0
            self.box.set_reveal_child(False)
            return False
        self.timer = GLib.timeout_add(int(seconds * 1000), hide)


def escape_closes(win, before=None):
    """Esc: first whatever before() handles (clear a search, close a prompt), then the window."""
    keys = Gtk.EventControllerKey()

    def key(_c, keyval, _code, _state):
        if (Gdk.keyval_name(keyval) or "").lower() == "escape":
            if before and before():
                return True
            win.close()
            return True
        return False
    keys.connect("key-pressed", key)
    win.add_controller(keys)


def single_window(app_id, make):
    """A Gtk.Application that shows one window (a second start brings it to the front)."""
    app = Gtk.Application(application_id=app_id)
    holder = {}

    def activate(a):
        if "win" in holder:
            holder["win"].present()
            return
        holder["win"] = make(a)
        holder["win"].present()
    app.connect("activate", activate)
    return app, holder
