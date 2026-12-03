"""Games: one window with every game you have, ready to play.

    lennox-gamehub            open the window
    lennox-gamehub list       print the games found
    lennox-gamehub play ID    start one game

Fortnite sits at the top with its readiness (it needs the Fortnite boot, see lennox-fortnite). Below it are your
Steam games, Minecraft instances (Prism Launcher) and Epic games (Heroic), recently played first. Typing searches,
Enter plays the first match, Esc closes.
"""

import os
import shutil
import sys
import threading
import urllib.parse
import zlib

from . import gamelib as L

CSS = """
window.lennox-games {{ background: {surface}; color: {on_surface}; }}
.games-title {{ font-size: 32px; font-weight: 900; }}
.games-sub {{ color: {on_surface_variant}; }}
entry.games-search, searchentry.games-search {{ border-radius: 999px; min-height: 38px; padding: 0 14px;
                                                background: {surface_container_high}; }}
.fn-hero {{ border-radius: 30px; padding: 26px 30px;
            background-image: linear-gradient(115deg, {primary_container}, {secondary_container});
            color: {on_primary_container}; }}
.fn-eyebrow {{ font-size: 11px; font-weight: 800; letter-spacing: 3px; opacity: 0.75; }}
.fn-name {{ font-size: 38px; font-weight: 900; }}
.fn-line {{ font-size: 14px; }}
.fn-dot {{ min-width: 10px; min-height: 10px; border-radius: 999px; background: {outline}; }}
.fn-dot.ready {{ background: #4ade80; }}
.fn-dot.restart {{ background: {primary}; }}
.fn-dot.setup {{ background: #fbbf24; }}
.fn-dot.blocked {{ background: {error}; }}
button.pill-primary {{ background: {primary}; color: {on_primary}; border-radius: 999px; padding: 8px 26px;
                       font-weight: 800; }}
button.pill {{ border-radius: 999px; padding: 8px 20px; background: alpha({on_surface}, 0.08); }}
.fn-hero button.pill {{ color: {on_primary_container}; background: alpha({on_primary_container}, 0.12); }}
button.pill {{ color: {on_surface}; }}
button.chip {{ border-radius: 999px; padding: 5px 18px; background: {surface_container}; color: {on_surface};
               font-weight: 600; border: none; box-shadow: none; }}
button.chip:checked {{ background: {secondary_container}; color: {on_secondary_container}; }}
button.game-tile {{ background: none; border: none; box-shadow: none; padding: 8px; border-radius: 24px; color: {on_surface};
                    transition: all 220ms cubic-bezier(0.05, 0.7, 0.1, 1); }}
button.game-tile:hover, button.game-tile:focus-visible {{ background: {surface_container}; }}
.cover {{ border-radius: 18px; background: {surface_container_high}; }}
.cover-0 {{ background-image: linear-gradient(160deg, {primary_container}, {surface_container_highest}); }}
.cover-1 {{ background-image: linear-gradient(160deg, {secondary_container}, {surface_container_highest}); }}
.cover-2 {{ background-image: linear-gradient(160deg, {surface_container_highest}, {primary_container}); }}
.cover-art {{ background-size: cover; background-position: center; background-repeat: no-repeat; }}
.cover-icon {{ background-size: contain; background-position: center; background-repeat: no-repeat; }}
.cover-initials {{ font-size: 46px; font-weight: 900; color: {on_primary_container}; }}
.cover-badge {{ background: alpha({surface}, 0.82); color: {on_surface}; border-radius: 999px; padding: 2px 10px;
                font-size: 11px; font-weight: 700; margin: 8px; }}
.tile-name {{ font-weight: 700; }}
.tile-meta {{ font-size: 12px; color: {on_surface_variant}; }}
.games-empty {{ background: {surface_container}; border-radius: 26px; padding: 34px; }}
.games-toast {{ background: {on_surface}; color: {surface}; border-radius: 999px; padding: 10px 24px; margin-bottom: 24px;
                font-weight: 700; }}
"""

