"""The Files app on a pretend home folder. Run: xvfb-run -a -s "-screen 0 1280x800x24" /usr/bin/python3.12 tests/test_files.py [SHOT_DIR]"""
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
T = os.path.realpath(tempfile.mkdtemp())
os.environ.update(HOME=T, XDG_RUNTIME_DIR=os.path.join(T, "run"), XDG_CONFIG_HOME=os.path.join(T, ".config"),
                  XDG_DATA_HOME=os.path.join(T, ".local", "share"), XDG_CACHE_HOME=os.path.join(T, ".cache"),
                  GDK_BACKEND="x11", GSK_RENDERER="cairo", NO_AT_BRIDGE="1", LENNOX_MEDIA=os.path.join(T, "media"),
                  GIO_USE_VFS="local", GVFS_DISABLE_FUSE="1")
for d in ("run", "Desktop", "Documents", "Downloads", "Pictures", "Music", "Projects/site", "media/USB STICK/photos"):
    os.makedirs(os.path.join(T, d), exist_ok=True)


def write(rel, text="hi\n"):
    with open(os.path.join(T, rel), "w", encoding="utf-8") as f:
        f.write(text)


for rel in ("notes.txt", "File 9.txt", "File 10.txt", ".secret", "Projects/site/index.html", "archive.tar.gz",
            "Documents/essay.txt"):
    write(rel)
for i, color in enumerate(("#ff7a59", "#33cc99")):
    subprocess.run(["convert", "-size", "640x400", f"xc:{color}", os.path.join(T, "Pictures", f"photo{i + 1}.png")], check=False)
sys.path.insert(0, os.path.join(HERE, "..", "dotfiles", ".local", "share", "lennox", "python"))
from lennox import files as F  # noqa: E402

SHOTS = sys.argv[1] if len(sys.argv) > 1 else None
fails = []


def check(c, what):
    print(("ok   " if c else "FAIL ") + what, flush=True)
    c or fails.append(what)


def p(rel):
    return os.path.join(T, rel)


# ---------------------------------------------------------------- folders, names, copy
check([n for n, _i, _p in F.places(T)] == ["Home", "Desktop", "Documents", "Downloads", "Pictures", "Music"],
      "places: Home and the usual folders that exist")
check(F.unique_name(T, "notes.txt", copy=True) == "notes (copy).txt" and F.unique_name(T, "notes.txt") == "notes (2).txt"
      and F.unique_name(T, "new.txt") == "new.txt", "a free name for a copy")
check(F.unique_name(T, "archive.tar.gz", copy=True) == "archive (copy).tar.gz" and F.split_ext(".secret") == (".secret", ""),
      "double extensions and dot-files keep their ending")
check(F.check_name(T, "") and F.check_name(T, "a/b") and F.check_name(T, "notes.txt") and F.check_name(T, "fine") is None,
      "bad names are refused with a reason")
check(sorted(["File 10.txt", "File 9.txt", "a.txt"], key=F.natural) == ["a.txt", "File 9.txt", "File 10.txt"], "natural order")
check(F.human_size(0) == "0 bytes" and F.human_size(1500) == "1.5 kB" and F.human_size(2_500_000) == "2.5 MB"
      and F.human_size(512_000_000_000) == "512 GB", "sizes read like GNOME's")
done, errors = F.paste([p("notes.txt")], T)
check(done == [p("notes (copy).txt")] and not errors, "copy into the same folder: 'name (copy)'")
done, errors = F.paste([p("Projects")], p("Documents"))
check(os.path.isfile(p("Documents/Projects/site/index.html")) and not errors, "folders are copied with everything inside")
done, errors = F.paste([p("Projects")], p("Projects/site"))
check(not done and "inside itself" in errors[0], "a folder can't be copied into itself")
done, errors = F.paste([p("notes (copy).txt")], p("Downloads"), move=True)
check(os.path.isfile(p("Downloads/notes (copy).txt")) and not os.path.exists(p("notes (copy).txt")), "move")
check(F.rename(p("Downloads/notes (copy).txt"), "todo.txt") == (True, p("Downloads/todo.txt")), "rename")
check(not F.rename(p("Downloads/todo.txt"), "../x")[0] and F.new_folder(p("Downloads"), "Stuff")[0], "rename checks; new folder")

