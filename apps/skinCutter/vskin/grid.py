"""Grid detection and photo flattening.

Takes a phone photo containing a transparent sheet printed with a 1-inch grid
(thick lines every inch, thin lines every 1/4 inch) and produces a mapping from
real-world millimetres to photo pixels. Because the mapping is built from the
actual positions of every grid intersection it can see, it corrects perspective,
lens distortion and gentle bending of the sheet all at once.

Pipeline:
  1. ridge map    - highlight the blue printed lines (colour + top-hat filter)
  2. coarse fit   - two line families -> vanishing points -> homography H0
  3. lattice      - in the roughly flattened view, find every 1-inch
                    intersection by growing outward from the centre
  4. mesh         - smooth model (homography + interpolated residuals) that maps
                    lattice coordinates (inches) to photo pixels
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field

import cv2
import numpy as np

INCH_MM = 25.4
MINOR_PER_MAJOR = 4          # thin lines every 1/4 inch


class GridError(RuntimeError):
    """Raised when the grid sheet cannot be found in the photo."""


# --------------------------------------------------------------------------
# 1. ridge map
# --------------------------------------------------------------------------
def blue_ridge(img: np.ndarray, line_px: float) -> np.ndarray:
    """Return a float32 map that is bright on the blue grid lines.

    The printed lines are the only strongly *blue* thing in the scene, so the
    signal is (B - R). A white top-hat then keeps only thin bright ridges
    (narrower than the kernel), which removes blue-ish large areas.
    """
    b, g, r = cv2.split(img.astype(np.int16))
    blue = np.clip(b - r + 64, 0, 255).astype(np.uint8)         # B-R, offset so it's >= 0
    k = max(3, int(round(line_px * 3)) | 1)                       # kernel wider than a line
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    top = cv2.morphologyEx(blue, cv2.MORPH_TOPHAT, kernel)
    return top.astype(np.float32)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def _apply_h(H: np.ndarray, pts: np.ndarray) -> np.ndarray:
    """Apply a 3x3 homography to an (N,2) array of points."""
    p = np.c_[pts, np.ones(len(pts))] @ H.T
    return p[:, :2] / p[:, 2:3]


def _vanishing_point(lines: np.ndarray, weights: np.ndarray, rng: np.random.Generator):
    """Robust (RANSAC + weighted least squares) common point of homogeneous lines."""
    n = len(lines)
    best_inl, best_score = None, -1.0
    for _ in range(300):
        a, b = rng.choice(n, 2, replace=False)
        v = np.cross(lines[a], lines[b])
        nv = np.linalg.norm(v)
        if nv < 1e-12:
            continue
        v /= nv
        # angular error between each line and the candidate point
        err = np.abs(lines @ v)
        inl = err < 0.002
        score = weights[inl].sum()
        if score > best_score:
            best_score, best_inl = score, inl
    if best_inl is None or best_inl.sum() < 4:
        raise GridError("not enough consistent grid lines")
    A = lines[best_inl] * weights[best_inl, None]
    _, _, vt = np.linalg.svd(A)
    v = vt[-1]
    return v / np.linalg.norm(v), best_inl


# --------------------------------------------------------------------------
# 2. coarse fit
# --------------------------------------------------------------------------
def coarse_homography(img: np.ndarray):
    """Find a homography that makes the grid roughly axis-aligned and square.

    Returns (H0, pitch) where H0 maps photo px -> canvas px and `pitch` is the
    approximate size of one inch in canvas px (canvas is built so pitch ~ 1).
    """
    h, w = img.shape[:2]
    s = 1400.0 / max(h, w)
    small = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    ridge = blue_ridge(small, line_px=2.0)
    thr = max(12.0, float(np.percentile(ridge, 90)))
    binary = (ridge > thr).astype(np.uint8) * 255
    segs = cv2.HoughLinesP(binary, 1, np.pi / 720, threshold=60,
                           minLineLength=int(0.08 * max(small.shape)), maxLineGap=6)
    if segs is None or len(segs) < 8:
        raise GridError("could not find the grid lines - is the grid sheet in the photo?")
    segs = segs.reshape(-1, 4).astype(np.float64) / s     # back to full-res px

    # normalise coordinates for numerical stability
    T = np.array([[2.0 / w, 0, -1], [0, 2.0 / w, -h / w], [0, 0, 1]])
    p1 = _apply_h(T, segs[:, :2])
    p2 = _apply_h(T, segs[:, 2:])
    d = p2 - p1
    length = np.hypot(d[:, 0], d[:, 1])
    ang = np.arctan2(d[:, 1], d[:, 0]) % np.pi

    # two orientation families: k-means on doubled angle (so 0 and pi are equal)
    feats = np.c_[np.cos(2 * ang), np.sin(2 * ang)].astype(np.float32)
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 50, 1e-4)
    _, labels, _ = cv2.kmeans(feats, 2, None, crit, 5, cv2.KMEANS_PP_CENTERS)
    labels = labels.ravel()

    lines = np.cross(np.c_[p1, np.ones(len(p1))], np.c_[p2, np.ones(len(p2))])
    lines /= np.linalg.norm(lines[:, :2], axis=1, keepdims=True)
    rng = np.random.default_rng(1)
    vps = []
    for k in (0, 1):
        sel = labels == k
        if sel.sum() < 4:
            raise GridError("grid lines found in only one direction")
        v, _ = _vanishing_point(lines[sel], length[sel], rng)
        vps.append(v)

    # projective part: send the vanishing line to infinity
    l_inf = np.cross(vps[0], vps[1])
    if abs(l_inf[2]) < 1e-9:
        l_inf = np.array([0.0, 0.0, 1.0])
    l_inf = l_inf / l_inf[2]
    Hp = np.array([[1, 0, 0], [0, 1, 0], l_inf], dtype=np.float64)

    # affine part: make the two families point along x and y
    def direction(v):
        q = Hp @ v
        dvec = q[:2] if abs(q[2]) < 1e-9 * np.linalg.norm(q) else q[:2]
        return dvec / np.linalg.norm(dvec)

    d0, d1 = direction(vps[0]), direction(vps[1])
    # pick which family is "x": the one closest to the photo's horizontal
    if abs(d0[0]) < abs(d1[0]):
        d0, d1 = d1, d0
    if d0[0] < 0:
        d0 = -d0
    if d1[1] < 0:
        d1 = -d1
    A = np.linalg.inv(np.c_[d0, d1])
    Ha = np.eye(3)
    Ha[:2, :2] = A
    H = Ha @ Hp @ T
    if np.linalg.det(H[:2, :2]) < 0:           # never mirror the photo
        H = np.diag([1.0, -1.0, 1.0]) @ H
    return H


def _peaks(profile: np.ndarray, radius: int = 2):
    """Indices of local maxima of a 1-D profile."""
    p = profile
    n = len(p)
    idx = []
    for i in range(radius, n - radius):
        v = p[i]
        if v > 0 and v == p[i - radius:i + radius + 1].max() and v > p[i - 1] - 1e-9:
            idx.append(i)
    return np.array(idx, int)


def major_pitch(profile: np.ndarray):
    """Find the 1-inch period from a line profile.

    The sheet has a line hierarchy: thick lines every inch, thin lines every
    1/4", and faint dotted lines every 1/8". We find the finest regular spacing
    q, index every peak on that spacing, and then look at which residue class
    (n mod 8) is the strongest. That class is the inch lines; whether the inch
    period is 8q, 4q or q follows from how the other classes compare.
    Returns (pitch, phase) or (nan, nan).
    """
    prof = cv2.GaussianBlur(profile.astype(np.float32).reshape(1, -1), (0, 0), 1.0).ravel()
    pk = _peaks(prof, 2)
    if len(pk) < 6:
        return float("nan"), float("nan")
    d = np.diff(pk).astype(float)
    q0 = float(np.median(d))
    # merge peaks that are too close together (a blurred line can split in two)
    merged = [pk[0]]
    for x in pk[1:]:
        if x - merged[-1] < 0.65 * q0:
            if prof[x] > prof[merged[-1]]:
                merged[-1] = x
        else:
            merged.append(x)
    pk = np.array(merged)
    d = np.diff(pk).astype(float)
    q0 = np.percentile(d, 25)
    near = d[np.abs(d - q0) < 0.25 * q0]
    if len(near) < 3:
        return float("nan"), float("nan")
    q = float(np.median(near))
    # integer index of every peak on the q-lattice (follows slow drift)
    n = np.zeros(len(pk), int)
    for i in range(1, len(pk)):
        n[i] = n[i - 1] + max(1, int(round((pk[i] - pk[i - 1]) / q)))
    # least-squares lattice through the peaks: x = x0 + n * q
    A = np.c_[np.ones(len(n)), n]
    x0, q = np.linalg.lstsq(A, pk.astype(float), rcond=None)[0]
    h = prof[pk]
    med = np.array([np.median(h[n % 8 == r]) if np.any(n % 8 == r) else 0 for r in range(8)])
    r = int(np.argmax(med))
    if med.max() < 1.3 * max(1e-6, np.median(med)):
        period = 1                                  # no hierarchy visible: every line is an inch line
    elif med[(r + 4) % 8] > 0.75 * med[r]:
        period = 4                                  # finest visible lines are the 1/4" lines
    else:
        period = 8
    pitch = q * period
    phase = (x0 + r * q) % pitch
    return float(pitch), float(phase)


# --------------------------------------------------------------------------
# 3. lattice of 1-inch intersections
# --------------------------------------------------------------------------
@dataclass
class Lattice:
    nodes: dict = field(default_factory=dict)   # (i, j) -> (u, v) photo px
    conf: dict = field(default_factory=dict)    # (i, j) -> confidence


def _canvas_setup(img: np.ndarray, H: np.ndarray, target_pitch: float = 96.0):
    """Scale/translate H so the photo lands in a canvas with ~target_pitch px/inch.

    Returns (Hc, canvas_size, ridge_canvas, pitch_xy).
    """
    h, w = img.shape[:2]
    corners = np.array([[0, 0], [w, 0], [w, h], [0, h]], float)
    # measure pitch at a provisional scale
    c = _apply_h(H, corners)
    span = (c.max(0) - c.min(0)).max()
    scale = 1600.0 / span
    S = np.array([[scale, 0, -c[:, 0].min() * scale], [0, scale, -c[:, 1].min() * scale], [0, 0, 1]])
    Hs = S @ H
    size = (int((c[:, 0].max() - c[:, 0].min()) * scale) + 1, int((c[:, 1].max() - c[:, 1].min()) * scale) + 1)
    if size[0] * size[1] > 9e6:
        raise GridError("photo is too oblique to flatten")
    ridge_full = blue_ridge(img, line_px=max(2.0, max(h, w) / 640.0))
    rc = cv2.warpPerspective(ridge_full, Hs, size, flags=cv2.INTER_LINEAR)
    # central band profiles -> pitch of the thin lines (strongest periodicity)
    cy, cx = size[1] // 2, size[0] // 2
    band = rc[max(0, cy - size[1] // 6): cy + size[1] // 6, :]
    px = band.sum(0)
    band = rc[:, max(0, cx - size[0] // 6): cx + size[0] // 6]
    py = band.sum(1)
    pitches = np.array([major_pitch(px)[0], major_pitch(py)[0]])
    if not np.all(np.isfinite(pitches)):
        raise GridError("could not measure the grid spacing")
    # resample canvas so 1 inch ~ target_pitch px in both axes
    sx, sy = target_pitch / pitches[0], target_pitch / pitches[1]
    S2 = np.diag([sx, sy, 1.0])
    Hc = S2 @ Hs
    c = _apply_h(Hc, corners)
    size = (int(c[:, 0].max()) + 1, int(c[:, 1].max()) + 1)
    if size[0] * size[1] > 2.5e7:
        raise GridError("photo is too oblique to flatten")
    rc = cv2.warpPerspective(ridge_full, Hc, size, flags=cv2.INTER_LINEAR)
    valid = cv2.warpPerspective(np.ones((h, w), np.uint8), Hc, size, flags=cv2.INTER_NEAREST)
    return Hc, size, rc, valid, ridge_full


def _line_pos(profile: np.ndarray, center: float):
    """Sub-pixel peak location + prominence in a 1-D profile."""
    i = int(np.argmax(profile))
    peak = profile[i]
    base = float(np.median(profile))
    if 0 < i < len(profile) - 1:
        a, b, c = profile[i - 1], profile[i], profile[i + 1]
        den = a - 2 * b + c
        off = 0.5 * (a - c) / den if den != 0 else 0.0
    else:
        off = 0.0
    return i + off, peak - base, base


def _refine_node(rc: np.ndarray, valid: np.ndarray, x: float, y: float, P: float, search: float):
    """Locate the intersection of a vertical + horizontal major line near (x, y)."""
    H, W = rc.shape
    L = int(P * 0.42)                     # how far along each line we integrate
    s = int(math.ceil(search))
    x0, y0 = int(round(x)), int(round(y))
    if x0 - L - s < 0 or y0 - L - s < 0 or x0 + L + s >= W or y0 + L + s >= H:
        return None
    gap = max(3, int(P * 0.06))           # skip the crossing itself
    # vertical line: integrate columns over rows above and below the crossing
    rows = np.r_[y0 - L:y0 - gap, y0 + gap + 1:y0 + L + 1]
    win = rc[rows][:, x0 - s:x0 + s + 1]
    prof_x = win.sum(0)
    rows_valid = valid[y0 - L:y0 + L + 1, x0 - L:x0 + L + 1].mean()
    cols = np.r_[x0 - L:x0 - gap, x0 + gap + 1:x0 + L + 1]
    win2 = rc[y0 - s:y0 + s + 1][:, cols]
    prof_y = win2.sum(1)
    px_, promx, basex = _line_pos(prof_x, s)
    py_, promy, basey = _line_pos(prof_y, s)
    n = len(rows)
    # confidence: weakest of the two lines, per unit length
    conf = min(promx, promy) / n
    return x0 - s + px_, y0 - s + py_, conf, rows_valid


def find_lattice(img: np.ndarray):
    H0 = coarse_homography(img)
    Hc, size, rc, valid, ridge_full = _canvas_setup(img, H0)
    P = 96.0
    W, Hh = size

    # --- choose the starting node: strongest major crossing near the centre
    cx, cy = W / 2.0, Hh / 2.0
    # thin-line responses are periodic with P/4; the major lines carry the
    # most integrated ridge energy, so test all 4x4 phase offsets.
    # coarse integration of the ridge over the central region
    reg = rc[int(cy - 2.5 * P):int(cy + 2.5 * P), int(cx - 2.5 * P):int(cx + 2.5 * P)]
    if reg.size == 0:
        raise GridError("grid not found near the centre of the photo")
    colp = reg.sum(0)
    rowp = reg.sum(1)
    def phase(prof):
        n = len(prof)
        best, bp = -1, 0
        for ph in range(int(P)):
            idx = np.arange(ph, n, P).astype(int)
            idx = idx[idx < n]
            # use a small window around each expected line (max within +-2)
            v = sum(prof[max(0, i - 2):i + 3].max() for i in idx) / max(1, len(idx))
            if v > best:
                best, bp = v, ph
        return bp
    px0 = int(cx - 2.5 * P) + phase(colp)
    py0 = int(cy - 2.5 * P) + phase(rowp)

    lat_canvas = {}
    conf = {}
    start = _refine_node(rc, valid, px0, py0, P, P * 0.15)
    if start is None:
        raise GridError("grid not found near the centre of the photo")
    # global confidence reference from the start neighbourhood
    lat_canvas[(0, 0)] = start[:2]
    conf[(0, 0)] = start[2]
    ref_conf = start[2]

    # breadth-first growth; prediction from already-found neighbours
    q = deque([(0, 0)])
    visited = {(0, 0)}
    dirs = [(1, 0), (-1, 0), (0, 1), (0, -1)]
    while q:
        i, j = q.popleft()
        xi, yi = lat_canvas[(i, j)]
        for di, dj in dirs:
            key = (i + di, j + dj)
            if key in visited:
                continue
            # prediction: continue the local step vector when available
            back = (i - di, j - dj)
            if back in lat_canvas:
                bx, by = lat_canvas[back]
                px, py = 2 * xi - bx, 2 * yi - by
            else:
                # use the perpendicular neighbours' step if present
                steps = []
                for (oi, oj) in [(i + dj, j + di), (i - dj, j - di)]:
                    a = (oi, oj)
                    b2 = (oi + di, oj + dj)
                    if a in lat_canvas and b2 in lat_canvas:
                        steps.append(np.subtract(lat_canvas[b2], lat_canvas[a]))
                if steps:
                    st = np.mean(steps, axis=0)
                    px, py = xi + st[0], yi + st[1]
                else:
                    px, py = xi + di * P, yi + dj * P
            res = _refine_node(rc, valid, px, py, P, P * 0.11)
            visited.add(key)
            if res is None:
                continue
            x, y, c, rv = res
            if c < 0.18 * ref_conf or rv < 0.9:
                continue
            if math.hypot(x - px, y - py) > P * 0.11:
                continue
            lat_canvas[key] = (x, y)
            conf[key] = c
            q.append(key)

    if len(lat_canvas) < 9:
        raise GridError("found too few grid intersections")

    # back to photo pixels
    keys = list(lat_canvas.keys())
    pts = np.array([lat_canvas[k] for k in keys])
    photo = _apply_h(np.linalg.inv(Hc), pts)
    lat = Lattice()
    for k, p in zip(keys, photo):
        lat.nodes[k] = (float(p[0]), float(p[1]))
        lat.conf[k] = float(conf[k])
    return lat, Hc


# --------------------------------------------------------------------------
# 4. mesh mapping (lattice inches -> photo px) and flattening
# --------------------------------------------------------------------------
@dataclass
class Flattening:
    image: np.ndarray            # flattened photo (BGR), 1 px = 1/ppm mm
    ppm: float                   # pixels per millimetre in `image`
    coverage: np.ndarray         # uint8 mask: 255 where the grid was measured
    valid: np.ndarray            # uint8 mask: 255 where the photo has pixels
    rms_mm: float                # how well the mesh fits the detected crossings
    nodes: int                   # number of crossings used
    origin_inch: tuple           # lattice coords of output pixel (0, 0)
    sheet_poly_mm: list          # outline of the measured grid area (mm)


def _fill_residuals(ii, jj, res, shape, sigma=0.7, prior=0.02):
    """Interpolate residuals defined on a subset of a lattice to the full lattice.

    Normalised Gaussian convolution: smooth, fills holes, and fades to zero far
    away from measured nodes (where only the homography is trusted).
    """
    num = np.zeros(shape + (2,), np.float64)
    den = np.zeros(shape, np.float64)
    num[jj, ii] = res
    den[jj, ii] = 1.0
    k = int(math.ceil(sigma * 4)) * 2 + 1
    numb = np.dstack([cv2.GaussianBlur(num[..., c], (k, k), sigma, borderType=cv2.BORDER_CONSTANT) for c in (0, 1)])
    denb = cv2.GaussianBlur(den, (k, k), sigma, borderType=cv2.BORDER_CONSTANT)
    # far-field: wider blur so big gaps get a sensible value before fading out
    k2 = int(math.ceil(sigma * 4 * 3)) * 2 + 1
    numw = np.dstack([cv2.GaussianBlur(num[..., c], (k2, k2), sigma * 3, borderType=cv2.BORDER_CONSTANT) for c in (0, 1)])
    denw = cv2.GaussianBlur(den, (k2, k2), sigma * 3, borderType=cv2.BORDER_CONSTANT)
    near = numb / np.maximum(denb, 1e-9)[..., None]
    far = numw / (denw + prior)[..., None]
    wnear = np.clip(denb / 0.05, 0, 1)[..., None]
    return near * wnear + far * (1 - wnear)


def flatten(img: np.ndarray, lat: Lattice, ppm: float | None = None, margin_in: float = 3.0,
            max_px: int = 4200) -> Flattening:
    keys = np.array(list(lat.nodes.keys()), float)
    pts = np.array(list(lat.nodes.values()), float)

    # robust homography lattice(inch) -> photo px
    Hm, inl = cv2.findHomography(keys, pts, cv2.RANSAC, 6.0)
    if Hm is None:
        raise GridError("could not fit the grid")
    # iterative outlier rejection against a locally smooth residual field
    i0, j0 = keys.min(0).astype(int)
    i1, j1 = keys.max(0).astype(int)
    shape = (j1 - j0 + 1, i1 - i0 + 1)
    good = np.ones(len(keys), bool)
    for _ in range(3):
        res = pts - _apply_h(Hm, keys)
        ii = (keys[good, 0] - i0).astype(int)
        jj = (keys[good, 1] - j0).astype(int)
        field = _fill_residuals(ii, jj, res[good], shape, sigma=1.0)
        pred = field[(keys[:, 1] - j0).astype(int), (keys[:, 0] - i0).astype(int)]
        err = np.hypot(*(res - pred).T)
        thr = max(2.5, 4.0 * 1.4826 * float(np.median(err[good])))
        newgood = err < thr
        if newgood.sum() < 9 or np.array_equal(newgood, good):
            good = newgood if newgood.sum() >= 9 else good
            break
        good = newgood
        Hm, _ = cv2.findHomography(keys[good], pts[good], 0)

    # local scale of the photo (px per mm) near the lattice centre
    c = keys[good].mean(0)
    d = _apply_h(Hm, np.array([c, c + [1, 0], c + [0, 1]]))
    photo_ppm = 0.5 * (np.linalg.norm(d[1] - d[0]) + np.linalg.norm(d[2] - d[0])) / INCH_MM
    if ppm is None:
        ppm = float(np.clip(round(photo_ppm * 2) / 2, 3.0, 8.0))

    # residual field on an extended lattice (margin around the measured nodes)
    m = int(math.ceil(margin_in)) + 1
    E0i, E0j = i0 - m, j0 - m
    eshape = (j1 - j0 + 1 + 2 * m, i1 - i0 + 1 + 2 * m)
    res = pts[good] - _apply_h(Hm, keys[good])
    ii = (keys[good, 0] - E0i).astype(int)
    jj = (keys[good, 1] - E0j).astype(int)
    field = _fill_residuals(ii, jj, res, eshape, sigma=0.6).astype(np.float32)
    pred = field[jj, ii]
    rms_px = float(np.sqrt(np.mean(np.sum((res - pred) ** 2, 1))))

    # output canvas in mm: lattice extent + margin, clipped to the photo
    ax0, ay0 = i0 - margin_in, j0 - margin_in
    ax1, ay1 = i1 + margin_in, j1 + margin_in
    W = int((ax1 - ax0) * INCH_MM * ppm)
    Hh = int((ay1 - ay0) * INCH_MM * ppm)
    # coarse pass to find which part of the canvas maps inside the photo
    step = 8
    gx, gy = np.meshgrid(np.arange(0, W, step), np.arange(0, Hh, step))
    a = ax0 + gx / (INCH_MM * ppm)
    b = ay0 + gy / (INCH_MM * ppm)
    p = _apply_h(Hm, np.c_[a.ravel(), b.ravel()]).reshape(a.shape + (2,))
    h, w = img.shape[:2]
    inside = (p[..., 0] >= 0) & (p[..., 0] < w) & (p[..., 1] >= 0) & (p[..., 1] < h)
    if not inside.any():
        raise GridError("grid mapping is degenerate")
    ys, xs = np.nonzero(inside)
    cx0, cx1 = xs.min() * step, min(W, (xs.max() + 1) * step)
    cy0, cy1 = ys.min() * step, min(Hh, (ys.max() + 1) * step)
    W, Hh = cx1 - cx0, cy1 - cy0
    if max(W, Hh) > max_px:            # keep the working image a sane size
        f = max_px / max(W, Hh)
        ppm *= f
        cx0, cy0, W, Hh = int(cx0 * f), int(cy0 * f), int(W * f), int(Hh * f)
    ax0 += cx0 / (INCH_MM * ppm)
    ay0 += cy0 / (INCH_MM * ppm)

    # full-resolution map: homography (analytic) + residual (bicubic from lattice)
    xs = ax0 + (np.arange(W, dtype=np.float32) + 0.5) / (INCH_MM * ppm)
    ys = ay0 + (np.arange(Hh, dtype=np.float32) + 0.5) / (INCH_MM * ppm)
    A, B = np.meshgrid(xs, ys)
    den = Hm[2, 0] * A + Hm[2, 1] * B + Hm[2, 2]
    mx = (Hm[0, 0] * A + Hm[0, 1] * B + Hm[0, 2]) / den
    my = (Hm[1, 0] * A + Hm[1, 1] * B + Hm[1, 2]) / den
    li = (A - E0i).astype(np.float32)
    lj = (B - E0j).astype(np.float32)
    mx += cv2.remap(np.ascontiguousarray(field[..., 0]), li, lj, cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT)
    my += cv2.remap(np.ascontiguousarray(field[..., 1]), li, lj, cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT)
    out = cv2.remap(img, mx.astype(np.float32), my.astype(np.float32), cv2.INTER_LINEAR,
                    borderMode=cv2.BORDER_CONSTANT, borderValue=(24, 22, 20))
    valid = cv2.remap(np.full(img.shape[:2], 255, np.uint8), mx.astype(np.float32), my.astype(np.float32),
                      cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    valid = cv2.erode(valid, np.ones((5, 5), np.uint8))

    # coverage mask = hull of measured crossings
    hull = cv2.convexHull(keys[good].astype(np.float32))
    hull_px = ((hull.reshape(-1, 2) - [ax0, ay0]) * INCH_MM * ppm).astype(np.int32)
    cov = np.zeros((Hh, W), np.uint8)
    cv2.fillPoly(cov, [hull_px], 255)
    return Flattening(image=out, ppm=ppm, coverage=cov, valid=valid, rms_mm=rms_px / photo_ppm,
                      nodes=int(good.sum()), origin_inch=(ax0, ay0),
                      sheet_poly_mm=(hull_px / ppm).round(2).tolist())
