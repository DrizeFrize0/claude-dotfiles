"""Files: the Lennox file manager, in your colors.

    lennox-files [FOLDER]     open a window (your home folder if none)
    lennox-files --trash      open the Trash

Your places and USB drives on the left; double-click or Enter opens; right-click for copy, cut, paste,
rename, trash. Typing searches the folder. Ctrl+H shows hidden files, Ctrl+L goes to a path, F2 renames,
Delete moves to the Trash (in the Trash: restore or delete forever). Photos get previews, shared with
other apps in ~/.cache/thumbnails.
"""

import hashlib
import os
import re
import shutil
import sys
import time
import urllib.parse

HOME = os.path.expanduser("~")
PLACES = [("Desktop", "user-desktop-symbolic", "DESKTOP"), ("Documents", "folder-documents-symbolic", "DOCUMENTS"),
          ("Downloads", "folder-download-symbolic", "DOWNLOAD"), ("Pictures", "folder-pictures-symbolic", "PICTURES"),
          ("Music", "folder-music-symbolic", "MUSIC"), ("Videos", "folder-videos-symbolic", "VIDEOS")]
DEFAULT_DIRS = {"DESKTOP": "Desktop", "DOCUMENTS": "Documents", "DOWNLOAD": "Downloads", "PICTURES": "Pictures",
                "MUSIC": "Music", "VIDEOS": "Videos"}


# ---------------------------------------------------------------- folders and drives

