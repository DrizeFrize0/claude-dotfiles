"""Lennox Settings: one window to control the whole desktop.

    lennox-settings                 open (or focus) the window
    lennox-settings --page NAME     open on a page, e.g. wallpaper, sound, updates
"""

import importlib
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from .. import VERSION  # noqa: E402
from .store import Store  # noqa: E402

APP_ID = "dev.lennox.Settings"

# (page id, title, icon, module in lennox.app.pages)
PAGES = [
    ("welcome", "Welcome", "user-home-symbolic", "welcome"),
    ("profile", "Profile", "avatar-default-symbolic", "profile"),
    ("appearance", "Appearance", "applications-graphics-symbolic", "appearance"),
    ("wallpaper", "Wallpaper", "preferences-desktop-wallpaper-symbolic", "wallpaper"),
    ("bar", "Bar & Dock", "view-grid-symbolic", "bar"),
    ("widgets", "Widgets", "view-app-grid-symbolic", "widgets"),
    ("sound", "Sound", "audio-volume-high-symbolic", "sound"),
    ("display", "Display", "video-display-symbolic", "display"),
    ("input", "Keyboard & Touchpad", "input-keyboard-symbolic", "input"),
    ("connections", "Wi-Fi & Bluetooth", "network-wireless-symbolic", "connections"),
    ("phone", "Phone", "phone-symbolic", "phone"),
    ("power", "Power & Battery", "battery-good-symbolic", "power"),
    ("night", "Night", "weather-clear-night-symbolic", "night"),
    ("focus", "Focus", "find-location-symbolic", "focus"),
    ("extras", "Extras", "starred-symbolic", "extras"),
    ("trophies", "Trophies", "emblem-favorite-symbolic", "trophies"),
    ("storage", "Storage", "drive-harddisk-symbolic", "storage"),
    ("clockdate", "Date & time", "preferences-system-time-symbolic", "clockdate"),
    ("care", "Daily care", "weather-showers-symbolic", "care"),
    ("games", "Game Center", "input-gaming-symbolic", "games"),
    ("graphics", "Graphics", "applications-games-symbolic", "graphics"),
    ("store", "App Store", "system-software-install-symbolic", "store"),
    ("apps", "Default Apps", "applications-system-symbolic", "apps"),
    ("updates", "Updates", "software-update-available-symbolic", "updates"),
    ("cleanup", "Cleanup", "user-trash-symbolic", "cleanup"),
    ("features", "Features", "view-more-symbolic", "features"),
    ("safety", "Safety & Restore", "security-high-symbolic", "safety"),
    ("school", "School", "alarm-symbolic", "school"),
    ("backup", "Backup", "document-save-symbolic", "backup"),
    ("clipboard", "Clipboard", "edit-paste-symbolic", "clipboard"),
    ("passwords", "Passwords", "dialog-password-symbolic", "passwords"),
    ("keybinds", "Keybindings", "preferences-desktop-keyboard-shortcuts-symbolic", "keybinds"),
    ("health", "Health Check", "emblem-ok-symbolic", "health"),
    ("about", "About", "help-about-symbolic", "about"),
]
PAGE_IDS = [p[0] for p in PAGES]

# The sidebar, in groups: (header or None, [page ids])
GROUPS = [
    (None, ["welcome", "profile"]),
    ("Look & feel", ["appearance", "wallpaper", "bar", "widgets"]),
    ("Devices", ["sound", "display", "input", "connections", "phone", "power", "graphics"]),
    ("Everyday", ["focus", "school", "care", "extras", "trophies", "night", "games", "store", "apps", "clipboard", "passwords"]),
    ("Keep it safe", ["updates", "safety", "cleanup", "features", "storage", "backup", "clockdate", "health"]),
    ("Help", ["keybinds", "about"]),
]

PAGE_IDS_IN_ORDER = [page_id for _title, ids in GROUPS for page_id in ids]