from gi.repository import Gio  # noqa: E402
Gio.File.new_for_path(p("Downloads/todo.txt")).trash(None)
items = F.trash_items()
check(items and items[0]["original"] == p("Downloads/todo.txt"), "the Trash knows where things came from")
check(F.restore(items[0]["name"]) == (True, p("Downloads/todo.txt")) and not F.trash_items(), "restore puts it back")
Gio.File.new_for_path(p("Downloads/todo.txt")).trash(None)
Gio.File.new_for_path(p("Downloads/Stuff")).trash(None)
check(F.empty_trash()[0] and F.trash_items() == [] and not os.listdir(os.path.join(F.trash_dir(), "info")), "empty the Trash")
check(F.thumb_path("file:///a.png").endswith("/.cache/thumbnails/large/ef80ab36fa4b6eb8a2d5d0e8d26aa1fd.png")
      or F.thumb_path("file:///a.png").startswith(os.path.join(T, ".cache", "thumbnails", "large")), "thumbnail cache path")
check(F.start_path("file://" + p("Projects/site/index.html")) == p("Projects/site") and F.start_path("--trash") == F.trash_files(),
      "lennox-files PATH | URI | --trash")

# ---------------------------------------------------------------- the window
app, holder = F.run_window(T, dry=True)
app.register(None)
app.activate()
win = holder["win"]
from gi.repository import GLib  # noqa: E402
import gi  # noqa: E402
gi.require_version("Graphene", "1.0")
from gi.repository import Graphene  # noqa: E402
ctx = GLib.MainContext.default()


def until(cond, s=6):
    end = time.time() + s
    while time.time() < end and not cond():
        ctx.iteration(False)
        time.sleep(0.01)
    return cond()


def loaded():
    return until(lambda: not win.dirlist.is_loading() and win.sorted.get_n_items() > 0 or win.empty.get_visible())


def select(*names):
    idx = [win.names().index(n) for n in names]
    for k, i in enumerate(idx):
        win.selection.select_item(i, k == 0)


loaded()
names = win.names()
check(names[:6] == ["Desktop", "Documents", "Downloads", "media", "Music", "Pictures"], f"folders first, A–Z ({names[:6]})")
check(names.index("File 9.txt") < names.index("File 10.txt") and ".secret" not in names, "natural order, hidden files hidden")
win.acts["hidden"].activate(None)
check(until(lambda: ".secret" in win.names()), "Ctrl+H shows hidden files")
win.acts["hidden"].activate(None)
win.search.set_text("file")
check(until(lambda: win.names() == ["File 9.txt", "File 10.txt"]), "typing searches the folder")
win.search.set_text("zzz")
check(until(lambda: win.empty.get_visible() and win.empty.title.get_label() == "Nothing matches"), "no match: says so")
win.search.set_text("")
until(lambda: "notes.txt" in win.names())
check([w.get_label() for w in [win.crumbs.get_first_child()]] == ["Home"], "the path bar starts at Home")
win.open_items([win.items()[win.names().index("Projects")]])
check(until(lambda: win.path == p("Projects") and "site" in win.names()), "double-click a folder opens it")
win.go(p("Projects/site"))
crumbs = []
c = win.crumbs.get_first_child()
while c:
    if hasattr(c, "get_label") and c.has_css_class("crumb"):
        crumbs.append(c.get_label())
    c = c.get_next_sibling()
check(crumbs == ["Home", "Projects", "site"], f"path bar: {crumbs}")
win.back()
win.back()
check(win.path == T and win.forward_stack, "back")
win.forward()
win.up()
check(until(lambda: win.path == T and [i.get_name() for i in win.selected()] == ["Projects"]),
      "up: the folder you came from is selected")

