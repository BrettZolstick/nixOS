"""Turn a rough pixel outline into clean, exact cut geometry.

1. snap      - move every outline point onto the true edge (sub-pixel peak of
               the edge-strength map along the outline normal)
2. classify  - circle?  lines + rounded corners?  free-form?
3. rebuild   - perfect straight lines, tangent fillet arcs between them,
               true circles; free-form shapes are smoothed and simplified.

All geometry returned is in millimetres.
"""
from __future__ import annotations

import math

import cv2
import numpy as np


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _resample_closed(p: np.ndarray, step: float) -> np.ndarray:
    q = np.vstack([p, p[:1]])
    seg = np.hypot(*np.diff(q, axis=0).T)
    L = np.r_[0, np.cumsum(seg)]
    total = L[-1]
    if total < step * 3:
        return p.copy()
    n = max(8, int(total / step))
    t = np.linspace(0, total, n, endpoint=False)
    x = np.interp(t, L, q[:, 0])
    y = np.interp(t, L, q[:, 1])
    return np.c_[x, y]


def _smooth_closed(p: np.ndarray, sigma: float) -> np.ndarray:
    if sigma <= 0 or len(p) < 5:
        return p
    r = int(math.ceil(3 * sigma))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    k /= k.sum()
    ext = np.vstack([p[-r:], p, p[:r]])
    return np.c_[np.convolve(ext[:, 0], k, "valid"), np.convolve(ext[:, 1], k, "valid")]


