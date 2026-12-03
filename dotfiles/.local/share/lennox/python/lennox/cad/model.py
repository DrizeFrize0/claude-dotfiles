"""The drawing: objects (line, circle, arc, polyline, ellipse, point, text), layers, undo snapshots."""

import copy
import math

from . import geom as G

ARC_STEPS = 48


class Xf:
    """A move, rotation, scale or mirror: how every point (and angle) of an object changes."""

    def __init__(self, fn, scale=1.0, rot=0.0, flip=False, axis=0.0):
        self.fn, self.scale, self.rot, self.flip, self.axis = fn, scale, rot, flip, axis

    def point(self, p):
        return self.fn(p)

    def vec(self, v):
        a, b = self.fn((0.0, 0.0)), self.fn(v)
        return (b[0] - a[0], b[1] - a[1])

    def ang(self, deg):
        return (2 * self.axis - deg) % 360 if self.flip else (deg + self.rot) % 360

    @staticmethod
    def move(dx, dy):
        return Xf(lambda p: (p[0] + dx, p[1] + dy))

    @staticmethod
    def rotate(base, deg):
        c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
        return Xf(lambda p: (base[0] + (p[0] - base[0]) * c - (p[1] - base[1]) * s,
                             base[1] + (p[0] - base[0]) * s + (p[1] - base[1]) * c), rot=deg)

    @staticmethod
    def scaled(base, k):
        return Xf(lambda p: (base[0] + (p[0] - base[0]) * k, base[1] + (p[1] - base[1]) * k), scale=k)

    @staticmethod
    def mirror(a, b):
        phi = G.angle(a, b)
        c, s = math.cos(math.radians(2 * phi)), math.sin(math.radians(2 * phi))
        return Xf(lambda p: (a[0] + (p[0] - a[0]) * c + (p[1] - a[1]) * s,
                             a[1] + (p[0] - a[0]) * s - (p[1] - a[1]) * c), flip=True, axis=phi)


class Entity:
    kind = "?"

    def __init__(self, layer="0", color=None, linetype=None):
        self.handle = None
        self.layer, self.color, self.linetype = layer, color, linetype

    def clone(self):
        e = copy.deepcopy(self)
        e.handle = None
        return e

    def moved(self, dx, dy):
        return self.apply(Xf.move(dx, dy))

    def apply(self, xf):
        e = self.clone()
        e._apply(xf)
        e.handle = self.handle
        return e

    # subclasses: _apply(xf), prims(), snaps(), points(), label()
    def prims(self):
        return []

    def snaps(self):
        return []

    def points(self):
        return []

    def bounds(self):
        pts = []
        for p in self.prims():
            if p[0] == "s":
                pts += [p[1], p[2]]
            else:
                c, r = p[1], p[2]
                pts += [(c[0] - r, c[1] - r), (c[0] + r, c[1] + r)]
        return G.bbox(pts) if pts else None

    def distance(self, p):
        best = 1e300
        for pr in self.prims():
            if pr[0] == "s":
                best = min(best, G.dist(p, G.seg_closest(pr[1], pr[2], p)[0]))
            else:
                _k, c, r, a0, a1 = pr
                if a1 is None or G.on_arc(G.angle(c, p), a0, a1):
                    best = min(best, abs(G.dist(p, c) - r))
                else:
                    best = min(best, G.dist(p, G.polar(c, a0, r)), G.dist(p, G.polar(c, a1, r)))
        return best


class Line(Entity):
    kind = "LINE"

    def __init__(self, a, b, **kw):
        super().__init__(**kw)
        self.a, self.b = tuple(a), tuple(b)

    def _apply(self, xf):
        self.a, self.b = xf.point(self.a), xf.point(self.b)

    def prims(self):
        return [("s", self.a, self.b)]

    def snaps(self):
        return [("endpoint", self.a), ("endpoint", self.b), ("midpoint", G.mid(self.a, self.b))]

    def points(self):
        return [self.a, self.b]

    def length(self):
        return G.dist(self.a, self.b)