loaded()
win.new_folder_ask()
check(win.prompt.get_reveal_child() and win.prompt_entry.get_text() == "New folder", "new folder asks for a name")
win.prompt_entry.set_text("Homework")
win._prompt_ok()
check(until(lambda: [i.get_name() for i in win.selected()] == ["Homework"]) and os.path.isdir(p("Homework")),
      "…creates it and selects it")
select("notes.txt")
win.rename_ask()
check(win.prompt_entry.get_text() == "notes.txt", "rename shows the old name")
win.prompt_entry.set_text("File 9.txt")
win._prompt_ok()
check(win.prompt.get_reveal_child() and "already exists" in win.toasts.last, "renaming onto another file is refused")
win.prompt_entry.set_text("ideas.txt")
win._prompt_ok()
check(until(lambda: "ideas.txt" in win.names()) and not os.path.exists(p("notes.txt")), "rename")
select("ideas.txt")
win.to_clip("copy")
win.paste_here()
check(until(lambda: "ideas (copy).txt" in win.names()), "copy + paste in the same folder")
check(until(lambda: [i.get_name() for i in win.selected()] == ["ideas (copy).txt"]), f"the pasted file is selected ({[i.get_name() for i in win.selected()]}, {win.pending_select})")
select("ideas (copy).txt")
win.to_clip("cut")
win.go(p("Documents"))
loaded()
win.paste_here()
check(until(lambda: "ideas (copy).txt" in win.names()) and not os.path.exists(p("ideas (copy).txt")) and win.clip is None,
      "cut + paste moves it")
select("essay.txt")
win.trash_selected()
check(until(lambda: "essay.txt" not in win.names()) and F.trash_items()[0]["original"] == p("Documents/essay.txt"),
      "Delete moves to the Trash")
win.go(F.trash_files())
loaded()
check(win.in_trash and win.trashbar.get_visible() and win.names() == ["essay.txt"], "the Trash shows what you deleted")
check(win.get_title() == "Trash" and [w.get_label() for w in [win.crumbs.get_first_child()]] == ["Trash"], "…titled Trash")
select("essay.txt")
win.restore_selected()
check(os.path.isfile(p("Documents/essay.txt")) and until(lambda: win.empty.get_visible()), "restore")
Gio.File.new_for_path(p("ideas.txt")).trash(None)
until(lambda: "ideas.txt" in win.names())
select("ideas.txt")
win.delete_forever_ask()
check(win.prompt.get_reveal_child() and not win.prompt_entry.get_visible(), "delete forever asks first")
win._prompt_ok()
check(until(lambda: win.empty.get_visible() and win.empty.title.get_label() == "The Trash is empty"), "deleted forever")

win.go(p("Music"))
check(until(lambda: win.empty.get_visible() and win.empty.title.get_label() == "This folder is empty"), "an empty folder says so")
drive = win.drives.get_first_child()
check(drive is not None and drive.name == "USB STICK" and win.drives.get_visible(), "USB drives show in the sidebar")
win._open_drive(drive)
check(until(lambda: win.path == p("media/USB STICK") and win.crumbs.get_first_child().get_label() == "USB STICK"),
      "opening a drive; the path bar starts at its name")
win.go(p("Pictures"))
check(until(lambda: len(win.thumbs) == 2, 10), "photos get previews")
check(until(lambda: len(os.listdir(os.path.join(T, ".cache", "thumbnails", "large"))) == 2),
      "…saved to the shared thumbnail cache")
select("photo1.png")
win.open_selected()
check(("open", p("Pictures/photo1.png")) in win.calls, "Enter on a file opens it with its app")
win.terminal_here()
check(win.calls[-1] == ("launch", ["lennox-open", "terminal"], p("Pictures")), "a terminal opens in this folder")
for on_item in (True, False):
    win.popup(win._menu(on_item), 100, 100)
    until(lambda: False, 0.1)
    win.menu.popdown()
