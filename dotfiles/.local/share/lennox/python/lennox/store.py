"""App Store: browse, search, install, update and remove apps, in the spirit of GNOME Software.

    lennox-store                         open the window
    lennox-store --page installed|updates
    lennox-store --search WORDS          open with a search
    lennox-store catalog                 how many Flathub apps the catalog has (and where it lives)

Explore comes from Flathub's own catalog (names, icons, descriptions, screenshots), which Flatpak keeps on
the laptop. Search covers Arch, the AUR and Flathub (lennox.appstore). Installing opens a small terminal
window, so you type your password there and watch it work.
"""

import datetime
import glob
import gzip
import hashlib
import json
import os
import shutil
import sys
import xml.etree.ElementTree as ET

from . import appstore as A
from . import sh

APPSTREAM_DIRS = [os.environ.get("LENNOX_APPSTREAM_DIR", ""),
                  "/var/lib/flatpak/appstream/flathub/x86_64/active",
                  os.path.expanduser("~/.local/share/flatpak/appstream/flathub/x86_64/active")]
PACMAN_DB = os.environ.get("LENNOX_PACMAN_DB", "/var/lib/pacman/local")
ROOT = os.environ.get("LENNOX_STORE_ROOT", "/")                 # where the apps' .desktop files are (tests: a pretend one)
CACHE_DIR = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "lennox")
CATALOG_VERSION = 2
LANG = "{http://www.w3.org/XML/1998/namespace}lang"
# Lennox itself needs these lists: their apps say "Part of Lennox" instead of Remove
CORE_LISTS = ("core", "desktop", "shell", "hardware", "nvidia", "fonts", "snapshots")

CATEGORIES = [
    ("games", "Games", "input-gaming-symbolic", {"Game"}),
    ("chat", "Chat", "user-available-symbolic", {"Chat", "InstantMessaging", "VideoConference", "Email"}),
    ("media", "Music & Video", "folder-music-symbolic", {"AudioVideo", "Audio", "Video", "Player", "Music"}),
    ("create", "Create", "applications-graphics-symbolic",
     {"Graphics", "2DGraphics", "3DGraphics", "RasterGraphics", "VectorGraphics", "Photography", "AudioVideoEditing"}),
    ("work", "School & Work", "x-office-document-symbolic", {"Office", "Education", "Science", "Math"}),
    ("dev", "Developer", "utilities-terminal-symbolic", {"Development", "IDE"}),
    ("tools", "Tools", "applications-utilities-symbolic", {"Utility", "System", "Settings", "Security", "FileTools", "Monitor"}),
]

# Hand-picked shelves for the Explore page. Name and line are only used when the catalog isn't there yet.
SHELVES = [
    ("Games and launchers", [
        ("com.valvesoftware.Steam", "Steam", "Your Steam library"),
        ("org.prismlauncher.PrismLauncher", "Prism Launcher", "Minecraft with mods, many versions side by side"),
        ("com.heroicgameslauncher.hgl", "Heroic Games Launcher", "Epic, GOG and Amazon games"),
        ("net.lutris.Lutris", "Lutris", "All your game launchers in one place"),
        ("com.usebottles.bottles", "Bottles", "Run Windows programs"),
        ("net.davidotek.pupgui2", "ProtonUp-Qt", "Newer Proton versions for Steam and Heroic"),
        ("com.moonlight_stream.Moonlight", "Moonlight", "Play games streamed from another PC"),
    ]),
    ("Chat with friends", [
        ("com.discordapp.Discord", "Discord", "Voice, video and text with your friends"),
        ("dev.vencord.Vesktop", "Vesktop", "Discord with screen-share sound"),
        ("org.telegram.desktop", "Telegram", "Fast and private messaging"),
        ("org.signal.Signal", "Signal", "Private messaging"),
        ("com.rtosta.zapzap", "ZapZap", "WhatsApp on your laptop"),
        ("us.zoom.Zoom", "Zoom", "Video meetings and classes"),
    ]),
    ("Music and video", [
        ("com.spotify.Client", "Spotify", "Music and podcasts"),
        ("org.videolan.VLC", "VLC", "Plays every video and music file"),
        ("com.obsproject.Studio", "OBS Studio", "Record your screen and stream"),
        ("org.kde.kdenlive", "Kdenlive", "Edit videos"),
        ("org.audacityteam.Audacity", "Audacity", "Record and edit sound"),
        ("io.mpv.Mpv", "mpv", "A simple, fast video player"),
    ]),
    ("Make things", [
        ("org.gimp.GIMP", "GIMP", "Edit photos and images"),
        ("org.kde.krita", "Krita", "Digital painting"),
        ("org.blender.Blender", "Blender", "3D modelling, animation and video"),
        ("org.inkscape.Inkscape", "Inkscape", "Vector drawing"),
        ("org.godotengine.Godot", "Godot", "Make your own games"),
        ("org.musescore.MuseScore", "MuseScore", "Write sheet music"),
    ]),
    ("School and work", [
        ("org.libreoffice.LibreOffice", "LibreOffice", "Documents, spreadsheets and slides"),
        ("org.onlyoffice.desktopeditors", "ONLYOFFICE", "Office files that look like Microsoft Office"),
        ("md.obsidian.Obsidian", "Obsidian", "Notes that link together"),
        ("net.ankiweb.Anki", "Anki", "Flashcards that remember for you"),
        ("org.mozilla.Thunderbird", "Thunderbird", "Email and calendar"),
        ("com.visualstudio.code", "Visual Studio Code", "Write code"),
    ]),
    ("Handy tools", [
        ("com.github.tchx84.Flatseal", "Flatseal", "What each Flatpak app may access"),
        ("io.missioncenter.MissionCenter", "Mission Center", "Processor, memory, disk and GPU at a glance"),
        ("com.bitwarden.desktop", "Bitwarden", "A password manager"),
        ("org.qbittorrent.qBittorrent", "qBittorrent", "Download torrents"),
        ("io.github.flattool.Warehouse", "Warehouse", "Manage your Flatpak apps and their data"),
        ("com.brave.Browser", "Brave", "A fast browser that blocks ads"),
    ]),
]
HERO = ["org.prismlauncher.PrismLauncher", "com.obsproject.Studio", "com.spotify.Client", "com.discordapp.Discord",
        "org.blender.Blender", "com.heroicgameslauncher.hgl", "org.kde.krita", "md.obsidian.Obsidian",
        "com.valvesoftware.Steam", "org.godotengine.Godot", "org.kde.kdenlive", "net.ankiweb.Anki"]
