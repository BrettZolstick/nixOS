"""Remove the printed grid lines from a flattened photo.

After flattening, every grid line is perfectly horizontal or vertical and sits
at a known position (multiples of 1/8 inch from the lattice origin). We measure
how wide each class of line looks in *this* photo (thick inch lines, 1/4" lines,
1/8" dotted lines) by folding the image modulo one inch, then erase each line
by interpolating straight across it from the clean pixels on either side.
Real edges that cross a grid line survive because we only interpolate across
the (thin) line, never along it.
"""
from __future__ import annotations

import cv2
import numpy as np

INCH_MM = 25.4
CLASSES = 8                     # line positions per inch (1/8" spacing)


def _line_signal(img: np.ndarray, ppm: float) -> np.ndarray:
    """Bright-on-line response: blue-ness top-hat plus a weaker luminance term."""
    b, g, r = cv2.split(img.astype(np.int16))
    blue = np.clip(b - r + 64, 0, 255).astype(np.uint8)
    k = int(round(ppm * 2.2)) | 1
    se = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    t = cv2.morphologyEx(blue, cv2.MORPH_TOPHAT, se).astype(np.float32)
    return t


def _class_widths(profile: np.ndarray, frac: np.ndarray, weight: np.ndarray, ppm: float):
    """Fold a 1-D line profile modulo one inch and measure every line class.

    Returns a list of (center_fraction, half_width_px) for classes that are
    actually visible in this photo.
    """
    nb = int(round(INCH_MM * ppm * 2))               # ~2 bins per pixel
    idx = (frac * nb).astype(int) % nb
    s = np.bincount(idx, weights=profile * weight, minlength=nb)
    c = np.bincount(idx, weights=weight, minlength=nb)
    have = c > 0
    fold = np.zeros(nb)
    fold[have] = s[have] / c[have]
    if (~have).any():                                # fill empty bins (periodic interp)
        xi = np.nonzero(have)[0]
        fold[~have] = np.interp(np.nonzero(~have)[0], np.r_[xi - nb, xi, xi + nb],
                                np.r_[fold[xi], fold[xi], fold[xi]])
    px_per_bin = INCH_MM * ppm / nb
    base = float(np.percentile(fold, 20))
    peak_all = float(fold.max() - base)
    out = []
    win = nb // (CLASSES * 2)                        # search +-1/16 inch
    for k in range(CLASSES):
        ctr = k * nb // CLASSES
        ids = (np.arange(ctr - win, ctr + win) % nb)
        seg = fold[ids] - base
        j = int(np.argmax(seg))
        amp = seg[j]
        if amp < 0.04 * peak_all:
            continue                                 # this class isn't visible
        half = amp / 2
        lo = j
        while lo > 0 and seg[lo] > half:
            lo -= 1
        hi = j
        while hi < len(seg) - 1 and seg[hi] > half:
            hi += 1
        # linear interpolation of the half-maximum crossings
        fl = lo + (half - seg[lo]) / max(seg[lo + 1] - seg[lo], 1e-9)
        fh = hi - (half - seg[hi]) / max(seg[hi - 1] - seg[hi], 1e-9)
        fwhm_px = max(0.5, (fh - fl)) * px_per_bin
        centre = ((ctr - win + j) % nb) / nb
        # band covers the line plus its soft fringe
        if k % 2:      # faint dotted 1/8" lines: thin, and their width estimate is noisy
            out.append((centre, 0.3 * ppm + 0.5))
        else:
            out.append((centre, min(0.5 * fwhm_px * 1.5 + 0.7, 0.9 * ppm)))
    return out


def grid_masks(img: np.ndarray, ppm: float, origin_inch, coverage: np.ndarray):
    """Masks of vertical and horizontal grid-line pixels (bool arrays)."""
    H, W = img.shape[:2]
    sig = _line_signal(img, ppm)
    grow = int(round(ppm * INCH_MM * 0.3))
    cov = cv2.dilate(coverage, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * grow + 1, 2 * grow + 1)))
    covf = (coverage > 0).astype(np.float32)
    ax0, ay0 = origin_inch
    xs = ax0 + (np.arange(W) + 0.5) / (INCH_MM * ppm)     # lattice coordinate of each column
    ys = ay0 + (np.arange(H) + 0.5) / (INCH_MM * ppm)
    colp = (sig * covf).sum(0)
    colw = covf.sum(0)
    rowp = (sig * covf).sum(1)
    roww = covf.sum(1)
    vcls = _class_widths(colp / np.maximum(colw, 1), np.mod(xs, 1.0), (colw > 0).astype(float), ppm)
    hcls = _class_widths(rowp / np.maximum(roww, 1), np.mod(ys, 1.0), (roww > 0).astype(float), ppm)

    def band(coord, classes):
        m = np.zeros(len(coord), bool)
        f = np.mod(coord, 1.0)
        for centre, hw in classes:
            d = np.abs(((f - centre + 0.5) % 1.0) - 0.5) * INCH_MM * ppm
            m |= d <= hw
        return m

    vcol = band(xs, vcls)
    hrow = band(ys, hcls)
    inside = cov > 0
    mv = inside & vcol[None, :]
    mh = inside & hrow[:, None]
    return mv, mh, vcls, hcls