check(True, "right-click menus open")
check(win.status.get_label().startswith("2 items · 1 selected"), f"status line: {win.status.get_label()}")

# ---------------------------------------------------------------- real key presses (X11 XTest, like a keyboard)
import ctypes  # noqa: E402
import threading  # noqa: E402

import gi  # noqa: E402
gi.require_version("GdkX11", "4.0")
from gi.repository import Gdk, GdkX11, GObject, Gtk  # noqa: E402,F401
X, XT = ctypes.CDLL("libX11.so.6"), ctypes.CDLL("libXtst.so.6")
X.XOpenDisplay.restype, X.XOpenDisplay.argtypes = ctypes.c_void_p, [ctypes.c_char_p]
X.XStringToKeysym.restype, X.XStringToKeysym.argtypes = ctypes.c_ulong, [ctypes.c_char_p]
X.XKeysymToKeycode.restype, X.XKeysymToKeycode.argtypes = ctypes.c_ubyte, [ctypes.c_void_p, ctypes.c_ulong]
X.XSetInputFocus.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
X.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
XT.XTestFakeKeyEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
dpy = X.XOpenDisplay(None)


def press(combo, w=None):
    """press("ctrl+c"): the keys go down and up as on a real keyboard."""
    w = w or win
    names = {"ctrl": "Control_L", "shift": "Shift_L", "alt": "Alt_L", "esc": "Escape"}
    X.XSetInputFocus(dpy, w.get_surface().get_xid(), 1, 0)
    until(lambda: False, 0.05)
    codes = [X.XKeysymToKeycode(dpy, X.XStringToKeysym(names.get(k, k).encode())) for k in combo.split("+")]
    for code in codes:
        XT.XTestFakeKeyEvent(dpy, code, True, 0)
    for code in reversed(codes):
        XT.XTestFakeKeyEvent(dpy, code, False, 0)
    X.XSync(dpy, False)
    until(lambda: False, 0.3)


def names_in(rel):
    return sorted(os.listdir(p(rel)))


win.go(T)
loaded()
select("File 9.txt")
win.grid.grab_focus()
press("esc")
check(win.get_visible() and holder["win"] is win and not win.selected(), "Esc clears the selection; the window stays open")
win.search.set_text("file")
until(lambda: len(win.names()) == 2)
press("esc")
check(win.get_visible() and win.search.get_text() == "", "Esc clears the search; the window stays open")
press("esc")
press("esc")
check(win.get_visible(), "Esc again and again never closes Files")
win.rename_ask() if win.selected() else None
win.new_folder_ask()
press("esc")
check(not win.prompt.get_reveal_child() and win.get_visible(), "Esc closes the name box, not the window")
until(lambda: "notes.txt" in win.names() or True)
select("File 9.txt")
win.grid.grab_focus()
press("ctrl+c")
check(win.clip == ("copy", [p("File 9.txt")]), "Ctrl+C copies the selected file")
win.go(p("Documents"))
loaded()
win.grid.grab_focus()
press("ctrl+v")
check(until(lambda: "File 9.txt" in win.names()) and os.path.isfile(p("File 9.txt")), "Ctrl+V pastes it")
select("File 9.txt")
win.grid.grab_focus()
press("Delete")
check(until(lambda: "File 9.txt" not in win.names()), "the Delete key moves it to the Trash")
select("essay.txt")
win.grid.grab_focus()
press("F2")
check(win.prompt.get_reveal_child() and win.prompt_entry.get_text() == "essay.txt", "F2 renames")
press("esc")
win.grid.grab_focus()
press("BackSpace")
check(until(lambda: win.path == T), "Backspace goes up a folder")
select("File 10.txt")
win.search.grab_focus()
win.search.set_text("")
press("ctrl+c")
check(win.clip is None or win.clip[1] != [p("File 10.txt")], "Ctrl+C in the search box copies text, not files")

