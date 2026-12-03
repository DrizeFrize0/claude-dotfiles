"""The command line brain: what you typed or clicked goes to the running command, which asks for the next thing.

A command is a generator: `p = yield s.pt("Specify first point")` asks for a point and gets it back when you
type x,y or click. The window (view.py) only draws, and passes clicks and text here, so all of this runs without GTK.
"""

import inspect
import re

from . import geom as G

NOTHING = object()


def fmt(v):
    if isinstance(v, tuple):
        return ",".join(fmt(x) for x in v)
    if isinstance(v, float):
        return f"{v:.4f}".rstrip("0").rstrip(".") or "0"
    return str(v)


class Req:
    def __init__(self, kind, prompt, keys=(), default=None, base=None, rubber=None, pickfirst=True, number=False,
                 angle=False, allow_empty=True):
        self.kind, self.prompt, self.keys, self.default = kind, prompt, list(keys), default
        self.base, self.rubber, self.pickfirst, self.number, self.angle = base, rubber, pickfirst, number, angle
        self.allow_empty = allow_empty


class NullUI:
    """What the command line calls to change the window; the real window replaces this, tests record it."""

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)

        def call(*args):
            self.calls.append((name,) + args)
        return call


def key_match(text, keys):
    t = text.strip().lower()
    if not t:
        return None
    for k in keys:
        if k.lower() == t:
            return k
    for k in keys:
        if k.lower().startswith(t):
            return k
    return None


def parse_point(text, base, cursor, last):
    """x,y   @dx,dy   @dist<angle   dist<angle   #x,y   or just a distance (toward the cursor, from base)."""
    t = text.strip().replace(" ", "")
    rel = t.startswith("@")
    t = t.lstrip("@#")
    ref = last if rel else (0.0, 0.0)
    try:
        if "<" in t:
            d, a = t.split("<", 1)
            return G.polar(ref or (0.0, 0.0), float(a), float(d))
        if "," in t:
            x, y = t.split(",", 1)
            return (ref[0] + float(x), ref[1] + float(y))
        if base is not None and cursor is not None and re.fullmatch(r"-?\d*\.?\d+", t):
            d = float(t)
            a = G.angle(base, cursor) if G.dist(base, cursor) > 1e-9 else 0.0
            return G.polar(base, a, d)
    except ValueError:
        return None
    return None