class Circle(Entity):
    kind = "CIRCLE"

    def __init__(self, c, r, **kw):
        super().__init__(**kw)
        self.c, self.r = tuple(c), float(r)

    def _apply(self, xf):
        self.c, self.r = xf.point(self.c), self.r * xf.scale

    def prims(self):
        return [("c", self.c, self.r, 0.0, None)]

    def snaps(self):
        c, r = self.c, self.r
        return [("center", c)] + [("quadrant", G.polar(c, a, r)) for a in (0, 90, 180, 270)]

    def points(self):
        return [self.c]


class Arc(Entity):
    kind = "ARC"

    def __init__(self, c, r, a0, a1, **kw):
        super().__init__(**kw)
        self.c, self.r, self.a0, self.a1 = tuple(c), float(r), float(a0) % 360, float(a1) % 360

    def _apply(self, xf):
        self.c, self.r = xf.point(self.c), self.r * xf.scale
        a0, a1 = xf.ang(self.a0), xf.ang(self.a1)
        self.a0, self.a1 = (a1, a0) if xf.flip else (a0, a1)

    def prims(self):
        return [("c", self.c, self.r, self.a0, self.a1)]

    def start(self):
        return G.polar(self.c, self.a0, self.r)

    def end(self):
        return G.polar(self.c, self.a1, self.r)

    def snaps(self):
        mid_angle = self.a0 + ((self.a1 - self.a0) % 360) / 2
        return [("endpoint", self.start()), ("endpoint", self.end()), ("midpoint", G.polar(self.c, mid_angle, self.r)),
                ("center", self.c)]

    def points(self):
        return [self.c, self.start(), self.end()]

    def span(self):
        return (self.a1 - self.a0) % 360 or 360


class Polyline(Entity):
    kind = "LWPOLYLINE"

    def __init__(self, pts, closed=False, **kw):
        super().__init__(**kw)
        self.pts = [tuple(p) for p in pts]
        self.closed = closed

    def _apply(self, xf):
        self.pts = [xf.point(p) for p in self.pts]

    def segments(self):
        n = len(self.pts)
        out = [(self.pts[i], self.pts[i + 1]) for i in range(n - 1)]
        if self.closed and n > 2:
            out.append((self.pts[-1], self.pts[0]))
        return out

    def prims(self):
        return [("s", a, b) for a, b in self.segments()]

    def snaps(self):
        return [("endpoint", p) for p in self.pts] + [("midpoint", G.mid(a, b)) for a, b in self.segments()]

    def points(self):
        return list(self.pts)

    def length(self):
        return sum(G.dist(a, b) for a, b in self.segments())

    def area(self):
        s = sum(a[0] * b[1] - b[0] * a[1] for a, b in self.segments())
        return abs(s) / 2


class Ellipse(Entity):
    kind = "ELLIPSE"

    def __init__(self, c, major, ratio, t0=0.0, t1=2 * math.pi, **kw):
        super().__init__(**kw)
        self.c, self.major, self.ratio, self.t0, self.t1 = tuple(c), tuple(major), float(ratio), t0, t1

    def _apply(self, xf):
        self.c, self.major = xf.point(self.c), xf.vec(self.major)
        if xf.flip:
            self.t0, self.t1 = -self.t1, -self.t0

    def full(self):
        return abs((self.t1 - self.t0) % (2 * math.pi)) < 1e-9 or abs(self.t1 - self.t0 - 2 * math.pi) < 1e-9

    def sample(self, n=ARC_STEPS * 2):
        span = (self.t1 - self.t0) % (2 * math.pi) or 2 * math.pi
        return [G.ellipse_point(self.c, self.major, self.ratio, self.t0 + span * i / n) for i in range(n + 1)]

    def prims(self):
        pts = self.sample()
        return [("s", pts[i], pts[i + 1]) for i in range(len(pts) - 1)]

    def snaps(self):
        pts = [G.ellipse_point(self.c, self.major, self.ratio, t) for t in (0, math.pi / 2, math.pi, 3 * math.pi / 2)]
        return [("center", self.c)] + [("quadrant", p) for p in pts]

    def points(self):
        return [self.c]