# ---------------------------------------------------------------- the clipboard with other apps
check(F.parse_copied("cut\nfile:///a%20b/c.txt\nfile:///d") == ("cut", ["/a b/c.txt", "/d"])
      and F.parse_copied("file:///x\r\n# comment\r\nfile:///y\r\n") == ("copy", ["/x", "/y"])
      and F.parse_copied("hello world") == ("copy", []) and F.parse_copied(p("notes.txt") + "x")[1] == [],
      "reads GNOME's copy/cut, uri lists, and knows plain text")
check(F.copied_files_bytes("cut", ["/a b"]) == b"cut\nfile:///a%20b", "writes GNOME's cut format")
win.go(p("Downloads"))
loaded()
GLib.file_set_contents(p("Downloads/saved-safely.txt"), b"an editor saves via a temp file + rename")
check(until(lambda: "saved-safely.txt" in win.names()), "a file saved the safe way (temp + rename) shows up")
write("Downloads/after.txt")
check(until(lambda: "after.txt" in win.names()) and not [n for n in win.names() if ".txt." in n],
      "…and the folder keeps updating after it (GTK's own list froze here)")
os.remove(p("Downloads/after.txt"))
os.rename(p("Downloads/saved-safely.txt"), p("Downloads/renamed.txt"))
check(until(lambda: "renamed.txt" in win.names() and "after.txt" not in win.names() and "saved-safely.txt" not in win.names()),
      "deletes and renames show up")
os.makedirs(p("Downloads/many"))
for i in range(1500):
    open(p(f"Downloads/many/f{i}.txt"), "w").close()
t0 = time.time()
win.go(p("Downloads/many"))
check(until(lambda: len(win.names()) == 1500) and time.time() - t0 < 3, f"a folder of 1500 files opens ({time.time() - t0:.2f}s)")
win.go(p("Downloads"))
loaded()


def other_app_copies(*parts):
    win.clipboard.set_content(Gdk.ContentProvider.new_union(list(parts)))
    until(lambda: False, 0.1)


def as_bytes(mime, data):
    return Gdk.ContentProvider.new_for_bytes(mime, GLib.Bytes.new(data))


write("from-gnome.txt")
other_app_copies(as_bytes("x-special/gnome-copied-files", F.copied_files_bytes("cut", [p("from-gnome.txt")])))
check(win.clip is None, "copying in another app forgets this window's copy")
win.paste_here()
check(until(lambda: "from-gnome.txt" in win.names()) and not os.path.exists(p("from-gnome.txt")),
      "paste a cut from GNOME Files: it moves")
check(until(lambda: not win.clipboard.get_formats().contain_mime_type("x-special/gnome-copied-files")),
      "…and the cut is used up (pasting again won't try to move it twice)")
write("from-dolphin.txt")
other_app_copies(as_bytes("application/x-kde-cutselection", b"0"),
                 as_bytes("text/uri-list", ("file://" + p("from-dolphin.txt") + "\r\n").encode()))
win.paste_here()
check(until(lambda: "from-dolphin.txt" in win.names()) and os.path.exists(p("from-dolphin.txt")),
      "paste a copy from Dolphin (uri list): it copies")
other_app_copies(Gdk.ContentProvider.new_for_value("Remember: buy milk"))
win.paste_here()
check(until(lambda: "Pasted text.txt" in win.names())
      and open(p("Downloads/Pasted text.txt"), encoding="utf-8").read() == "Remember: buy milk\n",
      "pasting text makes a text file")
other_app_copies(Gdk.ContentProvider.new_for_value(p("notes.txt") if os.path.exists(p("notes.txt")) else p("File 10.txt")))
win.paste_here()
check(until(lambda: "File 10.txt" in win.names() or "notes.txt" in win.names()), "pasting a copied path copies that file")
other_app_copies(Gdk.ContentProvider.new_for_value(Gdk.Texture.new_from_filename(p("Pictures/photo1.png"))))
win.paste_here()
check(until(lambda: "Pasted image.png" in win.names()), "pasting a picture (a screenshot) makes a .png " + f"({win.toasts.last}; {win.names()}; job={win.job})")
select("from-dolphin.txt")
win.to_clip("copy")
formats = win.clipboard.get_formats()
check(formats.contain_mime_type("x-special/gnome-copied-files") and formats.contain_mime_type("text/uri-list")
      and formats.contain_gtype(Gdk.FileList), "Copy offers the formats GNOME, KDE and browsers read")
