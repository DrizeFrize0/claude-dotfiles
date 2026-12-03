"""The commands: each is a generator that asks for what it needs (see session.py). Names and aliases follow AutoCAD."""

import math

from . import geom as G
from . import model as M

ALIASES = {
    "L": "LINE", "C": "CIRCLE", "A": "ARC", "REC": "RECTANG", "RECT": "RECTANG", "PL": "PLINE", "EL": "ELLIPSE",
    "PO": "POINT", "T": "TEXT", "DT": "TEXT", "MT": "TEXT", "MTEXT": "TEXT", "E": "ERASE", "DEL": "ERASE", "M": "MOVE",
    "CO": "COPY", "CP": "COPY", "RO": "ROTATE", "SC": "SCALE", "MI": "MIRROR", "U": "UNDO", "Z": "ZOOM", "P": "PAN",
    "DI": "DIST", "LI": "LIST", "LS": "LIST", "RE": "REGEN", "F8": "ORTHO", "F10": "POLAR", "F7": "GRID", "F9": "SNAP",
    "OS": "OSNAP", "EXIT": "QUIT", "CLOSE": "QUIT", "POLYLINE": "PLINE", "RECTANGLE": "RECTANG", "RECTANGULAR": "RECTANG",
    "SELECTALL": "SELALL", "AI_SELALL": "SELALL",
}


INSTANT = ("UNDO", "REDO", "SELALL")     # act at once: not a command that can be undone, not repeated with Enter


def resolve(word):
    w = word.upper()
    w = ALIASES.get(w, w)
    return w if w in COMMANDS or w in INSTANT else None


def _rect(a, b):
    return [(a[0], a[1]), (b[0], a[1]), (b[0], b[1]), (a[0], b[1])]


# ---------------------------------------------------------------- drawing

def cmd_line(s):
    p = yield s.pt("Specify first point")
    if p is None:
        if not s.doc.entities or not isinstance(s.doc.entities[-1], M.Line):
            return
        p = s.doc.entities[-1].b
    start, made = p, []
    while True:
        keys = (["Close"] if len(made) >= 2 else []) + (["Undo"] if made else [])
        q = yield s.pt("Specify next point", base=p, keys=keys, rubber=lambda c, p=p: [M.Line(p, c)])
        if q is None:
            return
        if q == "Undo":
            s.doc.remove(made.pop())
            p = made[-1].b if made else start
            continue
        if q == "Close":
            made.append(s.doc.new(M.Line(p, start)))
            return
        made.append(s.doc.new(M.Line(p, q)))
        p = q


def cmd_circle(s):
    c = yield s.pt("Specify center point for circle or", keys=["3P", "2P", "Ttr"])
    if c is None:
        return
    if c == "3P":
        a = yield s.pt("Specify first point on circle")
        if a is None:
            return
        b = yield s.pt("Specify second point on circle", base=a, rubber=lambda q: [M.Line(a, q)])
        if b is None:
            return
        got = yield s.pt("Specify third point on circle", rubber=lambda q: _three(a, b, q))
        if got is None:
            return
        res = G.circle_3p(a, b, got)
        if not res:
            s.say("Those three points are in a line.")
            return
        s.doc.new(M.Circle(*res))
        return
    if c == "2P":
        a = yield s.pt("Specify first end point of circle's diameter")
        if a is None:
            return
        b = yield s.pt("Specify second end point of circle's diameter", base=a,
                       rubber=lambda q: [M.Circle(G.mid(a, q), G.dist(a, q) / 2)])
        if b is None:
            return
        if G.dist(a, b) < 1e-9:
            s.say("The two points are the same.")
            return
        s.doc.new(M.Circle(G.mid(a, b), G.dist(a, b) / 2))
        return
    if c == "Ttr":
        s.say("Tan Tan Radius comes with the editing tools (next stage).")
        return
    last = s.memory.get("radius")
    r = yield s.num("Specify radius of circle", default=last, base=c, keys=["Diameter"],
                    rubber=lambda q: [M.Circle(c, G.dist(c, q))])
    if r == "Diameter":
        r = yield s.num("Specify diameter of circle", default=(last * 2 if last else None), base=c,
                        rubber=lambda q: [M.Circle(c, G.dist(c, q) / 2)])
        if r is not None:
            r = r / 2
    if r is None or r <= 0:
        if r is not None:
            s.say("Requires a positive number.")
        return
    s.memory["radius"] = r
    s.doc.new(M.Circle(c, r))


