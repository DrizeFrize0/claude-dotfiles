"""Opening and saving DXF files (the format AutoCAD reads and writes), through the ezdxf library."""

import importlib.util
import math

from . import model as M


def available():
    return importlib.util.find_spec("ezdxf") is not None


def _need():
    try:
        import ezdxf
    except ImportError as err:
        raise RuntimeError("DXF files need the ezdxf library: yay -S python-ezdxf") from err
    return ezdxf


def _color(e):
    c = e.dxf.get("color", 256)
    return None if c in (0, 256) else abs(c)      # ByBlock/ByLayer stay "by layer"


def _common(e):
    return {"layer": e.dxf.get("layer", "0"), "color": _color(e)}


def _lt(e):
    name = e.dxf.get("linetype", "")
    return None if name.upper() in ("", "BYLAYER") else name


def load(path):
    """Reads a DXF file into a Drawing. Object types the app can't draw yet are counted in drawing.skipped."""
    ezdxf = _need()
    try:
        src = ezdxf.readfile(path)
    except (ezdxf.DXFError, OSError) as err:
        raise RuntimeError(f"Couldn't open that file ({err})") from err
    d = M.Drawing()
    for layer in src.layers:
        d.layers[layer.dxf.name] = M.Layer(layer.dxf.name, abs(layer.dxf.get("color", 7)) or 7,
                                           layer.dxf.get("linetype", "Continuous"), on=layer.is_on(),
                                           frozen=layer.is_frozen(), locked=layer.is_locked())
    for e in src.modelspace():
        kind = e.dxftype()
        kw = _common(e)
        made = None
        if kind == "LINE":
            made = M.Line(tuple(e.dxf.start)[:2], tuple(e.dxf.end)[:2], **kw)
        elif kind == "CIRCLE":
            made = M.Circle(tuple(e.dxf.center)[:2], e.dxf.radius, **kw)
        elif kind == "ARC":
            made = M.Arc(tuple(e.dxf.center)[:2], e.dxf.radius, e.dxf.start_angle, e.dxf.end_angle, **kw)
        elif kind == "LWPOLYLINE":
            made = M.Polyline([(p[0], p[1]) for p in e.get_points("xy")], closed=e.closed, **kw)
        elif kind == "POLYLINE" and e.is_2d_polyline:
            made = M.Polyline([(v.dxf.location.x, v.dxf.location.y) for v in e.vertices], closed=e.is_closed, **kw)
        elif kind == "ELLIPSE":
            made = M.Ellipse(tuple(e.dxf.center)[:2], tuple(e.dxf.major_axis)[:2], e.dxf.ratio,
                             e.dxf.start_param, e.dxf.end_param, **kw)
        elif kind == "POINT":
            made = M.Point(tuple(e.dxf.location)[:2], **kw)
        elif kind == "TEXT":
            made = M.Text(tuple(e.dxf.insert)[:2], e.dxf.text, e.dxf.get("height", 2.5), e.dxf.get("rotation", 0), **kw)
        elif kind == "MTEXT":
            made = M.Text(tuple(e.dxf.insert)[:2], e.plain_text().replace("\n", " "), e.dxf.get("char_height", 2.5),
                          e.dxf.get("rotation", 0), **kw)
        if made is None:
            d.skipped[kind] = d.skipped.get(kind, 0) + 1
            continue
        made.linetype = _lt(e)
        d.add(made)
    d.version = 0
    return d


def save(drawing, path):
    ezdxf = _need()
    out = ezdxf.new("R2018", setup=True)
    for layer in drawing.layers.values():
        if layer.name != "0" and layer.name not in out.layers:
            out.layers.add(layer.name)
        row = out.layers.get(layer.name)
        row.dxf.color = layer.color
        row.dxf.linetype = layer.linetype if layer.linetype in out.linetypes else "Continuous"
        if not layer.on:
            row.off()
        if layer.frozen:
            row.freeze()
        if layer.locked:
            row.lock()
    msp = out.modelspace()
    for e in drawing.entities:
        attr = {"layer": e.layer}
        if e.color:
            attr["color"] = e.color
        if e.linetype and e.linetype in out.linetypes:
            attr["linetype"] = e.linetype
        if isinstance(e, M.Line):
            msp.add_line(e.a, e.b, dxfattribs=attr)
        elif isinstance(e, M.Circle):
            msp.add_circle(e.c, e.r, dxfattribs=attr)
        elif isinstance(e, M.Arc):
            msp.add_arc(e.c, e.r, e.a0, e.a1, dxfattribs=attr)
        elif isinstance(e, M.Polyline):
            msp.add_lwpolyline(e.pts, format="xy", close=e.closed, dxfattribs=attr)
        elif isinstance(e, M.Ellipse):
            msp.add_ellipse(e.c, major_axis=e.major, ratio=e.ratio, start_param=e.t0, end_param=e.t1 if e.t1 != e.t0 else e.t0 + 2 * math.pi,
                            dxfattribs=attr)
        elif isinstance(e, M.Point):
            msp.add_point(e.p, dxfattribs=attr)
        elif isinstance(e, M.Text):
            msp.add_text(e.text, height=e.height, rotation=e.rotation, dxfattribs=attr).set_placement(e.p)
    out.saveas(path)