COVER_W, COVER_H = 156, 222
FN_BUTTONS = {          # state: [(label, command, in a terminal?, primary?)]
    "ready": [("Play", "lennox-fortnite play", False, True)],
    "restart": [("Restart and play", "lennox-fortnite play", True, True)],
    "setup": [("Set up next step", "lennox-fortnite setup", True, True)],
    "blocked": [],
}
FN_ALWAYS = [("Play in the cloud", "lennox-fortnite cloud", False, False),
             ("Details", "lennox-settings --page games", False, False)]


def fortnite_state():
    """(state, line) from the Fortnite checks; never raises (the window must open even if a check fails)."""
    try:
        from . import fortnite as F
        return F.verdict(F.checks())
    except Exception as e:                                   # noqa: BLE001 - shown to the user instead
        return "blocked", f"Could not check: {e}"


def fortnite_buttons(state):
    return FN_BUTTONS.get(state, []) + FN_ALWAYS


def cover_class(name):
    return f"cover-{zlib.crc32(name.encode()) % 3}"


def cover_name(g):
    return f"cv-{zlib.crc32(g['id'].encode())}"


def cover_css(games):
    """One CSS rule per game with a cover image (GTK loads them itself, and the tiles keep their size)."""
    rules = []
    for g in games:
        path = g.get("cover")
        if path and os.path.isfile(path):
            url = "file://" + urllib.parse.quote(os.path.abspath(path))
            rules.append(f'.{cover_name(g)} {{ background-image: url("{url}"); }}')
    return "\n".join(rules)


def store_buttons(have=shutil.which):
    """Shown when no games were found: open the stores that are installed."""
    out = []
    for cmd, label in (("steam", "Open Steam"), ("prismlauncher", "Open Minecraft"), ("heroic", "Open Heroic")):
        if have(cmd):
            out.append((label, cmd))
    return out