def _three(a, b, q):
    res = G.circle_3p(a, b, q)
    return [M.Circle(*res)] if res else [M.Line(a, b), M.Line(b, q)]


def arc_through(a, b, c):
    """The arc that starts at a, passes b and ends at c."""
    res = G.circle_3p(a, b, c)
    if not res:
        return None
    cen, r = res
    a0, a1, a2 = G.angle(cen, a), G.angle(cen, b), G.angle(cen, c)
    if G.on_arc(a1, a0, a2):
        return M.Arc(cen, r, a0, a2)
    return M.Arc(cen, r, a2, a0)


def cmd_arc(s):
    a = yield s.pt("Specify start point of arc or", keys=["Center"])
    if a is None:
        return
    if a == "Center":
        c = yield s.pt("Specify center point of arc")
        if c is None:
            return
        st = yield s.pt("Specify start point of arc", base=c, rubber=lambda q: [M.Line(c, q)])
        if st is None:
            return
        r = G.dist(c, st)
        a0 = G.angle(c, st)
        en = yield s.pt("Specify end point of arc (hold the direction)", base=c,
                        rubber=lambda q: [M.Arc(c, r, a0, G.angle(c, q))])
        if en is None:
            return
        if r < 1e-9 or G.angle(c, en) == a0:
            s.say("That arc has no length.")
            return
        s.doc.new(M.Arc(c, r, a0, G.angle(c, en)))
        return
    b = yield s.pt("Specify second point of arc", base=a, rubber=lambda q: [M.Line(a, q)])
    if b is None:
        return
    e = yield s.pt("Specify end point of arc", rubber=lambda q: [arc_through(a, b, q) or M.Line(a, q)])
    if e is None:
        return
    arc = arc_through(a, b, e)
    if arc is None:
        s.say("Those three points are in a line.")
        return
    s.doc.new(arc)


def cmd_rectang(s):
    a = yield s.pt("Specify first corner point")
    if a is None:
        return
    while True:
        b = yield s.pt("Specify other corner point or", base=a, keys=["Dimensions"],
                       rubber=lambda q: [M.Polyline(_rect(a, q), True)])
        if b is None:
            return
        if b != "Dimensions":
            break
        w = yield s.num("Specify length for rectangles", default=s.memory.get("rw"))
        if w is None:
            return
        h = yield s.num("Specify width for rectangles", default=s.memory.get("rh"))
        if h is None:
            return
        s.memory["rw"], s.memory["rh"] = w, h

        def ghost(q, a=a, w=w, h=h):
            return [M.Polyline(_rect(a, (a[0] + math.copysign(w, q[0] - a[0] or 1), a[1] + math.copysign(h, q[1] - a[1] or 1))), True)]
        b2 = yield s.pt("Specify other corner point or", base=a, rubber=ghost)
        if b2 is None:
            return
        b = (a[0] + math.copysign(w, b2[0] - a[0] or 1), a[1] + math.copysign(h, b2[1] - a[1] or 1))
        break
    if abs(b[0] - a[0]) < 1e-9 or abs(b[1] - a[1]) < 1e-9:
        s.say("That rectangle has no area.")
        return
    s.doc.new(M.Polyline(_rect(a, b), True))