class Point(Entity):
    kind = "POINT"

    def __init__(self, p, **kw):
        super().__init__(**kw)
        self.p = tuple(p)

    def _apply(self, xf):
        self.p = xf.point(self.p)

    def prims(self):
        return [("s", self.p, self.p)]

    def snaps(self):
        return [("node", self.p)]

    def points(self):
        return [self.p]


class Text(Entity):
    kind = "TEXT"

    def __init__(self, p, text, height=2.5, rotation=0.0, **kw):
        super().__init__(**kw)
        self.p, self.text, self.height, self.rotation = tuple(p), text, float(height), float(rotation)

    def _apply(self, xf):
        self.p, self.height = xf.point(self.p), self.height * xf.scale
        self.rotation = (self.rotation + xf.rot) % 360

    def box(self):
        """The four corners of the text's rectangle (about 0.6 of the height per character)."""
        w, h = max(len(self.text), 1) * self.height * 0.6, self.height
        return [G.polar(G.polar(self.p, self.rotation, x), self.rotation + 90, y) for x, y in ((0, 0), (w, 0), (w, h), (0, h))]

    def prims(self):
        b = self.box()
        return [("s", b[i], b[(i + 1) % 4]) for i in range(4)]

    def snaps(self):
        return [("insertion", self.p)]

    def points(self):
        return [self.p]

    def distance(self, p):
        b = self.box()
        if G.dist(p, G.mid(b[0], b[2])) <= G.dist(b[0], b[2]) / 2:
            return 0.0
        return super().distance(p)


class Layer:
    def __init__(self, name, color=7, linetype="Continuous", on=True, frozen=False, locked=False, lineweight=None):
        self.name, self.color, self.linetype = name, color, linetype
        self.on, self.frozen, self.locked, self.lineweight = on, frozen, locked, lineweight

    def visible(self):
        return self.on and not self.frozen


class Drawing:
    def __init__(self):
        self.entities = []
        self.layers = {"0": Layer("0")}
        self.current_layer = "0"
        self.version = 0
        self.skipped = {}            # object types a file had that the app doesn't draw yet
        self._next = 1

    def add(self, e):
        e.handle = self._next
        self._next += 1
        if e.layer not in self.layers:
            self.layers[e.layer] = Layer(e.layer)
        self.entities.append(e)
        self.version += 1
        return e

    def new(self, e):
        """Adds e on the current layer."""
        e.layer = self.current_layer
        return self.add(e)

    def remove(self, e):
        self.entities = [x for x in self.entities if x.handle != e.handle]
        self.version += 1

    def replace(self, e):
        """Puts e (same handle) in place of the object it was made from."""
        for i, x in enumerate(self.entities):
            if x.handle == e.handle:
                self.entities[i] = e
                self.version += 1
                return

    def get(self, handle):
        for e in self.entities:
            if e.handle == handle:
                return e
        return None

    def visible(self):
        return [e for e in self.entities if self.layers.get(e.layer, Layer(e.layer)).visible()]

    def editable(self):
        return [e for e in self.visible() if not self.layers.get(e.layer, Layer(e.layer)).locked]

    def extents(self):
        boxes = [b for b in (e.bounds() for e in self.visible()) if b]
        if not boxes:
            return None
        return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))

    def snapshot(self):
        return copy.deepcopy((self.entities, self.layers, self.current_layer, self._next))

    def restore(self, snap):
        self.entities, self.layers, self.current_layer, self._next = copy.deepcopy(snap)
        self.version += 1
