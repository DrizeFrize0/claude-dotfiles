"""Lennox CAD: a 2D drafting app with an AutoCAD-style command line.

    lennox-cad [FILE.dxf]

Type a command (LINE, CIRCLE, MOVE...) or press a tool, then click points or type them: 10,5  @3,4  @5<45.
Enter or right-click finishes, Esc cancels, space is Enter, Enter alone repeats the last command.
"""

import math
import os
import sys

from .. import appkit as K
from ..widgets.style import load_colors
from . import commands, dxfio, model as M
from .session import Session
from .view import Canvas

Gtk, GLib, Gdk = K.Gtk, K.GLib, K.Gdk

CSS = """
.cad-tools {{ background: {surface_container_low}; padding: 8px 6px; }}
.cad-tools .section {{ font-size: 10px; margin: 8px 0 2px 4px; }}
button.tool {{ min-width: 36px; min-height: 36px; padding: 0; border-radius: 12px; background: none; border: none; box-shadow: none;
               color: {on_surface}; }}
button.tool.active {{ color: {on_primary}; }}
window.lennox-app headerbar {{ background: {surface_container_low}; color: {on_surface}; box-shadow: none; border: none; }}
button.tool:hover {{ background: alpha({on_surface}, 0.12); }}
button.tool.active {{ background: {primary}; }}
.cad-bottom {{ background: {surface_container_low}; padding: 6px 10px 6px 10px; }}
.cad-log {{ background: transparent; color: {on_surface_variant}; font-family: monospace; font-size: 12px; }}
.cad-log text {{ background: transparent; }}
.cad-prompt {{ font-family: monospace; font-size: 13px; font-weight: 700; color: {primary}; }}
entry.cad-entry {{ font-family: monospace; font-size: 14px; border-radius: 12px; min-height: 34px; padding: 0 12px;
                   background: {surface_container_high}; color: {on_surface}; border: none; box-shadow: none; }}
.cad-status {{ background: {surface_container}; padding: 3px 10px; font-family: monospace; font-size: 12px; }}
.cad-status button.toggle {{ border-radius: 8px; padding: 2px 9px; min-height: 22px; font-weight: 800; font-size: 11px;
                             background: none; color: {on_surface_variant}; border: none; box-shadow: none; }}
.cad-status button.toggle:checked {{ background: {primary}; color: {on_primary}; }}
.cad-coords {{ color: {on_surface_variant}; }}
"""

TOOLS = [
    ("DRAW", [("LINE", "Line (L)"), ("PLINE", "Polyline (PL)"), ("CIRCLE", "Circle (C)"), ("ARC", "Arc (A)"),
              ("RECTANG", "Rectangle (REC)"), ("ELLIPSE", "Ellipse (EL)"), ("POINT", "Point (PO)"), ("TEXT", "Text (T)")]),
    ("MODIFY", [("ERASE", "Erase (E)"), ("MOVE", "Move (M)"), ("COPY", "Copy (CO)"), ("ROTATE", "Rotate (RO)"),
                ("SCALE", "Scale (SC)"), ("MIRROR", "Mirror (MI)")]),
]
MODIFY = {n for n, _t in TOOLS[1][1]}
OSNAP_MODES = [("endpoint", "Endpoint"), ("midpoint", "Midpoint"), ("center", "Center"), ("quadrant", "Quadrant"),
               ("intersection", "Intersection"), ("perpendicular", "Perpendicular"), ("nearest", "Nearest"), ("node", "Node")]


