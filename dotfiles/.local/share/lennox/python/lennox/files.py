"""Files: the Lennox file manager, in your colors.

    lennox-files [FOLDER]     open a window (your home folder if none)
    lennox-files --trash      open the Trash

Your places, pinned folders and USB drives on the left; double-click or Enter opens; right-click for
Open with, copy, cut, paste, duplicate, rename, zip and unzip, pin, trash and Properties. Drag files onto
a folder, the sidebar or another app. Copy and paste work with every other app (GNOME Files, Dolphin,
the browser); pasting a picture or text makes a file. Big copies show progress and can be cancelled.
Typing searches the folder. Ctrl+C/X/V, Delete, F2, Ctrl+H hidden files, Ctrl+L go to a path,
Ctrl+N new window, Ctrl+W close. Esc clears the search and the selection (it never closes the window).
Photos get previews, shared with other apps in ~/.cache/thumbnails.
"""

import functools
import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.parse
import zipfile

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


class Cancelled(Exception):
    pass


def tree_size(paths):
    """(bytes, files) under these paths, without following links."""
    total = count = 0
    for top in paths:
        stack = [top]
        while stack:
            path = stack.pop()
            try:
                st = os.lstat(path)
            except OSError:
                continue
            if stat.S_ISDIR(st.st_mode):
                try:
                    stack += [e.path for e in os.scandir(path)]
                except OSError:
                    pass
            else:
                total += st.st_size if stat.S_ISREG(st.st_mode) else 0
                count += 1
    return total, count


def _copy_file(src, dst, tick, cancel):
    if not stat.S_ISREG(os.stat(src).st_mode):
        raise OSError(f"{os.path.basename(src)} is a special file (not copied)")
    try:
        with open(src, "rb") as fi, open(dst, "xb") as fo:
            while True:
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                chunk = fi.read(1 << 20)
                if not chunk:
                    break
                fo.write(chunk)
                tick(len(chunk))
    except BaseException:
        try:
            os.remove(dst)                                       # never leave half a file behind
        except OSError:
            pass
        raise
    try:
        shutil.copystat(src, dst)
    except OSError:
        pass


def _copy_any(src, dst, tick, cancel):
    if os.path.islink(src):
        os.symlink(os.readlink(src), dst)
    elif os.path.isdir(src):
        os.mkdir(dst)
        for entry in sorted(os.scandir(src), key=lambda e: e.name):
            _copy_any(entry.path, os.path.join(dst, entry.name), tick, cancel)
        try:
            shutil.copystat(src, dst, follow_symlinks=False)
        except OSError:
            pass
    else:
        _copy_file(src, dst, tick, cancel)


def transfer(paths, dest, move=False, progress=None, cancel=None):
    """Copies (or moves) paths into dest; a name clash gets a new name, nothing is overwritten.

    A move on the same drive is instant; to another drive it is a copy, then the original goes.
    progress(done_bytes, total_bytes) is called as it goes; cancel is a threading.Event.
    Returns (done, errors, cancelled)."""
    done, errors, todo = [], [], []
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
        todo.append(src)
    try:
        dest_dev = os.stat(dest).st_dev
    except OSError as e:
        return done, errors + [f"Can't open {dest}: {e.strerror or e}"], False
    same = {}
    for src in todo:
        try:
            same[src] = move and os.lstat(src).st_dev == dest_dev
        except OSError:
            same[src] = False
    total = tree_size([src for src in todo if not same[src]])[0]
    copied = [0]

    def tick(n):
        copied[0] += n
        if progress:
            progress(copied[0], total)

    for src in todo:
        if cancel is not None and cancel.is_set():
            return done, errors, True
        name = os.path.basename(src.rstrip(os.sep))
        target = os.path.join(dest, unique_name(dest, name, copy=not move))
        try:
            if same[src]:
                os.rename(src, target)
            else:
                _copy_any(src, target, tick, cancel)
                if move:
                    _remove(src)
            done.append(target)
        except Cancelled:
            if os.path.lexists(target) and not same[src]:
                try:
                    _remove(target)                              # the half-copied folder goes too
                except OSError:
                    pass
            return done, errors, True
        except (OSError, shutil.Error) as e:
            errors.append(f"{name}: {getattr(e, 'strerror', None) or e}")
    return done, errors, False


def paste(paths, dest, move=False):
    """Copies (or moves) paths into dest without progress. (done, errors)."""
    done, errors, _cancelled = transfer(paths, dest, move)
    return done, errors


# ---------------------------------------------------------------- the clipboard (shared with every other app)

def parse_copied(text):
    """Files on the clipboard: GNOME's "copy|cut" + URIs, a text/uri-list, or plain paths. (mode, [paths]);
    no paths when it is ordinary text."""
    lines = [ln.strip() for ln in text.replace("\r", "").split("\n") if ln.strip() and not ln.startswith("#")]
    mode = "copy"
    if lines and lines[0] in ("copy", "cut"):
        mode, lines = lines[0], lines[1:]
    paths = []
    for line in lines:
        if line.startswith("file://"):
            paths.append(urllib.parse.unquote(urllib.parse.urlparse(line).path))
        elif line.startswith("/") and os.path.lexists(line):
            paths.append(line)
        else:
            return mode, []
    return mode, paths


def copied_files_bytes(mode, paths):
    """What GNOME Files and others read to know copy or cut (x-special/gnome-copied-files)."""
    return (mode + "\n" + "\n".join("file://" + urllib.parse.quote(p) for p in paths)).encode()


# ---------------------------------------------------------------- zip and unzip

ARCHIVES = (".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst", ".tgz", ".tbz2", ".txz", ".tzst", ".zip", ".tar", ".7z", ".rar")


def archive_kind(name):
    low = name.lower()
    return next((ext for ext in ARCHIVES if low.endswith(ext)), None)


def compress(paths, folder):
    """Puts the paths in one .zip next to them. Returns its path."""
    name = os.path.basename(paths[0].rstrip(os.sep)) if len(paths) == 1 else "Archive"
    if len(paths) == 1 and not os.path.isdir(paths[0]):
        name = split_ext(name)[0]
    target = os.path.join(folder, unique_name(folder, name + ".zip"))
    try:
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
            for top in paths:
                base = os.path.dirname(top.rstrip(os.sep))
                if os.path.isdir(top) and not os.path.islink(top):
                    for root, dirs, files in os.walk(top):
                        dirs.sort()
                        z.write(root, os.path.relpath(root, base))
                        for f in sorted(files):
                            full = os.path.join(root, f)
                            if os.path.isfile(full) and not os.path.islink(full):
                                z.write(full, os.path.relpath(full, base))
                else:
                    z.write(top, os.path.basename(top))
    except BaseException:
        try:
            os.remove(target)
        except OSError:
            pass
        raise
    return target