class Session:
    def __init__(self, doc, ui=None):
        from . import commands
        self.commands = commands
        self.doc = doc
        self.ui = ui or NullUI()
        self.handles = []                  # selected objects
        self.undo_stack, self.redo_stack = [], []
        self.gen = self.req = None
        self.name = self.last_name = ""
        self.cursor = (0.0, 0.0)
        self.lastpoint = (0.0, 0.0)
        self.log = []
        self.on_log = None
        self.ortho = self.polar = self.snap = False
        self.grid = self.osnap = True
        self.osnap_modes = {"endpoint", "midpoint", "center", "quadrant", "intersection", "node", "insertion"}
        self.snap_step = 10.0
        self.debug = False
        self.memory = {}                   # remembered answers (last radius, text height...)
        self._before = None
        self._version0 = 0

    # ------------------------------------------------------------ log and prompt
    def say(self, text):
        for line in str(text).split("\n"):
            self.log.append(line)
            if self.on_log:
                self.on_log(line)

    def prompt(self):
        if not self.req:
            return "Command:"
        r = self.req
        t = r.prompt
        if r.keys:
            t += " or [" + "/".join(r.keys) + "]"
        if r.default is not None:
            t += f" <{fmt(r.default)}>"
        return f"{self.name}  {t}:"

    @property
    def busy(self):
        return self.gen is not None

    # ------------------------------------------------------------ requests (used by commands)
    def pt(self, prompt, base=None, keys=(), rubber=None, default=None, number=False):
        return Req("point", prompt, keys, default, base, rubber, number=number)

    def num(self, prompt, default=None, base=None, keys=(), rubber=None, angle=False):
        return Req("num", prompt, keys, default, base, rubber, angle=angle)

    def text(self, prompt, default=None):
        return Req("text", prompt, default=default)

    def key(self, prompt, keys, default=None):
        return Req("key", prompt, keys, default)

    def select(self, prompt="Select objects", pickfirst=True):
        return Req("select", prompt, pickfirst=pickfirst)

    # ------------------------------------------------------------ selection
    def selected(self):
        return [e for e in (self.doc.get(h) for h in self.handles) if e is not None]

    def select_set(self, ents):
        self.handles = [e.handle for e in ents]

    def select_all(self):
        self.handles = [e.handle for e in self.doc.editable()]

    def pick(self, p, aperture, remove=False):
        """The editable object nearest p inside the aperture (None if nothing is close)."""
        best, best_d = None, aperture
        for e in self.doc.editable():
            d = e.distance(p)
            if d <= best_d:
                best, best_d = e, d
        if best is None:
            return None
        if remove:
            self.handles = [h for h in self.handles if h != best.handle]
        elif best.handle not in self.handles:
            self.handles.append(best.handle)
        return best

    def window(self, p1, p2, remove=False):
        """Window (drag right: only objects wholly inside) or crossing (drag left: anything it touches)."""
        crossing = p2[0] < p1[0]
        x0, x1 = sorted((p1[0], p2[0]))
        y0, y1 = sorted((p1[1], p2[1]))
        got = [e for e in self.doc.editable() if self._in_window(e, (x0, y0, x1, y1), crossing)]
        for e in got:
            if remove:
                self.handles = [h for h in self.handles if h != e.handle]
            elif e.handle not in self.handles:
                self.handles.append(e.handle)
        return got

    @staticmethod
    def _in_window(e, box, crossing):
        b = e.bounds()
        if b is None:
            return False
        x0, y0, x1, y1 = box
        if b[0] > x1 or b[2] < x0 or b[1] > y1 or b[3] < y0:
            return False
        if b[0] >= x0 and b[2] <= x1 and b[1] >= y0 and b[3] <= y1:
            return True
        if not crossing:
            return False
        corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        edges = [(corners[i], corners[(i + 1) % 4]) for i in range(4)]
        for pr in e.prims():
            if pr[0] == "s":
                if any(x0 <= q[0] <= x1 and y0 <= q[1] <= y1 for q in pr[1:3]):
                    return True
                if any(G.seg_seg(pr[1], pr[2], a, c) for a, c in edges):
                    return True
            else:
                _k, c, r, a0, a1 = pr
                for a, c2 in edges:
                    for q in G.line_circle(a, c2, c, r):
                        if a1 is None or G.on_arc(G.angle(c, q), a0, a1):
                            return True
                for i in range(24):
                    deg = i * 15
                    if (a1 is None or G.on_arc(deg, a0, a1)):
                        q = G.polar(c, deg, r)
                        if x0 <= q[0] <= x1 and y0 <= q[1] <= y1:
                            return True
        return False

    # ------------------------------------------------------------ running commands
    def start(self, text):
        word = text.strip().split()[0] if text.strip() else ""
        name = self.commands.resolve(word)
        if name is None:
            self.say(f'Unknown command "{word}".  Press F1 for help.')
            return False
        if name in self.commands.INSTANT:
            if name == "UNDO":
                self.undo()
            elif name == "REDO":
                self.redo()
            else:
                self.select_all()
                self.say(f"{len(self.handles)} found")
            return True
        self.name = name
        self.last_name = name
        self._before = self.doc.snapshot()
        self._version0 = self.doc.version
        fn = self.commands.COMMANDS[name]
        self.req = None
        try:
            result = fn(self)
            if inspect.isgenerator(result):
                self.gen = result
                self._advance(NOTHING)
            else:
                self._finish()
        except Exception as err:        # a bug in one command must not take the window down
            if self.debug:
                raise
            self.say(f"{name} failed: {err}")
            self._finish(failed=True)
        return True

    def _advance(self, value):
        try:
            req = next(self.gen) if value is NOTHING else self.gen.send(value)
            while req.kind == "select" and req.pickfirst and self.handles:
                req = self.gen.send(self.selected())
            self.req = req
        except StopIteration:
            self._finish()
        except Exception as err:
            if self.debug:
                raise
            self.say(f"{self.name} failed: {err}")
            self._finish(failed=True)

    def _finish(self, failed=False):
        if self.doc.version != self._version0:
            if failed:
                self.doc.restore(self._before)
            else:
                self.undo_stack.append(self._before)
                self.redo_stack.clear()
        self.gen = self.req = None
        self.handles = []
        self.name = ""

    def cancel(self):
        if self.gen:
            self.gen.close()
            self.say("*Cancel*")
            if self.doc.version != self._version0:
                self.undo_stack.append(self._before)
                self.redo_stack.clear()
            self.gen = self.req = None
            self.name = ""
        self.handles = []

    def undo(self):
        if self.gen:
            return False
        if not self.undo_stack:
            self.say("Nothing to undo.")
            return False
        self.redo_stack.append(self.doc.snapshot())
        self.doc.restore(self.undo_stack.pop())
        return True

    def redo(self):
        if self.gen or not self.redo_stack:
            return False
        self.undo_stack.append(self.doc.snapshot())
        self.doc.restore(self.redo_stack.pop())
        return True

    # ------------------------------------------------------------ input from the window
    def enter(self, text=""):
        """The user pressed Enter (or space) after typing text."""
        text = text.strip()
        self.say(f"{self.prompt()} {text}".rstrip())
        if not self.gen:
            if not text:
                if self.last_name:
                    self.start(self.last_name)
                return
            self.start(text)
            return
        r = self.req
        if text == "":
            if r.kind == "select":
                return self._advance(self.selected())
            if r.default is not None:
                return self._advance(r.default)
            return self._advance(None)
        if r.keys:
            k = key_match(text, r.keys)
            if k:
                return self._advance(k)
        if r.kind == "point":
            p = parse_point(text, r.base, self.cursor, self.lastpoint)
            if p is not None:
                return self.got_point(p, said=True)
            if r.number:
                try:
                    return self._advance(float(text.lower().rstrip("x")))
                except ValueError:
                    pass
            self.say("Point or option keyword required.")
        elif r.kind == "num":
            try:
                return self._advance(float(text))
            except ValueError:
                p = parse_point(text, r.base, self.cursor, self.lastpoint)
                if p is not None and r.base is not None:
                    return self.got_point(p, said=True)
                self.say("Requires a numeric value or option keyword.")
        elif r.kind == "text":
            self._advance(text)
        elif r.kind == "key":
            self.say("Option keyword required.")
        elif r.kind == "select":
            word = text.lower()
            if word in ("all", "a"):
                self.select_all()
                self.say(f"{len(self.handles)} found")
            elif word in ("l", "last") and self.doc.entities:
                self.handles.append(self.doc.entities[-1].handle)
            else:
                self.say("Select objects: click them, drag a window, or type ALL. Press Enter when done.")

    def got_point(self, p, said=False):
        """A point arrived (clicked, or typed and understood)."""
        r = self.req
        if not self.gen:
            return
        if r.kind == "point":
            self.lastpoint = p
            if not said:
                self.say(f"{self.prompt()} {fmt(tuple(round(v, 4) for v in p))}")
            return self._advance(p)
        if r.kind == "num" and r.base is not None:
            v = G.angle(r.base, p) if r.angle else G.dist(r.base, p)
            self.lastpoint = p
            return self._advance(v)

    def click(self, p, aperture, remove=False):
        """A click on the drawing. While a command asks for a point or a number it answers; else it picks."""
        if self.gen and self.req.kind == "select":
            self.pick(p, aperture, remove)
            self.say(f"{len(self.handles)} found")
        elif self.gen:
            self.got_point(p)
        else:
            self.pick(p, aperture, remove)

    def preview(self, p):
        """Temporary objects to draw while the cursor moves (the rubber band of the running command)."""
        r = self.req
        if r and r.rubber:
            try:
                return r.rubber(p) or []
            except Exception:
                return []
        return []

    def wants_point(self):
        return bool(self.gen and self.req and self.req.kind in ("point", "num"))

    def base(self):
        return self.req.base if self.req else None
