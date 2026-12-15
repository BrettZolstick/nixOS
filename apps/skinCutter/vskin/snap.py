"""Snap rough geometry onto real edges, and find rounded rectangles.

Everything here works on the grid-suppressed edge field (shapes.EdgeField).

* refine_line   - best straight edge near a rough segment (offset + angle
                  search, then a sub-pixel least-squares fit)
* fillet        - best tangent arc between two fitted lines (radius search)
* snap_polygon  - rough polygon (user drawn or detected) -> exact lines + fillets
* snap_circle   - rough circle -> exact circle
* main_outlines - automatic outer outline (colour segmentation -> hull -> snapped lines)
"""
from __future__ import annotations

import math

import cv2
import numpy as np

from .fit import _arc_points, _bilinear, fit_circle


def _normal_component(field, x, y, n):
    """Edge strength across direction n (|g . n|) at points x, y."""
    gx = _bilinear(field.gx, x, y)
    gy = _bilinear(field.gy, x, y)
    return np.abs(gx * n[0] + gy * n[1])


def refine_line(field, p0, p1, search: float, max_angle_deg: float = 3.0, trim: float = 0.12,
                outward=None, reach: float = 0.0, prefer_near: bool = False):
    """Find the strongest straight edge near segment p0->p1 (px).

    If `outward` (unit vector) and `reach` are given, the search extends
    `reach` px in that direction and picks the *first* strong edge met when
    scanning outward - used when the rough outline sits inside the object.
    Returns (point, unit_dir, support) where support is the mean edge
    contrast along the fitted line, or None.
    """
    p0 = np.asarray(p0, float)
    p1 = np.asarray(p1, float)
    L = float(np.hypot(*(p1 - p0)))
    if L < 4:
        return None
    d = (p1 - p0) / L
    n = np.array([-d[1], d[0]])
    mid = 0.5 * (p0 + p1)
    ns = max(12, int(L / 2))
    t = np.linspace(-L / 2 * (1 - 2 * trim), L / 2 * (1 - 2 * trim), ns)
    sgn = 1.0
    if outward is not None and reach > 0:
        sgn = 1.0 if float(np.dot(outward, n)) >= 0 else -1.0
        offs = np.arange(-search, reach + 1e-9, 0.5) * sgn
    else:
        offs = np.arange(-search, search + 1e-9, 0.5)
    angs = np.radians(np.arange(-max_angle_deg, max_angle_deg + 1e-9, 0.25))
    best = (-1.0, 0.0, 0.0)
    table = []
    for a in angs:
        ca, sa = math.cos(a), math.sin(a)
        da = np.array([d[0] * ca - d[1] * sa, d[0] * sa + d[1] * ca])
        na = np.array([-da[1], da[0]])
        px = mid[0] + offs[:, None] * na[0] + t[None, :] * da[0]
        py = mid[1] + offs[:, None] * na[1] + t[None, :] * da[1]
        v = _normal_component(field, px.ravel(), py.ravel(), na).reshape(px.shape)
        # robust line score: mean of the middle 80% (ignores small gaps / clutter)
        vs = np.sort(v, 1)[:, int(ns * 0.1):int(ns * 0.9) + 1].mean(1)
        if prefer_near:
            # a user-drawn line means "this edge": favour edges close to it
            vs = vs / (1.0 + (offs / max(1.0, 0.45 * search)) ** 2)
        table.append(vs)
        i = int(np.argmax(vs))
        if vs[i] > best[0]:
            best = (float(vs[i]), float(offs[i]), float(a))
    score, off, a = best
    if outward is not None and reach > 0:
        # first strong edge scanning outward (offs is ordered inside -> outside)
        T = np.array(table)                       # angles x offsets
        prof = T.max(0)
        thr = max(0.45 * prof.max(), field.noise * 1.2)
        for i in range(1, len(prof) - 1):
            if prof[i] >= thr and prof[i] >= prof[i - 1] and prof[i] >= prof[i + 1]:
                ai = int(np.argmax(T[:, i]))
                best = (float(prof[i]), float(offs[i]), float(angs[ai]))
                break
        score, off, a = best
    ca, sa = math.cos(a), math.sin(a)
    da = np.array([d[0] * ca - d[1] * sa, d[0] * sa + d[1] * ca])
    na = np.array([-da[1], da[0]])
    c = mid + na * off
    # sub-pixel refinement: edge peak across the line at many stations
    tt = np.linspace(-L / 2 * (1 - 2 * trim), L / 2 * (1 - 2 * trim), max(12, int(L)))
    oo = np.arange(-2.0, 2.01, 0.25)
    px = c[0] + tt[:, None] * da[0] + oo[None, :] * na[0]
    py = c[1] + tt[:, None] * da[1] + oo[None, :] * na[1]
    v = _normal_component(field, px.ravel(), py.ravel(), na).reshape(px.shape)
    k = np.clip(np.argmax(v, 1), 1, len(oo) - 2)
    a_, b_, c_ = v[np.arange(len(k)), k - 1], v[np.arange(len(k)), k], v[np.arange(len(k)), k + 1]
    den = a_ - 2 * b_ + c_
    with np.errstate(divide="ignore", invalid="ignore"):
        sub = np.where(np.abs(den) > 1e-9, 0.5 * (a_ - c_) / den, 0.0)
    o = oo[k] + np.clip(sub, -0.5, 0.5) * 0.25
    good = b_ > max(field.noise * 0.8, np.percentile(b_, 30))
    if good.sum() >= 6:
        pts = c + tt[good, None] * da + o[good, None] * na
        w = b_[good]
        # iteratively re-weighted (Tukey) line fit
        for _ in range(4):
            cen = np.average(pts, axis=0, weights=w)
            q = (pts - cen) * np.sqrt(w)[:, None]
            _, _, vt = np.linalg.svd(q, full_matrices=False)
            dd = vt[0]
            nn = np.array([-dd[1], dd[0]])
            r = (pts - cen) @ nn
            s = 1.4826 * np.median(np.abs(r)) + 0.15
            u = r / (4.685 * s)
            w = b_[good] * np.where(np.abs(u) < 1, (1 - u * u) ** 2, 0)
            if w.sum() < 1e-6:
                break
        if dd @ da < 0:
            dd = -dd
        c, da = cen, dd
    return c, da, score