def cmd_pline(s):
    a = yield s.pt("Specify start point")
    if a is None:
        return
    pts = [a]
    while True:
        keys = (["Close"] if len(pts) > 2 else []) + (["Undo"] if len(pts) > 1 else [])
        q = yield s.pt("Specify next point", base=pts[-1], keys=keys,
                       rubber=lambda c: [M.Polyline(pts + [c], False)])
        if q is None:
            break
        if q == "Undo":
            pts.pop()
            continue
        if q == "Close":
            s.doc.new(M.Polyline(pts, True))
            return
        pts.append(q)
    if len(pts) > 1:
        s.doc.new(M.Polyline(pts, False))


def cmd_ellipse(s):
    a = yield s.pt("Specify axis endpoint of ellipse or", keys=["Center"])
    if a is None:
        return
    if a == "Center":
        c = yield s.pt("Specify center of ellipse")
        if c is None:
            return
        e1 = yield s.pt("Specify endpoint of axis", base=c, rubber=lambda q: [M.Line(c, q)])
        if e1 is None:
            return
        major = (e1[0] - c[0], e1[1] - c[1])
    else:
        e1 = yield s.pt("Specify other endpoint of axis", base=a, rubber=lambda q: [M.Line(a, q)])
        if e1 is None:
            return
        c = G.mid(a, e1)
        major = (e1[0] - c[0], e1[1] - c[1])
    half = math.hypot(*major)
    if half < 1e-9:
        s.say("The axis has no length.")
        return

    def ghost(q):
        return [M.Ellipse(c, major, min(max(G.dist(c, q) / half, 1e-3), 1.0))]
    d = yield s.num("Specify distance to other axis", base=c, rubber=ghost)
    if d is None or d <= 0:
        return
    s.doc.new(M.Ellipse(c, major, min(d / half, 1.0)))


def cmd_point(s):
    while True:
        p = yield s.pt("Specify a point")
        if p is None:
            return
        s.doc.new(M.Point(p))


def cmd_text(s):
    p = yield s.pt("Specify start point of text")
    if p is None:
        return
    h = yield s.num("Specify height", default=s.memory.get("th", 2.5), base=p)
    if h is None or h <= 0:
        return
    s.memory["th"] = h
    rot = yield s.num("Specify rotation angle of text", default=0.0, base=p, angle=True)
    if rot is None:
        return
    text = yield s.text("Enter text")
    if text:
        s.doc.new(M.Text(p, text, h, rot))


# ---------------------------------------------------------------- modify

def _grab(s, objs):
    """Objects that can be changed: not on a locked layer."""
    return [e for e in objs if not s.doc.layers[e.layer].locked] if objs else []


def cmd_erase(s):
    objs = _grab(s, (yield s.select()))
    for e in objs:
        s.doc.remove(e)
    if objs:
        s.say(f"{len(objs)} found")


def cmd_move(s):
    objs = _grab(s, (yield s.select()))
    if not objs:
        return
    a = yield s.pt("Specify base point", rubber=None)
    if a is None:
        return

    def ghost(q):
        return [e.moved(q[0] - a[0], q[1] - a[1]) for e in objs]
    b = yield s.pt("Specify second point", base=a, rubber=ghost)
    if b is None:
        return
    for e in objs:
        s.doc.replace(e.moved(b[0] - a[0], b[1] - a[1]))


def cmd_copy(s):
    objs = _grab(s, (yield s.select()))
    if not objs:
        return
    a = yield s.pt("Specify base point")
    if a is None:
        return
    count = 0
    while True:
        def ghost(q):
            return [e.moved(q[0] - a[0], q[1] - a[1]) for e in objs]
        b = yield s.pt("Specify second point", base=a, rubber=ghost, keys=["Exit"])
        if b is None or b == "Exit":
            break
        for e in objs:
            copy = e.moved(b[0] - a[0], b[1] - a[1])
            copy.handle = None
            s.doc.add(copy)
        count += 1
    if not count:
        return