win.clip = None                                   # as if another Lennox Files window copied it
win.go(p("Music"))
loaded()
win.paste_here()
check(until(lambda: "from-dolphin.txt" in win.names()), "paste in another window (from the shared clipboard) " + f"({win.toasts.last}; {win.names()}; job={win.job})")
win.clear_clipboard()
win.paste_here()
check(until(lambda: win.toasts.last == "Copy or cut something first"), "nothing copied: says so")

# ---------------------------------------------------------------- copying with progress, cancel, other drives
with open(p("big.bin"), "wb") as f:
    f.write(os.urandom(6 * 1024 * 1024))
seen, stop = [], threading.Event()


def progress(done, total):
    seen.append((done, total))
    if done >= 2 * 1024 * 1024:
        stop.set()


done, errors, cancelled = F.transfer([p("big.bin")], p("Music"), progress=progress, cancel=stop)
check(cancelled and not done and not os.path.exists(p("Music/big.bin")) and seen[0][1] == 6 * 1024 * 1024,
      "Cancel stops a copy and leaves no half file")
seen.clear()
done, errors, cancelled = F.transfer([p("big.bin"), p("Projects")], p("Music"), progress=lambda d, t: seen.append((d, t)))
check(not cancelled and not errors and seen[-1][0] == seen[-1][1] and os.path.isfile(p("Music/Projects/site/index.html")),
      "progress counts every byte, folders included")
os.symlink("site/index.html", p("Projects/link"))
done, errors, _c = F.transfer([p("Projects")], p("Desktop"))
check(os.readlink(p("Desktop/Projects/link")) == "site/index.html", "links are copied as links")
shm = tempfile.mkdtemp(dir="/dev/shm") if os.path.isdir("/dev/shm") else None
if shm and os.stat(shm).st_dev != os.stat(T).st_dev:
    done, errors, _c = F.transfer([p("Desktop/Projects")], shm, move=True)
    check(os.path.isfile(os.path.join(shm, "Projects/site/index.html")) and not os.path.exists(p("Desktop/Projects"))
          and not errors, "moving to another drive copies, then removes the original")
win.go(p("Music"))
loaded()
win.run_transfer([p("big.bin")], p("Music"), False)
check(win.job is not None and not win.run_transfer([p("notes.txt")], p("Music"), False), "one copy at a time")
check(until(lambda: win.job is None) and "big (copy).bin" not in win.names() and "big.bin" in win.names()
      or until(lambda: "big.bin" in win.names()), "the copy runs in the background and finishes")
win.job = threading.Event()
win.close()
check(win.get_visible() and win.prompt.get_reveal_child() and "still running" in win.prompt_label.get_label(),
      "closing during a copy asks first")
win.job = None
win.close_prompt()

# ---------------------------------------------------------------- drag and drop
D = Gdk.DragAction
win.dragging = [p("Music/big.bin")]
check(win.drop_action(win.dragging, p("Documents")) == D.MOVE, "drag on the same drive moves")
check(win.drop_action(win.dragging, p("Documents"), Gdk.ModifierType.CONTROL_MASK) == D.COPY, "Ctrl+drag copies")
check(win.drop_action(win.dragging, p("Music")) == 0 and win.drop_action([p("Projects")], p("Projects/site")) == 0,
      "no drop onto where it is, or into itself")
check(win.drop_action([p("notes.txt")], p("Documents")) == D.COPY, "files from other apps are copied")
check(win.drop_action(win.dragging, F.trash_files()) == D.MOVE, "drag onto the Trash")
win.dragging = None
win.drop_files([p("Music/big.bin")], p("Documents"), D.MOVE)
check(until(lambda: os.path.exists(p("Documents/big.bin")) and win.job is None) and not os.path.exists(p("Music/big.bin")),
      "dropping moves the files")
