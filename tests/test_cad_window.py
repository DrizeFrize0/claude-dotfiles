"""The Lennox CAD window: tools, clicks, typed commands and keys on a virtual screen.
Run: xvfb-run -a -s "-screen 0 1400x900x24" /usr/bin/python3.12 tests/test_cad_window.py [SHOT_DIR]"""
import ctypes
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
T = os.path.realpath(tempfile.mkdtemp())
os.environ.update(HOME=T, XDG_RUNTIME_DIR=os.path.join(T, "run"), XDG_CONFIG_HOME=os.path.join(T, ".config"),
                  XDG_DATA_HOME=os.path.join(T, ".local", "share"), XDG_CACHE_HOME=os.path.join(T, ".cache"),
                  GDK_BACKEND="x11", GSK_RENDERER="cairo", NO_AT_BRIDGE="1", GIO_USE_VFS="local")
os.makedirs(os.path.join(T, "run"), exist_ok=True)
sys.path.insert(0, os.path.join(HERE, "..", "dotfiles", ".local", "share", "lennox", "python"))
from lennox.cad import app as A, model as M  # noqa: E402

SHOTS = sys.argv[1] if len(sys.argv) > 1 else None
fails = []


def check(c, what):
    print(("ok   " if c else "FAIL ") + what, flush=True)
    c or fails.append(what)


app, holder = A.run_window(dry=True)
app.register(None)
app.activate()
win = holder["win"]
from gi.repository import GLib  # noqa: E402
ctx = GLib.MainContext.default()
S = win.session
S.debug = True
C = win.canvas


def until(cond, s=6):
    end = time.time() + s
    while time.time() < end and not cond():
        ctx.iteration(False)
        time.sleep(0.01)
    return cond()


def settle(t=0.25):
    until(lambda: False, t)


X = ctypes.CDLL("libX11.so.6")
XT = ctypes.CDLL("libXtst.so.6")
X.XOpenDisplay.restype = ctypes.c_void_p
X.XOpenDisplay.argtypes = [ctypes.c_char_p]
X.XStringToKeysym.argtypes = [ctypes.c_char_p]
X.XStringToKeysym.restype = ctypes.c_ulong
X.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
X.XKeysymToKeycode.restype = ctypes.c_ubyte
X.XSetInputFocus.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
X.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
XT.XTestFakeKeyEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
dpy = X.XOpenDisplay(None)
NAMES = {"ctrl": "Control_L", "shift": "Shift_L", "esc": "Escape", "space": "space", "del": "Delete", "enter": "Return"}


def press(combo):
    X.XSetInputFocus(dpy, win.get_surface().get_xid(), 1, 0)
    settle(0.05)
    codes = [X.XKeysymToKeycode(dpy, X.XStringToKeysym(NAMES.get(k, k).encode())) for k in combo.split("+")]
    for code in codes:
        XT.XTestFakeKeyEvent(dpy, code, True, 0)
    for code in reversed(codes):
        XT.XTestFakeKeyEvent(dpy, code, False, 0)
    X.XSync(dpy, False)
    settle(0.2)


def typeit(text):
    for ch in text:
        press({" ": "space", ",": "comma", "@": "shift+at", "<": "shift+less", ".": "period", "-": "minus"}.get(ch, ch))


def click_at(p):
    """A left click at drawing point p, the way the mouse would do it."""
    x, y = C.w2s(p)
    C._motion(None, x, y)
    C._left_begin(None, x, y)
    C._left_end(type("G", (), {"get_current_event_state": lambda self: 0})(), 0, 0)
    settle(0.05)


win.present()
settle(0.6)
check(win.get_visible() and C.size[0] > 400, "the window opens with a drawing area")
check("Command:" in win.prompt.get_label(), "the command line says Command:")

# ---------------------------------------------------------------- tools and clicks
win.tool("LINE")
check(S.name == "LINE" and "Specify first point" in win.prompt.get_label(), "a tool button starts its command")
click_at((0, 0))
click_at((100, 0))
click_at((100, 60))
win.run("c")
check(len(S.doc.entities) == 3 and max(abs(v) for v in S.doc.entities[-1].b) < 1e-6, "clicking points draws, c closes")
win.tool("CIRCLE")
click_at((50, 30))
win.run("15")
check(isinstance(S.doc.entities[-1], M.Circle) and abs(S.doc.entities[-1].r - 15) < 1e-9, "circle: click the center, type the radius")

# object snap: the click lands on the line's end even if the mouse is a little off
S.osnap = True
win.tool("LINE")
x, y = C.w2s((100, 0))
C._motion(None, x + 4, y - 3)
check(C.hit and C.hit[0] == "endpoint" and abs(C.cur[0] - 100) < 1e-6 and abs(C.cur[1]) < 1e-6, "the cursor snaps to an endpoint")
S.cancel()
S.osnap_modes.add("midpoint")
win.tool("LINE")
x, y = C.w2s((50, 0))
C._motion(None, x + 3, y)
check(C.hit and C.hit[0] == "midpoint" and abs(C.cur[0] - 50) < 1e-9, "the cursor snaps to a midpoint")
S.cancel()
win.tool("LINE")
x, y = C.w2s((50, 30))
C._motion(None, x - 40, y)
S.osnap_modes.add("quadrant")
C._motion(None, *C.w2s((35, 30)))
check(C.hit and C.hit[0] == "quadrant", "quadrant snap on a circle")
S.cancel()
S.osnap_modes.discard("quadrant")