# Words that find a page in the search box besides its title
KEYWORDS = {
    "safety": "restore point snapshot undo rollback update broke backup files usb drive copy heal fix blocked disk full",
    "school": "deadline homework due exam quiet hours class notifications study pomodoro",
    "profile": "name picture photo avatar face account user login lock screen me",
    "appearance": "theme colors dark light mode rounded corners gaps blur animations border opacity font cursor icons",
    "wallpaper": "background live video animated gif lock screen picture",
    "bar": "waybar dock panel top clock style islands",
    "widgets": "desktop dashboard weather island lock screen notes ai spend music minecraft",
    "sound": "audio volume microphone mic speakers headphones bluetooth effects lag driver clean noise",
    "display": "monitor screen resolution brightness scale refresh hdmi second",
    "input": "keyboard layout arabic language touchpad mouse scroll tap speed shortcut switch",
    "connections": "wifi wi-fi bluetooth network internet airplane devices",
    "phone": "android iphone kde connect notifications battery files ring",
    "power": "battery saver sleep suspend lid idle lock charge",
    "graphics": "nvidia gpu intel hybrid driver games",
    "focus": "pomodoro study homework block distractions timer break deep work",
    "care": "water drink reminder heat hot temperature fan prayer salah azan adhan fajr times health",
    "extras": "pet cat music wallpaper visualizer cursor trail spotlight lyrics screensaver season ramadan eid halloween profile wifi fan noise silent turbo discord downloads ask claude snake flappy game boot startup animation plymouth",
    "trophies": "achievements badges trophies",
    "storage": "disk space big files folders trash free",
    "clockdate": "date time zone clock 12 24 hour internet sync",
    "night": "night light bedtime sleep wind down warm blue light",
    "games": "fortnite epic anti-cheat eac secure boot steam minecraft clips record fps overlay performance server mangohud",
    "store": "apps install uninstall flathub aur pacman software discord chrome",
    "apps": "default browser terminal editor files",
    "clipboard": "copy paste history pinned snippets cliphist text image",
    "passwords": "bitwarden vault login autofill",
    "updates": "upgrade system packages arch news",
    "cleanup": "free space disk trash cache storage junk",
    "features": "features slim lighter faster turn off unused remove disable memory ram battery background helpers "
                "extras pet corners phone clips care profiles login animation",
    "backup": "restore reinstall save settings usb drive",
    "health": "doctor check problems fix troubleshoot",
    "keybinds": "keyboard shortcuts keys hotkeys",
    "about": "version whats new changelog credits",
}


class Context:
    """What every page gets: the settings store and a few window helpers."""

    def __init__(self, window, store):
        self.window = window
        self.store = store

    def toast(self, text, timeout=3):
        self.window.toast(text, timeout)

    def navigate(self, page_id):
        self.window.show_page(page_id)