def run_window(dry=False, games=None, fn=None, home=None):
    """Builds the window. dry: record launches instead of starting them; games/fn: fixed data for tests."""
    from . import overlay as O
    from .widgets.style import load_colors
    from gi.repository import Pango
    Gtk, GLib, Gdk = O.Gtk, O.GLib, O.Gdk

    class Hub(Gtk.ApplicationWindow):
        def __init__(self, app):
            super().__init__(application=app, title="Games", default_width=1120, default_height=760)
            self.add_css_class("lennox-games")
            O.css(CSS.format(**load_colors()))
            self.dry = dry
            self.launched = []
            self.source = "All"
            self.played = L.load_played()
            self.games = L.ordered(games if games is not None else L.all_games(home), self.played)
            if any(g.get("cover") for g in self.games):
                O.css(cover_css(self.games))

            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=22, margin_top=30, margin_bottom=30,
                           margin_start=34, margin_end=34)
            page.append(self._header())
            page.append(self._hero())
            page.append(self._chips())
            self.flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, row_spacing=6,
                                    column_spacing=6, max_children_per_line=12, valign=Gtk.Align.START)
            self.flow.set_filter_func(self._visible)
            self.tiles = []
            for g in self.games:
                tile = self._tile(g)
                self.flow.append(tile)
                self.tiles.append(tile)
            page.append(self.flow)
            self.empty = self._empty()
            page.append(self.empty)

            scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
            scroll.set_child(page)
            overlay = Gtk.Overlay()
            overlay.set_child(scroll)
            self.toast = Gtk.Label(css_classes=["games-toast"])
            self.toast_box = Gtk.Revealer(child=self.toast, halign=Gtk.Align.CENTER, valign=Gtk.Align.END,
                                          transition_type=Gtk.RevealerTransitionType.SLIDE_UP, transition_duration=260)
            overlay.add_overlay(self.toast_box)
            self.set_child(overlay)

            keys = Gtk.EventControllerKey()
            keys.connect("key-pressed", self._key)
            self.add_controller(keys)
            self.search.set_key_capture_widget(self)
            self._refilter()
            self.fn_state = None
            if fn is not None:
                self.show_fortnite(*fn)
            else:
                def check():
                    result = fortnite_state()                    # slow (pacman, efivars): off the main thread
                    GLib.idle_add(lambda: self.show_fortnite(*result))
                threading.Thread(target=check, daemon=True).start()

        # ------------------------------------------------------------ parts
        def _header(self):
            row = Gtk.Box(spacing=16)
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
            text.append(Gtk.Label(label="Games", xalign=0, css_classes=["games-title"]))
            n = len(self.games)
            self.count = Gtk.Label(xalign=0, css_classes=["games-sub"],
                                   label=f"{n} game{'s' if n != 1 else ''} ready to play" if n
                                   else "Your Steam, Minecraft and Epic games show up here")
            text.append(self.count)
            row.append(text)
            self.search = Gtk.SearchEntry(placeholder_text="Search your games", css_classes=["games-search"],
                                          valign=Gtk.Align.CENTER, width_chars=24)
            self.search.connect("search-changed", lambda *_: self._refilter())
            self.search.connect("activate", lambda *_: self.play_first())
            row.append(self.search)
            return row

        def _hero(self):
            hero = Gtk.Box(spacing=24, css_classes=["fn-hero"])
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True, valign=Gtk.Align.CENTER)
            text.append(Gtk.Label(label="NOW ON LINUX  ·  BETA", xalign=0, css_classes=["fn-eyebrow"]))
            text.append(Gtk.Label(label="Fortnite", xalign=0, css_classes=["fn-name"]))
            status = Gtk.Box(spacing=8)
            self.fn_dot = Gtk.Box(css_classes=["fn-dot"], valign=Gtk.Align.CENTER)
            self.fn_line = Gtk.Label(label="Checking your PC…", xalign=0, wrap=True, css_classes=["fn-line"])
            status.append(self.fn_dot)
            status.append(self.fn_line)
            text.append(status)
            hero.append(text)
            self.fn_actions = Gtk.Box(spacing=10, valign=Gtk.Align.CENTER)
            hero.append(self.fn_actions)
            return hero

        def _chips(self):
            row = Gtk.Box(spacing=8)
            first = None
            self.chips = {}
            for name in ("All",) + L.SOURCES:
                count = sum(1 for g in self.games if name == "All" or g["source"] == name)
                chip = Gtk.ToggleButton(label=f"{name}  {count}" if count else name, css_classes=["chip"],
                                        active=name == "All")
                if first is None:
                    first = chip
                else:
                    chip.set_group(first)
                chip.connect("toggled", self._chip, name)
                row.append(chip)
                self.chips[name] = chip
            return row

        def _cover(self, g):
            box = Gtk.Overlay(css_classes=["cover"], overflow=Gtk.Overflow.HIDDEN, halign=Gtk.Align.CENTER)
            box.set_size_request(COVER_W, COVER_H)
            art = g.get("cover") and os.path.isfile(g["cover"])
            if art and g["source"] == "Steam":
                box.set_child(Gtk.Box(css_classes=["cover-art", cover_name(g)]))
            else:
                blank = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=[cover_class(g["name"])])
                if art:
                    icon = Gtk.Box(css_classes=["cover-icon", cover_name(g)], vexpand=True, valign=Gtk.Align.CENTER,
                                   halign=Gtk.Align.CENTER)
                    icon.set_size_request(84, 84)
                    blank.append(icon)
                else:
                    blank.append(Gtk.Label(label=L.initials(g["name"]), css_classes=["cover-initials"], vexpand=True,
                                           valign=Gtk.Align.CENTER))
                box.set_child(blank)
            box.add_overlay(Gtk.Label(label=g["source"], css_classes=["cover-badge"], halign=Gtk.Align.START,
                                      valign=Gtk.Align.START))
            return box

        def _tile(self, g):
            button = Gtk.Button(css_classes=["game-tile"], tooltip_text=f"Play {g['name']}", halign=Gtk.Align.CENTER)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            box.append(self._cover(g))
            name = Gtk.Label(label=g["name"], xalign=0, css_classes=["tile-name"], max_width_chars=1,
                             ellipsize=Pango.EllipsizeMode.END)
            name.set_size_request(COVER_W, -1)
            box.append(name)
            box.append(Gtk.Label(label=L.last_played_text(self.played.get(g["id"])) or g["source"], xalign=0,
                                 css_classes=["tile-meta"]))
            button.set_child(box)
            button.connect("clicked", lambda _b: self.play(g))
            button.game = g
            return button

        def _empty(self):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, css_classes=["games-empty"])
            self.empty_title = Gtk.Label(css_classes=["tile-name"])
            box.append(self.empty_title)
            box.append(Gtk.Label(label="Install a game in Steam, a Minecraft instance in Prism Launcher or an Epic game "
                                       "in Heroic, and it shows up here.", wrap=True, css_classes=["games-sub"]))
            buttons = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER)
            for label, cmd in store_buttons():
                b = Gtk.Button(label=label, css_classes=["pill"])
                b.connect("clicked", lambda _b, c=cmd: self.launch(c))
                buttons.append(b)
            box.append(buttons)
            return box

        # ------------------------------------------------------------ behaviour
        def show_fortnite(self, state, line):
            self.fn_state = state
            self.fn_line.set_label(line)
            for s in FN_BUTTONS:
                self.fn_dot.remove_css_class(s)
            self.fn_dot.add_css_class(state)
            child = self.fn_actions.get_first_child()
            while child:
                nxt = child.get_next_sibling()
                self.fn_actions.remove(child)
                child = nxt
            for label, cmd, terminal, primary in fortnite_buttons(state):
                b = Gtk.Button(label=label, css_classes=["pill-primary" if primary else "pill"])
                full = f"kitty --class lennox-floating --hold {cmd}" if terminal else cmd
                b.connect("clicked", lambda _b, c=full: self.launch(c))
                self.fn_actions.append(b)
            return False

        def _visible(self, child):
            return L.matches(child.get_child().game, self.search.get_text(), self.source)

        def _chip(self, chip, name):
            if chip.get_active():
                self.source = name
                self._refilter()

        def _refilter(self):
            self.flow.invalidate_filter()
            shown = [t for t in self.tiles if L.matches(t.game, self.search.get_text(), self.source)]
            self.empty.set_visible(not shown)
            self.empty_title.set_label("No games yet" if not self.games else "Nothing matches")
            return shown

        def shown(self):
            return [t.game for t in self._refilter()]

        def play_first(self):
            games = self.shown()
            if games:
                self.play(games[0])

        def play(self, g):
            self.launched.append(g["id"])
            self.say(f"Starting {g['name']}…")
            if not self.dry:
                try:
                    L.start(g)
                except OSError as e:
                    self.say(f"Could not start {g['name']}: {e.strerror}")

        def launch(self, command):
            self.launched.append(command)
            if self.dry:
                return
            env_path = os.path.join(os.path.expanduser("~"), ".local", "bin") + os.pathsep + os.environ.get("PATH", "")
            try:
                GLib.spawn_async(["env", f"PATH={env_path}", "sh", "-c", command], flags=GLib.SpawnFlags.SEARCH_PATH)
            except GLib.Error:
                pass

        def say(self, text):
            self.toast.set_label(text)
            self.toast_box.set_reveal_child(True)
            GLib.timeout_add(2600, lambda: self.toast_box.set_reveal_child(False) and False)

        def _key(self, _c, keyval, _code, _state):
            if (Gdk.keyval_name(keyval) or "").lower() == "escape":
                if self.search.get_text():
                    self.search.set_text("")
                else:
                    self.close()
                return True
            return False

    app = Gtk.Application(application_id="dev.lennox.Games")
    holder = {}

    def activate(a):
        if "win" in holder:
            holder["win"].present()
            return
        holder["win"] = Hub(a)
        holder["win"].present()

    app.connect("activate", activate)
    return app, holder


def main(argv):
    if len(argv) > 1 and argv[1] in ("list", "play"):
        return L.main(argv)
    if len(argv) > 1:
        print("usage: lennox-gamehub [list | play ID]", file=sys.stderr)
        return 2
    app, _holder = run_window()
    return app.run([])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
