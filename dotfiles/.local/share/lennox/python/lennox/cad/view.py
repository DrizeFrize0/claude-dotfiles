"""The drawing area of Lennox CAD: pan, zoom, grid, objects, object snaps, rubber bands and grips (GTK4 + cairo)."""

import math

from .. import appkit as K
from . import geom as G
from . import model as M

Gtk, GLib, Gdk = K.Gtk, K.GLib, K.Gdk

APERTURE = 12            # pixels: how close the cursor must be to snap or pick
DASHES = {"DASHED": [12, 6], "HIDDEN": [6, 4], "CENTER": [24, 6, 6, 6], "DASHDOT": [12, 6, 2, 6], "DOT": [2, 6],
          "PHANTOM": [24, 6, 6, 6, 6, 6], "DIVIDE": [12, 6, 2, 6, 2, 6], "BORDER": [12, 6, 12, 6, 2, 6]}
BASIC_ACI = {1: "#ff0000", 2: "#ffff00", 3: "#00ff00", 4: "#00ffff", 5: "#0000ff", 6: "#ff00ff", 7: "#ffffff",
             8: "#808080", 9: "#c0c0c0"}
SNAP_ORDER = ["endpoint", "intersection", "midpoint", "center", "quadrant", "node", "insertion", "perpendicular", "nearest"]


def aci_rgb(i):
    try:
        from ezdxf import colors
        v = colors.DXF_DEFAULT_COLORS[i]
        return ((v >> 16) & 255) / 255, ((v >> 8) & 255) / 255, (v & 255) / 255
    except Exception:
        h = BASIC_ACI.get(i, "#ffffff").lstrip("#")
        return tuple(int(h[k:k + 2], 16) / 255 for k in (0, 2, 4))


def hexrgb(h):
    h = h.lstrip("#")
    return tuple(int(h[k:k + 2], 16) / 255 for k in (0, 2, 4))