def glyph(cr, name, w, h, rgba):
    """The little picture on a tool button."""
    cr.set_source_rgba(*rgba)
    cr.set_line_width(1.8)
    cr.set_line_cap(1)
    cr.set_line_join(1)
    x0, y0, x1, y1 = 6, 6, w - 6, h - 6
    cx, cy = w / 2, h / 2

    def arrow(ax, ay, bx, by):
        cr.move_to(ax, ay)
        cr.line_to(bx, by)
        a = math.atan2(by - ay, bx - ax)
        for d in (2.6, -2.6):
            cr.move_to(bx, by)
            cr.line_to(bx - 5 * math.cos(a + d / 3.2), by - 5 * math.sin(a + d / 3.2))
    if name == "LINE":
        cr.move_to(x0, y1)
        cr.line_to(x1, y0)
        cr.stroke()
        for p in ((x0, y1), (x1, y0)):
            cr.rectangle(p[0] - 2.5, p[1] - 2.5, 5, 5)
            cr.fill()
    elif name == "PLINE":
        cr.move_to(x0, y1)
        for p in ((x0 + 5, y0 + 3), (cx + 2, cy + 4), (x1, y0)):
            cr.line_to(*p)
        cr.stroke()
    elif name == "CIRCLE":
        cr.arc(cx, cy, (w - 12) / 2, 0, 2 * math.pi)
        cr.stroke()
    elif name == "ARC":
        cr.arc(cx, cy + 3, (w - 12) / 2, math.pi * 1.05, math.pi * 1.95)
        cr.stroke()
    elif name == "RECTANG":
        cr.rectangle(x0, y0 + 2, x1 - x0, y1 - y0 - 4)
        cr.stroke()
    elif name == "ELLIPSE":
        cr.save()
        cr.translate(cx, cy)
        cr.scale(1, 0.62)
        cr.arc(0, 0, (w - 10) / 2, 0, 2 * math.pi)
        cr.restore()
        cr.stroke()
    elif name == "POINT":
        cr.arc(cx, cy, 2.4, 0, 2 * math.pi)
        cr.fill()
        for d in ((-7, 0, -4, 0), (4, 0, 7, 0), (0, -7, 0, -4), (0, 4, 0, 7)):
            cr.move_to(cx + d[0], cy + d[1])
            cr.line_to(cx + d[2], cy + d[3])
        cr.stroke()
    elif name == "TEXT":
        cr.select_font_face("sans-serif", 0, 1)
        cr.set_font_size(h * 0.62)
        e = cr.text_extents("A")
        cr.move_to(cx - e.width / 2 - e.x_bearing, cy + e.height / 2)
        cr.show_text("A")
    elif name == "ERASE":
        cr.move_to(x0 + 1, y0 + 1)
        cr.line_to(x1 - 1, y1 - 1)
        cr.move_to(x1 - 1, y0 + 1)
        cr.line_to(x0 + 1, y1 - 1)
        cr.stroke()
    elif name == "MOVE":
        arrow(cx, cy, cx, y0 - 1)
        arrow(cx, cy, cx, y1 + 1)
        arrow(cx, cy, x0 - 1, cy)
        arrow(cx, cy, x1 + 1, cy)
        cr.stroke()
    elif name == "COPY":
        cr.rectangle(x0, y0 + 4, w * 0.45, h * 0.45)
        cr.stroke()
        cr.rectangle(x0 + 6, y0, w * 0.45, h * 0.45)
        cr.stroke()
    elif name == "ROTATE":
        cr.arc(cx, cy, (w - 14) / 2, -math.pi * 0.2, math.pi * 1.2)
        cr.stroke()
        a = math.pi * 1.2
        px, py = cx + (w - 14) / 2 * math.cos(a), cy + (w - 14) / 2 * math.sin(a)
        cr.move_to(px, py)
        cr.line_to(px + 5, py - 1)
        cr.move_to(px, py)
        cr.line_to(px + 1, py - 5)
        cr.stroke()
    elif name == "SCALE":
        cr.rectangle(x0, cy, (cx - x0) , y1 - cy)
        cr.stroke()
        cr.rectangle(x0 + 4, y0, x1 - x0 - 4, cy - y0 + 4)
        cr.stroke()
    elif name == "MIRROR":
        cr.set_dash([2.5, 2.5])
        cr.move_to(cx, y0 - 1)
        cr.line_to(cx, y1 + 1)
        cr.stroke()
        cr.set_dash([])
        cr.move_to(cx - 3, y0 + 3)
        cr.line_to(cx - 3, y1 - 3)
        cr.line_to(x0, y1 - 3)
        cr.close_path()
        cr.stroke()
        cr.move_to(cx + 3, y0 + 3)
        cr.line_to(cx + 3, y1 - 3)
        cr.line_to(x1, y1 - 3)
        cr.close_path()
        cr.stroke()


def tool_button(name, tip, callback):
    b = Gtk.Button(css_classes=["tool"], tooltip_text=tip)
    area = Gtk.DrawingArea(content_width=34, content_height=34)

    def draw(a, cr, w, h):
        c = a.get_color()
        glyph(cr, name, w, h, (c.red, c.green, c.blue, c.alpha))
    area.set_draw_func(draw)
    b.set_child(area)
    b.connect("clicked", lambda _b: callback(name))
    return b