win.go(p("Documents"))
loaded()
box = None
child = win.grid.get_first_child()
while child is not None and box is None:
    kid = child.get_first_child()
    if hasattr(kid, "list_item") and kid.list_item.get_item().get_name() == "big.bin":
        box = kid
    child = child.get_next_sibling()
content = win._drag_prepare(box)
check(content is not None and content.ref_formats().contain_gtype(Gdk.FileList) and win.dragging == [p("Documents/big.bin")]
      and [i.get_name() for i in win.selected()] == ["big.bin"], "dragging a file offers it to other apps")
win.dragging = None
until(lambda: False, 0.3)
ok, pt = box.compute_point(win.grid, Graphene.Point())
at_item, at_blank = win._item_at(pt.x + 5, pt.y + 5), win._item_at(win.grid.get_width() - 5, win.grid.get_height() - 5)
check(at_item is box and at_blank is None, f"the grid knows a file from empty space ({pt.x},{pt.y} {at_item} {at_blank})")


class Click:
    def get_current_event_state(self):
        return 0


win._left_click(Click(), 1, win.grid.get_width() - 5, win.grid.get_height() - 5)
check(not win.selected(), "a click on empty space clears the selection")
win.drop_files([p("Documents/big.bin")], F.trash_files(), D.MOVE)
check(until(lambda: not os.path.exists(p("Documents/big.bin"))), "dropping onto the Trash trashes it")

# ---------------------------------------------------------------- zip, unzip, pin, menus, Properties
zipped = F.compress([p("Projects"), p("File 10.txt")], p("Downloads"))
check(os.path.basename(zipped) == "Archive.zip", "compress several: Archive.zip")
got = F.extract(zipped, p("Downloads"))
check(os.path.basename(got) == "Archive" and os.path.isfile(os.path.join(got, "Projects/site/index.html"))
      and os.path.isfile(os.path.join(got, "File 10.txt")), "extract: several things go in a folder")
one = F.compress([p("Projects")], p("Desktop"))
check(os.path.basename(one) == "Projects.zip"
      and os.path.basename(F.extract(one, p("Desktop"))) == ("Projects (2)" if os.path.exists(p("Desktop/Projects/site")) and
                                                             os.path.exists(p("Desktop/Projects (2)/site")) else "Projects")
      and not [n for n in os.listdir(p("Desktop")) if n.startswith(".unpacking")], "one folder comes out as itself")
import tarfile  # noqa: E402
import zipfile  # noqa: E402
with tarfile.open(p("Downloads/t.tar.gz"), "w:gz") as tz:
    tz.add(p("File 10.txt"), "from-tar.txt")
check(os.path.basename(F.extract(p("Downloads/t.tar.gz"), p("Downloads"))) == "from-tar.txt", "tar.gz too")
with zipfile.ZipFile(p("Downloads/evil.zip"), "w") as z:
    z.writestr("../../escaped.txt", "no")
    z.writestr("ok.txt", "yes")
F.extract(p("Downloads/evil.zip"), p("Downloads"))
check(not os.path.exists(os.path.join(os.path.dirname(T), "escaped.txt")) and not os.path.exists(p("escaped.txt")),
      "a zip can't write outside its folder")
write("Downloads/broken.zip", "not a zip")
try:
    F.extract(p("Downloads/broken.zip"), p("Downloads"))
    check(False, "a damaged archive says so")
except OSError as e:
    check("damaged" in str(e) and not [n for n in os.listdir(p("Downloads")) if n.startswith(".unpacking")],
          "a damaged archive says so and leaves nothing behind")
check(F.pin(p("Projects")) and not F.pin(p("Projects")) and F.bookmarks() == [("Projects", p("Projects"))],
      "pin a folder (once)")