def cmd_rotate(s):
    objs = _grab(s, (yield s.select()))
    if not objs:
        return
    base = yield s.pt("Specify base point")
    if base is None:
        return

    def ghost(q):
        return [e.apply(M.Xf.rotate(base, G.angle(base, q))) for e in objs]
    ang = yield s.num("Specify rotation angle or", base=base, angle=True, keys=["Copy", "Reference"], rubber=ghost)
    keep = False
    if ang == "Copy":
        keep = True
        ang = yield s.num("Specify rotation angle", base=base, angle=True, keys=["Reference"], rubber=ghost)
    if ang == "Reference":
        ref = yield s.num("Specify the reference angle", default=0.0, base=base, angle=True)
        if ref is None:
            return
        new = yield s.num("Specify the new angle", base=base, angle=True)
        if new is None:
            return
        ang = new - ref
    if ang is None:
        return
    for e in objs:
        r = e.apply(M.Xf.rotate(base, ang))
        if keep:
            r.handle = None
            s.doc.add(r)
        else:
            s.doc.replace(r)


def cmd_scale(s):
    objs = _grab(s, (yield s.select()))
    if not objs:
        return
    base = yield s.pt("Specify base point")
    if base is None:
        return

    k = yield s.num("Specify scale factor or", keys=["Copy", "Reference"], base=base)
    keep = False
    if k == "Copy":
        keep = True
        k = yield s.num("Specify scale factor or", keys=["Reference"], base=base)
    if k == "Reference":
        ref = yield s.num("Specify reference length", default=1.0)
        if ref is None:
            return
        new = yield s.num("Specify new length")
        if new is None or ref == 0:
            return
        k = new / ref
    if k is None or k <= 0:
        if k is not None:
            s.say("The scale factor must be more than zero.")
        return
    for e in objs:
        r = e.apply(M.Xf.scaled(base, k))
        if keep:
            r.handle = None
            s.doc.add(r)
        else:
            s.doc.replace(r)


def cmd_mirror(s):
    objs = _grab(s, (yield s.select()))
    if not objs:
        return
    a = yield s.pt("Specify first point of mirror line")
    if a is None:
        return

    def ghost(q):
        return [e.apply(M.Xf.mirror(a, q)) for e in objs] if G.dist(a, q) > 1e-9 else []
    b = yield s.pt("Specify second point of mirror line", base=a, rubber=ghost)
    if b is None or G.dist(a, b) < 1e-9:
        return
    erase = yield s.key("Erase source objects?", ["Yes", "No"], default="No")
    for e in objs:
        r = e.apply(M.Xf.mirror(a, b))
        if erase == "Yes":
            s.doc.replace(r)
        else:
            r.handle = None
            s.doc.add(r)


# ---------------------------------------------------------------- inquiry and view

def cmd_dist(s):
    a = yield s.pt("Specify first point")
    if a is None:
        return
    b = yield s.pt("Specify second point", base=a, rubber=lambda q: [M.Line(a, q)])
    if b is None:
        return
    s.say(f"Distance = {G.dist(a, b):.4f},  Angle in XY Plane = {G.angle(a, b):.4f}")
    s.say(f"Delta X = {b[0] - a[0]:.4f},  Delta Y = {b[1] - a[1]:.4f}")


def cmd_id(s):
    p = yield s.pt("Specify point")
    if p is not None:
        s.say(f"X = {p[0]:.4f}   Y = {p[1]:.4f}   Z = 0.0000")


def describe(e):
    out = [f"{e.kind}   Layer: {e.layer}"]
    if isinstance(e, M.Line):
        out += [f"  from point, X={e.a[0]:.4f}  Y={e.a[1]:.4f}", f"    to point, X={e.b[0]:.4f}  Y={e.b[1]:.4f}",
                f"  Length = {e.length():.4f},  Angle in XY Plane = {G.angle(e.a, e.b):.4f}"]
    elif isinstance(e, M.Circle):
        out += [f"  center point, X={e.c[0]:.4f}  Y={e.c[1]:.4f}", f"  radius {e.r:.4f}",
                f"  circumference {2 * math.pi * e.r:.4f}", f"  area {math.pi * e.r * e.r:.4f}"]
    elif isinstance(e, M.Arc):
        out += [f"  center point, X={e.c[0]:.4f}  Y={e.c[1]:.4f}", f"  radius {e.r:.4f}",
                f"  start angle {e.a0:.4f}  end angle {e.a1:.4f}",
                f"  length {math.radians(e.span()) * e.r:.4f}"]
    elif isinstance(e, M.Polyline):
        out += [f"  {'Closed' if e.closed else 'Open'}, {len(e.pts)} vertices", f"  length {e.length():.4f}"]
        if e.closed:
            out.append(f"  area {e.area():.4f}")
    elif isinstance(e, M.Text):
        out += [f"  text '{e.text}'", f"  height {e.height:.4f}  rotation {e.rotation:.4f}"]
    return out