class WindowUI:
    """What commands may ask of the window (zoom, toggles, file dialogs)."""

    def __init__(self, win):
        self.win = win

    def zoom_extents(self):
        self.win.canvas.zoom_extents()

    def zoom_window(self, a, b):
        self.win.canvas.zoom_window(a, b)

    def zoom_scale(self, k):
        self.win.canvas.zoom_scale(k)

    def zoom_previous(self):
        self.win.canvas.zoom_previous()

    def pan_by(self, dx, dy):
        self.win.canvas.pan_by(dx, dy)

    def regen(self):
        self.win.canvas.queue_draw()

    def toggled(self, _name, _on):
        self.win.sync_toggles()

    def file_new(self):
        self.win.file_new()

    def file_open(self):
        self.win.file_open()

    def file_save(self):
        self.win.file_save()

    def file_saveas(self):
        self.win.file_saveas()

    def quit(self):
        self.win.close()


def run_window(dry=False):
    class CadWindow(Gtk.ApplicationWindow):
        def __init__(self, app, path=None):
            super().__init__(application=app, title="Lennox CAD", default_width=1280, default_height=800)
            self.add_css_class("lennox-app")
            K.style(CSS)
            self.dry = dry
            self.colors = load_colors()
            self.path = None
            self.saved_version = 0
            self.typed, self.typed_at = [], 0
            self.session = Session(M.Drawing(), WindowUI(self))
            self.session.on_log = self._log
            self.canvas = Canvas(self.session, self.colors, self._moved, self._clicked)
            self.tool_buttons = {}
            self.tool_calls = []
            self.dialogs = []                # file dialogs and questions shown (tests read this)

            self._header()
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            middle = Gtk.Box()
            middle.append(self._tools())
            self.toasts = K.Toasts(self.canvas)
            middle.append(self.toasts.overlay)
            body.append(middle)
            body.append(self._bottom())
            body.append(self._status())
            self.set_child(body)
            self._keys()
            K.escape_closes(self, before=lambda: True)    # Esc cancels the command; closing is the window's own button
            self.connect("close-request", self._close_request)
            self.entry.grab_focus()
            GLib.idle_add(self._first_view, path)
            self.refresh()

        # ------------------------------------------------------------ layout
        def _header(self):
            bar = Gtk.HeaderBar()
            for icon, tip, fn in (("document-new-symbolic", "New (Ctrl+N)", self.file_new),
                                  ("document-open-symbolic", "Open a DXF (Ctrl+O)", self.file_open),
                                  ("document-save-symbolic", "Save (Ctrl+S)", self.file_save)):
                bar.pack_start(K.round_button(icon, fn, tip))
            for icon, tip, fn in (("view-fullscreen-symbolic", "Zoom to fit all (ZOOM E)", lambda: self.canvas.zoom_extents()),
                                  ("edit-redo-symbolic", "Redo (Ctrl+Y)", self.redo),
                                  ("edit-undo-symbolic", "Undo (Ctrl+Z)", self.undo)):
                bar.pack_end(K.round_button(icon, fn, tip))
            self.set_titlebar(bar)

        def _tools(self):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, css_classes=["cad-tools"])
            for section, items in TOOLS:
                box.append(Gtk.Label(label=section, xalign=0, css_classes=["section"]))
                for name, tip in items:
                    b = tool_button(name, tip, self.tool)
                    self.tool_buttons[name] = b
                    box.append(b)
            return box

        def _bottom(self):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, css_classes=["cad-bottom"])
            self.log = Gtk.TextView(editable=False, cursor_visible=False, css_classes=["cad-log"], wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                    can_focus=False, focusable=False)
            self.log_scroll = Gtk.ScrolledWindow(child=self.log, min_content_height=52, max_content_height=52,
                                                 vscrollbar_policy=Gtk.PolicyType.AUTOMATIC, hscrollbar_policy=Gtk.PolicyType.NEVER)
            box.append(self.log_scroll)
            row = Gtk.Box(spacing=8)
            self.prompt = Gtk.Label(xalign=0, css_classes=["cad-prompt"])
            row.append(self.prompt)
            self.entry = Gtk.Entry(hexpand=True, css_classes=["field", "cad-entry"])
            self.entry.connect("activate", lambda e: self.submit())
            row.append(self.entry)
            box.append(row)
            return box

        def _status(self):
            box = Gtk.Box(spacing=4, css_classes=["cad-status"])
            self.coords = Gtk.Label(label="0.0000, 0.0000", xalign=0, hexpand=True, css_classes=["cad-coords"])
            box.append(self.coords)
            self.toggles = {}
            for key, label, tip in (("snap", "SNAP", "Snap to the grid (F9)"), ("grid", "GRID", "Show the grid (F7)"),
                                    ("ortho", "ORTHO", "Only straight horizontal and vertical lines (F8)"),
                                    ("polar", "POLAR", "Stick to every 15° (F10)"), ("osnap", "OSNAP", "Snap to ends, middles, centers... (F3)")):
                t = Gtk.ToggleButton(label=label, css_classes=["toggle"], tooltip_text=tip)
                t.connect("toggled", lambda b, k=key: self._flip(k, b.get_active()))
                self.toggles[key] = t
                box.append(t)
            pop = Gtk.Popover()
            holder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            self.mode_checks = {}
            for mode, label in OSNAP_MODES:
                c = Gtk.CheckButton(label=label, active=mode in self.session.osnap_modes)
                c.connect("toggled", lambda b, m=mode: self._osnap_mode(m, b.get_active()))
                self.mode_checks[mode] = c
                holder.append(c)
            pop.set_child(holder)
            box.append(Gtk.MenuButton(icon_name="pan-up-symbolic", popover=pop, tooltip_text="Which points to snap to",
                                      css_classes=["flat"], direction=Gtk.ArrowType.UP))
            return box

        def _first_view(self, path):
            def show():
                if path:
                    self.load(path)
                else:
                    self.canvas.zoom_window((0, 0), (420, 297))
            if self.canvas.size[0]:
                show()
            else:
                self.canvas.on_first_size = show
            self._log("Lennox CAD.  Type a command or pick a tool.  LINE, CIRCLE, MOVE...  Esc cancels, Enter repeats.")
            return False

        # ------------------------------------------------------------ keys
        def _keys(self):
            keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
            keys.connect("key-pressed", self._key)
            self.add_controller(keys)
            shortcuts = Gtk.ShortcutController(propagation_phase=Gtk.PropagationPhase.CAPTURE)
            for combo, fn in (("<Control>z", self.undo), ("<Control>y", self.redo), ("<Control><Shift>z", self.redo),
                              ("<Control>a", self.select_all), ("<Control>s", self.file_save),
                              ("<Control><Shift>s", self.file_saveas), ("<Control>o", self.file_open),
                              ("<Control>n", self.file_new)):
                shortcuts.add_shortcut(Gtk.Shortcut(trigger=Gtk.ShortcutTrigger.parse_string(combo),
                                                    action=Gtk.CallbackAction.new(lambda _w, _a, f=fn: (f(), True)[1])))
            self.add_controller(shortcuts)

        def _key(self, _c, keyval, _code, state):
            name = (Gdk.keyval_name(keyval) or "")
            s = self.session
            if name == "Escape":
                self.entry.set_text("")
                s.cancel()
                self.refresh()
                return True
            if name in ("F3", "F7", "F8", "F9", "F10"):
                key = {"F3": "osnap", "F7": "grid", "F8": "ortho", "F9": "snap", "F10": "polar"}[name]
                self.toggles[key].set_active(not self.toggles[key].get_active())
                return True
            if name == "F2":
                big = self.log_scroll.get_min_content_height() < 100
                if big:                         # GTK wants max >= min at every step
                    self.log_scroll.set_max_content_height(220)
                    self.log_scroll.set_min_content_height(220)
                else:
                    self.log_scroll.set_min_content_height(52)
                    self.log_scroll.set_max_content_height(52)
                return True
            if name in ("Delete", "KP_Delete") and not self.entry.get_text() and not s.busy and s.handles:
                s.start("ERASE")
                self.refresh()
                return True
            if name == "space" and not (s.busy and s.req and s.req.kind == "text") and self._typing():
                self.submit()
                return True
            if name in ("Up", "Down") and self._typing() and self.typed:
                self.typed_at = max(0, min(len(self.typed), self.typed_at + (-1 if name == "Up" else 1)))
                self.entry.set_text(self.typed[self.typed_at] if self.typed_at < len(self.typed) else "")
                self.entry.set_position(-1)
                return True
            if not self._typing() and keyval < 0x7f and not (state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK)):
                self.entry.grab_focus_without_selecting()
            return False

        def _typing(self):
            """Is the keyboard on the command line? (The focus sits on the text inside the entry.)"""
            w = self.get_focus()
            return w is not None and (w is self.entry or w.is_ancestor(self.entry))

        # ------------------------------------------------------------ the command line
        def submit(self):
            text = self.entry.get_text()
            self.entry.set_text("")
            if text.strip():
                self.typed.append(text.strip())
                self.typed_at = len(self.typed)
            self.session.enter(text)
            self.refresh()

        def run(self, text):
            """Runs a command line as if typed (used by tests and the tool buttons)."""
            self.session.enter(text)
            self.refresh()

        def tool(self, name):
            self.tool_calls.append(name)
            s = self.session
            keep = list(s.handles)
            if s.busy:
                s.cancel()
            s.handles = keep if name in MODIFY else []
            s.enter(name)
            self.entry.grab_focus_without_selecting()
            self.refresh()

        def undo(self):
            if self.session.gen:
                self.session.cancel()
            self.session.undo()
            self.refresh()

        def redo(self):
            self.session.redo()
            self.refresh()

        def select_all(self):
            if not self.session.busy:
                self.session.select_all()
                self.refresh()

        def _flip(self, key, on):
            setattr(self.session, key, on)
            self.canvas.queue_draw()

        def _osnap_mode(self, mode, on):
            (self.session.osnap_modes.add if on else self.session.osnap_modes.discard)(mode)

        def sync_toggles(self):
            for key, t in self.toggles.items():
                if t.get_active() != getattr(self.session, key):
                    t.set_active(getattr(self.session, key))

        def _log(self, line):
            buf = self.log.get_buffer()
            buf.insert(buf.get_end_iter(), line + "\n")
            if buf.get_line_count() > 400:
                buf.delete(buf.get_start_iter(), buf.get_iter_at_line(100))
            GLib.idle_add(lambda: self.log_scroll.get_vadjustment().set_value(1e9) or False)

        def _moved(self, p, hit):
            self.coords.set_label(f"{p[0]:.4f}, {p[1]:.4f}" + (f"     {hit[0]}" if hit else ""))

        def _clicked(self):
            self.entry.grab_focus_without_selecting()
            self.refresh()

        def refresh(self):
            s = self.session
            self.prompt.set_label(s.prompt())
            if s.busy and s.req and s.req.kind == "point":
                self.entry.set_placeholder_text("click, or type  x,y   @dx,dy   @dist<angle   or a distance")
            elif s.busy:
                self.entry.set_placeholder_text("")
            else:
                self.entry.set_placeholder_text("Type a command: LINE, CIRCLE, MOVE...")
            for name, b in self.tool_buttons.items():
                (b.add_css_class if s.name == name else b.remove_css_class)("active")
            self.sync_toggles()
            self.set_title(("• " if self.modified() else "") + (os.path.basename(self.path) if self.path else "Untitled") + " — Lennox CAD")
            self.canvas.queue_draw()

        # ------------------------------------------------------------ files
        def modified(self):
            return self.session.doc.version != self.saved_version

        def _set_doc(self, doc, path):
            s = self.session
            s.cancel()
            s.doc = doc
            s.undo_stack.clear()
            s.redo_stack.clear()
            self.path = path
            self.saved_version = doc.version
            self.canvas.history.clear()
            self.canvas.zoom_extents() if doc.entities else self.canvas.zoom_window((0, 0), (420, 297))
            self.refresh()

        def load(self, path):
            try:
                doc = dxfio.load(path)
            except RuntimeError as err:
                self.toasts.say(str(err), 6)
                self._log(str(err))
                return False
            self._set_doc(doc, path)
            note = ""
            if doc.skipped:
                what = ", ".join(f"{n} {k}" for k, n in sorted(doc.skipped.items()))
                note = f" Not shown yet: {what}."
                self._log(f"Opened with objects Lennox CAD can't draw yet ({what}). They are skipped.")
            self.toasts.say(f"Opened {os.path.basename(path)}.{note}", 5)
            return True

        def _ask(self, message, detail, buttons, then):
            self.dialogs.append((message, buttons))
            if self.dry:
                return
            dialog = Gtk.AlertDialog(message=message, detail=detail, buttons=buttons, cancel_button=0, default_button=len(buttons) - 1)

            def done(d, res):
                try:
                    then(d.choose_finish(res))
                except GLib.Error:
                    pass
            dialog.choose(self, None, done)

        def _unsaved(self, then):
            """Runs then() once it's fine to throw the current drawing away."""
            if not self.modified():
                return then()
            name = os.path.basename(self.path) if self.path else "this drawing"
            self._ask(f"Save changes to {name}?", "If you don't save, your changes are lost.", ["Cancel", "Don't save", "Save"],
                      lambda i: (self._save_then(then) if i == 2 else then() if i == 1 else None))

        def _save_then(self, then):
            if self.file_save(after=then) is True:
                then()

        def file_new(self):
            self._unsaved(lambda: self._set_doc(M.Drawing(), None))

        def _dxf_filter(self):
            f = Gtk.FileFilter(name="DXF drawings")
            f.add_pattern("*.dxf")
            f.add_pattern("*.DXF")
            filters = Gio_list(f)
            return f, filters

        def file_open(self):
            def go():
                self.dialogs.append(("open", []))
                if self.dry:
                    return
                dialog = Gtk.FileDialog(title="Open a drawing")
                _f, filters = self._dxf_filter()
                dialog.set_filters(filters)

                def done(d, res):
                    try:
                        gfile = d.open_finish(res)
                    except GLib.Error:
                        return
                    if gfile and gfile.get_path():
                        self.load(gfile.get_path())
                dialog.open(self, None, done)
            self._unsaved(go)

        def file_save(self, after=None):
            if not self.path:
                self.file_saveas(after)
                return False
            return self._write(self.path, after)

        def file_saveas(self, after=None):
            self.dialogs.append(("saveas", []))
            if self.dry:
                return
            dialog = Gtk.FileDialog(title="Save the drawing", initial_name=(os.path.basename(self.path) if self.path else "drawing.dxf"))
            _f, filters = self._dxf_filter()
            dialog.set_filters(filters)

            def done(d, res):
                try:
                    gfile = d.save_finish(res)
                except GLib.Error:
                    return
                path = gfile.get_path() if gfile else None
                if path:
                    if not path.lower().endswith(".dxf"):
                        path += ".dxf"
                    self._write(path, after)
            dialog.save(self, None, done)

        def _write(self, path, after=None):
            doc = self.session.doc
            if doc.skipped and path == self.path:
                what = ", ".join(f"{n} {k}" for k, n in sorted(doc.skipped.items()))
                copy = os.path.splitext(path)[0] + "-lennox.dxf"

                def choose(i):
                    if i == 2:
                        self._really_write(copy, after)
                    elif i == 1:
                        self._really_write(path, after)
                self._ask("Saving would lose some objects", f"This file has objects Lennox CAD can't draw yet ({what}). "
                          "Saving over it would delete them. Save a copy instead?",
                          ["Cancel", "Overwrite anyway", "Save a copy"], choose)
                return False
            return self._really_write(path, after)

        def _really_write(self, path, after=None):
            try:
                dxfio.save(self.session.doc, path)
            except (RuntimeError, OSError) as err:
                self.toasts.say(f"Couldn't save: {err}", 6)
                self._log(f"Couldn't save: {err}")
                return False
            self.path = path
            self.saved_version = self.session.doc.version
            self.toasts.say(f"Saved {os.path.basename(path)}")
            self.refresh()
            if after:
                after()
            return True

        def _close_request(self, _w):
            if not self.modified() or getattr(self, "closing", False):
                return False
            self._unsaved(lambda: (setattr(self, "closing", True), self.close()))
            return True

    return K.single_window("dev.lennox.CAD", lambda a: CadWindow(a, run_window.path))


def Gio_list(f):
    from gi.repository import Gio
    store = Gio.ListStore.new(Gtk.FileFilter)
    store.append(f)
    return store


run_window.path = None


def main(argv):
    args = [a for a in argv[1:] if not a.startswith("-")]
    if "--commands" in argv:
        print(" ".join(sorted(commands.COMMANDS)))
        return 0
    run_window.path = os.path.abspath(args[0]) if args else None
    app, _holder = run_window()
    return app.run([])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
