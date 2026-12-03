"""Plain 2D geometry for the drafting app: points are (x, y) tuples, angles are degrees counter-clockwise."""

import math

EPS = 1e-9


def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def add(a, b):
    return (a[0] + b[0], a[1] + b[1])


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def mul(a, k):
    return (a[0] * k, a[1] * k)


def mid(a, b):
    return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)


def polar(p, deg, d):
    r = math.radians(deg)
    return (p[0] + d * math.cos(r), p[1] + d * math.sin(r))


def angle(a, b):
    """Direction from a to b, 0 to 360."""
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 360


def norm(deg):
    return deg % 360


def on_arc(deg, a0, a1):
    """Is the direction deg inside the arc that runs counter-clockwise from a0 to a1?"""
    span = (a1 - a0) % 360 or 360
    return (deg - a0) % 360 <= span + 1e-7


def seg_closest(a, b, p):
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = dx * dx + dy * dy
    t = 0.0 if n < EPS else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / n))
    return (a[0] + t * dx, a[1] + t * dy), t


def line_closest(a, b, p):
    """The foot of the perpendicular from p onto the infinite line a-b."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = dx * dx + dy * dy
    if n < EPS:
        return a
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / n
    return (a[0] + t * dx, a[1] + t * dy)


def seg_seg(a, b, c, d, extend=False):
    """Where segment a-b crosses segment c-d (extend: treat both as infinite lines)."""
    r, s = sub(b, a), sub(d, c)
    den = r[0] * s[1] - r[1] * s[0]
    if abs(den) < EPS:
        return None
    qp = sub(c, a)
    t = (qp[0] * s[1] - qp[1] * s[0]) / den
    u = (qp[0] * r[1] - qp[1] * r[0]) / den
    if not extend and not (-1e-9 <= t <= 1 + 1e-9 and -1e-9 <= u <= 1 + 1e-9):
        return None
    return (a[0] + t * r[0], a[1] + t * r[1])


def line_circle(a, b, c, r, extend=False):
    d = sub(b, a)
    f = sub(a, c)
    qa = d[0] ** 2 + d[1] ** 2
    if qa < EPS:
        return []
    qb = 2 * (f[0] * d[0] + f[1] * d[1])
    qc = f[0] ** 2 + f[1] ** 2 - r * r
    disc = qb * qb - 4 * qa * qc
    if disc < -1e-9:
        return []
    disc = math.sqrt(max(disc, 0.0))
    out = []
    for t in sorted({(-qb - disc) / (2 * qa), (-qb + disc) / (2 * qa)}):
        if extend or -1e-9 <= t <= 1 + 1e-9:
            out.append((a[0] + t * d[0], a[1] + t * d[1]))
    return out


def circle_circle(c1, r1, c2, r2):
    d = dist(c1, c2)
    if d < EPS or d > r1 + r2 + 1e-9 or d < abs(r1 - r2) - 1e-9:
        return []
    x = (d * d + r1 * r1 - r2 * r2) / (2 * d)
    h = math.sqrt(max(r1 * r1 - x * x, 0.0))
    ux, uy = (c2[0] - c1[0]) / d, (c2[1] - c1[1]) / d
    base = (c1[0] + ux * x, c1[1] + uy * x)
    if h < 1e-9:
        return [base]
    return [(base[0] - uy * h, base[1] + ux * h), (base[0] + uy * h, base[1] - ux * h)]


def circle_3p(a, b, c):
    """Center and radius of the circle through three points (None if they are in a line)."""
    ax, ay = a
    bx, by = b
    cx, cy = c
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < EPS:
        return None
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / d
    return (ux, uy), math.hypot(ax - ux, ay - uy)


def ellipse_point(c, major, ratio, t):
    mx, my = major
    px, py = -my * ratio, mx * ratio
    return (c[0] + math.cos(t) * mx + math.sin(t) * px, c[1] + math.cos(t) * my + math.sin(t) * py)


def bbox(points):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys))