SOURCE_WORDS = {"flathub": "Flathub", "arch": "Arch", "aur": "AUR"}
WHERE = {"flathub": "Flathub · sandboxed, updates by itself", "arch": "Arch · official package",
         "aur": "AUR · made by the community, built on your PC"}


# ---------------------------------------------------------------- Flathub's catalog (AppStream)

def appstream_dir():
    for d in APPSTREAM_DIRS:
        if d and any(os.path.exists(os.path.join(d, n)) for n in ("appstream.xml.gz", "appstream.xml")):
            return d
    return None


def _xml_path(folder):
    gz = os.path.join(folder, "appstream.xml.gz")
    return gz if os.path.exists(gz) else os.path.join(folder, "appstream.xml")


def _text(el):
    return " ".join("".join(el.itertext()).split())


def _english(el):
    return not el.get(LANG) or el.get(LANG).startswith("en")


def _icon_path(folder, name, sizes=("128x128", "64x64")):
    for size in sizes:
        path = os.path.join(folder, "icons", size, name)
        if os.path.exists(path):
            return path
    return ""


def parse_component(c, folder):
    """One <component> -> an app, or None (runtimes, add-ons, fonts)."""
    if c.get("type") not in ("desktop-application", "desktop", "console-application"):
        return None
    app = {"id": "", "name": "", "summary": "", "description": [], "categories": [], "developer": "",
           "icon": "", "screenshots": [], "homepage": "", "version": "", "license": "", "keywords": []}
    icon_name = ""
    for child in c:
        tag = child.tag
        if child.get(LANG) and not child.get(LANG).startswith("en"):
            continue
        if tag == "id":
            app["id"] = app["id"] or (child.text or "").strip()
        elif tag == "bundle" and child.get("type") == "flatpak":
            parts = (child.text or "").strip().split("/")
            if len(parts) > 1 and parts[0] == "app":
                app["id"] = parts[1]                            # the bundle names the real Flatpak id
        elif tag == "name" and not app["name"]:
            app["name"] = _text(child)
        elif tag == "summary" and not app["summary"]:
            app["summary"] = _text(child)
        elif tag == "description" and not app["description"]:
            for part in child:
                if not _english(part):
                    continue
                if part.tag == "p":
                    app["description"].append(_text(part))
                elif part.tag in ("ul", "ol"):
                    app["description"] += ["• " + _text(li) for li in part if _english(li)]
        elif tag == "categories":
            app["categories"] = [(x.text or "").strip() for x in child if (x.text or "").strip()]
        elif tag == "keywords":
            app["keywords"] = [(x.text or "").strip().lower() for x in child if _english(x) and (x.text or "").strip()]
        elif tag == "developer_name" and not app["developer"]:
            app["developer"] = _text(child)
        elif tag == "developer" and not app["developer"]:
            for n in child:
                if n.tag == "name" and _english(n):
                    app["developer"] = _text(n)
                    break
        elif tag == "icon" and child.get("type") == "cached":
            if not icon_name or int(child.get("width") or 0) > 64:
                icon_name = (child.text or "").strip()
        elif tag == "screenshots":
            for shot in child:
                url = _screenshot_url(shot)
                if url and len(app["screenshots"]) < 4:
                    app["screenshots"].append(url)
        elif tag == "url" and child.get("type") == "homepage":
            app["homepage"] = (child.text or "").strip()
        elif tag == "releases" and not app["version"]:
            for rel in child:
                if rel.get("version"):
                    app["version"] = rel.get("version")
                    break
        elif tag == "project_license":
            app["license"] = (child.text or "").strip()
    if app["id"].endswith(".desktop"):
        app["id"] = app["id"][:-len(".desktop")]
    if icon_name:
        app["icon"] = _icon_path(folder, icon_name)
    return app if app["id"] and app["name"] else None


def _screenshot_url(shot):
    """The screenshot picture to show: a thumbnail about 600 to 1300 wide, else the full picture."""
    best, source = None, None
    for image in shot:
        if image.tag != "image":
            continue
        url = (image.text or "").strip()
        if image.get("type") == "source":
            source = url
        elif 600 <= int(image.get("width") or 0) <= 1300 and best is None:
            best = url
    return best or source


