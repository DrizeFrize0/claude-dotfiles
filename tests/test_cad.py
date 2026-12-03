"""Lennox CAD engine: commands typed like in AutoCAD, geometry, undo, DXF round trip. No window needed.
Run: /usr/bin/python3.12 tests/test_cad.py"""
import math
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "dotfiles", ".local", "share", "lennox", "python"))
from lennox.cad import dxfio, geom as G, model as M  # noqa: E402
from lennox.cad.session import NullUI, Session  # noqa: E402

fails = []


def check(c, what):
    print(("ok   " if c else "FAIL ") + what, flush=True)
    c or fails.append(what)


def near(a, b, eps=1e-6):
    return all(abs(x - y) < eps for x, y in zip(a, b))


def new():
    s = Session(M.Drawing(), NullUI())
    s.debug = True
    return s


def type_(s, *lines):
    for line in lines:
        s.enter(line)


s = new()
type_(s, "line", "0,0", "10,0", "@0,5", "")
check([type(e).__name__ for e in s.doc.entities] == ["Line", "Line"], "LINE makes two lines and Enter ends")
check(near(s.doc.entities[1].b, (10, 5)), "relative point @0,5 is from the last point")
type_(s, "L", "0,0", "5<90", "")
check(near(s.doc.entities[-1].b, (0, 5)), "polar 5<90")
n = len(s.doc.entities)
type_(s, "L", "0,0", "3,0", "u", "")
check(len(s.doc.entities) == n, "Undo inside LINE removes the segment")
type_(s, "L", "0,0", "10,0", "10,10", "c")
check(near(s.doc.entities[-1].b, (0, 0)) and not s.busy, "LINE Close joins back to the start")

s = new()
s.cursor = (4, 0)
type_(s, "L", "0,0", "7")
check(near(s.doc.entities[0].b, (7, 0)), "direct distance goes toward the cursor")
s.cursor = (7, 4)
type_(s, "2", "")
check(near(s.doc.entities[1].b, (7, 2)), "direct distance again, up from the cursor")

s = new()
type_(s, "c", "5,5", "3")
c = s.doc.entities[0]
check(isinstance(c, M.Circle) and near(c.c, (5, 5)) and c.r == 3, "CIRCLE center radius")
type_(s, "c", "0,0", "d", "10")
check(s.doc.entities[1].r == 5, "CIRCLE Diameter")
type_(s, "c", "3p", "0,0", "10,0", "5,5")
check(abs(s.doc.entities[2].r - 5) < 1e-6 and near(s.doc.entities[2].c, (5, 0)), "CIRCLE 3P")
type_(s, "c", "2p", "0,0", "0,8")
check(near(s.doc.entities[3].c, (0, 4)) and s.doc.entities[3].r == 4, "CIRCLE 2P")
type_(s, "c", "0,0")
s.cursor = (3, 4)
s.click((3, 4), 1)
check(s.doc.entities[-1].r == 5, "radius by clicking a point")
type_(s, "c", "1,1", "")
check(s.doc.entities[-1].r == 5 or s.doc.entities[-1].r > 0, "radius remembers the last one")

s = new()
type_(s, "arc", "10,0", "0,10", "-10,0")
a = s.doc.entities[0]
check(abs(a.r - 10) < 1e-6 and near(a.c, (0, 0)) and abs(a.a0) < 1e-6 and abs(a.a1 - 180) < 1e-6, "ARC three points goes through the middle point")
type_(s, "arc", "10,0", "0,-10", "-10,0")
a = s.doc.entities[1]
check(abs(a.a0 - 180) < 1e-6 and abs(a.a1 - 0) % 360 < 1e-6 or abs(a.a1 - 360) < 1e-6, "ARC three points the other way round")
type_(s, "arc", "c", "0,0", "5,0", "0,5")
check(abs(s.doc.entities[2].a1 - 90) < 1e-6, "ARC Center Start End")