# ortho: a diagonal mouse draws a straight line
S.ortho = True
win.tool("LINE")
click_at((0, 100))
x, y = C.w2s((40, 103))
C._motion(None, x, y)
check(abs(C.cur[1] - 100) < 1e-6, "ortho keeps the line horizontal")
C._left_begin(None, x, y)
S.cancel()
S.ortho = False

# selecting with the mouse, then a command uses the selection
S.handles = []
click_at((50, 0.5))
check(len(S.handles) == 1, "a click selects the object under it")
n = len(S.doc.entities)
win.run("e")
check(len(S.doc.entities) == n - 1, "ERASE works on what was clicked first")
win.undo()
check(len(S.doc.entities) == n, "undo brings it back")

# window selection drag
C._left_begin(None, *C.w2s((-10, -10)))
C._left_update(None, *[a - b for a, b in zip(C.w2s((200, 200)), C.w2s((-10, -10)))])
check(C.box is not None, "dragging on empty space draws a selection box")
C._motion(None, *C.w2s((200, 200)))
C._left_end(type("G", (), {"get_current_event_state": lambda self: 0})(), 0, 0)
check(len(S.handles) == len(S.doc.entities), "the box selects what it surrounds")
S.handles = []

# zoom and pan
before = (C.scale, C.ox, C.oy)
C.zoom_scale(2.0)
check(abs(C.scale - before[0] * 2) < 1e-9, "zoom in")
C.zoom_extents()
check(C.scale > 0 and len(C.history) >= 2, "zoom extents")
C.zoom_previous()
check(abs(C.scale - before[0] * 2) < 1e-9, "zoom previous")
C.pan_by(10, 10)

# ---------------------------------------------------------------- keys: typing goes to the command line
win.entry.grab_focus_without_selecting()
settle(0.1)
typeit("line")
check(win.entry.get_text() == "line", "typing goes to the command line")
press("space")
check(S.name == "LINE" and win.entry.get_text() == "", "space acts as Enter")
typeit("0,0")
press("enter")
typeit("30,40")
press("enter")
press("enter")
check(not S.busy and isinstance(S.doc.entities[-1], M.Line) and S.doc.entities[-1].length() == 50, "typed points draw a line")
press("enter")
check(S.busy and S.name == "LINE", "Enter on an empty line repeats the command")
press("esc")
check(not S.busy and "Cancel" in "".join(S.log[-3:]), "Esc cancels")
S.handles = [S.doc.entities[-1].handle]
count = len(S.doc.entities)
press("del")
check(len(S.doc.entities) == count - 1, "Delete erases the selection")
press("ctrl+z")
check(len(S.doc.entities) == count, "Ctrl+Z undoes")
press("ctrl+y")
check(len(S.doc.entities) == count - 1, "Ctrl+Y redoes")
press("ctrl+z")
press("ctrl+a")
check(len(S.handles) == len(S.doc.visible()), "Ctrl+A selects everything")
S.handles = []
press("F8")
check(S.ortho is True and win.toggles["ortho"].get_active(), "F8 turns ortho on")
press("F8")
check(S.ortho is False, "F8 turns it off again")
press("F7")
check(S.grid is False, "F7 hides the grid")
press("F7")
press("F2")
check(win.log_scroll.get_min_content_height() > 100, "F2 opens the history")
press("F2")

# ---------------------------------------------------------------- files
path = os.path.join(T, "plan.dxf")
check(win._really_write(path) is True and os.path.exists(path), "save writes a DXF")
check(not win.modified(), "saved drawing isn't marked as changed")
win.run("l")
win.run("1,1")
win.run("2,2")
win.run("")
check(win.modified() and win.get_title().startswith("•"), "a change marks the title")
win.file_new()
check(win.dialogs and win.dialogs[-1][0].startswith("Save changes"), "New asks before throwing changes away")
win._set_doc(M.Drawing(), None)
check(win.load(path) and len(S.doc.entities) >= 4 and win.path == path, "open reads the file back")
settle(0.2)
doc = S.doc
doc.skipped = {"HATCH": 2}
win._write(path)
check(win.dialogs[-1][0] == "Saving would lose some objects", "saving over a file with unsupported objects asks first")
check(not win.load(os.path.join(T, "nothing.dxf")) and "open" in win.toasts.last.lower(), "opening a missing file says so")

if SHOTS:
    win.load(path)
    S.doc.skipped = {}
    for line in ("rec 200,20 260,70", "el 150,120 230,120 15", "arc 120,20 140,40 160,20", "t 20,130 6 0 Lennox_CAD"):
        parts = line.split()
        win.run(parts[0])
        for q in parts[1:]:
            win.run(q.replace("_", " "))
        S.cancel()
    S.doc.entities[1].color = 3
    win.tool("LINE")
    click_at((0, 0))
    x, y = C.w2s((60, 45))
    C._motion(None, x, y)
    C.zoom_extents()
    settle(0.4)
    C._motion(None, *C.w2s((60, 45)))
    settle(0.3)
    subprocess.run(["import", "-window", "root", os.path.join(SHOTS, "cad.png")], check=False)
    S.cancel()

print()
print("OK cad window" if not fails else f"FAILED {len(fails)}: {fails}")
sys.exit(1 if fails else 0)