def user_dirs(home=HOME):
    """XDG_*_DIR from ~/.config/user-dirs.dirs, the usual names when it's missing."""
    dirs = {k: os.path.join(home, v) for k, v in DEFAULT_DIRS.items()}
    cfg = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config"), "user-dirs.dirs")
    try:
        with open(cfg, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        lines = []
    for line in lines:
        m = re.match(r'^XDG_(\w+)_DIR="(.*)"', line.strip())
        if m:
            dirs[m.group(1)] = m.group(2).replace("$HOME", home)
    return dirs


def places(home=HOME):
    """[(name, icon, path)]: Home first, then the usual folders that exist."""
    dirs = user_dirs(home)
    out = [("Home", "user-home-symbolic", home)]
    for name, icon, key in PLACES:
        path = dirs.get(key)
        if path and os.path.isdir(path) and os.path.realpath(path) != os.path.realpath(home):
            out.append((name, icon, path))
    return out


def media_dirs():
    """USB sticks and drives mounted for you (/run/media/USER/*)."""
    base = os.environ.get("LENNOX_MEDIA") or os.path.join("/run/media", os.environ.get("USER") or os.path.basename(HOME))
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return []
    return [(n, os.path.join(base, n)) for n in names if os.path.isdir(os.path.join(base, n))]


def free_space(path):
    try:
        st = os.statvfs(path)
    except OSError:
        return None
    return st.f_bavail * st.f_frsize


def human_size(n):
    if n < 1000:
        return f"{n} byte{'s' if n != 1 else ''}"
    for unit in ("kB", "MB", "GB", "TB"):
        n /= 1000
        if n < 1000 or unit == "TB":
            return f"{n:.1f} {unit}" if n < 100 else f"{n:.0f} {unit}"
    return ""


def natural(name):
    """'File 10' after 'File 9'."""
    return [int(t) if t.isdigit() else t.casefold() for t in re.split(r"(\d+)", name)]


# ---------------------------------------------------------------- names, copy, move

def split_ext(name):
    for double in (".tar.gz", ".tar.xz", ".tar.zst", ".tar.bz2"):
        if name.lower().endswith(double) and len(name) > len(double):
            return name[:-len(double)], name[-len(double):]
    if name.startswith(".") and name.count(".") == 1:
        return name, ""
    return os.path.splitext(name)


def unique_name(folder, name, copy=False):
    """A name still free in folder: 'photo.jpg' -> 'photo (copy).jpg', 'photo (copy 2).jpg' (or '(2)', '(3)')."""
    if not os.path.lexists(os.path.join(folder, name)):
        return name
    stem, ext = split_ext(name)
    n = 1
    while True:
        tag = ("copy" if n == 1 else f"copy {n}") if copy else str(n + 1)
        candidate = f"{stem} ({tag}){ext}"
        if not os.path.lexists(os.path.join(folder, candidate)):
            return candidate
        n += 1


def check_name(folder, name, old=None):
    """Why this name can't be used here, or None."""
    name = name.strip()
    if not name:
        return "Type a name"
    if "/" in name:
        return "A name can't contain /"
    if name in (".", ".."):
        return "That name is reserved"
    if name != old and os.path.lexists(os.path.join(folder, name)):
        return f"“{name}” already exists here"
    return None


def rename(path, new):
    folder, old = os.path.split(path)
    error = check_name(folder, new, old)
    if error:
        return False, error
    target = os.path.join(folder, new.strip())
    if target == path:
        return True, path
    try:
        os.rename(path, target)
    except OSError as e:
        return False, e.strerror or str(e)
    return True, target


def new_folder(folder, name):
    error = check_name(folder, name)
    if error:
        return False, error
    target = os.path.join(folder, name.strip())
    try:
        os.mkdir(target)
    except OSError as e:
        return False, e.strerror or str(e)
    return True, target


def inside(child, parent):
    c, p = os.path.realpath(child), os.path.realpath(parent)
    return c == p or c.startswith(p.rstrip(os.sep) + os.sep)


def paste(paths, dest, move=False):
    """Copies (or moves) paths into dest; a name clash gets a new name, nothing is overwritten. (done, errors)."""
    done, errors = [], []
    for src in paths:
        name = os.path.basename(src.rstrip(os.sep))
        if not os.path.lexists(src):
            errors.append(f"{name} is gone")
            continue
        real_dir = os.path.isdir(src) and not os.path.islink(src)
        if real_dir and inside(dest, src):
            errors.append(f"Can't put {name} inside itself")
            continue
        if move and os.path.realpath(os.path.dirname(os.path.abspath(src))) == os.path.realpath(dest):
            done.append(src)                                     # moved to where it already is
            continue
        target = os.path.join(dest, unique_name(dest, name, copy=not move))
        try:
            if move:
                shutil.move(src, target)
            elif real_dir:
                shutil.copytree(src, target, symlinks=True)
            else:
                shutil.copy2(src, target, follow_symlinks=False)
            done.append(target)
        except (OSError, shutil.Error) as e:
            errors.append(f"{name}: {getattr(e, 'strerror', None) or e}")
    return done, errors


# ---------------------------------------------------------------- the Trash (freedesktop.org layout)

def trash_dir():
    return os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local", "share"), "Trash")


def trash_files():
    return os.path.join(trash_dir(), "files")


def trash_items():
    """[{name, path, original, deleted}], newest first."""
    info_dir = os.path.join(trash_dir(), "info")
    try:
        names = os.listdir(trash_files())
    except OSError:
        return []
    out = []
    for name in names:
        original, deleted = "", ""
        try:
            with open(os.path.join(info_dir, name + ".trashinfo"), encoding="utf-8") as f:
                for line in f:
                    if line.startswith("Path="):
                        original = urllib.parse.unquote(line[5:].strip())
                    elif line.startswith("DeletionDate="):
                        deleted = line[13:].strip()
        except OSError:
            pass
        out.append({"name": name, "path": os.path.join(trash_files(), name), "original": original, "deleted": deleted})
    return sorted(out, key=lambda i: i["deleted"], reverse=True)


def _remove(path):
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    else:
        os.remove(path)


def restore(name):
    """Puts a trashed item back where it was (a clash gets a new name)."""
    item = next((i for i in trash_items() if i["name"] == name), None)
    if item is None:
        return False, "It's no longer in the Trash"
    if not item["original"]:
        return False, f"Lennox doesn't know where {name} came from"
    folder = os.path.dirname(item["original"])
    try:
        os.makedirs(folder, exist_ok=True)
        target = os.path.join(folder, unique_name(folder, os.path.basename(item["original"])))
        shutil.move(item["path"], target)
    except (OSError, shutil.Error) as e:
        return False, f"{name}: {getattr(e, 'strerror', None) or e}"
    try:
        os.remove(os.path.join(trash_dir(), "info", name + ".trashinfo"))
    except OSError:
        pass
    return True, target


def delete_forever(path):
    try:
        _remove(path)
    except OSError as e:
        return False, e.strerror or str(e)
    if os.path.dirname(path) == trash_files():
        try:
            os.remove(os.path.join(trash_dir(), "info", os.path.basename(path) + ".trashinfo"))
        except OSError:
            pass
    return True, ""


def empty_trash():
    errors = [msg for ok, msg in (delete_forever(i["path"]) for i in trash_items()) if not ok]
    info_dir = os.path.join(trash_dir(), "info")
    for leftover in (os.listdir(info_dir) if os.path.isdir(info_dir) else []):
        try:
            os.remove(os.path.join(info_dir, leftover))
        except OSError:
            pass
    return not errors, errors


def thumb_path(uri, size="large"):
    """Where the shared thumbnail of a file lives (freedesktop.org thumbnail spec)."""
    cache = os.environ.get("XDG_CACHE_HOME") or os.path.join(HOME, ".cache")
    return os.path.join(cache, "thumbnails", size, hashlib.md5(uri.encode()).hexdigest() + ".png")


# ---------------------------------------------------------------- window

CSS = """
.sidebar {{ background: {surface_container_low}; padding: 20px 12px; }}
.side-title {{ font-size: 24px; font-weight: 900; margin: 0 10px 10px 10px; }}
list.side {{ background: none; }}
list.side > row {{ border-radius: 14px; padding: 8px 12px; color: {on_surface}; background: none; }}
list.side > row:hover {{ background: alpha({on_surface}, 0.06); }}
list.side > row:selected {{ background: {secondary_container}; color: {on_secondary_container}; }}
button.crumb {{ border-radius: 999px; padding: 4px 12px; background: none; color: {on_surface_variant}; border: none;
                box-shadow: none; font-weight: 600; }}
button.crumb:hover {{ background: alpha({on_surface}, 0.08); }}
button.crumb.last {{ color: {on_surface}; font-weight: 800; background: {surface_container_high}; }}
.crumb-sep {{ color: {outline}; }}
entry.find, searchentry.find {{ border-radius: 999px; min-height: 36px; background: {surface_container_high}; color: {on_surface};
                                 border: none; box-shadow: none; }}
menubutton.round > button {{ border-radius: 999px; padding: 8px; background: alpha({on_surface}, 0.06); color: {on_surface};
                             border: none; box-shadow: none; }}
gridview.files {{ background: none; padding: 6px 12px; }}
gridview.files > child {{ border-radius: 18px; padding: 10px 6px; color: {on_surface}; background: none; }}
gridview.files > child:hover {{ background: {surface_container}; }}
gridview.files > child:selected {{ background: {secondary_container}; color: {on_secondary_container}; }}
.file-name {{ font-size: 13px; }}
.status {{ color: {on_surface_variant}; font-size: 12px; padding: 8px 22px; }}
.prompt {{ background: {surface_container}; border-radius: 18px; padding: 10px 14px; margin: 0 18px 8px 18px; }}
.trashbar {{ background: {surface_container}; border-radius: 18px; padding: 10px 16px; margin: 0 18px 8px 18px; }}
popover.menu contents {{ background: {surface_container_high}; color: {on_surface}; border-radius: 16px; }}
"""
ATTRS = ("standard::name,standard::display-name,standard::icon,standard::type,standard::size,standard::content-type,"
         "standard::is-hidden,standard::is-backup,standard::is-symlink,time::modified,thumbnail::path")


def run_window(start=None, dry=False):
    """dry: record what would be opened or launched instead of doing it (tests)."""
    from concurrent.futures import ThreadPoolExecutor

    from . import appkit as K
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    gi.require_version("Pango", "1.0")
    from gi.repository import GdkPixbuf, Gio, Pango
    Gtk, GLib, Gdk = K.Gtk, K.GLib, K.Gdk
    pool = ThreadPoolExecutor(max_workers=2)
    cache_root = os.path.dirname(os.path.dirname(thumb_path("x")))

    def order(x):
        return Gtk.Ordering.SMALLER if x < 0 else Gtk.Ordering.LARGER if x > 0 else Gtk.Ordering.EQUAL

    def is_dir(info):
        return info.get_file_type() == Gio.FileType.DIRECTORY

    def mtime(info):
        t = info.get_modification_date_time()
        return t.to_unix() if t else 0

    def make_thumb(path, uri, stamp):
        """A 256 px preview (from the shared cache when it's fresh). Runs in a worker thread."""
        cached = thumb_path(uri)
        try:
            if os.path.exists(cached):
                pix = GdkPixbuf.Pixbuf.new_from_file(cached)
                if pix.get_option("tEXt::Thumb::MTime") == str(stamp):
                    return pix
            pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 256, 256, True)
            pix = pix.apply_embedded_orientation() or pix
            if not path.startswith(cache_root + os.sep):
                os.makedirs(os.path.dirname(cached), exist_ok=True)
                tmp = f"{cached}.{os.getpid()}.tmp"
                pix.savev(tmp, "png", ["tEXt::Thumb::URI", "tEXt::Thumb::MTime"], [uri, str(stamp)])
                os.replace(tmp, cached)
            return pix
        except (GLib.Error, OSError):
            return None

    class Files(Gtk.ApplicationWindow):
        def __init__(self, app, path):
            super().__init__(application=app, title="Files", default_width=1120, default_height=720)
            self.add_css_class("lennox-app")
            K.style(CSS)
            self.dry = dry
            self.calls = []
            self.path = None
            self.back_stack, self.forward_stack = [], []
            self.query = ""
            self.show_hidden = False
            self.sort_by = "name"
            self.clip = None                                     # ("copy" | "cut", [paths])
            self.thumbs = {}
            self.pending_select, self.pending_until = set(), 0.0
            self.prompt_cb = None
            self.in_trash = False
            self.drive_roots = {}

            self._actions()
            self.dirlist = Gtk.DirectoryList(attributes=ATTRS, monitored=True)
            self.filter = Gtk.CustomFilter.new(self._keep, None)
            self.sorter = Gtk.CustomSorter.new(self._compare, None)
            self.sorted = Gtk.SortListModel(model=Gtk.FilterListModel(model=self.dirlist, filter=self.filter),
                                            sorter=self.sorter)
            self.selection = Gtk.MultiSelection(model=self.sorted)
            factory = Gtk.SignalListItemFactory()
            factory.connect("setup", self._setup)
            factory.connect("bind", self._bind)
            self.grid = Gtk.GridView(model=self.selection, factory=factory, max_columns=14, min_columns=2,
                                     enable_rubberband=True, css_classes=["files"], vexpand=True)
            self.grid.connect("activate", lambda _g, pos: self.open_items([self.sorted.get_item(pos)]))
            self.sorted.connect("items-changed", self._changed)
            self.selection.connect("selection-changed", lambda *_: self._status())
            self.dirlist.connect("notify::loading", lambda *_: self._status())
            click = Gtk.GestureClick(button=3)
            click.connect("pressed", self._right_click)
            self.grid.add_controller(click)
            keys = Gtk.EventControllerKey()
            keys.connect("key-pressed", self._grid_key)
            self.grid.add_controller(keys)

            root = Gtk.Box()
            root.append(self._sidebar())
            main = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
            main.append(self._toolbar())
            main.append(self._prompt())
            self.trashbar = Gtk.Box(spacing=12, css_classes=["trashbar"])
            self.trashbar.append(Gtk.Label(label="Things you deleted. Right-click one to put it back.", xalign=0,
                                           hexpand=True, wrap=True))
            self.trashbar.append(K.pill("Empty the Trash", self.empty_trash_ask))
            main.append(self.trashbar)
            stack = Gtk.Overlay(vexpand=True)
            scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
            scroll.set_child(self.grid)
            stack.set_child(scroll)
            self.empty = K.empty("This folder is empty", "")
            self.empty.set_halign(Gtk.Align.CENTER)
            self.empty.set_valign(Gtk.Align.CENTER)
            self.empty_text = self.empty.get_first_child().get_next_sibling()
            stack.add_overlay(self.empty)
            main.append(stack)
            bar = Gtk.Box()
            self.status = Gtk.Label(xalign=0, hexpand=True, css_classes=["status"])
            self.free = Gtk.Label(xalign=1, css_classes=["status"])
            bar.append(self.status)
            bar.append(self.free)
            main.append(bar)
            root.append(main)
            self.toasts = K.Toasts(root)
            self.set_child(self.toasts.overlay)
            K.escape_closes(self, self._escape)
            self.search.set_key_capture_widget(self.grid)
            try:
                self.monitor = Gio.VolumeMonitor.get()
                for sig in ("mount-added", "mount-removed", "volume-added", "volume-removed"):
                    self.monitor.connect(sig, lambda *_: self._fill_drives())
            except Exception:                                    # noqa: BLE001 - no GIO volume support: /run/media only
                self.monitor = None
            self._fill_drives()
            self.go(path)
            self.grid.grab_focus()

        # ------------------------------------------------------------ parts
        def _sidebar(self):
            side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=["sidebar"])
            side.set_size_request(220, -1)
            side.append(Gtk.Label(label="Files", xalign=0, css_classes=["side-title"]))
            self.places = Gtk.ListBox(css_classes=["side"])
            for name, icon, path in places():
                self.places.append(self._side_row(name, icon, path))
            os.makedirs(trash_files(), exist_ok=True)
            self.places.append(self._side_row("Trash", "user-trash-symbolic", trash_files()))
            self.places.connect("row-activated", lambda _l, row: self.go(row.path))
            side.append(self.places)
            self.drives_label = Gtk.Label(label="DRIVES", xalign=0, css_classes=["section"])
            side.append(self.drives_label)
            self.drives = Gtk.ListBox(css_classes=["side"])
            self.drives.connect("row-activated", lambda _l, row: self._open_drive(row))
            side.append(self.drives)
            return side

        def _side_row(self, name, icon, path=None, eject=None):
            row = Gtk.ListBoxRow()
            box = Gtk.Box(spacing=12)
            box.append(Gtk.Image(icon_name=icon) if isinstance(icon, str) else Gtk.Image(gicon=icon))
            box.append(Gtk.Label(label=name, xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END))
            if eject is not None:
                box.append(K.round_button("media-eject-symbolic", lambda: self.eject(eject), f"Safely remove {name}"))
            row.set_child(box)
            row.path, row.name, row.volume = path, name, None
            return row

        def _toolbar(self):
            bar = Gtk.Box(spacing=8, margin_top=16, margin_bottom=10, margin_start=18, margin_end=18)
            self.back_button = K.round_button("go-previous-symbolic", self.back, "Back (Alt+Left)")
            self.forward_button = K.round_button("go-next-symbolic", self.forward, "Forward (Alt+Right)")
            self.up_button = K.round_button("go-up-symbolic", self.up, "Up a folder (Backspace)")
            for b in (self.back_button, self.forward_button, self.up_button):
                bar.append(b)
            self.crumbs = Gtk.Box(spacing=2, valign=Gtk.Align.CENTER)
            crumbs_scroll = Gtk.ScrolledWindow(vscrollbar_policy=Gtk.PolicyType.NEVER, hexpand=True,
                                               propagate_natural_height=True)
            crumbs_scroll.set_child(self.crumbs)
            bar.append(crumbs_scroll)
            self.search = Gtk.SearchEntry(placeholder_text="Search this folder", css_classes=["find"], width_chars=20,
                                          valign=Gtk.Align.CENTER)
            self.search.connect("search-changed", self._search_changed)
            self.search.connect("activate", lambda *_: self._open_first())
            bar.append(self.search)
            menu = Gio.Menu()
            first = Gio.Menu()
            first.append("New folder…", "win.new-folder")
            first.append("Open a terminal here", "win.terminal")
            first.append("Go to a path…", "win.location")
            menu.append_section(None, first)
            view = Gio.Menu()
            view.append("Show hidden files", "win.hidden")
            for label, key in (("Sort by name", "name"), ("Newest first", "modified"), ("Biggest first", "size")):
                view.append(label, f"win.sort::{key}")
            menu.append_section(None, view)
            if shutil.which("nautilus"):
                more = Gio.Menu()
                more.append("Open in GNOME Files", "win.nautilus")
                menu.append_section(None, more)
            bar.append(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, css_classes=["round"],
                                      tooltip_text="More", valign=Gtk.Align.CENTER))
            return bar

        def _prompt(self):
            box = Gtk.Box(spacing=10, css_classes=["prompt"])
            self.prompt_label = Gtk.Label(css_classes=["row-name"])
            self.prompt_entry = Gtk.Entry(css_classes=["field"], hexpand=True)
            self.prompt_entry.connect("activate", lambda *_: self._prompt_ok())
            self.prompt_spacer = Gtk.Box(hexpand=True)
            self.prompt_button = K.pill("OK", self._prompt_ok, primary=True)
            for w in (self.prompt_label, self.prompt_entry, self.prompt_spacer, self.prompt_button,
                      K.pill("Cancel", self.close_prompt)):
                box.append(w)
            self.prompt = Gtk.Revealer(child=box, transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
            return self.prompt

        def _actions(self):
            self.acts = {}
            for name, fn in (("open", self.open_selected), ("new-folder", self.new_folder_ask), ("rename", self.rename_ask),
                             ("copy", lambda: self.to_clip("copy")), ("cut", lambda: self.to_clip("cut")),
                             ("paste", self.paste_here), ("trash", self.trash_selected), ("restore", self.restore_selected),
                             ("delete-forever", self.delete_forever_ask), ("empty-trash", self.empty_trash_ask),
                             ("copy-path", self.copy_path), ("terminal", self.terminal_here), ("location", self.location_ask),
                             ("back", self.back), ("forward", self.forward), ("up", self.up),
                             ("select-all", lambda: self.selection.select_all()), ("refresh", self.refresh),
                             ("nautilus", lambda: self.launch(["nautilus", self.path]))):
                action = Gio.SimpleAction.new(name, None)
                action.connect("activate", lambda _a, _p, fn=fn: fn())
                self.add_action(action)
                self.acts[name] = action
            hidden = Gio.SimpleAction.new_stateful("hidden", None, GLib.Variant.new_boolean(False))
            hidden.connect("change-state", self._hidden_changed)
            self.add_action(hidden)
            sort = Gio.SimpleAction.new_stateful("sort", GLib.VariantType.new("s"), GLib.Variant.new_string("name"))
            sort.connect("change-state", self._sort_changed)
            self.add_action(sort)
            self.acts["hidden"], self.acts["sort"] = hidden, sort

        # ------------------------------------------------------------ the grid
        def _setup(self, _factory, item):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, halign=Gtk.Align.CENTER)
            box.set_size_request(112, -1)
            box.append(Gtk.Image(pixel_size=72))
            box.append(Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, lines=2, justify=Gtk.Justification.CENTER,
                                 ellipsize=Pango.EllipsizeMode.END, max_width_chars=14, width_chars=14,
                                 css_classes=["file-name"]))
            box.list_item = item
            item.set_child(box)

        def _bind(self, _factory, item):
            box, info = item.get_child(), item.get_item()
            image, label = box.get_first_child(), box.get_last_child()
            name = info.get_display_name()
            label.set_label(name)
            box.set_tooltip_text(name)
            box.set_opacity(0.6 if info.get_is_hidden() or info.get_is_backup() else 1.0)
            image.thumb_key = None
            icon = info.get_icon()
            if icon is not None:
                image.set_from_gicon(icon)
            else:
                image.set_from_icon_name("folder" if is_dir(info) else "text-x-generic")
            self._thumb(image, info)

        def _thumb(self, image, info):
            ctype = info.get_content_type() or ""
            gfile = info.get_attribute_object("standard::file")
            path = gfile.get_path() if gfile else None
            if not path or not ctype.startswith("image/") or info.get_size() > 80_000_000:
                return
            key = (path, mtime(info))
            image.thumb_key = key
            if key in self.thumbs:
                image.set_from_paintable(self.thumbs[key])
                return
            future = pool.submit(make_thumb, path, gfile.get_uri(), key[1])

            def show():
                pix = future.result()
                if pix is not None:
                    self.thumbs[key] = Gdk.Texture.new_for_pixbuf(pix)
                    if getattr(image, "thumb_key", None) == key:
                        image.set_from_paintable(self.thumbs[key])
                return False
            future.add_done_callback(lambda _f: GLib.idle_add(show, priority=GLib.PRIORITY_DEFAULT))

        def _keep(self, info, *_):
            if not self.show_hidden and (info.get_is_hidden() or info.get_is_backup()):
                return False
            return not self.query or self.query in info.get_display_name().casefold()

        def _compare(self, a, b, *_):
            da, db = is_dir(a), is_dir(b)
            if da != db:
                return order(-1 if da else 1)
            if self.sort_by == "modified" and mtime(a) != mtime(b):
                return order(-1 if mtime(a) > mtime(b) else 1)
            if self.sort_by == "size" and not da and a.get_size() != b.get_size():
                return order(-1 if a.get_size() > b.get_size() else 1)
            na, nb = natural(a.get_display_name()), natural(b.get_display_name())
            return order((na > nb) - (na < nb))

        def items(self):
            return [self.sorted.get_item(i) for i in range(self.sorted.get_n_items())]

        def names(self):
            return [i.get_display_name() for i in self.items()]

        def selected(self):
            bits = self.selection.get_selection()
            return [self.sorted.get_item(bits.get_nth(i)) for i in range(bits.get_size())]

        def selected_paths(self):
            return [self.path_of(i) for i in self.selected()]

        def path_of(self, info):
            gfile = info.get_attribute_object("standard::file")
            return gfile.get_path() if gfile else os.path.join(self.path, info.get_name())

        def select_names(self, names):
            """Selects these names as soon as they show up (new folders and pasted files appear a moment later,
            and a copied file is replaced once more when its date is set: it is selected again for 2 s)."""
            self.pending_select = set(names)
            self.pending_until = time.monotonic() + 2.0
            self._changed()

        def _changed(self, *_):
            if self.pending_select and time.monotonic() < self.pending_until:
                found = [i for i, info in enumerate(self.items()) if info.get_name() in self.pending_select]
                if found and not all(self.selection.is_selected(i) for i in found):
                    for n, pos in enumerate(found):
                        self.selection.select_item(pos, n == 0)
                    self.grid.scroll_to(found[0], Gtk.ListScrollFlags.FOCUS, None)
            elif self.pending_select:
                self.pending_select = set()
            self._status()

        def _status(self):
            n = self.sorted.get_n_items()
            text = f"{n} item{'s' if n != 1 else ''}"
            sel = self.selected()
            if sel:
                size = sum(i.get_size() for i in sel if not is_dir(i))
                text += f" · {len(sel)} selected" + (f" ({human_size(size)})" if size else "")
            self.status.set_label(text)
            free = free_space(self.path) if self.path else None
            self.free.set_label(f"{human_size(free)} free" if free is not None and not self.in_trash else "")
            error = self.dirlist.get_error()
            show_empty = not self.dirlist.is_loading() and n == 0
            self.empty.set_visible(show_empty)
            if show_empty:
                if error is not None:
                    title, line = "Can't open this folder", error.message
                elif self.query:
                    title, line = "Nothing matches", f"No name here has “{self.search.get_text()}” in it"
                elif self.in_trash:
                    title, line = "The Trash is empty", "Things you delete wait here until you empty it"
                else:
                    title, line = "This folder is empty", "Paste something here or make a new folder (Ctrl+Shift+N)"
                self.empty.title.set_label(title)
                self.empty_text.set_label(line)
            return False

        # ------------------------------------------------------------ navigation
        def go(self, path, record=True):
            path = os.path.abspath(os.path.expanduser(path or HOME))
            if not os.path.isdir(path):
                self.toasts.say(f"Can't find {path}")
                return False
            if record and self.path and path != self.path:
                self.back_stack.append(self.path)
                self.forward_stack.clear()
            self.path = path
            self.in_trash = os.path.realpath(path) == os.path.realpath(trash_files())
            self.pending_select = set()
            self.query = ""
            self.search.set_text("")
            self.close_prompt()
            self.dirlist.set_file(Gio.File.new_for_path(path))
            self.trashbar.set_visible(self.in_trash)
            self.back_button.set_sensitive(bool(self.back_stack))
            self.forward_button.set_sensitive(bool(self.forward_stack))
            self.up_button.set_sensitive(path != "/" and not self.in_trash)
            self.set_title("Trash" if self.in_trash else os.path.basename(path) or "Computer")
            self._crumbs()
            self._sync_sidebar()
            self._status()
            return True

        def _crumbs(self):
            K.clear(self.crumbs)
            path = self.path
            root_name, root = "Computer", "/"
            if self.in_trash:
                root_name, root = "Trash", path
            else:
                for drive_root, name in self.drive_roots.items():
                    if inside(path, drive_root):
                        root_name, root = name, drive_root
                        break
                else:
                    if inside(path, HOME):
                        root_name, root = "Home", HOME
            parts = [(root_name, root)]
            rest = os.path.relpath(path, root)
            if rest != ".":
                acc = root
                for seg in rest.split(os.sep):
                    acc = os.path.join(acc, seg)
                    parts.append((seg, acc))
            for i, (label, target) in enumerate(parts):
                if i:
                    self.crumbs.append(Gtk.Label(label="›", css_classes=["crumb-sep"]))
                b = Gtk.Button(label=label, css_classes=["crumb"] + (["last"] if i == len(parts) - 1 else []))
                b.connect("clicked", lambda _b, t=target: self.go(t))
                self.crumbs.append(b)

        def _sync_sidebar(self):
            for box in (self.places, self.drives):
                box.unselect_all()
                row = box.get_first_child()
                while row:
                    if getattr(row, "path", None) and os.path.realpath(row.path) == os.path.realpath(self.path):
                        box.select_row(row)
                    row = row.get_next_sibling()

        def back(self):
            if self.back_stack:
                self.forward_stack.append(self.path)
                self.go(self.back_stack.pop(), record=False)

        def forward(self):
            if self.forward_stack:
                self.back_stack.append(self.path)
                self.go(self.forward_stack.pop(), record=False)

        def up(self):
            parent = os.path.dirname(self.path)
            if not self.in_trash and parent != self.path:
                came_from = os.path.basename(self.path)
                if self.go(parent):
                    self.select_names([came_from])

        def refresh(self):
            self.dirlist.set_file(None)
            self.dirlist.set_file(Gio.File.new_for_path(self.path))

        def _search_changed(self, entry):
            self.query = entry.get_text().strip().casefold()
            self.filter.changed(Gtk.FilterChange.DIFFERENT)
            self._status()

        def _open_first(self):
            items = self.items()
            if items:
                self.open_items(items[:1])

        def _hidden_changed(self, action, value):
            action.set_state(value)
            self.show_hidden = value.get_boolean()
            self.filter.changed(Gtk.FilterChange.DIFFERENT)
            self._status()

        def _sort_changed(self, action, value):
            action.set_state(value)
            self.sort_by = value.get_string()
            self.sorter.changed(Gtk.SorterChange.DIFFERENT)

        # ------------------------------------------------------------ drives
        def _fill_drives(self):
            K.clear(self.drives)
            self.drive_roots = {}
            seen = set()
            if self.monitor is not None:
                for mount in self.monitor.get_mounts():
                    root = mount.get_root().get_path() if mount.get_root() else None
                    if mount.is_shadowed() or not root or not root.startswith(("/run/media/", "/media/", "/mnt/")):
                        continue
                    row = self._side_row(mount.get_name(), mount.get_symbolic_icon(), root, eject=mount)
                    self.drives.append(row)
                    self.drive_roots[root] = mount.get_name()
                    seen.add(root)
                for vol in self.monitor.get_volumes():
                    drive = vol.get_drive()
                    if vol.get_mount() is not None or not vol.can_mount() or (
                            drive is not None and not (drive.is_removable() or drive.is_media_removable())):
                        continue
                    row = self._side_row(vol.get_name(), vol.get_symbolic_icon())
                    row.volume = vol
                    self.drives.append(row)
            for name, path in media_dirs():
                if path not in seen:
                    self.drives.append(self._side_row(name, "drive-removable-media-symbolic", path))
                    self.drive_roots[path] = name
            has = self.drives.get_first_child() is not None
            self.drives_label.set_visible(has)
            self.drives.set_visible(has)
            return False

        def _open_drive(self, row):
            if row.path:
                self.go(row.path)
                return
            if row.volume is None:
                return
            self.toasts.say(f"Opening {row.name}…")

            def mounted(vol, result):
                try:
                    vol.mount_finish(result)
                except GLib.Error as e:
                    self.toasts.say(f"Couldn't open {row.name}: {e.message}")
                    return
                mount = vol.get_mount()
                if mount is not None and mount.get_root().get_path():
                    self._fill_drives()
                    self.go(mount.get_root().get_path())
            row.volume.mount(Gio.MountMountFlags.NONE, Gtk.MountOperation(parent=self), None, mounted)

        def eject(self, mount):
            name = mount.get_name()
            root = mount.get_root().get_path()
            if root and self.path and inside(self.path, root):
                self.go(HOME)

            def done(m, result):
                try:
                    (m.eject_with_operation_finish if m.can_eject() else m.unmount_with_operation_finish)(result)
                    self.toasts.say(f"{name} can be unplugged now")
                except GLib.Error as e:
                    self.toasts.say(f"{name} is still busy: {e.message}")
            op = Gtk.MountOperation(parent=self)
            if mount.can_eject():
                mount.eject_with_operation(Gio.MountUnmountFlags.NONE, op, None, done)
            else:
                mount.unmount_with_operation(Gio.MountUnmountFlags.NONE, op, None, done)

        # ------------------------------------------------------------ the prompt bar (rename, new folder, confirm)
        def ask(self, label, text, button, on_ok, entry=True, select_to=None):
            self.prompt_label.set_label(label)
            self.prompt_entry.set_visible(entry)
            self.prompt_spacer.set_visible(not entry)
            self.prompt_entry.set_text(text)
            self.prompt_button.set_label(button)
            self.prompt_cb = on_ok
            self.prompt.set_reveal_child(True)
            if entry:
                self.prompt_entry.grab_focus()
                self.prompt_entry.select_region(0, len(text) if select_to is None else select_to)
            else:
                self.prompt_button.grab_focus()

        def _prompt_ok(self):
            if self.prompt_cb is None:
                return
            error = self.prompt_cb(self.prompt_entry.get_text())
            if error:
                self.toasts.say(error)
            else:
                self.close_prompt()

        def close_prompt(self):
            was = self.prompt.get_reveal_child()
            self.prompt.set_reveal_child(False)
            self.prompt_cb = None
            if was:
                self.grid.grab_focus()
            return was

        def _escape(self):
            if self.close_prompt():
                return True
            if self.search.get_text():
                self.search.set_text("")
                return True
            return False

        # ------------------------------------------------------------ menus and keys
        def _menu(self, on_item):
            menu = Gio.Menu()
            sections = []
            if self.in_trash:
                sections = [[("Restore", "win.restore"), ("Delete forever", "win.delete-forever")]] if on_item else \
                    [[("Empty the Trash", "win.empty-trash")]]
            elif on_item:
                one = len(self.selected()) == 1
                sections = [[("Open", "win.open")],
                            [("Copy", "win.copy"), ("Cut", "win.cut")] + ([("Rename…", "win.rename")] if one else [])
                            + [("Copy path", "win.copy-path")],
                            [("Move to Trash", "win.trash")]]
            else:
                sections = [[("New folder…", "win.new-folder")] + ([("Paste", "win.paste")] if self.clip else [])
                            + [("Select all", "win.select-all")],
                            [("Open a terminal here", "win.terminal"), ("Show hidden files", "win.hidden")]]
            for section in sections:
                part = Gio.Menu()
                for label, action in section:
                    part.append(label, action)
                menu.append_section(None, part)
            return menu

        def _right_click(self, gesture, _n, x, y):
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            widget = self.grid.pick(x, y, Gtk.PickFlags.DEFAULT)
            item = None
            while widget is not None and widget is not self.grid:
                if hasattr(widget, "list_item"):
                    item = widget.list_item
                    break
                widget = widget.get_parent()
            if item is not None:
                if not self.selection.is_selected(item.get_position()):
                    self.selection.select_item(item.get_position(), True)
            else:
                self.selection.unselect_all()
            self.popup(self._menu(item is not None), x, y)

        def popup(self, menu, x, y):
            pop = Gtk.PopoverMenu.new_from_model(menu)
            pop.set_parent(self.grid)
            pop.set_has_arrow(False)
            rect = Gdk.Rectangle()
            rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
            pop.set_pointing_to(rect)
            pop.connect("closed", lambda p: GLib.idle_add(p.unparent))
            pop.popup()
            self.menu = pop

        def _grid_key(self, _c, keyval, _code, state):
            name = Gdk.keyval_name(keyval) or ""
            ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
            shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
            if name == "Delete":
                self.delete_forever_ask() if shift or self.in_trash else self.trash_selected()
            elif name == "F2":
                self.rename_ask()
            elif name == "BackSpace":
                self.up()
            elif ctrl and name.lower() in ("c", "x", "v"):
                {"c": lambda: self.to_clip("copy"), "x": lambda: self.to_clip("cut"), "v": self.paste_here}[name.lower()]()
            elif name == "Menu" or shift and name == "F10":
                self.popup(self._menu(bool(self.selected())), 60, 60)
            else:
                return False
            return True

        # ------------------------------------------------------------ actions
        def open_selected(self):
            self.open_items(self.selected())

        def open_items(self, infos):
            if not infos:
                return
            folders = [i for i in infos if is_dir(i)]
            if self.in_trash:
                self.toasts.say("Restore it first to open it")
                return
            if len(infos) == 1 and folders:
                self.go(self.path_of(folders[0]))
                return
            for info in infos:
                if not is_dir(info):
                    self.open_file(self.path_of(info))

        def open_file(self, path):
            self.calls.append(("open", path))
            if self.dry:
                return
            try:
                Gio.AppInfo.launch_default_for_uri(Gio.File.new_for_path(path).get_uri(), None)
            except GLib.Error:
                self.toasts.say(f"No app opens {os.path.basename(path)} yet. Install one in Lennox Settings > Apps.")

        def launch(self, argv, cwd=None):
            self.calls.append(("launch", argv, cwd))
            if self.dry:
                return
            bin_dir = os.path.join(HOME, ".local", "bin")
            env = [f"{k}={v}" for k, v in os.environ.items() if k != "PATH"] + [f"PATH={bin_dir}:{os.environ.get('PATH', '')}"]
            try:
                GLib.spawn_async(argv, envp=env, working_directory=cwd or self.path, flags=GLib.SpawnFlags.SEARCH_PATH_FROM_ENVP)
            except GLib.Error as e:
                self.toasts.say(f"Couldn't start {argv[0]}: {e.message}")

        def terminal_here(self):
            self.launch(["lennox-open", "terminal"], cwd=self.path)

        def new_folder_ask(self):
            if self.in_trash:
                return

            def ok(text):
                done, result = new_folder(self.path, text)
                if not done:
                    return result
                self.select_names([os.path.basename(result)])
                return None
            name = unique_name(self.path, "New folder")
            self.ask("New folder", name, "Create", ok)

        def rename_ask(self):
            sel = self.selected()
            if len(sel) != 1 or self.in_trash:
                return
            path = self.path_of(sel[0])
            old = os.path.basename(path)

            def ok(text):
                done, result = rename(path, text)
                if not done:
                    return result
                self.select_names([os.path.basename(result)])
                return None
            stem = len(old) if is_dir(sel[0]) else len(split_ext(old)[0])
            self.ask("Rename", old, "Rename", ok, select_to=stem)

        def location_ask(self):
            self.ask("Go to", self.path, "Go", lambda text: None if self.go(text.strip()) else f"Can't find {text}")

        def to_clip(self, mode):
            paths = self.selected_paths()
            if not paths or self.in_trash:
                return
            self.clip = (mode, paths)
            n = len(paths)
            what = os.path.basename(paths[0]) if n == 1 else f"{n} items"
            self.toasts.say(f"{'Copied' if mode == 'copy' else 'Cut'} {what}. Paste it anywhere with Ctrl+V")
            uris = "".join(Gio.File.new_for_path(p).get_uri() + "\r\n" for p in paths)
            try:
                provider = Gdk.ContentProvider.new_union([
                    Gdk.ContentProvider.new_for_bytes("text/uri-list", GLib.Bytes.new(uris.encode())),
                    Gdk.ContentProvider.new_for_value("\n".join(paths))])
                self.get_clipboard().set_content(provider)
            except (TypeError, GLib.Error):
                pass

        def copy_path(self):
            paths = self.selected_paths() or [self.path]
            self.get_clipboard().set("\n".join(paths))
            self.toasts.say("Path copied")

        def paste_here(self):
            if self.in_trash:
                return
            if not self.clip:
                self.toasts.say("Copy or cut something first")
                return
            mode, paths = self.clip
            move = mode == "cut"
            dest = self.path
            self.toasts.say(f"{'Moving' if move else 'Copying'} {len(paths)} item{'s' if len(paths) != 1 else ''}…", 60)

            def done(result):
                finished, errors = result
                if move:
                    self.clip = None
                self.select_names([os.path.basename(p) for p in finished if os.path.dirname(p) == dest])
                if errors:
                    self.toasts.say(errors[0] + (f" (and {len(errors) - 1} more)" if len(errors) > 1 else ""), 5)
                else:
                    self.toasts.say(f"{'Moved' if move else 'Pasted'} {len(finished)} item{'s' if len(finished) != 1 else ''}")
            K.background(lambda: paste(paths, dest, move), done)

        def trash_selected(self):
            paths = self.selected_paths()
            if not paths or self.in_trash:
                return

            def work():
                errors = []
                for p in paths:
                    try:
                        Gio.File.new_for_path(p).trash(None)
                    except GLib.Error as e:
                        errors.append(e.message)
                return errors

            def done(errors):
                n = len(paths) - len(errors)
                self.toasts.say(errors[0] if errors else
                                f"Moved {os.path.basename(paths[0]) if n == 1 else f'{n} items'} to the Trash")
            K.background(work, done)

        def restore_selected(self):
            names = [os.path.basename(p) for p in self.selected_paths()]
            if not names:
                return
            results = [restore(n) for n in names]
            bad = [msg for ok, msg in results if not ok]
            good = len(results) - len(bad)
            self.toasts.say(bad[0] if bad else f"Put back {good} item{'s' if good != 1 else ''}")

        def delete_forever_ask(self):
            paths = self.selected_paths()
            if not paths:
                return
            n = len(paths)

            def ok(_text):
                errors = [msg for done, msg in (delete_forever(p) for p in paths) if not done]
                self.toasts.say(errors[0] if errors else f"Deleted {n} item{'s' if n != 1 else ''} forever")
                return None
            what = os.path.basename(paths[0]) if n == 1 else f"{n} items"
            self.ask(f"Delete {what} forever? This can't be undone.", "", "Delete", ok, entry=False)

        def empty_trash_ask(self):
            count = len(trash_items())
            if not count:
                self.toasts.say("The Trash is already empty")
                return

            def ok(_text):
                done, errors = empty_trash()
                self.toasts.say("The Trash is empty" if done else errors[0])
                return None
            self.ask(f"Delete all {count} item{'s' if count != 1 else ''} in the Trash forever?", "", "Empty", ok,
                     entry=False)

    app = Gtk.Application(application_id="dev.lennox.Files", flags=Gio.ApplicationFlags.NON_UNIQUE)
    holder = {}

    def activate(a):
        for action, keys in (("win.back", ["<Alt>Left"]), ("win.forward", ["<Alt>Right"]), ("win.up", ["<Alt>Up"]),
                             ("win.hidden", ["<Control>h"]), ("win.location", ["<Control>l"]),
                             ("win.new-folder", ["<Control><Shift>n"]), ("win.refresh", ["F5"])):
            a.set_accels_for_action(action, keys)
        holder["win"] = Files(a, start or HOME)
        holder["win"].present()

    app.connect("activate", activate)
    return app, holder


def start_path(arg):
    if not arg:
        return HOME
    if arg == "--trash":
        return trash_files()
    if arg.startswith("file://"):
        arg = urllib.parse.unquote(urllib.parse.urlparse(arg).path)
    arg = os.path.abspath(os.path.expanduser(arg))
    return arg if os.path.isdir(arg) else os.path.dirname(arg)


def main(argv):
    if len(argv) > 1 and argv[1] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    app, _holder = run_window(start_path(argv[1] if len(argv) > 1 else ""))
    return app.run([])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