def _intersect(p1, d1, p2, d2):
    A = np.array([d1, -d2]).T
    if abs(np.linalg.det(A)) < 1e-9:
        return None
    t = np.linalg.solve(A, p2 - p1)
    return p1 + d1 * t[0]


def fillet(field, l1, l2, rmax_px: float):
    """Best tangent arc between line l1 (incoming) and l2 (outgoing), in px.

    Returns ('arc', c, r, t1, t2, ccw) or ('sharp', X).
    """
    p1, d1 = l1
    p2, d2 = l2
    X = _intersect(p1, d1, p2, d2)
    if X is None:
        return None
    cross = d1[0] * d2[1] - d1[1] * d2[0]
    n1 = np.array([-d1[1], d1[0]]) * np.sign(cross)
    n2 = np.array([-d2[1], d2[0]]) * np.sign(cross)
    cosang = float(np.clip(-d1 @ d2, -1, 1))
    half = 0.5 * math.acos(cosang)
    if half < math.radians(10):
        return ("sharp", X)
    bis = n1 + n2
    nb = np.linalg.norm(bis)
    if nb < 1e-9:
        return ("sharp", X)
    bis /= nb
    best = (-1.0, 0.0)
    rs = np.arange(1.0, rmax_px, 0.5)
    for r in rs:
        c = X + bis * (r / math.sin(half))
        t1 = c - n1 * r
        t2 = c - n2 * r
        arc = _arc_points(c, r, t1, t2, ccw=cross > 0, tol=0.3)
        m = len(arc)
        if m < 5:
            continue
        mid = arc[int(m * 0.2):int(m * 0.8) + 1]
        nrm = (mid - c) / r
        gx = _bilinear(field.gx, mid[:, 0], mid[:, 1])
        gy = _bilinear(field.gy, mid[:, 0], mid[:, 1])
        v = np.abs(gx * nrm[:, 0] + gy * nrm[:, 1])
        s = float(np.mean(v))
        if s > best[0]:
            best = (s, r)
    # compare against a sharp corner: edge strength right at the apex region
    s_arc, r = best
    if r <= 1.0 or s_arc < field.noise * 0.8:
        return ("sharp", X)
    # refine r by golden section on a finer step
    lo, hi = max(0.5, r - 0.5), r + 0.5

    def score(rr):
        c = X + bis * (rr / math.sin(half))
        arc = _arc_points(c, rr, c - n1 * rr, c - n2 * rr, ccw=cross > 0, tol=0.2)
        m = len(arc)
        mid = arc[int(m * 0.2):int(m * 0.8) + 1]
        nrm = (mid - c) / rr
        gx = _bilinear(field.gx, mid[:, 0], mid[:, 1])
        gy = _bilinear(field.gy, mid[:, 0], mid[:, 1])
        return float(np.mean(np.abs(gx * nrm[:, 0] + gy * nrm[:, 1])))
    for _ in range(18):
        m1, m2 = lo + (hi - lo) * 0.382, lo + (hi - lo) * 0.618
        if score(m1) > score(m2):
            hi = m2
        else:
            lo = m1
    r = 0.5 * (lo + hi)
    c = X + bis * (r / math.sin(half))
    return ("arc", c, r, c - n1 * r, c - n2 * r, cross > 0)