def _median_axis(img: np.ndarray, mask: np.ndarray, k: int, axis: int) -> np.ndarray:
    """Replace masked pixels by the 1-D median (length k) along `axis`.

    A 1-D median across a thin line removes the line but keeps step edges -
    including an edge that runs right along the line - unlike interpolation.
    """
    if axis == 0:
        return np.ascontiguousarray(_median_axis(img.transpose(1, 0, 2), mask.T, k, 1).transpose(1, 0, 2))
    r = k // 2
    out = img.copy()
    padded = np.pad(img, ((0, 0), (r, r), (0, 0)), mode="edge")
    rows = np.nonzero(mask.any(1))[0]
    step = 128
    for i in range(0, len(rows), step):
        rr = rows[i:i + step]
        win = np.lib.stride_tricks.sliding_window_view(padded[rr], k, axis=1)  # (n, W, C, k)
        m = mask[rr]
        med = np.partition(win[m], r, axis=-1)[..., r]
        block = out[rr]
        block[m] = med
        out[rr] = block
    return out


def remove_grid(img: np.ndarray, ppm: float, origin_inch, coverage: np.ndarray):
    """Visual grid removal. Returns (clean_image, vertical_bands, horizontal_bands)."""
    mv, mh, _, _ = grid_masks(img, ppm, origin_inch, coverage)
    k = int(round(ppm * 2.8)) | 1                  # wider than 2x the thickest line
    mvw = cv2.dilate(mv.astype(np.uint8), np.ones((1, 3), np.uint8)) > 0
    mhw = cv2.dilate(mh.astype(np.uint8), np.ones((3, 1), np.uint8)) > 0
    out = _median_axis(img, mvw, k, axis=1)        # vertical lines: median along x
    out = _median_axis(out, mhw, k, axis=0)        # horizontal lines: median along y
    return out, mvw, mhw


def _shift_median(q: np.ndarray, covd: np.ndarray, shifts) -> np.ndarray:
    H, W = q.shape
    qd = cv2.dilate(q, np.ones((3, 3), np.uint8))           # tolerate +-1 px mesh error
    samples = []
    for dx, dy in shifts:
        M = np.float32([[1, 0, -dx], [0, 1, -dy]])           # sample at (x+dx, y+dy)
        s = cv2.warpAffine(qd, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        c = cv2.warpAffine(covd.astype(np.uint8), M, (W, H), flags=cv2.INTER_NEAREST, borderValue=0)
        s[c == 0] = 0                                         # no grid there -> no artefact evidence
        samples.append(s)
    st = np.stack(samples, 0)
    n = len(shifts)
    return np.partition(st, [n // 2 - 1, n // 2], axis=0)[n // 2 - 1:n // 2 + 1].mean(0)


def suppress_periodic(gx: np.ndarray, gy: np.ndarray, ppm: float, coverage: np.ndarray) -> np.ndarray:
    """Remove edge energy that repeats every inch (grid lines, their shadows, dots).

    Grid lines repeat *across* themselves: a vertical line shows up again 1"
    and 2" to the left/right. So the x-gradient (vertical edges) is compared to
    the same spot shifted in x, and the y-gradient to shifts in y. A real edge
    is not repeated there, so it survives - even where it overlaps a line.
    Returns (magnitude, |gx|, |gy|) after suppression.
    """
    P = INCH_MM * ppm
    covd = coverage > 0
    out = []
    for comp, shifts in ((np.abs(gx), ((P, 0), (-P, 0), (2 * P, 0), (-2 * P, 0))),
                         (np.abs(gy), ((0, P), (0, -P), (0, 2 * P), (0, -2 * P)))):
        q = np.clip(comp * 8, 0, 255).astype(np.uint8)
        med = _shift_median(q, covd, shifts)
        c = np.maximum(q.astype(np.float32) - med, 0) / 8.0
        c[~covd] = comp[~covd]
        out.append(c)
    return np.sqrt(out[0] ** 2 + out[1] ** 2), out[0], out[1]