def cmd_list(s):
    objs = yield s.select()
    for e in objs or []:
        for line in describe(e):
            s.say(line)


def cmd_zoom(s):
    k = yield s.pt("Specify corner of window, enter a scale factor (nX), or", number=True,
                   keys=["All", "Extents", "Window", "Previous", "Scale"], default="Extents")
    if k in ("All", "Extents", None):
        s.ui.zoom_extents()
    elif k == "Previous":
        s.ui.zoom_previous()
    elif k == "Scale":
        f = yield s.num("Enter a scale factor (nX)", default=1.0)
        if f:
            s.ui.zoom_scale(f)
    elif k == "Window":
        a = yield s.pt("Specify first corner")
        if a is None:
            return
        b = yield s.pt("Specify opposite corner", base=a)
        if b is not None:
            s.ui.zoom_window(a, b)
    elif isinstance(k, float):
        s.ui.zoom_scale(k)
    else:
        b = yield s.pt("Specify opposite corner", base=k)
        if b is not None:
            s.ui.zoom_window(k, b)


def cmd_pan(s):
    a = yield s.pt("Specify base point")
    if a is None:
        return
    b = yield s.pt("Specify second point", base=a)
    if b is not None:
        s.ui.pan_by(b[0] - a[0], b[1] - a[1])


def cmd_regen(s):
    s.ui.regen()
    s.say("Regenerating model.")


def _toggle(name, label):
    def run(s):
        v = yield s.key(f"Enter mode for {label}", ["ON", "OFF"], default="ON" if not getattr(s, name) else "OFF")
        if v is None:
            return
        setattr(s, name, v == "ON")
        s.say(f"<{label} {v.lower()}>")
        s.ui.toggled(name, v == "ON")
    return run


def cmd_osnap(s):
    v = yield s.key("Object snap mode", ["ON", "OFF"], default="OFF" if s.osnap else "ON")
    if v is not None:
        s.osnap = v == "ON"
        s.say(f"<Object snap {v.lower()}>")
        s.ui.toggled("osnap", s.osnap)


def _file(name):
    def run(s):
        getattr(s.ui, name)()
    return run


COMMANDS = {
    "LINE": cmd_line, "CIRCLE": cmd_circle, "ARC": cmd_arc, "RECTANG": cmd_rectang, "PLINE": cmd_pline,
    "ELLIPSE": cmd_ellipse, "POINT": cmd_point, "TEXT": cmd_text,
    "ERASE": cmd_erase, "MOVE": cmd_move, "COPY": cmd_copy, "ROTATE": cmd_rotate, "SCALE": cmd_scale, "MIRROR": cmd_mirror,
    "DIST": cmd_dist, "ID": cmd_id, "LIST": cmd_list,
    "ZOOM": cmd_zoom, "PAN": cmd_pan, "REGEN": cmd_regen,
    "ORTHO": _toggle("ortho", "Ortho"), "POLAR": _toggle("polar", "Polar"), "GRID": _toggle("grid", "Grid"),
    "SNAP": _toggle("snap", "Snap"), "OSNAP": cmd_osnap,
    "NEW": _file("file_new"), "OPEN": _file("file_open"), "SAVE": _file("file_save"), "QSAVE": _file("file_save"),
    "SAVEAS": _file("file_saveas"), "QUIT": _file("quit"),
}