def parse_appstream(path, folder):
    apps = {}
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rb") as f:
        for _event, el in ET.iterparse(f, events=("end",)):
            if el.tag == "component":
                app = parse_component(el, folder)
                if app:
                    apps.setdefault(app["id"], app)
                el.clear()
    return apps


def catalog(cache_dir=CACHE_DIR):
    """{id: app} of every Flathub app, read once and kept in ~/.cache (re-read when Flatpak refreshes it)."""
    folder = appstream_dir()
    if not folder:
        return {}
    path = _xml_path(folder)
    try:
        stamp = f"{CATALOG_VERSION}:{path}:{os.path.getmtime(path)}"
    except OSError:
        return {}
    cache = os.path.join(cache_dir, "store-catalog.json")
    try:
        with open(cache, encoding="utf-8") as f:
            saved = json.load(f)
        if saved.get("stamp") == stamp:
            return saved["apps"]
    except (OSError, ValueError, KeyError):
        pass
    try:
        apps = parse_appstream(path, folder)
    except (OSError, ET.ParseError, EOFError):
        return {}
    try:
        os.makedirs(cache_dir, exist_ok=True)
        with open(cache + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"stamp": stamp, "apps": apps}, f)
        os.replace(cache + ".tmp", cache)
    except OSError:
        pass
    return apps


def pick(cat, ident, name="", summary=""):
    """A Flathub app as the window shows it (the catalog's data when it has it)."""
    app = dict(cat.get(ident) or {"id": ident, "name": name or ident, "summary": summary, "description": [],
                                   "categories": [], "developer": "", "icon": "", "screenshots": [], "homepage": "",
                                   "version": "", "license": "", "keywords": []})
    app["source"] = "flathub"
    return app


def shelves(cat):
    """[(title, [app])] for Explore: the hand-picked apps the catalog really has (all of them when it's missing)."""
    out = []
    for title, picks in SHELVES:
        apps = [pick(cat, i, n, s) for i, n, s in picks if not cat or i in cat]
        if apps:
            out.append((title, apps))
    return out


def hero(cat, day=None):
    """Today's pick: a different one every day."""
    day = day or datetime.date.today()
    choices = [i for i in HERO if not cat or i in cat] or HERO
    ident = choices[day.toordinal() % len(choices)]
    names = {i: (n, s) for _t, picks in SHELVES for i, n, s in picks}
    return pick(cat, ident, *names.get(ident, ("", "")))


def in_category(cat, key, limit=150):
    """A category's apps: the hand-picked ones first, then A to Z."""
    wanted = next((c[3] for c in CATEGORIES if c[0] == key), set())
    picked = [i for _t, picks in SHELVES for i, _n, _s in picks]
    apps = [a for a in cat.values() if wanted & set(a.get("categories") or [])]
    apps.sort(key=lambda a: (a["id"] not in picked, picked.index(a["id"]) if a["id"] in picked else 0, a["name"].lower()))
    return [pick(cat, a["id"]) for a in apps[:limit]]


def enrich(results, cat):
    """Search results from Flathub get the catalog's icon, line and screenshots."""
    out = []
    for r in results:
        if r["source"] == "flathub" and r["id"] in cat:
            full = pick(cat, r["id"])
            full.update(installed=r.get("installed", False), update=r.get("update", False))
            out.append(full)
        else:
            r = dict(r)
            r.setdefault("summary", r.get("description", ""))
            r["description"] = [r["description"]] if isinstance(r.get("description"), str) and r["description"] else []
            out.append(r)
    return out


# ---------------------------------------------------------------- what's installed

def _desktop_entry(path):
    """Name, Icon, Comment of a .desktop file, or None when it isn't a visible app."""
    info, section = {}, ""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line.startswith("["):
                    section = line
                    continue
                if section != "[Desktop Entry]" or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                info.setdefault(key.strip(), value.strip())
    except OSError:
        return None
    if info.get("Type", "Application") != "Application" or info.get("NoDisplay") == "true" or info.get("Hidden") == "true":
        return None
    if not info.get("Name"):
        return None
    return info


def _desc_fields(path):
    fields, key = {}, None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.rstrip("\n")
                if line.startswith("%") and line.endswith("%"):
                    key = line.strip("%")
                elif line and key:
                    fields.setdefault(key, line)
    except OSError:
        pass
    return fields


def core_packages():
    """Packages Lennox itself installs (from its own lists in the Lennox folder)."""
    repo = sh.read_text(os.path.join(os.path.expanduser("~"), ".config", "lennox", "repo")).strip()
    names = set()
    for name in CORE_LISTS:
        for line in sh.read_text(os.path.join(repo, "setup", "packages", name + ".txt")).splitlines() if repo else []:
            word = line.split("#", 1)[0].strip()
            if word:
                names.add(word.split()[0])
    return names