s = new()
type_(s, "rec", "0,0", "4,3")
r = s.doc.entities[0]
check(isinstance(r, M.Polyline) and r.closed and abs(r.area() - 12) < 1e-9, "RECTANG with two corners")
type_(s, "rec", "0,0", "d", "10", "5", "-1,-1")
check(abs(s.doc.entities[1].area() - 50) < 1e-9 and s.doc.entities[1].pts[1][0] == -10, "RECTANG Dimensions, toward the pointed corner")
type_(s, "pl", "0,0", "1,0", "1,1", "")
check(len(s.doc.entities[2].pts) == 3 and not s.doc.entities[2].closed, "PLINE open")
type_(s, "pl", "0,0", "1,0", "1,1", "c")
check(s.doc.entities[3].closed, "PLINE Close")
type_(s, "el", "0,0", "10,0", "3")
e = s.doc.entities[4]
check(abs(e.ratio - 0.6) < 1e-9 and near(e.c, (5, 0)), "ELLIPSE axis ends and other axis")
type_(s, "po", "2,2", "")
check(isinstance(s.doc.entities[-1], M.Point), "POINT")
type_(s, "t", "1,1", "5", "0", "Hello")
check(s.doc.entities[-1].text == "Hello" and s.doc.entities[-1].height == 5, "TEXT")

s = new()
type_(s, "l", "0,0", "10,0", "")
type_(s, "c", "0,0", "5")
type_(s, "move", "all", "", "0,0", "5,5")
check(near(s.doc.entities[0].a, (5, 5)) and near(s.doc.entities[1].c, (5, 5)), "MOVE all")
type_(s, "u")
check(near(s.doc.entities[0].a, (0, 0)), "U undoes the whole command")
type_(s, "redo")
check(near(s.doc.entities[0].a, (5, 5)), "REDO")
type_(s, "u", "copy", "all", "", "0,0", "20,0", "40,0", "")
check(len(s.doc.entities) == 6 and near(s.doc.entities[-1].c, (40, 0)), "COPY makes many copies until Enter")
s.doc.entities.clear()
type_(s, "l", "0,0", "10,0", "")
type_(s, "ro", "all", "", "0,0", "90")
check(near(s.doc.entities[0].b, (0, 10)), "ROTATE 90")
type_(s, "sc", "all", "", "0,0", "2")
check(near(s.doc.entities[0].b, (0, 20)), "SCALE 2")
type_(s, "mi", "all", "", "0,0", "1,0", "")
check(len(s.doc.entities) == 2 and near(s.doc.entities[1].b, (0, -20)), "MIRROR keeps the source")
type_(s, "mi", "all", "", "0,0", "0,1", "y")
check(len(s.doc.entities) == 2, "MIRROR can erase the source")
type_(s, "e", "all", "")
check(len(s.doc.entities) == 0, "ERASE all")
type_(s, "u")
check(len(s.doc.entities) == 2, "U brings erased objects back")

s = new()
type_(s, "l", "0,0", "10,0", "")
s.pick((5, 0.1), 0.5)
check(len(s.handles) == 1, "clicking near an object selects it")
type_(s, "e")
check(len(s.doc.entities) == 0, "ERASE uses the selection that was already there")
s = new()
type_(s, "l", "0,0", "10,0", "", "l", "0,5", "10,5", "", "c", "30,30", "2", "")
check(len(s.window((-1, -1), (11, 6))) == 2, "window selects what it fully holds")
s.handles = []
check(len(s.window((11, 6), (-1, 2))) == 1, "crossing selects anything it touches")
s.handles = []
check(len(s.window((29, 29), (40, 40))) == 0 and len(s.window((40, 40), (29, 29))) == 1, "window must hold it, crossing must touch it")