def build_path(lines, corners):
    """Dense outline (px) from fitted lines and corner descriptors."""
    pts = []
    n = len(lines)
    for k in range(n):
        cprev = corners[k - 1]
        ccur = corners[k]
        start = cprev[1] if cprev[0] == "sharp" else cprev[4]
        end = ccur[1] if ccur[0] == "sharp" else ccur[3]
        pts.append(start)
        pts.append(end)
        if ccur[0] == "arc":
            arc = _arc_points(ccur[1], ccur[2], ccur[3], ccur[4], ccw=ccur[5], tol=0.02)
            pts.extend(arc[1:-1])
    return np.array(pts)


def snap_polygon(field, poly_px, search_px: float, max_angle: float = 4.0, rmax_mm: float = 25.0,
                 reach_px: float = 0.0, prefer_near: bool = False):
    """Rough closed polygon -> exact lines + fillets. Returns (shape_mm, support) or None.

    reach_px > 0: each side may also move up to that far *outward* and takes
    the first strong edge it meets (for rough outlines that sit inside).
    """
    poly = np.asarray(poly_px, float)
    if len(poly) < 3:
        return None
    # make orientation consistent (counter-clockwise in image coordinates)
    area = 0.5 * np.sum(poly[:, 0] * np.roll(poly[:, 1], -1) - np.roll(poly[:, 0], -1) * poly[:, 1])
    if area < 0:
        poly = poly[::-1]
    centre = poly.mean(0)
    lines = []
    supports = []
    for k in range(len(poly)):
        a, b = poly[k], poly[(k + 1) % len(poly)]
        out_dir = 0.5 * (a + b) - centre
        out_dir = out_dir / max(np.linalg.norm(out_dir), 1e-9)
        res = refine_line(field, a, b, search_px, max_angle, outward=out_dir if reach_px > 0 else None,
                          reach=reach_px, prefer_near=prefer_near)
        if res is None:
            return None
        c, d, s = res
        lines.append((c, d))
        supports.append(s)
    corners = []
    ppm = field.ppm
    for k in range(len(lines)):
        f = fillet(field, lines[k], lines[(k + 1) % len(lines)], rmax_mm * ppm)
        if f is None:
            return None
        corners.append(f)
    # clamp fillets so they don't overrun their sides
    for k in range(len(lines)):
        cprev, ccur = corners[k - 1], corners[k]
        start = cprev[1] if cprev[0] == "sharp" else cprev[4]
        end = ccur[1] if ccur[0] == "sharp" else ccur[3]
        if (end - start) @ lines[k][1] <= 0:
            # overlapping fillets: fall back to sharp corners on both ends
            for j in (k - 1, k):
                X = _intersect(lines[j % len(lines)][0], lines[j % len(lines)][1],
                               lines[(j + 1) % len(lines)][0], lines[(j + 1) % len(lines)][1])
                if X is None:
                    return None
                corners[j % len(lines)] = ("sharp", X)
    dense = build_path(lines, corners)
    shape = dict(type="path", kind="lines", pts=(dense / ppm).round(4).tolist(),
                 fit=0.0, radii=[round(c[2] / ppm, 2) if c[0] == "arc" else 0 for c in corners])
    return shape, float(np.mean(supports))


def snap_circle(field, cx, cy, r, search_px: float):
    """Rough circle (px) -> exact circle (mm). Returns (shape, support) or None."""
    ang = np.linspace(0, 2 * math.pi, max(24, int(2 * math.pi * r / 1.5)), endpoint=False)
    offs = np.arange(-search_px, search_px + 1e-9, 0.25)
    nrm = np.c_[np.cos(ang), np.sin(ang)]
    best = None
    pts = []
    ws = []
    for (nx, ny) in nrm:
        rr = np.clip(r + offs, 0.5, None)
        x = cx + nx * rr
        y = cy + ny * rr
        gx = _bilinear(field.gx, x, y)
        gy = _bilinear(field.gy, x, y)
        v = np.abs(gx * nx + gy * ny)
        i = int(np.argmax(v))
        pts.append((x[i], y[i]))
        ws.append(v[i])
    pts = np.array(pts)
    ws = np.array(ws)
    good = ws > max(field.noise * 0.6, np.percentile(ws, 25))
    if good.sum() < 6:
        return None
    ccx, ccy, rr, rms = fit_circle(pts[good], ws[good])
    # second pass, tighter, around the first estimate
    ppm = field.ppm
    shape = dict(type="circle", cx=ccx / ppm, cy=ccy / ppm, r=rr / ppm, fit=round(rms / ppm, 3))
    return shape, float(np.median(ws))


