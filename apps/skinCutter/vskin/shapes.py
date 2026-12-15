"""Find closed outlines (candidate cut paths) in the cleaned photo.

The edge map has the printed grid suppressed (see degrid.suppress_periodic),
so ordinary hysteresis edges now follow real features. Every area that is
fully enclosed by edges - and does not touch the photo border - is a
candidate shape. We run this at several edge thresholds (faint -> strong) and
with a little gap bridging, then merge duplicates.

Each candidate gets a *strength* = edge contrast / noise * sqrt(perimeter):
a long faint outline is as believable as a short crisp one. The UI's
sensitivity slider is simply a threshold on this number.
"""
from __future__ import annotations

import math

import cv2
import numpy as np

from .degrid import suppress_periodic
from .segment import gradients


class EdgeField:
    """Everything derived from the cleaned photo that tools need later."""

    def __init__(self, clean: np.ndarray, valid: np.ndarray, coverage: np.ndarray, ppm: float):
        self.ppm = ppm
        self.valid = valid > 0
        g, gx, gy = gradients(clean)
        mag, ax, ay = suppress_periodic(gx, gy, ppm, coverage)
        self.grad = mag.astype(np.float32)
        self.gx = (np.sign(gx) * ax).astype(np.float32)
        self.gy = (np.sign(gy) * ay).astype(np.float32)
        # the photo's own border (where the flattened image ends) is not an edge
        rim = cv2.dilate((~self.valid).astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
        for a in (self.grad, self.gx, self.gy):
            a[rim] = 0
        cov = (coverage > 0) & self.valid
        ref = self.grad[cov] if cov.sum() > 1000 else self.grad[self.valid]
        self.noise = float(np.percentile(ref, 90)) + 0.3

    def edges(self, hi: float, lo: float | None = None) -> np.ndarray:
        sc = 16.0
        dx = np.clip(self.gx * sc, -32000, 32000).astype(np.int16)
        dy = np.clip(self.gy * sc, -32000, 32000).astype(np.int16)
        lo = hi * 0.45 if lo is None else lo
        e = cv2.Canny(dx, dy, lo * sc, hi * sc, L2gradient=True)
        e[~self.valid] = 0
        return e

    def edge_preview(self) -> np.ndarray:
        """8-bit edge-strength image (for the UI and snapping)."""
        return np.clip(self.grad * (255.0 / max(8.0, self.noise * 12)), 0, 255).astype(np.uint8)


def _outlines(edges: np.ndarray, valid: np.ndarray, bridge: int, min_area: float, max_area: float):
    """Closed outlines implied by an edge map.

    Two kinds, both from one findContours pass over the free (non-edge) space:
      * outer contours of enclosed regions   (e.g. the inside of a screw hole)
      * holes of any region                  (e.g. the laptop, seen from the
        background: its outermost closed edge loop, whatever is inside it)
    Yields (contour_px, area, kind).
    """
    e = edges
    if bridge > 0:
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * bridge + 1, 2 * bridge + 1))
        e = cv2.dilate(e, k)
    free = ((e == 0) & valid).astype(np.uint8)
    n, lab = cv2.connectedComponents(free, connectivity=4)
    border = np.zeros_like(free)
    border[[0, -1], :] = 1
    border[:, [0, -1]] = 1
    near_out = cv2.dilate((~valid).astype(np.uint8), np.ones((3, 3), np.uint8)) | border
    open_comp = np.zeros(n, bool)
    open_comp[np.unique(lab[near_out > 0])] = True
    cs, hier = cv2.findContours(free, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    if hier is None:
        return
    hier = hier.reshape(-1, 4)
    for c, h in zip(cs, hier):
        if len(c) < 8:
            continue
        area = abs(cv2.contourArea(c))
        if area < min_area or area > max_area:
            continue
        x, y = c[0, 0]
        comp = lab[y, x]
        is_hole = h[3] >= 0
        if not is_hole and open_comp[comp]:
            continue                       # outer border of the background itself
        yield c.reshape(-1, 2).astype(np.float64), area, ("hole" if is_hole else "region")


def detect(field: EdgeField, roi=None, max_shapes: int = 600):
    """Candidate closed outlines inside roi=(x0,y0,x1,y1) px. Coordinates in px."""
    ppm = field.ppm
    H, W = field.grad.shape
    if roi is None:
        x0, y0, x1, y1 = 0, 0, W, H
    else:
        x0, y0, x1, y1 = [int(v) for v in roi]
        x0, y0 = max(0, x0), max(0, y0)
        x1, y1 = min(W, x1), min(H, y1)
    valid = field.valid[y0:y1, x0:x1]
    min_area = 2.0 * ppm * ppm                            # >= 2 mm^2 (small screw holes)
    max_area = 0.95 * valid.sum()
    # dilated edge maps for scoring (edge sits within a few px of a contour)
    dil = {b: cv2.dilate(field.grad[y0:y1, x0:x1], np.ones((2 * b + 5, 2 * b + 5), np.uint8)) for b in (0, 2)}
    found = []
    for f_ in (1.4, 2.0, 3.0, 4.5, 7.0):
        hi = field.noise * f_
        e = field.edges(hi)[y0:y1, x0:x1]
        for bridge in (0, 2):
            for c, area, kind in _outlines(e, valid, bridge, min_area, max_area):
                perim = cv2.arcLength(c.astype(np.float32), True)
                if 2.0 * area / perim < 1.0 * ppm:        # sliver: mean width < ~1 mm
                    continue
                step = max(1, len(c) // 300)
                ci = c[::step].astype(int)
                contrast = float(np.median(dil[bridge][ci[:, 1], ci[:, 0]]))
                c = c + [x0, y0]
                cx0, cy0 = c.min(0)
                cx1, cy1 = c.max(0)
                found.append(dict(contour=c, area=area, perim=perim,
                                  bbox=(float(cx0), float(cy0), float(cx1 - cx0), float(cy1 - cy0)),
                                  bridge=bridge, level=hi, kind=kind, contrast=contrast,
                                  score=contrast / field.noise * math.sqrt(perim / 4.0)))
    found.sort(key=lambda f: -f["score"])
    kept = []
    for f in found:
        if any(_same_outline(f, k, ppm) for k in kept):
            continue
        kept.append(f)
        if len(kept) >= max_shapes:
            break
    return kept


def _same_outline(a, b, ppm) -> bool:
    ax, ay, aw, ah = a["bbox"]
    bx, by, bw, bh = b["bbox"]
    tol = 2 + max(a["bridge"], b["bridge"]) * 2 + 0.3 * ppm
    if abs(ax - bx) > tol or abs(ay - by) > tol or abs(ax + aw - bx - bw) > tol or abs(ay + ah - by - bh) > tol:
        return False
    r = a["area"] / max(1, b["area"])
    return 0.85 < r < 1.18