def _bilinear(img: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Bilinear sampling of a 2-D float image at arbitrary points (0 outside)."""
    H, W = img.shape
    x = np.asarray(x, np.float64)
    y = np.asarray(y, np.float64)
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    fx, fy = x - x0, y - y0
    ok = (x0 >= 0) & (y0 >= 0) & (x0 < W - 1) & (y0 < H - 1)
    x0c = np.clip(x0, 0, W - 2)
    y0c = np.clip(y0, 0, H - 2)
    v = (img[y0c, x0c] * (1 - fx) * (1 - fy) + img[y0c, x0c + 1] * fx * (1 - fy)
         + img[y0c + 1, x0c] * (1 - fx) * fy + img[y0c + 1, x0c + 1] * fx * fy)
    return np.where(ok, v, 0.0)


def polygon_area(p: np.ndarray) -> float:
    x, y = p[:, 0], p[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


# ---------------------------------------------------------------------------
# 1. snap to the true edge
# ---------------------------------------------------------------------------
def snap(grad: np.ndarray, contour: np.ndarray, search: float = 4.0):
    """Move outline points onto the edge-strength ridge (sub-pixel).

    Returns (points_px, weights). Points that found no clear edge get a low
    weight and are pulled toward their neighbours.
    """
    p = _resample_closed(contour.astype(np.float64), 1.0)
    ps = _smooth_closed(p, 2.0)
    t = np.roll(ps, -2, 0) - np.roll(ps, 2, 0)
    t /= np.maximum(np.hypot(t[:, 0], t[:, 1]), 1e-9)[:, None]
    nrm = np.c_[-t[:, 1], t[:, 0]]
    offs = np.arange(-search, search + 0.01, 0.5)
    X = ps[:, None, 0] + nrm[:, None, 0] * offs[None, :]
    Y = ps[:, None, 1] + nrm[:, None, 1] * offs[None, :]
    v = _bilinear(grad, X.ravel(), Y.ravel()).reshape(X.shape)
    i = np.argmax(v, 1)
    i = np.clip(i, 1, len(offs) - 2)
    a = v[np.arange(len(i)), i - 1]
    b = v[np.arange(len(i)), i]
    c = v[np.arange(len(i)), i + 1]
    den = a - 2 * b + c
    with np.errstate(divide="ignore", invalid="ignore"):
        sub = np.where(np.abs(den) > 1e-9, 0.5 * (a - c) / den, 0.0)
    off = offs[i] + np.clip(sub, -0.5, 0.5) * 0.5
    q = ps + nrm * off[:, None]
    w = b
    # robust: points whose offset jumps from neighbours are distrusted
    offm = cv2.medianBlur(np.r_[off[-3:], off, off[:3]].astype(np.float32).reshape(-1, 1), 5).ravel()[3:-3]
    bad = np.abs(off - offm) > 1.5
    w = np.where(bad, w * 0.1, w)
    q[bad] = ps[bad] + nrm[bad] * offm[bad, None]
    return q, w


# ---------------------------------------------------------------------------
# 2a. circles
# ---------------------------------------------------------------------------
def fit_circle(p: np.ndarray, w: np.ndarray | None = None):
    """Weighted algebraic circle fit refined by Gauss-Newton. Returns (cx, cy, r, rms)."""
    if w is None:
        w = np.ones(len(p))
    x, y = p[:, 0], p[:, 1]
    A = np.c_[x, y, np.ones_like(x)] * w[:, None]
    b = (x * x + y * y) * w
    sol, *_ = np.linalg.lstsq(A, b, rcond=None)
    cx, cy = sol[0] / 2, sol[1] / 2
    r = math.sqrt(max(sol[2] + cx * cx + cy * cy, 1e-12))
    for _ in range(8):
        dx, dy = x - cx, y - cy
        d = np.hypot(dx, dy) + 1e-12
        res = (d - r) * w
        J = np.c_[-dx / d, -dy / d, -np.ones_like(d)] * w[:, None]
        step, *_ = np.linalg.lstsq(J, -res, rcond=None)
        cx, cy, r = cx + step[0], cy + step[1], r + step[2]
        if np.abs(step).max() < 1e-7:
            break
    rms = float(np.sqrt(np.average((np.hypot(x - cx, y - cy) - r) ** 2, weights=w)))
    return float(cx), float(cy), float(abs(r)), rms


# ---------------------------------------------------------------------------
# 2b. straight lines + fillet corners
# ---------------------------------------------------------------------------
def _rdp(points: np.ndarray, eps: float, closed: bool = True) -> list:
    """Ramer-Douglas-Peucker; returns vertex indices."""
    n = len(points)
    if closed:
        # split at the two farthest points for a stable start
        d = np.hypot(*(points - points[0]).T)
        far = int(np.argmax(d))
        a = _rdp_open(points, 0, far, eps)
        b = _rdp_open(np.vstack([points, points[:1]]), far, n, eps)
        idx = a[:-1] + [i % n for i in b[:-1]]
        return sorted(set(idx))
    return _rdp_open(points, 0, n - 1, eps)


def _rdp_open(p, i0, i1, eps):
    stack = [(i0, i1)]
    keep = {i0, i1}
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        seg = p[b] - p[a]
        L = math.hypot(*seg)
        q = p[a + 1:b] - p[a]
        if L < 1e-12:
            d = np.hypot(q[:, 0], q[:, 1])
        else:
            d = np.abs(q[:, 0] * seg[1] - q[:, 1] * seg[0]) / L
        k = int(np.argmax(d))
        if d[k] > eps:
            m = a + 1 + k
            keep.add(m)
            stack.append((a, m))
            stack.append((m, b))
    return sorted(keep)


def _fit_line(p: np.ndarray, w: np.ndarray | None = None):
    """Total-least-squares line. Returns (point, unit_dir, rms)."""
    if w is None:
        w = np.ones(len(p))
    c = np.average(p, axis=0, weights=w)
    q = (p - c) * np.sqrt(w)[:, None]
    _, s, vt = np.linalg.svd(q, full_matrices=False)
    d = vt[0]
    nrm = np.array([-d[1], d[0]])
    rms = float(np.sqrt(np.average(((p - c) @ nrm) ** 2, weights=w)))
    return c, d, rms


def _intersect(p1, d1, p2, d2):
    A = np.array([d1, -d2]).T
    if abs(np.linalg.det(A)) < 1e-9:
        return None
    t = np.linalg.solve(A, p2 - p1)
    return p1 + d1 * t[0]


def _fillet(l1, l2, zone: np.ndarray):
    """Best tangent arc between two lines for the corner points in `zone`.

    Lines are (point, dir) with dir pointing along the outline direction.
    Returns (center, radius, t1, t2) - tangent points on line1 / line2 - or
    None for a sharp corner.
    """
    p1, d1 = l1
    p2, d2 = l2
    X = _intersect(p1, d1, p2, d2)
    cross = d1[0] * d2[1] - d1[1] * d2[0]
    if X is None or abs(cross) < math.sin(math.radians(8)):
        return None
    # interior bisector: centre lies on the inner side of both lines
    n1 = np.array([-d1[1], d1[0]]) * np.sign(cross)
    n2 = np.array([-d2[1], d2[0]]) * np.sign(cross)
    half = 0.5 * math.acos(float(np.clip(-d1 @ d2, -1, 1)))   # half of interior angle
    if half < 1e-3:
        return None
    if len(zone) < 3:
        return None
    # distance from X to each zone point gives a robust radius estimate:
    # for a fillet of radius r, points sit between the two tangent points.
    def cost(r):
        dist_c = r / math.sin(half)
        bis = (n1 + n2)
        bis /= np.linalg.norm(bis)
        c = X + bis * dist_c
        return float(np.mean(np.abs(np.hypot(*(zone - c).T) - r))), c
    rmax = float(np.max(np.hypot(*(zone - X).T))) * math.tan(half) * 4 + 1e-3
    rs = np.linspace(0, rmax, 120)
    costs = [cost(r)[0] for r in rs]
    r = float(rs[int(np.argmin(costs))])
    # golden refinement
    lo, hi = max(0, r - rmax / 120), r + rmax / 120
    for _ in range(30):
        m1, m2 = lo + (hi - lo) * 0.382, lo + (hi - lo) * 0.618
        if cost(m1)[0] < cost(m2)[0]:
            hi = m2
        else:
            lo = m1
    r = 0.5 * (lo + hi)
    if r < 0.15:
        return None
    _, c = cost(r)
    t1 = c - n1 * r
    t2 = c - n2 * r
    return c, r, t1, t2, cross > 0


def _arc_points(c, r, a, b, ccw: bool, tol: float = 0.01):
    """Points on an arc from point a to point b around centre c."""
    a0 = math.atan2(a[1] - c[1], a[0] - c[0])
    a1 = math.atan2(b[1] - c[1], b[0] - c[0])
    if ccw:
        while a1 <= a0:
            a1 += 2 * math.pi
    else:
        while a1 >= a0:
            a1 -= 2 * math.pi
    step = 2 * math.acos(max(-1.0, 1 - tol / max(r, 1e-6)))
    n = max(2, int(abs(a1 - a0) / max(step, 1e-3)) + 1)
    t = np.linspace(a0, a1, n)
    return np.c_[c[0] + r * np.cos(t), c[1] + r * np.sin(t)]


def fit_lines_and_fillets(p: np.ndarray, min_line: float, tol: float):
    """Try to describe a closed outline (mm) as straight lines + fillet arcs.

    Returns (dense_points, n_lines, max_err) or None if it doesn't fit.
    """
    n = len(p)
    idx = _rdp(p, tol * 1.6)
    if len(idx) < 3:
        return None
    # candidate straight runs between RDP vertices
    runs = []
    for k in range(len(idx)):
        i0, i1 = idx[k], idx[(k + 1) % len(idx)]
        ids = np.arange(i0, i1 + 1) if i1 > i0 else np.r_[np.arange(i0, n), np.arange(0, i1 + 1)]
        seg = p[ids]
        L = math.hypot(*(seg[-1] - seg[0]))
        if L < min_line:
            continue
        # trim 15% at each end (corner rounding bleeds into the run)
        m = max(1, int(len(ids) * 0.15))
        core = ids[m:-m] if len(ids) > 2 * m + 2 else ids
        c, d, rms = _fit_line(p[core])
        if rms > tol:
            continue
        if d @ (seg[-1] - seg[0]) < 0:
            d = -d
        runs.append([core, c, d, L])
    if len(runs) < 2:
        return None
    # merge consecutive collinear runs
    merged = [runs[0]]
    for r in runs[1:]:
        q = merged[-1]
        if q[2] @ r[2] > math.cos(math.radians(2.0)) and abs((r[1] - q[1]) @ np.array([-q[2][1], q[2][0]])) < tol * 2:
            ids = np.r_[q[0], r[0]]
            c, d, _ = _fit_line(p[ids])
            if d @ q[2] < 0:
                d = -d
            merged[-1] = [ids, c, d, q[3] + r[3]]
        else:
            merged.append(r)
    if len(merged) > 2:
        q, r = merged[-1], merged[0]
        if q[2] @ r[2] > math.cos(math.radians(2.0)) and abs((r[1] - q[1]) @ np.array([-q[2][1], q[2][0]])) < tol * 2:
            ids = np.r_[q[0], r[0]]
            c, d, _ = _fit_line(p[ids])
            if d @ q[2] < 0:
                d = -d
            merged[0] = [ids, c, d, q[3] + r[3]]
            merged.pop()
    runs = merged
    perim = float(np.sum(np.hypot(*np.diff(np.vstack([p, p[:1]]), axis=0).T)))
    if sum(r[3] for r in runs) < 0.55 * perim or len(runs) < 2:
        return None
    # corners
    corners = []
    for k in range(len(runs)):
        a, b = runs[k], runs[(k + 1) % len(runs)]
        e0 = int(a[0][-1])
        s1 = int(b[0][0])
        zone_ids = np.arange(e0, s1 + 1) if s1 >= e0 else np.r_[np.arange(e0, n), np.arange(0, s1 + 1)]
        zone = p[zone_ids]
        f = _fillet((a[1], a[2]), (b[1], b[2]), zone)
        if f is None:
            X = _intersect(a[1], a[2], b[1], b[2])
            if X is None:
                return None
            corners.append(("sharp", X))
        else:
            corners.append(("arc",) + f)
    pts = []
    for k in range(len(runs)):
        cprev = corners[k - 1]
        ccur = corners[k]
        start = cprev[1] if cprev[0] == "sharp" else cprev[4]
        end = ccur[1] if ccur[0] == "sharp" else ccur[3]
        if (end - start) @ runs[k][2] <= 0:
            return None                 # corners overlap: not a clean polygon
        pts.append(start)
        pts.append(end)
        if ccur[0] == "arc":
            c, r = ccur[1], ccur[2]
            arc = _arc_points(c, r, ccur[3], ccur[4], ccw=ccur[5])
            pts.extend(arc[1:-1])
    dense = np.array(pts)
    # sanity: every snapped point must be close to the rebuilt outline
    err = _max_dist(p, dense)
    return dense, len(runs), err


def _max_dist(p: np.ndarray, poly: np.ndarray) -> float:
    q = np.vstack([poly, poly[:1]])
    a = q[:-1][None]
    b = q[1:][None]
    ab = b - a
    ap = p[:, None] - a
    t = np.clip((ap * ab).sum(-1) / np.maximum((ab * ab).sum(-1), 1e-12), 0, 1)
    d = np.hypot(*(ap - ab * t[..., None]).transpose(2, 0, 1))
    return float(np.percentile(d.min(1), 95))


# ---------------------------------------------------------------------------
# 3. the full pipeline for one outline
# ---------------------------------------------------------------------------
def clean_shape(points_px: np.ndarray, weights: np.ndarray, ppm: float) -> dict:
    """Return {'type': 'circle'|'path', ...} in mm."""
    p = points_px / ppm
    w = np.clip(weights, 1e-3, None)
    perim = float(np.sum(np.hypot(*np.diff(np.vstack([p, p[:1]]), axis=0).T)))
    cx, cy, r, rms = fit_circle(p, w)
    if rms < max(0.05, min(0.025 * r, 0.2)) and r < 60:
        return dict(type="circle", cx=cx, cy=cy, r=r, fit=round(rms, 3))
    ps = _resample_closed(p, 0.25)
    ps = _smooth_closed(ps, 1.2)
    tol = max(0.12, 1.0 / ppm)
    res = fit_lines_and_fillets(ps, min_line=max(2.5, 0.04 * perim), tol=tol)
    if res is not None:
        dense, nl, err = res
        if err < tol * 2.5:
            return dict(type="path", kind="lines", pts=dense.round(4).tolist(), fit=round(err, 3))
    # free-form: smooth + simplify
    ff = _smooth_closed(_resample_closed(p, 0.15), 1.5)
    keep = _rdp(ff, 0.03)
    poly = ff[keep] if len(keep) >= 3 else ff
    return dict(type="path", kind="free", pts=poly.round(4).tolist(), fit=0.0)


def shape_points(shape: dict, tol: float = 0.01) -> np.ndarray:
    """Dense polygon (mm) for any shape."""
    if shape["type"] == "circle":
        r = shape["r"]
        n = max(24, int(2 * math.pi / (2 * math.acos(max(-1.0, 1 - tol / max(r, 1e-6))))))
        t = np.linspace(0, 2 * math.pi, n, endpoint=False)
        return np.c_[shape["cx"] + r * np.cos(t), shape["cy"] + r * np.sin(t)]
    return np.asarray(shape["pts"], float)