def pacman_apps(db=PACMAN_DB, root=ROOT):
    """Installed packages that bring an app to the menu: [{id, name, summary, icon, desktop, version, explicit}]."""
    apps = []
    for folder in sorted(glob.glob(os.path.join(db, "*"))):
        files = sh.read_text(os.path.join(folder, "files"))
        desktops = [ln.strip() for ln in files.splitlines()
                    if ln.startswith("usr/share/applications/") and ln.strip().endswith(".desktop")]
        if not desktops:
            continue
        desc = _desc_fields(os.path.join(folder, "desc"))
        for rel in desktops:
            entry = _desktop_entry(os.path.join(root, rel))
            if entry:
                apps.append({"id": desc.get("NAME", ""), "name": entry["Name"],
                             "summary": entry.get("Comment") or desc.get("DESC", ""),
                             "icon": entry.get("Icon", ""), "desktop": os.path.basename(rel),
                             "version": desc.get("VERSION", ""), "explicit": desc.get("REASON") != "1"})
                break                                            # one row per package
    return [a for a in apps if a["id"]]


def installed_apps(cat=None, db=PACMAN_DB, root=ROOT):
    """Everything you can open: Flatpak apps and the apps your packages added. Each says if it may be removed."""
    cat = cat or {}
    out = []
    if shutil.which("flatpak"):
        code, text, _e = sh.run(["flatpak", "list", "--app", "--columns=application,name,version"], 20)
        for line in text.splitlines() if code == 0 else []:
            parts = line.split("\t")
            if len(parts) >= 2 and parts[0]:
                app = pick(cat, parts[0], parts[1])
                app.update(installed=True, desktop=parts[0] + ".desktop", removable=True,
                           version=parts[2] if len(parts) > 2 and parts[2] else app["version"])
                out.append(app)
    code, text, _e = sh.run(["pacman", "-Qmq"], 10)
    foreign = set(text.split()) if code == 0 else set()
    core = core_packages()
    for a in pacman_apps(db, root):
        a.update(source="aur" if a["id"] in foreign else "arch", installed=True, description=[], screenshots=[],
                 removable=a["explicit"] and a["id"] not in core and not a["id"].startswith("lennox"),
                 why=("Part of Lennox" if a["id"] in core else "" if a["explicit"] else "Needed by another app"))
        out.append(a)
    out.sort(key=lambda a: a["name"].lower())
    return out


# ---------------------------------------------------------------- updates

def _arrow_lines(text, source):
    """`name old -> new` lines (checkupdates, yay -Qua)."""
    out = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[2] == "->" and "[ignored]" not in line:
            out.append({"source": source, "id": parts[0], "name": parts[0], "version": parts[3], "old": parts[1],
                        "summary": f"{parts[1]} → {parts[3]}", "installed": True, "update": True, "description": []})
    return out


def updates(cat=None):
    """Waiting updates: Flatpak apps, the AUR, and the system (which updates by itself)."""
    cat = cat or {}
    out = []
    if shutil.which("flatpak"):
        code, text, _e = sh.run(["flatpak", "remote-ls", "--updates", "--app", "--columns=application,name,version"], 60)
        for line in text.splitlines() if code == 0 else []:
            parts = line.split("\t")
            if parts and parts[0]:
                app = pick(cat, parts[0], parts[1] if len(parts) > 1 else "")
                app.update(installed=True, update=True, summary=f"New version {parts[2]}" if len(parts) > 2 and parts[2]
                           else app["summary"])
                out.append(app)
    helper = A.aur_helper()
    if helper:
        out += _arrow_lines(sh.run([helper, "-Qua"], 90)[1], "aur")
    system = _arrow_lines(sh.run(["checkupdates"], 90)[1], "arch") if shutil.which("checkupdates") else []
    return out, system


# ---------------------------------------------------------------- screenshots

def shot_path(url, cache_dir=CACHE_DIR):
    return os.path.join(cache_dir, "store-shots", hashlib.sha1(url.encode()).hexdigest()[:20])


def fetch_shot(url, cache_dir=CACHE_DIR, opener=None):
    """The picture's bytes (kept in ~/.cache/lennox/store-shots), or None."""
    path = shot_path(url, cache_dir)
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        pass
    import urllib.request
    try:
        with (opener or urllib.request.urlopen)(url, timeout=15) as reply:
            data = reply.read(8_000_000)
    except (OSError, ValueError):
        return None
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
    except OSError:
        pass
    return data


# ---------------------------------------------------------------- window

CSS = """
.store-top {{ padding: 14px 22px 10px 22px; }}
.store-title {{ font-size: 22px; font-weight: 900; }}
.tabs {{ background: {surface_container_high}; border-radius: 999px; padding: 4px; }}
.tabs button {{ border-radius: 999px; padding: 6px 18px; background: none; border: none; box-shadow: none;
                color: {on_surface_variant}; font-weight: 700; }}
.tabs button.active {{ background: {primary}; color: {on_primary}; }}
entry.store-search {{ min-width: 300px; min-height: 38px; border-radius: 999px; padding: 0 14px; border: none;
                      box-shadow: none; background: {surface_container_high}; color: {on_surface}; }}
.shelf-title {{ font-size: 18px; font-weight: 800; margin: 6px 4px 0 4px; }}
button.app-card {{ background: {surface_container_low}; border-radius: 22px; padding: 14px; border: none; box-shadow: none;
                   color: {on_surface}; }}
button.app-card:hover {{ background: {surface_container}; }}
.card-name {{ font-weight: 800; }}
.card-line {{ font-size: 12px; color: {on_surface_variant}; }}
.badge {{ font-size: 11px; font-weight: 700; border-radius: 999px; padding: 2px 10px;
          background: alpha({on_surface}, 0.08); color: {on_surface_variant}; }}
.badge.done {{ background: alpha({primary}, 0.18); color: {primary}; }}
button.chip {{ border-radius: 999px; padding: 10px 18px; background: {surface_container_high}; color: {on_surface};
               border: none; box-shadow: none; font-weight: 700; }}
button.chip:hover {{ background: {secondary_container}; color: {on_secondary_container}; }}
.detail-name {{ font-size: 32px; font-weight: 900; }}
.detail-dev {{ color: {on_surface_variant}; font-weight: 600; }}
.detail-text {{ font-size: 14px; }}
.shot {{ border-radius: 18px; background: {surface_container}; }}
.fact {{ background: {surface_container_low}; border-radius: 18px; padding: 12px 16px; }}
.fact-key {{ font-size: 11px; font-weight: 800; letter-spacing: 1px; color: {on_surface_variant}; }}
.note {{ color: {on_surface_variant}; font-size: 13px; }}
"""