class Canvas(Gtk.DrawingArea):
    def __init__(self, session, colors, on_move, on_click_done=None):
        super().__init__(hexpand=True, vexpand=True, focusable=False, can_focus=False)
        self.s = session
        self.on_move = on_move
        self.after_click = on_click_done or (lambda: None)
        self.scale, self.ox, self.oy = 4.0, 40.0, 0.0
        self.size = (0, 0)
        self.fitted = False
        self.on_first_size = None        # called once, when the drawing area knows how big it is
        self.cur = (0.0, 0.0)            # cursor in the drawing (after snaps)
        self.cur_px = (0.0, 0.0)
        self.hit = None                  # (kind, point) of the object snap under the cursor
        self.box = None                  # (start_px, end_px) of a selection box being dragged
        self.pressed = None
        self.history = []
        self.focus_inside = False
        self.dark = True
        self.colors = colors
        self.set_draw_func(self.draw)
        self.set_cursor(Gdk.Cursor.new_from_name("none"))

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._motion)
        motion.connect("leave", lambda *_a: self._leave())
        self.add_controller(motion)
        left = Gtk.GestureDrag(button=1)
        left.connect("drag-begin", self._left_begin)
        left.connect("drag-update", self._left_update)
        left.connect("drag-end", self._left_end)
        self.add_controller(left)
        middle = Gtk.GestureDrag(button=2)
        middle.connect("drag-begin", lambda g, x, y: setattr(self, "pan_from", (self.ox, self.oy)))
        middle.connect("drag-update", self._pan)
        self.add_controller(middle)
        right = Gtk.GestureClick(button=3)
        right.connect("pressed", lambda g, n, x, y: self.right_click())
        self.add_controller(right)
        wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        wheel.connect("scroll", self._scroll)
        self.add_controller(wheel)
        self.pan_from = (0, 0)
        self.connect("resize", self._resized)

    # ------------------------------------------------------------ coordinates
    def w2s(self, p):
        return (self.ox + p[0] * self.scale, self.oy - p[1] * self.scale)

    def s2w(self, x, y):
        return ((x - self.ox) / self.scale, (self.oy - y) / self.scale)

    def _resized(self, _a, w, h):
        ow, oh = self.size
        self.size = (w, h)
        if not self.fitted:
            self.ox, self.oy = 40.0, h - 40.0
            self.fitted = True
            if self.on_first_size:
                GLib.idle_add(lambda: (self.on_first_size(), False)[1])
        elif ow:
            self.ox += (w - ow) / 2
            self.oy += (h - oh) / 2

    # ------------------------------------------------------------ view commands (called by the window's hooks)
    def remember(self):
        self.history.append((self.scale, self.ox, self.oy))
        del self.history[:-30]

    def zoom_window(self, a, b, margin=0.05):
        w, h = self.size
        x0, x1 = sorted((a[0], b[0]))
        y0, y1 = sorted((a[1], b[1]))
        dx, dy = max(x1 - x0, 1e-6), max(y1 - y0, 1e-6)
        self.remember()
        self.scale = max(1e-4, min(1e6, min(w * (1 - 2 * margin) / dx, h * (1 - 2 * margin) / dy)))
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        self.ox, self.oy = w / 2 - cx * self.scale, h / 2 + cy * self.scale
        self.queue_draw()

    def zoom_extents(self):
        ext = self.s.doc.extents()
        if not ext:
            self.zoom_window((0, 0), (self.size[0] / 4, self.size[1] / 4))
        else:
            if ext[2] - ext[0] < 1e-6 and ext[3] - ext[1] < 1e-6:
                ext = (ext[0] - 5, ext[1] - 5, ext[2] + 5, ext[3] + 5)
            self.zoom_window((ext[0], ext[1]), (ext[2], ext[3]))

    def zoom_scale(self, k, at=None):
        w, h = self.size
        at = at or (w / 2, h / 2)
        self.remember()
        new = max(1e-4, min(1e6, self.scale * k))
        k = new / self.scale
        self.ox = at[0] - (at[0] - self.ox) * k
        self.oy = at[1] - (at[1] - self.oy) * k
        self.scale = new
        self.queue_draw()

    def zoom_previous(self):
        if self.history:
            self.scale, self.ox, self.oy = self.history.pop()
            self.queue_draw()

    def pan_by(self, dx, dy):
        self.ox += dx * self.scale
        self.oy -= dy * self.scale
        self.queue_draw()

    # ------------------------------------------------------------ input
    def _scroll(self, _c, _dx, dy):
        self.zoom_scale(1.2 ** (-dy), self.cur_px)
        self._motion(None, *self.cur_px)
        return True

    def _pan(self, _g, dx, dy):
        self.ox, self.oy = self.pan_from[0] + dx, self.pan_from[1] + dy
        self.queue_draw()

    def _leave(self):
        self.focus_inside = False
        self.queue_draw()

    def _motion(self, _c, x, y):
        self.focus_inside = True
        self.cur_px = (x, y)
        self.cur, self.hit = self.snapped(x, y)
        self.s.cursor = self.cur
        self.on_move(self.cur, self.hit)
        self.queue_draw()

    def snapped(self, x, y):
        raw = self.s2w(x, y)
        s = self.s
        base = s.base() if s.wants_point() else None
        hit = None
        if s.osnap and (s.wants_point() or not s.busy or (s.req and s.req.kind == "select")) and s.osnap_modes:
            hit = self.find_snap(raw, base)
        if hit:
            return hit[1], hit
        p = raw
        if base is not None and (s.ortho or s.polar):
            d = G.dist(base, raw)
            a = G.angle(base, raw)
            if s.ortho:
                a = round(a / 90) * 90
                p = G.polar(base, a, d)
            else:
                near = round(a / 15) * 15
                if abs(a - near) < 4:
                    p = G.polar(base, near, d)
        elif s.snap and s.snap_step > 0 and s.wants_point():
            p = (round(raw[0] / s.snap_step) * s.snap_step, round(raw[1] / s.snap_step) * s.snap_step)
        return p, None

    def find_snap(self, raw, base):
        """The object snap near the cursor: endpoint, midpoint, center, intersection, perpendicular, nearest..."""
        r = APERTURE / self.scale
        modes = self.s.osnap_modes
        near = [e for e in self.s.doc.visible() if self._close(e, raw, r * 2)]
        cands = []
        for e in near[:60]:
            for kind, p in e.snaps():
                if kind in modes and G.dist(p, raw) <= r:
                    cands.append((kind, p))
        if "intersection" in modes:
            for i, a in enumerate(near[:30]):
                for b in near[i + 1:30]:
                    for p in self.intersections(a, b):
                        if G.dist(p, raw) <= r:
                            cands.append(("intersection", p))
        if "perpendicular" in modes and base is not None:
            for e in near[:60]:
                for pr in e.prims():
                    foot = None
                    if pr[0] == "s" and G.dist(pr[1], pr[2]) > 1e-9:
                        foot = G.line_closest(pr[1], pr[2], base)
                        t = G.seg_closest(pr[1], pr[2], foot)[0]
                        foot = foot if G.dist(t, foot) < 1e-9 else None
                    elif pr[0] == "c" and G.dist(base, pr[1]) > 1e-9:
                        foot = G.polar(pr[1], G.angle(pr[1], base), pr[2])
                        if pr[4] is not None and not G.on_arc(G.angle(pr[1], foot), pr[3], pr[4]):
                            foot = None
                    if foot and G.dist(foot, raw) <= r:
                        cands.append(("perpendicular", foot))
        if cands:
            cands.sort(key=lambda c: (G.dist(c[1], raw) > r * 0.5, SNAP_ORDER.index(c[0]), G.dist(c[1], raw)))
            return cands[0]
        if "nearest" in modes:
            best = None
            for e in near[:60]:
                for pr in e.prims():
                    q = G.seg_closest(pr[1], pr[2], raw)[0] if pr[0] == "s" else (
                        G.polar(pr[1], G.angle(pr[1], raw), pr[2]) if pr[4] is None or G.on_arc(G.angle(pr[1], raw), pr[3], pr[4]) else None)
                    if q is not None and G.dist(q, raw) <= r and (best is None or G.dist(q, raw) < G.dist(best, raw)):
                        best = q
            if best:
                return ("nearest", best)
        return None

    @staticmethod
    def _close(e, p, r):
        b = e.bounds()
        return bool(b) and b[0] - r <= p[0] <= b[2] + r and b[1] - r <= p[1] <= b[3] + r

    @staticmethod
    def intersections(a, b):
        out = []
        for pa in a.prims():
            for pb in b.prims():
                if pa[0] == "s" and pb[0] == "s":
                    q = G.seg_seg(pa[1], pa[2], pb[1], pb[2])
                    if q:
                        out.append(q)
                elif pa[0] == "s" and pb[0] == "c":
                    out += [q for q in G.line_circle(pa[1], pa[2], pb[1], pb[2]) if pb[4] is None or G.on_arc(G.angle(pb[1], q), pb[3], pb[4])]
                elif pa[0] == "c" and pb[0] == "s":
                    out += [q for q in G.line_circle(pb[1], pb[2], pa[1], pa[2]) if pa[4] is None or G.on_arc(G.angle(pa[1], q), pa[3], pa[4])]
                else:
                    out += [q for q in G.circle_circle(pa[1], pa[2], pb[1], pb[2])
                            if (pa[4] is None or G.on_arc(G.angle(pa[1], q), pa[3], pa[4])) and (pb[4] is None or G.on_arc(G.angle(pb[1], q), pb[3], pb[4]))]
        return out

    def _left_begin(self, _g, x, y):
        self.pressed = (x, y)
        self.box = None
        self._motion(None, x, y)
        if self.s.wants_point():
            self.s.got_point(self.cur)
            self.pressed = None
            self.after_click()

    def _left_update(self, _g, dx, dy):
        if self.pressed is None:
            return
        if self.box or abs(dx) + abs(dy) > 5:
            self.box = (self.pressed, (self.pressed[0] + dx, self.pressed[1] + dy))
            self.queue_draw()

    def _left_end(self, g, dx, dy):
        if self.pressed is None:
            return
        shift = bool(g.get_current_event_state() & Gdk.ModifierType.SHIFT_MASK)
        start = self.pressed
        self.pressed = None
        if self.box:
            a, b = self.s2w(*self.box[0]), self.s2w(*self.box[1])
            self.box = None
            if not shift and not (self.s.busy and self.s.req and self.s.req.kind == "select"):
                self.s.handles = []
            self.s.window(a, b, remove=shift)
        else:
            p = self.s2w(*start)
            if not shift and not self.s.busy:
                self.s.handles = []
            self.s.click(p, APERTURE / self.scale, remove=shift)
        self.after_click()
        self.queue_draw()

    def right_click(self):
        self.s.enter("")
        self.after_click()

    # ------------------------------------------------------------ drawing
    def fg(self):
        return (1, 1, 1) if self.dark else (0, 0, 0)

    def entity_color(self, e):
        layer = self.s.doc.layers.get(e.layer)
        i = e.color or (layer.color if layer else 7)
        if i == 7:
            return self.fg()
        return aci_rgb(i if 0 < i < 256 else 7)

    def draw(self, _a, cr, w, h):
        c = self.colors
        bg = hexrgb(c.get("surface_container_lowest", c["surface"]))
        self.dark = sum(bg) < 1.5
        cr.set_source_rgb(*bg)
        cr.paint()
        self.draw_grid(cr, w, h)
        cr.save()
        cr.translate(self.ox, self.oy)
        cr.scale(self.scale, -self.scale)
        px = 1 / self.scale
        sel = set(self.s.handles)
        for e in self.s.doc.visible():
            self.paint(cr, e, self.entity_color(e), 1.3 * px, e.handle in sel, e)
        accent = hexrgb(c["primary"])
        for e in self.s.preview(self.cur) if self.s.busy else []:
            self.paint(cr, e, accent, 1.2 * px, False, e, ghost=True)
        cr.restore()
        if not self.s.busy or (self.s.req and self.s.req.kind == "select"):
            self.draw_grips(cr)
        self.draw_ucs(cr, h)
        if self.box:
            self.draw_box(cr)
        self.draw_cursor(cr, w, h)

    def paint(self, cr, e, rgb, lw, selected, ent, ghost=False):
        cr.save()
        px = 1 / self.scale
        if selected:
            cr.set_source_rgba(*hexrgb(self.colors["primary"]), 1)
            cr.set_line_width(lw * 1.8)
            cr.set_dash([6 * px, 4 * px])
        else:
            cr.set_source_rgba(*rgb, 0.85 if ghost else 1)
            cr.set_line_width(lw)
            lt = ent.linetype or (self.s.doc.layers[ent.layer].linetype if ent.layer in self.s.doc.layers else "")
            pat = DASHES.get((lt or "").upper().split("_")[0])
            if ghost:
                pat = [5, 4]
            if pat:
                cr.set_dash([d * px for d in pat])
        if isinstance(e, M.Line):
            cr.move_to(*e.a)
            cr.line_to(*e.b)
            cr.stroke()
        elif isinstance(e, M.Circle):
            cr.arc(e.c[0], e.c[1], e.r, 0, 2 * math.pi)
            cr.stroke()
        elif isinstance(e, M.Arc):
            cr.arc(e.c[0], e.c[1], e.r, math.radians(e.a0), math.radians(e.a0 + e.span()))
            cr.stroke()
        elif isinstance(e, M.Polyline):
            if e.pts:
                cr.move_to(*e.pts[0])
                for p in e.pts[1:]:
                    cr.line_to(*p)
                if e.closed and len(e.pts) > 2:
                    cr.close_path()
                cr.stroke()
        elif isinstance(e, M.Ellipse):
            pts = e.sample()
            cr.move_to(*pts[0])
            for p in pts[1:]:
                cr.line_to(*p)
            cr.stroke()
        elif isinstance(e, M.Point):
            cr.set_dash([])
            for d in ((-4, 0, 4, 0), (0, -4, 0, 4)):
                cr.move_to(e.p[0] + d[0] * px, e.p[1] + d[1] * px)
                cr.line_to(e.p[0] + d[2] * px, e.p[1] + d[3] * px)
            cr.stroke()
        elif isinstance(e, M.Text):
            cr.set_dash([])
            cr.translate(*e.p)
            cr.scale(1, -1)
            cr.rotate(-math.radians(e.rotation))
            cr.select_font_face("sans-serif")
            cr.set_font_size(e.height)
            cr.move_to(0, 0)
            cr.show_text(e.text)
        cr.restore()

    def draw_grid(self, cr, w, h):
        s = self.s
        if not s.grid:
            return
        step = s.snap_step if s.snap_step > 0 else 10.0
        while step * self.scale < 10:
            step *= 5
        x0, y0 = self.s2w(0, h)
        x1, y1 = self.s2w(w, 0)
        fg = self.fg()
        i0, i1 = math.floor(x0 / step), math.ceil(x1 / step)
        j0, j1 = math.floor(y0 / step), math.ceil(y1 / step)
        if (i1 - i0) * (j1 - j0) > 40000:
            return
        for i in range(i0, i1 + 1):
            major = i % 5 == 0
            cr.set_source_rgba(*fg, 0.13 if major else 0.05)
            sx = self.w2s((i * step, 0))[0]
            cr.rectangle(round(sx) - 0.5, 0, 1, h)
            cr.fill()
        for j in range(j0, j1 + 1):
            major = j % 5 == 0
            cr.set_source_rgba(*fg, 0.13 if major else 0.05)
            sy = self.w2s((0, j * step))[1]
            cr.rectangle(0, round(sy) - 0.5, w, 1)
            cr.fill()

    def draw_ucs(self, cr, h):
        x, y = 36, h - 36
        cr.save()
        cr.set_line_width(2)
        cr.set_source_rgb(0.95, 0.3, 0.3)
        cr.move_to(x, y)
        cr.line_to(x + 34, y)
        cr.stroke()
        cr.set_source_rgb(0.3, 0.85, 0.4)
        cr.move_to(x, y)
        cr.line_to(x, y - 34)
        cr.stroke()
        cr.set_source_rgba(*self.fg(), 0.9)
        cr.set_font_size(11)
        cr.move_to(x + 38, y + 4)
        cr.show_text("X")
        cr.move_to(x - 4, y - 38)
        cr.show_text("Y")
        cr.restore()

    def draw_grips(self, cr):
        sel = self.s.selected()
        if not sel or len(sel) > 400:
            return
        cr.set_source_rgb(*hexrgb(self.colors["primary"]))
        for e in sel:
            pts = [p for k, p in e.snaps() if k in ("endpoint", "midpoint", "center", "quadrant", "insertion", "node")]
            for p in pts:
                x, y = self.w2s(p)
                cr.rectangle(x - 3.5, y - 3.5, 7, 7)
                cr.fill()

    def draw_box(self, cr):
        (x0, y0), (x1, y1) = self.box
        crossing = x1 < x0
        col = (0.3, 0.85, 0.45) if crossing else hexrgb(self.colors["primary"])
        cr.save()
        cr.rectangle(min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0))
        cr.set_source_rgba(*col, 0.14)
        cr.fill_preserve()
        cr.set_source_rgba(*col, 0.95)
        cr.set_line_width(1)
        if crossing:
            cr.set_dash([5, 4])
        cr.stroke()
        cr.restore()

    def draw_cursor(self, cr, w, h):
        if not self.focus_inside:
            return
        x, y = self.w2s(self.cur)
        s = self.s
        fg = self.fg()
        cr.save()
        base = s.base() if s.wants_point() else None
        if base is not None and (s.ortho or s.polar) and not self.hit:
            bx, by = self.w2s(base)
            cr.set_source_rgba(*hexrgb(self.colors["primary"]), 0.6)
            cr.set_line_width(1)
            cr.set_dash([4, 4])
            cr.move_to(bx, by)
            cr.line_to(x, y)
            cr.stroke()
            cr.set_dash([])
        arm = 26
        cr.set_source_rgba(*fg, 0.9)
        cr.set_line_width(1)
        cr.move_to(round(x - arm) + 0.5, round(y) + 0.5)
        cr.line_to(round(x + arm) + 0.5, round(y) + 0.5)
        cr.move_to(round(x) + 0.5, round(y - arm) + 0.5)
        cr.line_to(round(x) + 0.5, round(y + arm) + 0.5)
        cr.stroke()
        if not s.wants_point():
            cr.rectangle(round(x) - 5.5, round(y) - 5.5, 11, 11)
            cr.stroke()
        if self.hit:
            self.draw_marker(cr, self.hit[0], x, y)
        if base is not None:
            self.draw_tip(cr, base, x, y)
        cr.restore()

    def draw_marker(self, cr, kind, x, y):
        cr.set_source_rgb(0.95, 0.85, 0.2)
        cr.set_line_width(2)
        r = 6
        if kind in ("endpoint", "insertion"):
            cr.rectangle(x - r, y - r, 2 * r, 2 * r)
        elif kind == "midpoint":
            cr.move_to(x, y - r)
            cr.line_to(x + r, y + r)
            cr.line_to(x - r, y + r)
            cr.close_path()
        elif kind == "center":
            cr.arc(x, y, r, 0, 2 * math.pi)
        elif kind == "quadrant":
            cr.move_to(x, y - r)
            cr.line_to(x + r, y)
            cr.line_to(x, y + r)
            cr.line_to(x - r, y)
            cr.close_path()
        elif kind == "intersection":
            cr.move_to(x - r, y - r)
            cr.line_to(x + r, y + r)
            cr.move_to(x + r, y - r)
            cr.line_to(x - r, y + r)
        elif kind == "node":
            cr.arc(x, y, r, 0, 2 * math.pi)
            cr.move_to(x - r, y - r)
            cr.line_to(x + r, y + r)
            cr.move_to(x + r, y - r)
            cr.line_to(x - r, y + r)
        elif kind == "perpendicular":
            cr.move_to(x - r, y - r)
            cr.line_to(x - r, y + r)
            cr.line_to(x + r, y + r)
            cr.move_to(x - r, y)
            cr.line_to(x, y)
            cr.line_to(x, y + r)
        else:                                   # nearest
            cr.move_to(x - r, y - r)
            cr.line_to(x + r, y - r)
            cr.line_to(x - r, y + r)
            cr.line_to(x + r, y + r)
            cr.close_path()
        cr.stroke()
        cr.set_source_rgba(0.95, 0.85, 0.2, 1)
        cr.set_font_size(11)
        cr.move_to(x + 12, y + 20)
        cr.show_text(kind.capitalize())

    def draw_tip(self, cr, base, x, y):
        text = f"{G.dist(base, self.cur):.3f} < {G.angle(base, self.cur):.0f}°"
        cr.select_font_face("monospace")
        cr.set_font_size(11)
        ext = cr.text_extents(text)
        tx, ty = x + 16, y - 16
        cr.set_source_rgba(0, 0, 0, 0.72)
        cr.rectangle(tx - 5, ty - ext.height - 5, ext.width + 10, ext.height + 10)
        cr.fill()
        cr.set_source_rgb(1, 1, 1)
        cr.move_to(tx, ty)
        cr.show_text(text)