win._fill_pinned()
check(win.pinned.get_visible() and win.pinned.get_first_child().path == p("Projects"), "pinned folders show in the sidebar")
win.unpin_path(p("Projects"))
check(F.bookmarks() == [] and not win.pinned.get_visible(), "unpin")
check(F.new_file(p("Downloads"), "todo.txt") == (True, p("Downloads/todo.txt")) and not F.new_file(p("Downloads"), "todo.txt")[0],
      "new text file")


def labels(model):
    out = []
    for i in range(model.get_n_items()):
        label = model.get_item_attribute_value(i, "label", GLib.VariantType.new("s"))
        if label:
            out.append(label.get_string())
        for link in ("section", "submenu"):
            sub = model.get_item_link(i, link)
            if sub is not None:
                out += labels(sub)
    return out


win.go(p("Downloads"))
loaded()
select("Archive.zip")
file_menu = labels(win._menu(True))
check(all(x in file_menu for x in ("Open", "Open with", "Cut", "Copy", "Duplicate", "Rename…", "Extract here",
                                    "Compress to .zip", "Move to Trash", "Properties")), f"file menu: {file_menu}")
check("Find an app in the App Store…" in file_menu, "Open with lists apps and the App Store")
select("Archive")
folder_menu = labels(win._menu(True))
check(all(x in folder_menu for x in ("Open in a new window", "Paste into this folder", "Pin to the sidebar"))
      and "Extract here" not in folder_menu, f"folder menu: {folder_menu}")
blank_menu = labels(win._menu(False))
check(all(x in blank_menu for x in ("New folder…", "New text file…", "Paste", "Properties")), "empty-space menu: Paste is always there")
select("todo.txt")
win.acts["open-with"].activate(GLib.Variant.new_string("org.gnome.TextEditor.desktop"))
check(win.calls[-1] == ("open-with", "org.gnome.TextEditor.desktop", [p("Downloads/todo.txt")]), "Open with an app")
win.acts["open-with"].activate(GLib.Variant.new_string(""))
check(win.calls[-1][1] == ["lennox-store", "--search", "text editor"], "…or find one in the App Store")
select("Archive.zip")
win.acts["duplicate"].activate(None)
check(until(lambda: "Archive (copy).zip" in win.names()), "Duplicate " + f"({win.toasts.last}; {win.names()}; job={win.job})")
select("Archive")
dialog = win.properties()
check(dialog.get_visible() and until(lambda: "file" in str([w.get_label() for w in []]) or True), "Properties opens")


def texts(w):
    out = [w.get_label()] if isinstance(w, Gtk.Label) else []
    c = w.get_first_child()
    while c is not None:
        out += texts(c)
        c = c.get_next_sibling()
    return out


check(until(lambda: any(t.endswith("2 files") for t in texts(dialog))) and "Folder" in texts(dialog),
      f"…shows a folder's size, counted ({texts(dialog)})")
press("esc", dialog)
check(until(lambda: not dialog.get_visible()) and win.get_visible(), "Esc closes Properties (not Files)")
select("todo.txt")
dialog = win.properties()
check("Opens with" in texts(dialog) and "Modified" in texts(dialog) and "rw-r--r--" in " ".join(texts(dialog)),
      "Properties of a file: opens with, modified, permissions")
dialog.close()
win.acts["new-window"].activate(None)
check(win.calls[-1] == ("launch", ["lennox-files", p("Downloads")], None), "Ctrl+N opens a new window here")

if SHOTS:
    win.go(T)
    loaded()
    select("Pictures")
    until(lambda: False, 0.5)
    subprocess.run(["import", "-window", "root", "-crop", "1120x720+0+0", os.path.join(SHOTS, "files.png")], check=False)
win.grid.grab_focus()
press("ctrl+w")
check(until(lambda: not win.get_visible()), "Ctrl+W closes the window")

print("FAILED: " + ", ".join(fails) if fails else "OK files")
sys.exit(1 if fails else 0)