def run_window(dry=False, page="explore", search_text=""):
    from . import appkit as K
    from gi.repository import Gio, Pango
    Gtk, GLib, Gdk = K.Gtk, K.GLib, K.Gdk

    def icon_widget(app, size):
        path = app.get("icon") or ""
        if path.startswith("/") and os.path.exists(path):
            image = Gtk.Image.new_from_file(path)
        else:
            display = Gdk.Display.get_default()
            theme = Gtk.IconTheme.get_for_display(display) if display else None
            names = [n for n in (path, app["id"]) if n and not n.startswith("/")]
            name = next((n for n in names if theme and theme.has_icon(n)),
                        "application-x-executable" if app.get("source") == "flathub" else "package-x-generic")
            image = Gtk.Image(icon_name=name)
        image.set_pixel_size(size)
        return image

    def label(text, classes, lines=0, xalign=0):
        lab = Gtk.Label(label=text, xalign=xalign, css_classes=classes, wrap=True)
        if lines:
            lab.set_lines(lines)
            lab.set_ellipsize(Pango.EllipsizeMode.END)
            lab.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        return lab

    class Store(Gtk.ApplicationWindow):
        def __init__(self, app):
            super().__init__(application=app, title="App Store", default_width=1060, default_height=780)
            self.add_css_class("lennox-app")
            K.style(CSS)
            self.dry = dry
            self.calls = []
            self.cat = {}
            self.loaded = False
            self.installed_ids = set()
            self.busy = None                                     # the app being installed/removed
            self.history = []                                    # pages to go back to
            self.current = None
            self.search_generation = 0
            self.search_timer = 0
            self.update_count = 0
            self.detail_app = None

            root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            top = Gtk.Box(spacing=12, css_classes=["store-top"])
            self.back = K.round_button("go-previous-symbolic", self.go_back, "Back")
            self.back.set_visible(False)
            top.append(self.back)
            top.append(Gtk.Image(icon_name="system-software-install-symbolic", pixel_size=22))
            top.append(Gtk.Label(label="App Store", css_classes=["store-title"]))
            top.append(Gtk.Box(hexpand=True))
            tabs = Gtk.Box(css_classes=["tabs"], valign=Gtk.Align.CENTER)
            self.tab_buttons = {}
            for key, text in (("explore", "Explore"), ("installed", "Installed"), ("updates", "Updates")):
                b = Gtk.Button(label=text)
                b.connect("clicked", lambda _b, k=key: self.show_tab(k))
                tabs.append(b)
                self.tab_buttons[key] = b
            top.append(tabs)
            top.append(Gtk.Box(hexpand=True))
            self.search = Gtk.SearchEntry(placeholder_text="Search apps: discord, minecraft, obs…",
                                          css_classes=["store-search"], valign=Gtk.Align.CENTER)
            self.search.connect("search-changed", self._typed)
            self.search.connect("activate", lambda _e: self.run_search(self.search.get_text()))
            top.append(self.search)
            root.append(top)

            self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vexpand=True)
            self.pages = {}
            for key in ("explore", "category", "search", "installed", "updates", "detail"):
                box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, margin_top=6, margin_bottom=30,
                              margin_start=26, margin_end=26)
                scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
                scroll.set_child(box)
                self.stack.add_named(scroll, key)
                self.pages[key] = box
            root.append(self.stack)
            self.toasts = K.Toasts(root)
            self.set_child(self.toasts.overlay)
            K.escape_closes(self, self._escape)

            self._loading(self.pages["explore"], "Opening the store…")
            self.go(page if page in ("installed", "updates") else "explore", remember=False)
            K.background(lambda: (catalog(), self._installed_flatpaks()), self._catalog_ready)
            if search_text:
                self.search.set_text(search_text)
                self.run_search(search_text)

        # ------------------------------------------------------------ pages and tabs
        def go(self, key, remember=True):
            if remember and self.current and self.current != key:
                self.history.append(self.current)
            self.current = key
            self.stack.set_visible_child_name(key)
            self.back.set_visible(bool(self.history) and key in ("category", "search", "detail"))
            tab = key if key in self.tab_buttons else None
            for k, b in self.tab_buttons.items():
                (b.add_css_class if k == tab else b.remove_css_class)("active")
            if key == "installed":
                self.load_installed()
            elif key == "updates":
                self.load_updates()

        def show_tab(self, key):
            self.history = []
            if self.search.get_text():
                self.search.set_text("")
            self.go(key, remember=False)

        def go_back(self):
            if self.history:
                self.go(self.history.pop(), remember=False)
                if self.current == "explore" and self.loaded:
                    self.build_explore()                         # installs since then show their tick

        def _escape(self):
            if self.current in ("detail", "category", "search") and self.history:
                self.go_back()
                return True
            if self.search.get_text():
                self.search.set_text("")
                return True
            return False

        def _loading(self, box, text):
            K.clear(box)
            row = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER, margin_top=60)
            row.append(Gtk.Spinner(spinning=True))
            row.append(Gtk.Label(label=text, css_classes=["note"]))
            box.append(row)

        def _installed_flatpaks(self):
            return A.flatpak_installed()

        def _catalog_ready(self, result):
            self.cat, self.installed_ids = result
            self.loaded = True
            self.build_explore()
            if self.current == "installed":
                self.load_installed()

        # ------------------------------------------------------------ cards
        def is_installed(self, app):
            return app.get("installed") or (app.get("source") == "flathub" and app["id"] in self.installed_ids)

        def card(self, app):
            b = Gtk.Button(css_classes=["app-card"])
            box = Gtk.Box(spacing=14)
            box.append(icon_widget(app, 56))
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True, valign=Gtk.Align.CENTER)
            text.append(label(app["name"], ["card-name"], 1))
            text.append(label(app.get("summary") or "", ["card-line"], 2))
            badges = Gtk.Box(spacing=6, margin_top=4)
            if self.is_installed(app):
                badges.append(Gtk.Label(label="✓ Installed", css_classes=["badge", "done"]))
            badges.append(Gtk.Label(label=SOURCE_WORDS.get(app.get("source"), ""), css_classes=["badge"]))
            text.append(badges)
            box.append(text)
            b.set_child(box)
            b.app = app
            b.connect("clicked", lambda _b: self.open_detail(app))
            return b

        def grid(self, apps):
            flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, column_spacing=14,
                               row_spacing=14, min_children_per_line=1, max_children_per_line=3)
            for app in apps:
                flow.append(self.card(app))
            return flow

        # ------------------------------------------------------------ explore
        def build_explore(self):
            box = self.pages["explore"]
            K.clear(box)
            today = hero(self.cat)
            banner = Gtk.Box(spacing=24, css_classes=["hero"])
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True, valign=Gtk.Align.CENTER)
            text.append(Gtk.Label(label="TODAY'S PICK", xalign=0, css_classes=["hero-eyebrow"]))
            text.append(Gtk.Label(label=today["name"], xalign=0, css_classes=["hero-name"]))
            text.append(label(today.get("summary") or "", ["hero-line"], 2))
            buttons = Gtk.Box(spacing=10, margin_top=8)
            buttons.append(self.action_button(today))
            buttons.append(K.pill("Details", lambda: self.open_detail(today)))
            text.append(buttons)
            banner.append(text)
            banner.append(icon_widget(today, 112))
            box.append(banner)
            self.hero_app = today

            box.append(Gtk.Label(label="Categories", xalign=0, css_classes=["shelf-title"]))
            chips = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=10, row_spacing=10,
                                max_children_per_line=7)
            for key, text_, icon, _cats in CATEGORIES:
                chip = Gtk.Button(css_classes=["chip"])
                inner = Gtk.Box(spacing=8)
                inner.append(Gtk.Image(icon_name=icon))
                inner.append(Gtk.Label(label=text_))
                chip.set_child(inner)
                chip.connect("clicked", lambda _b, k=key, t=text_: self.open_category(k, t))
                chips.append(chip)
            box.append(chips)
            if not self.cat:
                box.append(label("Flathub's catalog isn't on this laptop yet, so categories and pictures are missing. "
                                 "It arrives with the first Flatpak update (Updates tab > Update everything).",
                                 ["note"]))
            self.shelf_names = []
            for title, apps in shelves(self.cat):
                box.append(Gtk.Label(label=title, xalign=0, css_classes=["shelf-title"]))
                box.append(self.grid(apps))
                self.shelf_names.append(title)

        def open_category(self, key, title):
            box = self.pages["category"]
            K.clear(box)
            box.append(Gtk.Label(label=title, xalign=0, css_classes=["app-title"]))
            apps = in_category(self.cat, key)
            self.category_apps = apps
            if apps:
                box.append(self.grid(apps))
            else:
                box.append(K.empty("Nothing here yet", "Flathub's catalog isn't on this laptop yet. Search still works."))
            self.go("category")

        # ------------------------------------------------------------ search
        def _typed(self, _entry):
            if self.search_timer:
                GLib.source_remove(self.search_timer)
            self.search_timer = GLib.timeout_add(500, self._typed_done)

        def _typed_done(self):
            self.search_timer = 0
            self.run_search(self.search.get_text())
            return False

        def run_search(self, text):
            words = text.split()
            if not words:
                if self.current == "search":
                    self.show_tab("explore")
                return
            if len(text.strip()) < 2:
                return
            self.search_generation += 1
            generation = self.search_generation
            box = self.pages["search"]
            self._loading(box, f"Searching Flathub, Arch and the AUR for “{text.strip()}”…")
            if self.current != "search":
                self.go("search")
            self.calls.append(("search", text.strip()))

            def done(results):
                if generation != self.search_generation:
                    return                                       # a newer search is on its way
                self.search_results = results
                K.clear(box)
                box.append(Gtk.Label(label=f"Results for “{text.strip()}”", xalign=0, css_classes=["shelf-title"]))
                if results:
                    box.append(self.grid(results))
                else:
                    box.append(K.empty("Nothing found", "Try another word, or the app's English name."))
            K.background(lambda: enrich(A.search(words), self.cat), done)

        # ------------------------------------------------------------ an app's page
        def action_button(self, app):
            if self.busy and self.busy["id"] == app["id"]:
                return Gtk.Spinner(spinning=True, valign=Gtk.Align.CENTER)
            if self.is_installed(app):
                if app.get("update"):
                    return K.pill("Update", lambda: self.act("update", app), primary=True)
                return K.pill("Open", lambda: self.launch(app), primary=True)
            return K.pill("Install", lambda: self.act("install", app), primary=True)

        def open_detail(self, app):
            self.detail_app = app
            box = self.pages["detail"]
            K.clear(box)
            head = Gtk.Box(spacing=22)
            head.append(icon_widget(app, 128))
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True, valign=Gtk.Align.CENTER)
            text.append(label(app["name"], ["detail-name"]))
            if app.get("developer"):
                text.append(label(app["developer"], ["detail-dev"]))
            text.append(label(app.get("summary") or "", ["app-sub"]))
            badges = Gtk.Box(spacing=6, margin_top=4)
            badges.append(Gtk.Label(label=WHERE.get(app.get("source"), ""), css_classes=["badge"]))
            if self.is_installed(app):
                badges.append(Gtk.Label(label="✓ Installed", css_classes=["badge", "done"]))
            text.append(badges)
            head.append(text)
            actions = Gtk.Box(spacing=10, valign=Gtk.Align.CENTER)
            actions.append(self.action_button(app))
            if self.is_installed(app) and app.get("removable", True) and not (self.busy and self.busy["id"] == app["id"]):
                actions.append(K.pill("Remove", lambda: self.act("remove", app)))
            elif self.is_installed(app) and app.get("why"):
                actions.append(Gtk.Label(label=app["why"], css_classes=["note"]))
            head.append(actions)
            box.append(head)

            if app.get("screenshots"):
                strip = Gtk.Box(spacing=14)
                for url in app["screenshots"][:3]:
                    frame = Gtk.Picture(css_classes=["shot"], can_shrink=True, height_request=300, width_request=520)
                    strip.append(frame)
                    self._load_shot(url, frame)
                scroll = Gtk.ScrolledWindow(vscrollbar_policy=Gtk.PolicyType.NEVER, min_content_height=310)
                scroll.set_child(strip)
                box.append(scroll)
            body = app.get("description") or []
            if body:
                box.append(Gtk.Label(label="About", xalign=0, css_classes=["shelf-title"]))
                for para in body[:14]:
                    box.append(label(para, ["detail-text"]))
            facts = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=12, row_spacing=12,
                                max_children_per_line=4)
            license_ = "Proprietary" if "proprietary" in (app.get("license") or "").lower() else app.get("license")
            for key, value in (("VERSION", app.get("version")), ("LICENSE", license_),
                               ("SOURCE", SOURCE_WORDS.get(app.get("source"), "")), ("ID", app["id"])):
                if value:
                    fact = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, css_classes=["fact"])
                    fact.append(Gtk.Label(label=key, xalign=0, css_classes=["fact-key"]))
                    fact.append(label(value, [], 1))
                    facts.append(fact)
            box.append(facts)
            if app.get("homepage"):
                box.append(Gtk.LinkButton(uri=app["homepage"], label="Website", halign=Gtk.Align.START))
            if self.current != "detail":
                self.go("detail")

        def _load_shot(self, url, frame):
            if self.dry:
                return

            def done(data):
                if not data:
                    return
                try:
                    frame.set_paintable(Gdk.Texture.new_from_bytes(GLib.Bytes.new(data)))
                except GLib.Error:
                    pass
            K.background(lambda: fetch_shot(url), done)

        # ------------------------------------------------------------ installed and updates
        def load_installed(self):
            box = self.pages["installed"]
            self._loading(box, "Looking at your apps…")

            def done(apps):
                self.installed_list = apps
                K.clear(box)
                head = Gtk.Box(spacing=10)
                head.append(Gtk.Label(label=f"Installed · {len(apps)} apps", xalign=0, hexpand=True,
                                      css_classes=["shelf-title"]))
                box.append(head)
                lst = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["lennox-list"])
                self.installed_rows = {}
                for app in apps:
                    lst.append(self.installed_row(app))
                box.append(lst)
            K.background(lambda: installed_apps(self.cat), done)

        def installed_row(self, app):
            ends = [Gtk.Label(label=SOURCE_WORDS.get(app["source"], ""), css_classes=["badge"], valign=Gtk.Align.CENTER)]
            if self.busy and self.busy["id"] == app["id"]:
                ends.append(Gtk.Spinner(spinning=True, valign=Gtk.Align.CENTER))
            else:
                ends.append(K.pill("Open", lambda: self.launch(app)))
                if app.get("removable"):
                    ends.append(K.round_button("user-trash-symbolic", lambda: self.act("remove", app), f"Remove {app['name']}"))
            row = Gtk.ListBoxRow(activatable=False)
            box = Gtk.Box(spacing=12)
            box.append(icon_widget(app, 36))
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
            text.append(label(app["name"], ["row-name"], 1))
            meta = app.get("summary") or ""
            if app.get("why"):
                meta = f"{meta} · {app['why']}" if meta else app["why"]
            text.append(label(meta, ["row-meta"], 1))
            box.append(text)
            for w in ends:
                box.append(w)
            click = Gtk.GestureClick()
            click.connect("released", lambda *_a: self.open_detail(app))
            text.add_controller(click)
            row.set_child(box)
            row.app = app
            self.installed_rows[(app["source"], app["id"])] = row
            return row

        def load_updates(self):
            box = self.pages["updates"]
            self._loading(box, "Looking for updates…")

            def done(result):
                apps, system = result
                self.update_list, self.system_updates = apps, system
                self.update_count = len(apps) + len(system)
                self.tab_buttons["updates"].set_label(f"Updates ({self.update_count})" if self.update_count else "Updates")
                K.clear(box)
                head = Gtk.Box(spacing=10)
                head.append(Gtk.Label(label="Updates", xalign=0, hexpand=True, css_classes=["shelf-title"]))
                head.append(K.pill("Update everything", self.update_all, primary=True,
                                   tooltip="System, drivers, AUR apps and Flatpaks, in one small window"))
                box.append(head)
                if not apps and not system:
                    box.append(K.empty("Everything is up to date", "Lennox checks again by itself every hour."))
                    return
                if apps:
                    lst = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["lennox-list"])
                    for app in apps:
                        ends = [Gtk.Label(label=SOURCE_WORDS.get(app["source"], ""), css_classes=["badge"],
                                          valign=Gtk.Align.CENTER),
                                K.pill("Update", lambda a=app: self.act("update", a), primary=True)]
                        lst.append(K.list_row("software-update-available-symbolic", app["name"], app.get("summary") or "",
                                              *ends))
                    box.append(lst)
                if system:
                    box.append(label(f"{len(system)} system updates (Arch packages and drivers) install by themselves "
                                     "within the hour, or now with Update everything.", ["note"]))
            K.background(lambda: updates(self.cat), done)

        def update_all(self):
            self.calls.append(("update-all",))
            if not self.dry:
                K.spawn("lennox-update")
            self.toasts.say("Updating everything… (see the small window)")

        # ------------------------------------------------------------ doing things
        def launch(self, app):
            self.calls.append(("open", app["id"]))
            if self.dry:
                return
            desktop = app.get("desktop") or (app["id"] + ".desktop")
            info = Gio.DesktopAppInfo.new(desktop)
            try:
                if info:
                    info.launch([], None)
                elif app.get("source") == "flathub":
                    K.spawn(f"flatpak run {app['id']}")
                else:
                    self.toasts.say(f"Couldn't find how to open {app['name']}: look in the app menu")
            except GLib.Error as e:
                self.toasts.say(f"Couldn't open {app['name']}: {e.message}")

        def act(self, action, app):
            if self.busy:
                self.toasts.say("One at a time: finish the open window first")
                return
            source = app.get("source")
            if A.command(action, source, app["id"]) is None:
                self.toasts.say("Installing from the AUR needs yay (Lennox installs it): run lennox upgrade"
                                if source == "aur" else f"Can't {action} {app['name']} here")
                return
            self.calls.append((action, source, app["id"]))
            self.busy = app
            verb = {"install": "Installing", "update": "Updating", "remove": "Removing"}[action]
            self.toasts.say(f"{verb} {app['name']}… (see the small window)", 600)
            self._redraw()
            work = (lambda: 0) if self.dry else (lambda: A.run_action(action, source, app["id"]))

            def done(code):
                self.busy = None
                past = {"install": "installed", "update": "updated", "remove": "removed"}[action]
                self.toasts.say(f"{app['name']} {past}" if code == 0 else f"{app['name']} was not {past}")
                if source == "flathub":
                    self.installed_ids = A.flatpak_installed()
                app["installed"] = (action != "remove") if code == 0 else app.get("installed", False)
                if code == 0 and action == "update":
                    app["update"] = False
                self._redraw()
            K.background(work, done)

        def _redraw(self):
            """The page you're on shows the new state."""
            if self.current == "detail" and self.detail_app:
                self.open_detail(self.detail_app)
            elif self.current == "installed":
                self.load_installed()
            elif self.current == "updates":
                self.load_updates()
            elif self.current == "explore" and self.loaded:
                self.build_explore()
            elif self.current == "search" and self.search.get_text():
                self.run_search(self.search.get_text())

    return K.single_window("dev.lennox.Store", Store)


def main(argv):
    args = argv[1:]
    if args and args[0] == "catalog":
        cat = catalog()
        folder = appstream_dir()
        print(f"{len(cat)} Flathub apps" + (f" (from {folder})" if folder else
                                            " (no catalog yet: run flatpak update --appstream)"))
        return 0
    page, text = "explore", ""
    if args[:1] == ["--page"] and len(args) > 1:
        page = args[1]
    elif args[:1] == ["--search"]:
        text = " ".join(args[1:])
    elif args:
        print("usage: lennox-store [--page installed|updates | --search WORDS | catalog]", file=sys.stderr)
        return 2
    app, _holder = run_window(page=page, search_text=text)
    return app.run([])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
