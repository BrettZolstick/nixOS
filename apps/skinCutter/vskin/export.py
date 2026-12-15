"""Offsets and DXF export.

Offset sign convention (what the user sees): offsets apply to the *vinyl*.
  +  the vinyl hangs over the edge
  -  the vinyl stops short of the edge
For the outer outline that means + grows it. For a hole (screw hole, logo,
rubber foot cut-out) it means + makes the hole *smaller* (vinyl covers more).
Which shapes are holes is worked out from nesting: a shape inside an odd
number of other enabled shapes is a hole.
"""
from __future__ import annotations

import io
import math

import numpy as np
from shapely.geometry import Polygon
from shapely.validation import make_valid

from .fit import shape_points


def _poly(shape) -> Polygon:
    p = Polygon(shape_points(shape, tol=0.01))
    if not p.is_valid:
        p = make_valid(p)
        if p.geom_type != "Polygon":
            p = max(getattr(p, "geoms", [p]), key=lambda g: g.area)
    return p


def nesting_depth(shapes):
    """How many other shapes contain each shape."""
    polys = [_poly(s) for s in shapes]
    reps = [p.representative_point() for p in polys]
    depth = []
    for i, p in enumerate(polys):
        d = 0
        for j, q in enumerate(polys):
            if i != j and q.area > p.area and q.contains(reps[i]):
                d += 1
        depth.append(d)
    return depth


def offset_shapes(shapes, global_offset: float):
    """Apply global + per-shape offsets. Returns list of dicts:
    {id, type, (cx, cy, r) | pts, hole: bool, ok: bool}"""
    depth = nesting_depth(shapes)
    out = []
    for s, d in zip(shapes, depth):
        hole = d % 2 == 1
        off = float(global_offset) + float(s.get("offset", 0) or 0)
        grow = -off if hole else off           # + means more vinyl
        if s["type"] == "circle":
            r = s["r"] + grow
            if r <= 0.05:
                out.append(dict(id=s["id"], ok=False, hole=hole))
                continue
            out.append(dict(id=s["id"], type="circle", cx=s["cx"], cy=s["cy"], r=r, hole=hole, ok=True))
            continue
        p = _poly(s)
        if abs(grow) > 1e-6:
            p = p.buffer(grow, join_style="mitre", mitre_limit=3.0, quad_segs=16)
        if p.is_empty or p.area < 0.05:
            out.append(dict(id=s["id"], ok=False, hole=hole))
            continue
        if p.geom_type != "Polygon":
            p = max(p.geoms, key=lambda g: g.area)
        pts = np.asarray(p.exterior.coords)[:-1]
        pts = _simplify_collinear(pts, 0.002)
        out.append(dict(id=s["id"], type="path", pts=pts.round(4).tolist(), hole=hole, ok=True))
    return out


def _simplify_collinear(p: np.ndarray, tol: float) -> np.ndarray:
    """Drop vertices that lie (almost) exactly on the line through their neighbours."""
    if len(p) < 4:
        return p
    keep = []
    n = len(p)
    for i in range(n):
        a, b, c = p[i - 1], p[i], p[(i + 1) % n]
        ab = c - a
        L = math.hypot(*ab)
        if L < 1e-9:
            continue
        d = abs((b[0] - a[0]) * ab[1] - (b[1] - a[1]) * ab[0]) / L
        if d > tol:
            keep.append(i)
    return p[keep] if len(keep) >= 3 else p


def to_dxf(offset_result, origin_at_zero: bool = True) -> bytes:
    """Write closed outlines as a millimetre DXF (R2010)."""
    import ezdxf
    from ezdxf import units

    doc = ezdxf.new("R2010", setup=False)
    doc.units = units.MM
    doc.header["$MEASUREMENT"] = 1
    doc.header["$LUNITS"] = 2
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    doc.layers.add("CUT", color=1)
    items = [o for o in offset_result if o.get("ok")]
    if not items:
        raise ValueError("nothing to export - enable at least one shape")
    # bounding box (image y points down; DXF y points up -> flip)
    xs, ys = [], []
    for o in items:
        if o["type"] == "circle":
            xs += [o["cx"] - o["r"], o["cx"] + o["r"]]
            ys += [o["cy"] - o["r"], o["cy"] + o["r"]]
        else:
            a = np.asarray(o["pts"])
            xs += [a[:, 0].min(), a[:, 0].max()]
            ys += [a[:, 1].min(), a[:, 1].max()]
    x0 = min(xs) if origin_at_zero else 0.0
    y1 = max(ys)
    y0 = min(ys)

    def tx(x, y):
        return (x - x0, (y1 - y) if origin_at_zero else -y)

    for o in items:
        attribs = {"layer": "CUT"}
        if o["type"] == "circle":
            msp.add_circle(tx(o["cx"], o["cy"]), o["r"], dxfattribs=attribs)
        else:
            msp.add_lwpolyline([tx(x, y) for x, y in o["pts"]], close=True, dxfattribs=attribs)
    # real drawing extents (ezdxf copies the modelspace values into the header;
    # some cutter software zooms to these on import)
    from ezdxf import bbox
    ext = bbox.extents(msp)
    if ext.has_data:
        msp.dxf.extmin = ext.extmin
        msp.dxf.extmax = ext.extmax
        msp.dxf.limmin = (ext.extmin.x, ext.extmin.y)
        msp.dxf.limmax = (ext.extmax.x, ext.extmax.y)
        # ezdxf skips copying an all-zero extmin, so set the header too
        doc.header["$EXTMIN"] = tuple(ext.extmin)
        doc.header["$EXTMAX"] = tuple(ext.extmax)
    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue().encode("utf-8")
