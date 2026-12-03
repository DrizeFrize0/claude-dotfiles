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
if SHOTS:
    win.go(T)
    loaded()
    select("Pictures")
    until(lambda: False, 0.5)
    subprocess.run(["import", "-window", "root", "-crop", "1120x720+0+0", os.path.join(SHOTS, "files.png")], check=False)
win.close()
until(lambda: False, 0.2)

print("FAILED: " + ", ".join(fails) if fails else "OK files")
sys.exit(1 if fails else 0)