class Window(Adw.ApplicationWindow):
    def __init__(self, app, store):
        super().__init__(application=app, title="Lennox Settings")
        self.set_default_size(1080, 720)
        self.set_size_request(360, 400)
        self.store = store
        self.ctx = Context(self, store)
        self.pages = {}          # id -> page object (built on first visit)
        self.rows = {}

        store.connect("apply-failed", lambda _s, err: self.toast(f"Could not apply: {err[:120]}", 6))

        # Sidebar
        self.sidebar_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.sidebar_list.add_css_class("navigation-sidebar")
        self.search = Gtk.SearchEntry(placeholder_text="Search settings", margin_start=8, margin_end=8,
                                      margin_bottom=6)
        self.search.connect("search-changed", self._on_search)
        self.search.connect("activate", self._open_first_match)
        self.search.connect("stop-search", lambda _e: (self.search.set_text(""), self.sidebar_list.grab_focus()))
        info = {p[0]: p for p in PAGES}
        for group_title, page_ids in GROUPS:
            for page_id in page_ids:
                _id, title, icon, _module = info[page_id]
                box = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6)
                box.append(Gtk.Image.new_from_icon_name(icon))
                box.append(Gtk.Label(label=title, xalign=0, hexpand=True))
                row = Gtk.ListBoxRow(child=box)
                row.page_id = page_id
                row.group = group_title
                row.search_text = f"{title} {KEYWORDS.get(page_id, '')}".lower()
                self.sidebar_list.append(row)
                self.rows[page_id] = row
        self.sidebar_list.set_header_func(self._sidebar_header)
        self.sidebar_list.set_filter_func(self._sidebar_filter)
        self.sidebar_list.connect("row-selected", self._on_row_selected)

        sidebar_header = Adw.HeaderBar()
        sidebar_header.set_title_widget(Adw.WindowTitle(title="Lennox", subtitle=f"Settings · {VERSION}"))
        sidebar_view = Adw.ToolbarView()
        sidebar_view.add_top_bar(sidebar_header)
        sidebar_view.add_top_bar(self.search)
        sidebar_view.set_content(Gtk.ScrolledWindow(child=self.sidebar_list, hscrollbar_policy=Gtk.PolicyType.NEVER))
        sidebar_page = Adw.NavigationPage(title="Lennox", child=sidebar_view)

        # Content
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=150)
        self.content_title = Adw.WindowTitle(title="")
        content_header = Adw.HeaderBar()
        content_header.set_title_widget(self.content_title)
        content_view = Adw.ToolbarView()
        content_view.add_top_bar(content_header)
        self.toasts = Adw.ToastOverlay(child=self.stack)
        content_view.set_content(self.toasts)
        self.content_page = Adw.NavigationPage(title="", child=content_view)

        self.split = Adw.NavigationSplitView(sidebar=sidebar_page, content=self.content_page)
        self.split.set_min_sidebar_width(220)
        self.split.set_max_sidebar_width(280)
        self.set_content(self.split)

        # Narrow windows collapse the sidebar into a back button
        breakpoint = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 640sp"))
        breakpoint.add_setter(self.split, "collapsed", True)
        self.add_breakpoint(breakpoint)

        # Escape closes the window, like the other Lennox popups
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

        self.connect("close-request", self._on_close)

    # ---------------------------------------------------------------- sidebar

    def _sidebar_header(self, row, before):
        """A small title above the first page of each group (not while searching)."""
        if self.search.get_text().strip() or row.group is None or (before is not None and before.group == row.group):
            row.set_header(None)
            return
        row.set_header(Gtk.Label(label=row.group, xalign=0, margin_start=12, margin_top=14, margin_bottom=4,
                                 css_classes=["dim-label", "caption-heading"]))

    def _sidebar_filter(self, row):
        words = self.search.get_text().lower().split()
        return all(w in row.search_text for w in words)

    def _on_search(self, _entry):
        self.sidebar_list.invalidate_filter()
        self.sidebar_list.invalidate_headers()

    def _open_first_match(self, _entry):
        for page_id in PAGE_IDS_IN_ORDER:
            if self._sidebar_filter(self.rows[page_id]):
                self.show_page(page_id)
                return

    # ---------------------------------------------------------------- pages

    def show_page(self, page_id):
        if page_id not in self.rows:
            page_id = "welcome"
        row = self.rows[page_id]
        if self.sidebar_list.get_selected_row() is row:
            self._open(page_id)
        else:
            self.sidebar_list.select_row(row)
        self.split.set_show_content(True)

    def _on_row_selected(self, _list, row):
        if row is not None:
            self._open(row.page_id)
            self.split.set_show_content(True)

    def _open(self, page_id):
        title = next(t for i, t, _ic, _m in PAGES if i == page_id)
        page = self.pages.get(page_id)
        if page is None:
            module_name = next(m for i, _t, _ic, m in PAGES if i == page_id)
            try:
                module = importlib.import_module(f"lennox.app.pages.{module_name}")
                page = module.Page(self.ctx)
            except Exception as e:  # a broken page must not take the app down
                page = _ErrorPage(title, e)
            self.pages[page_id] = page
            self.stack.add_named(page.widget, page_id)
        self.stack.set_visible_child_name(page_id)
        self.content_title.set_title(title)
        self.content_page.set_title(title)
        refresh = getattr(page, "refresh", None)
        if refresh:
            refresh()

    # ---------------------------------------------------------------- misc

    def toast(self, text, timeout=3):
        toast = Adw.Toast(title=GLib.markup_escape_text(text), timeout=timeout)
        self.toasts.add_toast(toast)

    def _on_key(self, _controller, keyval, _keycode, state):
        from gi.repository import Gdk
        if keyval == Gdk.KEY_Escape and not (state & Gdk.ModifierType.CONTROL_MASK):
            self.close()
            return True
        return False

    def _on_close(self, _window):
        self.store.flush_now()
        return False


class _ErrorPage:
    def __init__(self, title, error):
        self.widget = Adw.StatusPage(
            icon_name="dialog-error-symbolic",
            title=f"{title} could not open",
            description=f"{type(error).__name__}: {error}\n\nRun `lennox-settings` in a terminal to see details.",
        )
        print(f"lennox-settings: page {title} failed: {error!r}", file=sys.stderr)


class Application(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.add_main_option("page", ord("p"), GLib.OptionFlags.NONE, GLib.OptionArg.STRING,
                             "Open this page: " + ", ".join(PAGE_IDS), "NAME")
        self.window = None
        self.store = None

    def do_command_line(self, command_line):
        options = command_line.get_options_dict().end().unpack()
        page = options.get("page", "welcome")
        if self.window is None:
            self.store = Store()
            self.window = Window(self, self.store)
        else:
            self.store.reload()
        self.window.show_page(page)
        self.window.present()
        return 0


def main(argv=None):
    app = Application()
    return app.run(argv if argv is not None else sys.argv)