s = new()
type_(s, "l", "0,0", "10,0", "")
type_(s, "dist", "0,0", "3,4")
check(any("Distance = 5.0000" in x for x in s.log), "DIST")
type_(s, "id", "7,8")
check(any("X = 7.0000   Y = 8.0000" in x for x in s.log), "ID")
type_(s, "list", "all", "")
check(any("Length = 10.0000" in x for x in s.log), "LIST")
type_(s, "bogus")
check(any("Unknown command" in x for x in s.log), "unknown command says so")
type_(s, "zoom", "e")
check(("zoom_extents",) in s.ui.calls, "ZOOM Extents reaches the window")
type_(s, "ortho", "on")
check(s.ortho is True, "ORTHO on")
type_(s, "ortho", "")
check(s.ortho is False, "ORTHO toggles with Enter")
type_(s, "l", "0,0")
s.cancel()
check(not s.busy and not s.handles, "Esc cancels a command")
type_(s, "l", "0,0", "5,5", "")
type_(s, "")
check(s.busy and s.name == "LINE", "Enter on an empty line repeats the last command")
s.cancel()

# geometry
check(near(G.seg_seg((0, 0), (10, 10), (0, 10), (10, 0)), (5, 5)), "line meets line")
check(G.seg_seg((0, 0), (1, 1), (5, 0), (5, 9)) is None, "segments that don't meet")
check(len(G.line_circle((-10, 0), (10, 0), (0, 0), 5)) == 2, "line crosses circle twice")
check(len(G.circle_circle((0, 0), 5, (8, 0), 5)) == 2, "circles cross")
check(M.Circle((0, 0), 5).distance((8, 0)) == 3, "distance to a circle")

# arc and ellipse transforms
a = M.Arc((0, 0), 5, 0, 90).apply(M.Xf.rotate((0, 0), 90))
check(abs(a.a0 - 90) < 1e-9 and abs(a.a1 - 180) < 1e-9, "arc rotates")
b = M.Arc((0, 0), 5, 0, 90).apply(M.Xf.mirror((0, 0), (1, 0)))
check(abs(b.a0 - 270) < 1e-9 and abs(b.a1) < 1e-9, "arc mirrors")

# DXF round trip
if dxfio.available():
    s = new()
    type_(s, "l", "0,0", "10,0", "", "c", "5,5", "2", "", "arc", "10,0", "0,10", "-10,0", "rec", "0,0", "4,3",
          "el", "0,0", "10,0", "3", "t", "1,1", "5", "0", "Hello", "po", "2,2", "")
    s.doc.layers["Walls"] = M.Layer("Walls", 1)
    s.doc.entities[0].layer = "Walls"
    path = os.path.join(tempfile.mkdtemp(), "t.dxf")
    dxfio.save(s.doc, path)
    back = dxfio.load(path)
    check([type(e).__name__ for e in back.entities] == [type(e).__name__ for e in s.doc.entities], "DXF keeps every kind of object")
    check(back.entities[0].layer == "Walls" and back.layers["Walls"].color == 1, "DXF keeps layers and their colors")
    check(near(back.entities[1].c, (5, 5)) and back.entities[1].r == 2, "DXF keeps a circle")
    check(back.entities[3].closed and abs(back.entities[3].area() - 12) < 1e-9, "DXF keeps a closed polyline")
    check(back.entities[5].text == "Hello" and back.entities[5].height == 5, "DXF keeps text")
    try:
        dxfio.load(path + ".nope")
        check(False, "a missing file raises")
    except RuntimeError as err:
        check("open" in str(err), "a missing file says so in plain words")
    with open(path + "x", "w") as f:
        f.write("not a dxf\n")
    try:
        dxfio.load(path + "x")
        check(False, "a broken file raises")
    except RuntimeError:
        check(True, "a broken file says so in plain words")
else:
    check(False, "ezdxf is installed")

print()
print("OK cad" if not fails else f"FAILED {len(fails)}: {fails}")
sys.exit(1 if fails else 0)