# ---------------------------------------------------------------------------
# automatic main outline: colour segmentation -> hull -> snapped lines
# ---------------------------------------------------------------------------
def rough_body_mask(clean: np.ndarray, valid: np.ndarray, coverage: np.ndarray, ppm: float, px_per_mm: float = 0.9):
    """GrabCut at low resolution, seeded with 'photo border = background' and
    'middle of the sheet = probably the laptop'. Returns (mask_small, scale)."""
    s = px_per_mm / ppm
    sm = cv2.resize(clean, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    sm = cv2.bilateralFilter(sm, 5, 30, 4)
    val = cv2.resize(valid, (sm.shape[1], sm.shape[0]), interpolation=cv2.INTER_NEAREST) > 0
    cov = cv2.resize(coverage, (sm.shape[1], sm.shape[0]), interpolation=cv2.INTER_NEAREST) > 0
    mask = np.full(sm.shape[:2], cv2.GC_PR_BGD, np.uint8)
    band = cv2.erode(val.astype(np.uint8), np.ones((11, 11), np.uint8)) == 0
    mask[band] = cv2.GC_BGD
    ys, xs = np.nonzero(cov if cov.any() else val)
    cx0, cx1, cy0, cy1 = xs.min(), xs.max(), ys.min(), ys.max()
    w, h = cx1 - cx0, cy1 - cy0
    mask[int(cy0 + h * 0.35):int(cy1 - h * 0.35), int(cx0 + w * 0.35):int(cx1 - w * 0.35)] = cv2.GC_PR_FGD
    bgd = np.zeros((1, 65)); fgd = np.zeros((1, 65))
    try:
        cv2.grabCut(sm, mask, None, bgd, fgd, 4, cv2.GC_INIT_WITH_MASK)
    except cv2.error:
        return None, s
    fg = ((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD)).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(fg)
    if n < 2:
        return None, s
    k = 1 + int(np.argmax(st[1:, 4]))
    return (lab == k).astype(np.uint8), s


def main_outlines(field, clean, valid, coverage):
    """Candidate outer outlines of the laptop. Returns [(shape_mm, support)]."""
    ppm = field.ppm
    m, s = rough_body_mask(clean, valid, coverage, ppm)
    if m is None or m.sum() < 400:
        return []
    cs, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    c = max(cs, key=cv2.contourArea).reshape(-1, 2).astype(np.float32)
    hull = cv2.convexHull(c).reshape(-1, 2)
    out = []
    rect = cv2.boxPoints(cv2.minAreaRect(hull))
    res = snap_polygon(field, np.asarray(rect, float) / s, search_px=10 * ppm, max_angle=3.0)
    if res is not None:
        out.append(res)
    if cv2.contourArea(hull) < 0.9 * cv2.contourArea(rect):
        peri = cv2.arcLength(hull, True)
        approx = cv2.approxPolyDP(hull, 0.012 * peri, True).reshape(-1, 2)
        poly = _merge_short_sides(approx, 0.06 * peri)
        if poly is not None and len(poly) >= 3:
            res = snap_polygon(field, np.asarray(poly, float) / s, search_px=6 * ppm, max_angle=4.0)
            if res is not None:
                out.append(res)
    return out


def _merge_short_sides(poly: np.ndarray, min_len: float):
    """Remove vertices so that no side is shorter than min_len (by extending neighbours)."""
    p = [np.asarray(v, float) for v in poly]
    changed = True
    while changed and len(p) > 3:
        changed = False
        n = len(p)
        lens = [np.hypot(*(p[(i + 1) % n] - p[i])) for i in range(n)]
        i = int(np.argmin(lens))
        if lens[i] >= min_len:
            break
        a, b = p[i - 1], p[i]
        c, d = p[(i + 1) % n], p[(i + 2) % n]
        X = _intersect(a, (b - a) / max(np.hypot(*(b - a)), 1e-9), d, (c - d) / max(np.hypot(*(c - d)), 1e-9))
        if X is None:
            break
        p[i] = X
        del p[(i + 1) % n]
        changed = True
    return np.array(p)