def extract(archive, folder):
    """Unpacks next to the archive. One folder (or file) inside comes out as it is; several go into a folder
    named after the archive. Returns what was made."""
    kind = archive_kind(os.path.basename(archive)) or ""
    stem = os.path.basename(archive)[:-len(kind)] if kind else os.path.basename(archive)
    tmp = tempfile.mkdtemp(prefix=".unpacking-", dir=folder)
    try:
        if kind == ".zip":
            with zipfile.ZipFile(archive) as z:
                if any(i.flag_bits & 0x1 for i in z.infolist()):
                    raise OSError("It's protected with a password")
                z.extractall(tmp)                                # zipfile drops ../ and absolute paths
        elif kind in (".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz"):
            with tarfile.open(archive) as t:
                t.extractall(tmp, filter="data")                 # nothing outside the folder, no device files
        elif shutil.which("bsdtar"):                             # 7z, rar, zstd: libarchive (pacman's own)
            p = subprocess.run(["bsdtar", "-xf", archive, "-C", tmp], capture_output=True, text=True,
                               stdin=subprocess.DEVNULL, check=False)
            if p.returncode != 0:
                raise OSError(p.stderr.strip().splitlines()[-1] if p.stderr.strip() else "bsdtar failed")
        else:
            raise OSError("Lennox can't open this kind of archive")
        inside_ = os.listdir(tmp)
        if len(inside_) == 1:
            target = os.path.join(folder, unique_name(folder, inside_[0]))
            os.rename(os.path.join(tmp, inside_[0]), target)
            os.rmdir(tmp)
        else:
            target = os.path.join(folder, unique_name(folder, stem or "Unpacked"))
            os.rename(tmp, target)
        return target
    except (zipfile.BadZipFile, tarfile.TarError, EOFError) as e:
        shutil.rmtree(tmp, ignore_errors=True)
        raise OSError(f"The archive is damaged ({e})") from e
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


# ---------------------------------------------------------------- pinned folders (shared with GTK apps)

def bookmarks_file():
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(HOME, ".config"), "gtk-3.0", "bookmarks")


def bookmarks():
    """[(name, path)] of the folders pinned to the sidebar (the same list GNOME Files uses)."""
    out = []
    try:
        with open(bookmarks_file(), encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return out
    for line in lines:
        uri, _sep, label = line.strip().partition(" ")
        if uri.startswith("file://"):
            path = urllib.parse.unquote(urllib.parse.urlparse(uri).path)
            if os.path.isdir(path):
                out.append((label or os.path.basename(path.rstrip(os.sep)) or path, path))
    return out


def _bookmark_lines():
    try:
        with open(bookmarks_file(), encoding="utf-8") as f:
            return f.read().splitlines()
    except OSError:
        return []


def _bookmark_path(line):
    uri = line.strip().partition(" ")[0]
    return urllib.parse.unquote(urllib.parse.urlparse(uri).path) if uri.startswith("file://") else None


def pin(path):
    lines = _bookmark_lines()
    if any(_bookmark_path(ln) == path for ln in lines):
        return False
    os.makedirs(os.path.dirname(bookmarks_file()), exist_ok=True)
    with open(bookmarks_file(), "w", encoding="utf-8") as f:
        f.write("\n".join(lines + ["file://" + urllib.parse.quote(path)]) + "\n")
    return True


def unpin(path):
    lines = _bookmark_lines()
    keep = [ln for ln in lines if _bookmark_path(ln) != path]
    if len(keep) != len(lines):
        with open(bookmarks_file(), "w", encoding="utf-8") as f:
            f.write("\n".join(keep) + ("\n" if keep else ""))
    return len(keep) != len(lines)


def new_file(folder, name):
    """An empty file (a new text file). (done, path or error)."""
    error = check_name(folder, name)
    if error:
        return False, error
    path = os.path.join(folder, name)
    try:
        with open(path, "x", encoding="utf-8"):
            pass
    except OSError as e:
        return False, e.strerror or str(e)
    return True, path


def permissions(mode):
    """rwxr-xr-x"""
    return "".join(ch if mode & bit else "-" for ch, bit in zip("rwxrwxrwx", (0o400, 0o200, 0o100, 0o40, 0o20, 0o10, 0o4, 0o2, 0o1)))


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
.jobbar {{ background: {surface_container}; border-radius: 18px; padding: 10px 16px; margin: 0 18px 8px 18px; }}
.jobbar progressbar trough {{ min-height: 8px; border-radius: 999px; background: alpha({on_surface}, 0.10); }}
.jobbar progressbar progress {{ min-height: 8px; border-radius: 999px; background: {primary}; }}
.drop-into {{ background: alpha({primary}, 0.22); border-radius: 18px; }}
list.side > row:drop(active) {{ background: alpha({primary}, 0.22); box-shadow: none; }}
gridview.files:drop(active) {{ box-shadow: none; }}
.props {{ padding: 22px; }}
.props .key {{ color: {on_surface_variant}; }}
.props .big {{ font-size: 18px; font-weight: 800; }}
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
    gi.require_version("Graphene", "1.0")
    from gi.repository import GdkPixbuf, Gio, GObject, Graphene, Pango
    Gtk, GLib, Gdk = K.Gtk, K.GLib, K.Gdk
    BOTH = Gdk.DragAction.COPY | Gdk.DragAction.MOVE
    pool = ThreadPoolExecutor(max_workers=2)
    cache_root = os.path.dirname(os.path.dirname(thumb_path("x")))

    nat = functools.lru_cache(maxsize=50_000)(natural)          # sorting compares each name many times

    def order(x):
        return Gtk.Ordering.SMALLER if x < 0 else Gtk.Ordering.LARGER if x > 0 else Gtk.Ordering.EQUAL

    def is_dir(info):
        return info.get_file_type() == Gio.FileType.DIRECTORY

    def kind(info):
        """The file's type; an empty file goes by its name (a new .txt is a text file, not "empty")."""
        ctype = info.get_content_type() or "application/octet-stream"
        if ctype in ("application/x-zerosize", "application/octet-stream"):
            guess, _uncertain = Gio.content_type_guess(info.get_name(), None)
            if guess and guess not in ("application/x-zerosize", "application/octet-stream"):
                return guess
        return ctype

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

    class Folder:
        """The files in one folder, kept up to date as they change.

        GTK's own Gtk.DirectoryList (4.14) stops updating for good once any app saves a file the safe way
        (write a temp file, rename it over): its look-up of the vanished temp file fails, and from then on
        pasted or downloaded files never show up. This one shrugs that off."""

        def __init__(self, on_change):
            self.store = Gio.ListStore(item_type=Gio.FileInfo)
            self.on_change = on_change
            self.dir, self.loading, self.error = None, False, None
            self.by_name, self.pending = {}, set()
            self.monitor, self.cancel, self.flush_id = None, None, 0

        def is_loading(self):
            return self.loading

        def get_error(self):
            return self.error

        def get_file(self):
            return self.dir

        def set_file(self, gfile):
            if self.cancel is not None:
                self.cancel.cancel()
            if self.monitor is not None:
                self.monitor.cancel()
                self.monitor = None
            if self.flush_id:
                GLib.source_remove(self.flush_id)
                self.flush_id = 0
            self.pending.clear()
            self.by_name, self.error, self.dir = {}, None, gfile
            self.store.remove_all()
            self.loading = gfile is not None
            if gfile is not None:
                self.cancel = cancel = Gio.Cancellable()
                try:                                             # watch first, so nothing slips by while listing
                    self.monitor = gfile.monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
                    self.monitor.connect("changed", self._event)
                except GLib.Error:
                    self.monitor = None
                gfile.enumerate_children_async(ATTRS, Gio.FileQueryInfoFlags.NONE, GLib.PRIORITY_DEFAULT, cancel,
                                               self._opened, cancel)
            self.on_change()

        def _opened(self, gfile, result, cancel):
            try:
                en = gfile.enumerate_children_finish(result)
            except GLib.Error as e:
                if not cancel.is_cancelled():
                    self.error, self.loading = e, False
                    self.on_change()
                return
            en.next_files_async(256, GLib.PRIORITY_DEFAULT, cancel, self._batch, cancel)

        def _batch(self, en, result, cancel):
            try:
                infos = en.next_files_finish(result)
            except GLib.Error as e:
                if cancel.is_cancelled():
                    return
                self.error, infos = e, []
            if cancel.is_cancelled():
                return
            if not infos:
                self.loading = False
                en.close_async(GLib.PRIORITY_DEFAULT, None, None)
                self.on_change()
                return
            fresh = []
            for info in infos:
                info.set_attribute_object("standard::file", en.get_child(info))
                if info.get_name() in self.by_name:
                    self._put(info)
                else:
                    self.by_name[info.get_name()] = info
                    fresh.append(info)
            self.store.splice(self.store.get_n_items(), 0, fresh)
            en.next_files_async(256, GLib.PRIORITY_DEFAULT, cancel, self._batch, cancel)

        def _event(self, _monitor, gfile, other, event):
            E = Gio.FileMonitorEvent
            if self.dir is not None and gfile.equal(self.dir):
                if event in (E.DELETED, E.MOVED_OUT):
                    self.error = GLib.Error("This folder was deleted or moved")
                    self.on_change()
                return
            if event in (E.DELETED, E.MOVED_OUT, E.UNMOUNTED):
                self.pending.discard(gfile.get_basename())
                self._gone(gfile.get_basename())
            elif event == E.RENAMED:
                self._gone(gfile.get_basename())
                if other is not None and other.get_parent() is not None and other.get_parent().equal(self.dir):
                    self._later(other.get_basename())
            elif event in (E.CREATED, E.MOVED_IN, E.CHANGES_DONE_HINT, E.ATTRIBUTE_CHANGED):
                self._later(gfile.get_basename())                # E.CHANGED: wait for the "done" hint

        def _later(self, name):
            self.pending.add(name)
            if not self.flush_id:
                self.flush_id = GLib.timeout_add(60, self._flush)

        def _flush(self):
            self.flush_id = 0
            names, self.pending = self.pending, set()
            for name in names:
                child = self.dir.get_child(name)
                child.query_info_async(ATTRS, Gio.FileQueryInfoFlags.NONE, GLib.PRIORITY_DEFAULT, self.cancel,
                                       self._queried, (self.cancel, name))
            return False

        def _queried(self, child, result, data):
            cancel, name = data
            if cancel.is_cancelled():
                return
            try:
                info = child.query_info_finish(result)
            except GLib.Error:                                   # a temp file that's gone already: fine
                self._gone(name)
                return
            info.set_attribute_object("standard::file", child)
            if name in self.by_name:
                self._put(info)
            else:
                self.by_name[name] = info
                self.store.append(info)
            self.on_change()

        def _put(self, info):
            found, pos = self.store.find(self.by_name[info.get_name()])
            self.by_name[info.get_name()] = info
            if found:
                self.store.splice(pos, 1, [info])

        def _gone(self, name):
            old = self.by_name.pop(name, None)
            if old is not None:
                found, pos = self.store.find(old)
                if found:
                    self.store.remove(pos)
                self.on_change()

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
            self.clip = None                                     # ("copy" | "cut", [paths]) copied in this window
            self.job = None                                      # the copy or move that's running (a cancel Event)
            self.dragging = None                                 # paths being dragged out of this window
            self.drop_box = None
            self.menu = None
            self.drop_hover = None
            self.clip_provider = None
            self.close_after_job = False
            self.props_window = None
            self.opens_with = None
            self.thumbs = {}
            self.pending_select, self.pending_until = set(), 0.0
            self.prompt_cb = None
            self.in_trash = False
            self.drive_roots = {}

            self._actions()
            self.dirlist = Folder(lambda: self._status() if hasattr(self, "status") else None)
            self.filter = Gtk.CustomFilter.new(self._keep, None)
            self.sorter = Gtk.CustomSorter.new(self._compare, None)
            self.sorted = Gtk.SortListModel(model=Gtk.FilterListModel(model=self.dirlist.store, filter=self.filter),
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
            click = Gtk.GestureClick(button=3)
            click.connect("pressed", self._right_click)
            self.grid.add_controller(click)
            blank = Gtk.GestureClick(button=1, propagation_phase=Gtk.PropagationPhase.CAPTURE)
            blank.connect("pressed", self._left_click)
            self.grid.add_controller(blank)
            drop = Gtk.DropTarget.new(Gdk.FileList, BOTH)
            drop.connect("motion", lambda t, x, y: self._drop_motion(t, self._dest_at(x, y)))
            drop.connect("leave", lambda _t: self._drop_mark(None))
            drop.connect("drop", lambda t, value, x, y: self._dropped(t, value, self._dest_at(x, y)))
            self.grid.add_controller(drop)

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
            main.append(self._jobbar())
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
            self._keys()
            typing = Gtk.EventControllerKey()                    # typing on the files searches (any language)
            typing.connect("key-pressed", self._type_to_search)
            self.grid.add_controller(typing)
            self.search.connect("stop-search", lambda *_: self._escape())
            self.clipboard = self.get_clipboard()
            self.clipboard.connect("changed", self._clipboard_changed)
            self.connect("close-request", self._closing)
            try:
                self.monitor = Gio.VolumeMonitor.get()
                for sig in ("mount-added", "mount-removed", "volume-added", "volume-removed"):
                    self.monitor.connect(sig, lambda *_: self._fill_drives())
            except Exception:                                    # noqa: BLE001 - no GIO volume support: /run/media only
                self.monitor = None
            self._fill_drives()
            self._fill_pinned()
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
            self.pinned_label = Gtk.Label(label="PINNED", xalign=0, css_classes=["section"])
            side.append(self.pinned_label)
            self.pinned = Gtk.ListBox(css_classes=["side"])
            self.pinned.connect("row-activated", lambda _l, row: self.go(row.path))
            side.append(self.pinned)
            self.drives_label = Gtk.Label(label="DRIVES", xalign=0, css_classes=["section"])
            side.append(self.drives_label)
            self.drives = Gtk.ListBox(css_classes=["side"])
            self.drives.connect("row-activated", lambda _l, row: self._open_drive(row))
            side.append(self.drives)
            return side

        def _side_row(self, name, icon, path=None, eject=None, unpin_button=False):
            row = Gtk.ListBoxRow()
            box = Gtk.Box(spacing=12)
            box.append(Gtk.Image(icon_name=icon) if isinstance(icon, str) else Gtk.Image(gicon=icon))
            box.append(Gtk.Label(label=name, xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END))
            if eject is not None:
                box.append(K.round_button("media-eject-symbolic", lambda: self.eject(eject), f"Safely remove {name}"))
            if unpin_button:
                box.append(K.round_button("window-close-symbolic", lambda: self.unpin_path(path), f"Unpin {name}"))
            row.set_child(box)
            row.path, row.name, row.volume = path, name, None
            if path:
                drop = Gtk.DropTarget.new(Gdk.FileList, BOTH)
                drop.connect("motion", lambda t, _x, _y: self._drop_motion(t, row.path, mark=False))
                drop.connect("drop", lambda t, value, _x, _y: self._dropped(t, value, row.path))
                row.add_controller(drop)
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
            first.append("New text file…", "win.new-file")
            first.append("New window", "win.new-window")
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

        def _jobbar(self):
            box = Gtk.Box(spacing=12, css_classes=["jobbar"])
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True, valign=Gtk.Align.CENTER)
            self.job_label = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE, css_classes=["row-name"])
            self.job_progress = Gtk.ProgressBar()
            text.append(self.job_label)
            text.append(self.job_progress)
            box.append(text)
            box.append(K.pill("Cancel", self.cancel_job))
            self.jobs = Gtk.Revealer(child=box, transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
            return self.jobs

        def _keys(self):
            """Keys work on every keyboard layout (Arabic too): GTK matches shortcuts by the key, not the letter.
            They live on the window and run only if the focused widget didn't use the key, so Ctrl+C in the
            search box or the rename box still copies text."""
            keys = Gtk.ShortcutController(propagation_phase=Gtk.PropagationPhase.BUBBLE)
            for trigger, action in (("<Control>c", "copy"), ("<Control>x", "cut"), ("<Control>v", "paste"),
                                    ("Delete|KP_Delete", "delete-key"), ("<Shift>Delete|<Shift>KP_Delete", "delete-forever"),
                                    ("F2", "rename"), ("BackSpace", "up"), ("Menu|<Shift>F10", "menu"),
                                    ("<Alt>Return", "properties"), ("<Control>d", "duplicate"), ("Escape", "escape")):
                keys.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string(trigger),
                                                   Gtk.NamedAction.new("win." + action)))
            self.add_controller(keys)
            mouse = Gtk.GestureClick(button=0)                   # the side buttons on a mouse: back and forward
            mouse.connect("pressed", lambda g, *_: self.back() if g.get_current_button() == 8 else
                          self.forward() if g.get_current_button() == 9 else None)
            self.add_controller(mouse)

        def _actions(self):
            self.acts = {}
            for name, fn in (("open", self.open_selected), ("new-folder", self.new_folder_ask), ("rename", self.rename_ask),
                             ("copy", lambda: self.to_clip("copy")), ("cut", lambda: self.to_clip("cut")),
                             ("paste", self.paste_here), ("paste-into", self.paste_into),
                             ("trash", self.trash_selected), ("restore", self.restore_selected),
                             ("delete-key", self.delete_key), ("delete-forever", self.delete_forever_ask),
                             ("empty-trash", self.empty_trash_ask),
                             ("copy-path", self.copy_path), ("terminal", self.terminal_here), ("location", self.location_ask),
                             ("back", self.back), ("forward", self.forward), ("up", self.up),
                             ("select-all", lambda: self.selection.select_all()), ("refresh", self.refresh),
                             ("nautilus", lambda: self.launch(["nautilus", self.path])),
                             ("new-file", self.new_file_ask), ("duplicate", self.duplicate), ("compress", self.compress_selected),
                             ("extract", self.extract_selected), ("pin", self.pin_selected), ("unpin", self.unpin_selected),
                             ("properties", self.properties), ("new-window", self.new_window), ("open-window", self.open_window),
                             ("find", self.find), ("close", self.close), ("menu", self.menu_key), ("escape", self._escape)):
                action = Gio.SimpleAction.new(name, None)
                action.connect("activate", lambda _a, _p, fn=fn: fn())
                self.add_action(action)
                self.acts[name] = action
            open_with = Gio.SimpleAction.new("open-with", GLib.VariantType.new("s"))
            open_with.connect("activate", lambda _a, value: self.open_with(value.get_string()))
            self.add_action(open_with)
            self.acts["open-with"] = open_with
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
            drag = Gtk.DragSource(actions=BOTH)
            drag.connect("prepare", lambda _s, _x, _y: self._drag_prepare(box))
            drag.connect("drag-begin", lambda s, _d: s.set_icon(Gtk.WidgetPaintable.new(box.get_first_child()), 36, 36))
            drag.connect("drag-end", lambda *_: setattr(self, "dragging", None))
            box.add_controller(drag)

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
            na, nb = nat(a.get_display_name()), nat(b.get_display_name())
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
            for box in (self.places, self.pinned, self.drives):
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

        def _type_to_search(self, _c, keyval, _code, state):
            """Letters typed on the grid go to the search box. Only printable characters: Delete, Backspace
            and the shortcuts stay with the files (GTK's own key capture took Delete and Backspace too)."""
            if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK | Gdk.ModifierType.SUPER_MASK):
                return False
            ch = chr(Gdk.keyval_to_unicode(keyval) or 0)
            if not ch.isprintable() or ch in ("\x00", " "):
                return False
            self.search.grab_focus()
            self.search.set_text(self.search.get_text() + ch)
            self.search.set_position(-1)
            return True

        def _escape(self):
            """Esc: close the prompt, else clear the search, else clear the selection. Never closes the window
            (Ctrl+W does)."""
            if self.close_prompt():
                return True
            if self.search.get_text():
                self.search.set_text("")
                self.grid.grab_focus()
                return True
            if self.selected():
                self.selection.unselect_all()
            self.grid.grab_focus()
            return True

        # ------------------------------------------------------------ menus
        def _menu(self, on_item):
            menu = Gio.Menu()

            def section(*entries):
                part = Gio.Menu()
                for entry in entries:
                    if isinstance(entry, Gio.MenuItem):
                        part.append_item(entry)
                    elif entry:
                        part.append(*entry)
                if part.get_n_items():
                    menu.append_section(None, part)

            if self.in_trash:
                if on_item:
                    section(("Restore", "win.restore"), ("Delete forever", "win.delete-forever"))
                else:
                    section(("Empty the Trash", "win.empty-trash"))
                return menu
            sel = self.selected() if on_item else []
            one = sel[0] if len(sel) == 1 else None
            folder = one is not None and is_dir(one)
            pinned = [p for _n, p in bookmarks()]
            if on_item:
                section(("Open", "win.open"), self._open_with_menu(one) if one is not None and not folder else None,
                        ("Open in a new window", "win.open-window") if folder else None)
                section(("Cut", "win.cut"), ("Copy", "win.copy"),
                        ("Paste into this folder", "win.paste-into") if folder else None,
                        ("Duplicate", "win.duplicate"), ("Rename…", "win.rename") if one is not None else None,
                        ("Copy path", "win.copy-path"))
                section(("Compress to .zip", "win.compress"),
                        ("Extract here", "win.extract") if one is not None and not folder and archive_kind(one.get_name())
                        else None,
                        (("Unpin from the sidebar", "win.unpin") if self.path_of(one) in pinned
                         else ("Pin to the sidebar", "win.pin")) if folder else None)
                section(("Move to Trash", "win.trash"))
                section(("Properties", "win.properties"))
            else:
                section(("New folder…", "win.new-folder"), ("New text file…", "win.new-file"), ("Paste", "win.paste"))
                section(("Select all", "win.select-all"), ("Show hidden files", "win.hidden"))
                section(("Open a terminal here", "win.terminal"), ("Open in a new window", "win.new-window"),
                        ("Unpin from the sidebar", "win.unpin") if self.path in pinned else ("Pin to the sidebar", "win.pin"))
                section(("Properties", "win.properties"))
            return menu

        def apps_for(self, ctype):
            """(the default app, [apps that open this type])"""
            default = Gio.AppInfo.get_default_for_type(ctype, False)
            apps, seen = [], set()
            for a in ([default] if default else []) + list(Gio.AppInfo.get_all_for_type(ctype)):
                if a is not None and a.get_id() and a.get_id() not in seen and a.get_id() != "lennox-files.desktop":
                    seen.add(a.get_id())
                    apps.append(a)
            return default, apps

        def _open_with_menu(self, info):
            _default, apps = self.apps_for(kind(info))
            sub = Gio.Menu()
            for a in apps[:10]:
                item = Gio.MenuItem.new(a.get_display_name(), None)
                item.set_action_and_target_value("win.open-with", GLib.Variant.new_string(a.get_id()))
                sub.append_item(item)
            store = Gio.MenuItem.new("Find an app in the App Store…", None)
            store.set_action_and_target_value("win.open-with", GLib.Variant.new_string(""))
            more = Gio.Menu()
            more.append_item(store)
            sub.append_section(None, more)
            return Gio.MenuItem.new_submenu("Open with", sub)

        def _item_at(self, x, y):
            """The file's box under (x, y) on the grid, or None for empty space."""
            widget = self.grid.pick(x, y, Gtk.PickFlags.DEFAULT)
            while widget is not None and widget != self.grid:
                if hasattr(widget, "list_item"):
                    return widget
                if widget.get_parent() == self.grid:
                    kid = widget.get_first_child()
                    return kid if hasattr(kid, "list_item") else None
                widget = widget.get_parent()
            return None

        def _right_click(self, gesture, _n, x, y):
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            box = self._item_at(x, y)
            if box is not None:
                if not self.selection.is_selected(box.list_item.get_position()):
                    self.selection.select_item(box.list_item.get_position(), True)
            else:
                self.selection.unselect_all()
            self.popup(self._menu(box is not None), x, y)

        def _left_click(self, gesture, _n, x, y):
            """A click on empty space clears the selection (Ctrl or Shift keep it, for a rubber band)."""
            mods = gesture.get_current_event_state() & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK)
            if not mods and self._item_at(x, y) is None:
                self.selection.unselect_all()
                self.grid.grab_focus()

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

        def menu_key(self):
            sel = self.selection.get_selection()
            x, y = 60, 60
            if sel.get_size():
                child = self.grid.get_first_child()
                while child is not None:                         # the menu opens at the first selected file
                    kid = child.get_first_child()
                    if hasattr(kid, "list_item") and kid.list_item.get_position() == sel.get_nth(0):
                        ok, point = child.compute_point(self.grid, Graphene.Point())
                        if ok:
                            x, y = point.x + child.get_width() / 2, point.y + child.get_height() / 2
                        break
                    child = child.get_next_sibling()
            self.popup(self._menu(bool(sel.get_size())), x, y)

        # ------------------------------------------------------------ opening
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
                self.toasts.say(f"No app opens {os.path.basename(path)} yet. Right-click it > Open with, "
                                "or get one in the App Store.", 5)

        def open_with(self, app_id):
            paths = [p for p in self.selected_paths() if not os.path.isdir(p)]
            if not paths:
                return
            if not app_id:
                ctype = kind(self.selected()[0]) if self.selected() else ""
                major = ctype.split("/")[0]
                words = {"image": "photo", "video": "video", "audio": "music", "text": "text editor"}.get(major) or \
                    ("pdf" if "pdf" in ctype else (Gio.content_type_get_description(ctype) or "").split(" ")[0] or "")
                self.launch(["lennox-store", "--search", words] if words else ["lennox-store"])
                return
            self.calls.append(("open-with", app_id, paths))
            if self.dry:
                return
            try:
                app = Gio.DesktopAppInfo.new(app_id)
                app.launch([Gio.File.new_for_path(p) for p in paths], None)
            except (GLib.Error, TypeError, AttributeError) as e:
                self.toasts.say(f"Couldn't open it: {getattr(e, 'message', e)}")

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

        def new_window(self):
            self.launch(["lennox-files", self.path])

        def open_window(self):
            folders = [self.path_of(i) for i in self.selected() if is_dir(i)]
            for path in folders[:4] or [self.path]:
                self.launch(["lennox-files", path])

        def find(self):
            self.search.grab_focus()

        # ------------------------------------------------------------ new, rename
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

        def new_file_ask(self):
            if self.in_trash:
                return

            def ok(text):
                done, result = new_file(self.path, text)
                if not done:
                    return result
                self.select_names([os.path.basename(result)])
                return None
            name = unique_name(self.path, "New file.txt")
            self.ask("New text file", name, "Create", ok, select_to=len(split_ext(name)[0]))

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

        # ------------------------------------------------------------ the clipboard (works with every app)
        def file_content(self, paths, mode=None):
            """Files for the clipboard or a drag, in every format apps look for."""
            files = [Gio.File.new_for_path(p) for p in paths]
            parts = []
            try:
                parts.append(Gdk.ContentProvider.new_for_value(GObject.Value(Gdk.FileList, Gdk.FileList.new_from_list(files))))
            except (TypeError, AttributeError):
                pass
            if mode:
                parts.append(Gdk.ContentProvider.new_for_bytes("x-special/gnome-copied-files",
                                                              GLib.Bytes.new(copied_files_bytes(mode, paths))))
                if mode == "cut":
                    parts.append(Gdk.ContentProvider.new_for_bytes("application/x-kde-cutselection", GLib.Bytes.new(b"1")))
            parts.append(Gdk.ContentProvider.new_for_bytes(
                "text/uri-list", GLib.Bytes.new("".join(f.get_uri() + "\r\n" for f in files).encode())))
            parts.append(Gdk.ContentProvider.new_for_value("\n".join(paths)))
            return Gdk.ContentProvider.new_union(parts)

        def to_clip(self, mode):
            paths = self.selected_paths()
            if not paths or self.in_trash:
                return
            n = len(paths)
            what = os.path.basename(paths[0]) if n == 1 else f"{n} items"
            self.clip = (mode, paths)
            self.clip_provider = self.file_content(paths, mode)
            self.clipboard.set_content(self.clip_provider)
            self.toasts.say(f"{'Copied' if mode == 'copy' else 'Cut'} {what}. Paste it anywhere with Ctrl+V")

        def _clipboard_changed(self, cb):
            if self.clip is not None and cb.get_content() != getattr(self, "clip_provider", None):
                self.clip = None                                 # something else was copied since

        def clear_clipboard(self):
            self.clip = None
            self.clip_provider = None
            self.clipboard.set_content(None)

        def copy_path(self):
            paths = self.selected_paths() or [self.path]
            self.clipboard.set("\n".join(paths))
            self.toasts.say("Path copied")

        def paste_here(self):
            self.paste_into_folder(self.path)

        def paste_into(self):
            sel = self.selected()
            self.paste_into_folder(self.path_of(sel[0]) if len(sel) == 1 and is_dir(sel[0]) else self.path)

        def paste_into_folder(self, dest):
            """Ctrl+V: files copied here or in any other app; a picture becomes a .png, text a .txt."""
            if os.path.realpath(dest) == os.path.realpath(trash_files()):
                return
            cb = self.clipboard
            if self.clip and cb.get_content() is not None and cb.get_content() == getattr(self, "clip_provider", None):
                mode, paths = self.clip
                self.run_transfer(paths, dest, mode == "cut")
                return
            formats = cb.get_formats()
            mimes = list(formats.get_mime_types() or [])

            def files(mode, paths):
                if paths:
                    self.run_transfer(paths, dest, mode == "cut")
                else:
                    self.toasts.say("Nothing to paste here")
            if "x-special/gnome-copied-files" in mimes:
                self.read_clipboard("x-special/gnome-copied-files", lambda text: files(*parse_copied(text)))
            elif "text/uri-list" in mimes:
                def with_mode(flag):
                    self.read_clipboard("text/uri-list",
                                        lambda text: files("cut" if flag.strip() == "1" else "copy", parse_copied(text)[1]))
                if "application/x-kde-cutselection" in mimes:
                    self.read_clipboard("application/x-kde-cutselection", with_mode)
                else:
                    with_mode("0")
            elif any(GObject.type_is_a(t, Gdk.Texture) for t in formats.get_gtypes() or []) or \
                    any(m.startswith("image/") for m in mimes):
                cb.read_texture_async(None, lambda c, r: self._pasted_image(c, r, dest))
            elif formats.contain_gtype(GObject.TYPE_STRING) or any(m.startswith("text/") for m in mimes):
                cb.read_text_async(None, lambda c, r: self._pasted_text(c, r, dest))
            else:
                self.toasts.say("Copy or cut something first")

        def read_clipboard(self, mime, then):
            """Reads one format off the clipboard (another app's copy) and hands its text to then()."""
            def opened(cb, result):
                try:
                    stream, _mime = cb.read_finish(result)
                except GLib.Error as e:
                    self.toasts.say(f"Couldn't read what you copied: {e.message}")
                    return
                out = Gio.MemoryOutputStream.new_resizable()

                def spliced(o, res):
                    try:
                        o.splice_finish(res)
                    except GLib.Error as e:
                        self.toasts.say(f"Couldn't read what you copied: {e.message}")
                        return
                    then(bytes(o.steal_as_bytes().get_data() or b"").decode("utf-8", "replace"))
                out.splice_async(stream, Gio.OutputStreamSpliceFlags.CLOSE_SOURCE | Gio.OutputStreamSpliceFlags.CLOSE_TARGET,
                                 GLib.PRIORITY_DEFAULT, None, spliced)
            self.clipboard.read_async([mime], GLib.PRIORITY_DEFAULT, None, opened)

        def _pasted_image(self, cb, result, dest):
            try:
                texture = cb.read_texture_finish(result)
            except GLib.Error as e:
                self.toasts.say(f"Couldn't paste the picture: {e.message}")
                return
            name = unique_name(dest, "Pasted image.png")
            if texture is None or not texture.save_to_png(os.path.join(dest, name)):
                self.toasts.say("Couldn't save the picture here")
                return
            self.select_names([name])
            self.toasts.say(f"Pasted the picture as “{name}”")

        def _pasted_text(self, cb, result, dest):
            try:
                text = cb.read_text_finish(result)
            except GLib.Error:
                text = None
            if not text or not text.strip():
                self.toasts.say("Copy or cut something first")
                return
            mode, paths = parse_copied(text)
            if paths:
                self.run_transfer(paths, dest, mode == "cut")
                return
            name = unique_name(dest, "Pasted text.txt")
            try:
                with open(os.path.join(dest, name), "x", encoding="utf-8") as f:
                    f.write(text if text.endswith("\n") else text + "\n")
            except OSError as e:
                self.toasts.say(f"Couldn't paste here: {e.strerror or e}")
                return
            self.select_names([name])
            self.toasts.say(f"Pasted the text as “{name}”")

        # ------------------------------------------------------------ copying and moving (with progress)
        def run_transfer(self, paths, dest, move):
            """Copies or moves in the background with a progress bar and Cancel. A cut is done after one paste."""
            paths = [p for p in paths if p]
            if not paths:
                return False
            if self.job is not None:
                self.toasts.say("Another copy is still running. Wait for it, or cancel it")
                return False
            n = len(paths)
            what = f"“{os.path.basename(paths[0].rstrip(os.sep))}”" if n == 1 else f"{n} items"
            where = "" if dest == self.path else f" to {os.path.basename(dest.rstrip(os.sep)) or dest}"
            verb = "Moving" if move else "Copying"
            cancel = threading.Event()
            self.job = cancel
            state = {"done": 0, "total": 0, "start": time.monotonic()}
            self.job_label.set_label(f"{verb} {what}{where}…")
            self.job_progress.set_fraction(0.0)

            def progress(done, total):                           # worker thread: just note it
                state["done"], state["total"] = done, total

            def tick():
                if self.job is not cancel:
                    return False
                if time.monotonic() - state["start"] > 0.4:      # small copies finish before a bar would flash
                    self.jobs.set_reveal_child(True)
                if state["total"]:
                    self.job_progress.set_fraction(min(1.0, state["done"] / state["total"]))
                    self.job_label.set_label(f"{verb} {what}{where}… {human_size(state['done'])} of "
                                             f"{human_size(state['total'])}")
                else:
                    self.job_progress.pulse()
                return True
            GLib.timeout_add(120, tick)

            def finished(result):
                done, errors, cancelled = result
                self.job = None
                self.jobs.set_reveal_child(False)
                if move and not cancelled and self.clip is not None and self.clip[0] == "cut":
                    self.clear_clipboard()
                elif move and not cancelled and not self.clip:
                    formats = self.clipboard.get_formats()
                    if formats.contain_mime_type("x-special/gnome-copied-files") or \
                            formats.contain_mime_type("application/x-kde-cutselection"):
                        self.clear_clipboard()                   # another app's cut: it's been moved now
                self.select_names([os.path.basename(p) for p in done if os.path.dirname(p) == self.path])
                count = len(done)
                if cancelled:
                    msg = "Cancelled" + (f" ({count} finished first)" if count else "")
                elif errors:
                    msg = errors[0] + (f" (and {len(errors) - 1} more)" if len(errors) > 1 else "")
                else:
                    msg = f"{'Moved' if move else 'Pasted'} {what if count == n else f'{count} items'}{where}"
                self.toasts.say(msg, 5 if errors else 2.8)
                if self.close_after_job:
                    self.close()
            def work():
                try:
                    return transfer(paths, dest, move, progress, cancel)
                except Exception as e:                           # noqa: BLE001 - the job must always end
                    return [], [f"Couldn't finish: {getattr(e, 'strerror', None) or e}"], False
            K.background(work, finished)
            return True

        def cancel_job(self):
            if self.job is not None:
                self.job.set()
                self.job_label.set_label("Cancelling…")

        def _closing(self, *_):
            if self.job is None:
                return False
            if self.close_after_job:                             # cancelling: it closes when the copy has stopped
                return True

            def ok(_text):
                self.close_after_job = True
                self.cancel_job()
                return None
            self.ask("A copy is still running. Stop it and close?", "", "Stop and close", ok, entry=False)
            return True

        def duplicate(self):
            if not self.in_trash:
                self.run_transfer(self.selected_paths(), self.path, False)

        # ------------------------------------------------------------ drag and drop
        def _drag_prepare(self, box):
            pos = box.list_item.get_position()
            if self.in_trash or pos == Gtk.INVALID_LIST_POSITION:
                return None
            if not self.selection.is_selected(pos):
                self.selection.select_item(pos, True)
            paths = self.selected_paths()
            if not paths:
                return None
            self.dragging = paths
            return self.file_content(paths)

        def _dest_at(self, x, y):
            """Dropping on a folder puts things in it; anywhere else, in this folder."""
            box = self._item_at(x, y)
            info = box.list_item.get_item() if box is not None else None
            if info is not None and is_dir(info) and not self.in_trash:
                self.drop_hover = box
                return self.path_of(info)
            self.drop_hover = None
            return self.path

        def drop_action(self, paths, dest, state=0):
            """Like GNOME: a drag on the same drive moves, to another drive copies; Ctrl copies, Shift moves.
            Files from other apps are copied. Nothing goes into itself."""
            if os.path.realpath(dest) == os.path.realpath(trash_files()):
                return Gdk.DragAction.MOVE if paths is None or not inside(paths[0], trash_files()) else 0
            if paths and any(inside(dest, p) or os.path.dirname(p.rstrip(os.sep)) == dest and not state for p in paths):
                return 0
            if state & Gdk.ModifierType.CONTROL_MASK:
                return Gdk.DragAction.COPY
            if state & Gdk.ModifierType.SHIFT_MASK:
                return Gdk.DragAction.MOVE
            if not paths or paths is not self.dragging:
                return Gdk.DragAction.COPY
            try:
                return Gdk.DragAction.MOVE if os.stat(paths[0]).st_dev == os.stat(dest).st_dev else Gdk.DragAction.COPY
            except OSError:
                return Gdk.DragAction.COPY

        def _offered(self, target, action):
            drop = target.get_current_drop()
            offered = drop.get_actions() if drop is not None else BOTH
            if action and not action & offered:
                action = Gdk.DragAction.COPY if offered & Gdk.DragAction.COPY else \
                    Gdk.DragAction.MOVE if offered & Gdk.DragAction.MOVE else 0
            return action

        def _drop_motion(self, target, dest, mark=True):
            action = self._offered(target, self.drop_action(self.dragging, dest, target.get_current_event_state()))
            self._drop_mark(self.drop_hover if mark and action and dest != self.path else None)
            return action

        def _drop_mark(self, box):
            if self.drop_box is not None and self.drop_box is not box:
                self.drop_box.remove_css_class("drop-into")
            self.drop_box = box
            if box is not None:
                box.add_css_class("drop-into")

        def _dropped(self, target, value, dest):
            self._drop_mark(None)
            paths = [f.get_path() for f in (value.get_files() if value is not None else []) if f.get_path()]
            if self.dragging is not None and sorted(paths) == sorted(self.dragging):
                paths = self.dragging
            action = self._offered(target, self.drop_action(paths, dest, target.get_current_event_state()))
            return self.drop_files(paths, dest, action)

        def drop_files(self, paths, dest, action):
            if not paths or not action:
                return False
            if os.path.realpath(dest) == os.path.realpath(trash_files()):
                self.trash_paths(paths)
            else:
                self.run_transfer(paths, dest, action == Gdk.DragAction.MOVE)
            return True

        # ------------------------------------------------------------ zip, pin, properties
        def compress_selected(self):
            paths, folder = self.selected_paths(), self.path
            if not paths or self.in_trash:
                return
            self.toasts.say("Making a .zip…", 60)

            def work():
                try:
                    return compress(paths, folder), None
                except (OSError, ValueError) as e:
                    return None, getattr(e, "strerror", None) or str(e)

            def done(result):
                target, error = result
                if error:
                    self.toasts.say(f"Couldn't make the .zip: {error}", 5)
                    return
                self.select_names([os.path.basename(target)])
                self.toasts.say(f"Made “{os.path.basename(target)}”")
            K.background(work, done)

        def extract_selected(self):
            archives = [p for p in self.selected_paths() if archive_kind(os.path.basename(p)) and os.path.isfile(p)]
            folder = self.path
            if not archives or self.in_trash:
                return
            self.toasts.say("Unpacking…", 60)

            def work():
                made, errors = [], []
                for a in archives:
                    try:
                        made.append(extract(a, folder))
                    except OSError as e:
                        errors.append(f"{os.path.basename(a)}: {getattr(e, 'strerror', None) or e}")
                return made, errors

            def done(result):
                made, errors = result
                self.select_names([os.path.basename(p) for p in made])
                self.toasts.say(errors[0] if errors else f"Unpacked to “{os.path.basename(made[0])}”" if len(made) == 1
                                else f"Unpacked {len(made)} archives", 5 if errors else 2.8)
            K.background(work, done)

        def _fill_pinned(self):
            K.clear(self.pinned)
            for name, path in bookmarks():
                self.pinned.append(self._side_row(name, "folder-symbolic", path, unpin_button=True))
            has = self.pinned.get_first_child() is not None
            self.pinned_label.set_visible(has)
            self.pinned.set_visible(has)
            if self.path:
                self._sync_sidebar()

        def _target_folder(self):
            sel = self.selected()
            return self.path_of(sel[0]) if len(sel) == 1 and is_dir(sel[0]) else self.path

        def pin_selected(self):
            path = self._target_folder()
            if pin(path):
                self._fill_pinned()
                self.toasts.say(f"Pinned {os.path.basename(path) or path} to the sidebar")

        def unpin_selected(self):
            self.unpin_path(self._target_folder())

        def unpin_path(self, path):
            if unpin(path):
                self._fill_pinned()
                self.toasts.say(f"Unpinned {os.path.basename(path) or path}")

        def properties(self):
            sel = self.selected()
            paths = [self.path_of(i) for i in sel] or [self.path]
            dialog = Gtk.Window(transient_for=self, modal=True, title="Properties", default_width=460, resizable=False)
            dialog.add_css_class("lennox-app")
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, css_classes=["props"])
            head = Gtk.Box(spacing=14)
            facts = Gtk.Grid(column_spacing=18, row_spacing=8)
            row = [0]

            def fact(key, value):
                facts.attach(Gtk.Label(label=key, xalign=1, yalign=0, css_classes=["key"]), 0, row[0], 1, 1)
                label = Gtk.Label(label=value, xalign=0, wrap=True, selectable=True, hexpand=True,
                                  wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=40)
                facts.attach(label, 1, row[0], 1, 1)
                row[0] += 1
                return label

            ctype = None
            if len(paths) == 1:
                path = paths[0]
                try:
                    info = Gio.File.new_for_path(path).query_info(
                        "standard::name,standard::content-type,standard::icon,standard::display-name",
                        Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, None)
                    ctype, icon, name = kind(info), info.get_icon(), info.get_display_name()
                except GLib.Error:
                    icon, name = None, os.path.basename(path)
                if self.in_trash and not sel:
                    name = "Trash"
                head.append(Gtk.Image(gicon=icon, pixel_size=64) if icon else Gtk.Image(icon_name="folder", pixel_size=64))
                head.append(Gtk.Label(label=name or path, xalign=0, wrap=True, hexpand=True, css_classes=["big"],
                                      wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=True))
                folder = os.path.isdir(path) and not os.path.islink(path)
                fact("Type", "Folder" if folder else
                     ("Link to " + os.readlink(path)) if os.path.islink(path) else
                     Gio.content_type_get_description(ctype) if ctype else "File")
                size = fact("Size", "Counting…" if folder else "")
                fact("Location", os.path.dirname(path) or "/")
                try:
                    st = os.lstat(path)
                    fact("Modified", time.strftime("%-d %B %Y, %H:%M", time.localtime(st.st_mtime)))
                    fact("Permissions", permissions(st.st_mode) + ("  (you can't change it)"
                                                                     if not os.access(path, os.W_OK) else ""))
                    if not folder:
                        size.set_label(human_size(st.st_size))
                except OSError:
                    pass
                if folder:
                    K.background(lambda: tree_size([path]),
                                 lambda r: size.set_label(f"{human_size(r[0])}, {r[1]} file{'s' if r[1] != 1 else ''}"))
            else:
                head.append(Gtk.Image(icon_name="edit-select-all-symbolic", pixel_size=48))
                head.append(Gtk.Label(label=f"{len(paths)} items", xalign=0, hexpand=True, css_classes=["big"]))
                size = fact("Size", "Counting…")
                fact("Location", self.path)
                K.background(lambda: tree_size(paths),
                             lambda r: size.set_label(f"{human_size(r[0])}, {r[1]} file{'s' if r[1] != 1 else ''}"))
            box.append(head)
            box.append(facts)
            if ctype and len(paths) == 1 and not os.path.isdir(paths[0]):
                box.append(self._opens_with(ctype))
            buttons = Gtk.Box(halign=Gtk.Align.END)
            buttons.append(K.pill("Close", dialog.close, primary=True))
            box.append(buttons)
            dialog.set_child(box)
            K.escape_closes(dialog)
            self.props_window = dialog
            dialog.present()
            return dialog

        def _opens_with(self, ctype):
            row = Gtk.Box(spacing=12)
            row.append(Gtk.Label(label="Opens with", css_classes=["key"]))
            default, apps = self.apps_for(ctype)
            if not apps:
                row.append(Gtk.Label(label="No app yet", xalign=0, hexpand=True))
                row.append(K.pill("Find one", lambda: self.open_with("")))
                return row
            choose = Gtk.DropDown(model=Gtk.StringList.new([a.get_display_name() for a in apps]), hexpand=True)
            if default is not None:
                choose.set_selected(next(i for i, a in enumerate(apps) if a.get_id() == default.get_id()))
            else:
                choose.set_selected(Gtk.INVALID_LIST_POSITION)

            def picked(drop, _param):
                i = drop.get_selected()
                if i == Gtk.INVALID_LIST_POSITION:
                    return
                app = apps[i]
                self.calls.append(("default", app.get_id(), ctype))
                if not self.dry:
                    try:
                        app.set_as_default_for_type(ctype)
                    except GLib.Error as e:
                        self.toasts.say(f"Couldn't change it: {e.message}")
                        return
                self.toasts.say(f"{Gio.content_type_get_description(ctype)} files now open with {app.get_display_name()}")
            choose.connect("notify::selected", picked)
            row.append(choose)
            self.opens_with = choose
            return row

        # ------------------------------------------------------------ the Trash
        def delete_key(self):
            self.delete_forever_ask() if self.in_trash else self.trash_selected()

        def trash_selected(self):
            if not self.in_trash:
                self.trash_paths(self.selected_paths())

        def trash_paths(self, paths):
            if not paths:
                return

            def work():
                errors, no_trash = [], []
                for p in paths:
                    try:
                        Gio.File.new_for_path(p).trash(None)
                    except GLib.Error as e:
                        if e.matches(Gio.io_error_quark(), Gio.IOErrorEnum.NOT_SUPPORTED):
                            no_trash.append(p)                   # a drive with no Trash (or no room for one)
                        else:
                            errors.append(e.message)
                return errors, no_trash

            def done(result):
                errors, no_trash = result
                n = len(paths) - len(errors) - len(no_trash)
                if no_trash:
                    what = f"“{os.path.basename(no_trash[0])}”" if len(no_trash) == 1 else f"{len(no_trash)} items"
                    self.delete_forever_ask(no_trash, f"{what} can't go to the Trash on this drive. Delete forever? "
                                                      "This can't be undone.")
                elif errors:
                    self.toasts.say(errors[0])
                else:
                    self.toasts.say(f"Moved {os.path.basename(paths[0]) if n == 1 else f'{n} items'} to the Trash")
            K.background(work, done)

        def restore_selected(self):
            names = [os.path.basename(p) for p in self.selected_paths()]
            if not names:
                return
            results = [restore(n) for n in names]
            bad = [msg for ok, msg in results if not ok]
            good = len(results) - len(bad)
            self.toasts.say(bad[0] if bad else f"Put back {good} item{'s' if good != 1 else ''}")

        def delete_forever_ask(self, paths=None, question=None):
            paths = paths or self.selected_paths()
            if not paths:
                return
            n = len(paths)

            def ok(_text):
                errors = [msg for done, msg in (delete_forever(p) for p in paths) if not done]
                self.toasts.say(errors[0] if errors else f"Deleted {n} item{'s' if n != 1 else ''} forever")
                return None
            what = os.path.basename(paths[0]) if n == 1 else f"{n} items"
            self.ask(question or f"Delete {what} forever? This can't be undone.", "", "Delete", ok, entry=False)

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
                             ("win.new-folder", ["<Control><Shift>n"]), ("win.refresh", ["F5", "<Control>r"]),
                             ("win.new-window", ["<Control>n"]), ("win.find", ["<Control>f"]),
                             ("win.close", ["<Control>w", "<Control>q"])):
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
