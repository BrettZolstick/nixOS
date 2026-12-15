"""Colour edge gradient used by every edge-based step."""
from __future__ import annotations

import cv2
import numpy as np


def gradients(img: np.ndarray):
    """Colour gradient in roughly Lab contrast units.

    Returns (magnitude, gx, gy): gx/gy are signed per-axis components whose
    sign follows the L channel and whose size is the full colour gradient.
    """
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2Lab).astype(np.float32)
    lab = cv2.GaussianBlur(lab, (0, 0), 1.0)
    gx2 = np.zeros(img.shape[:2], np.float32)
    gy2 = np.zeros(img.shape[:2], np.float32)
    sx = sy = None
    for c, w in ((0, 1.0), (1, 2.0), (2, 2.0)):
        gx = cv2.Sobel(lab[..., c], cv2.CV_32F, 1, 0, ksize=3) / 8.0
        gy = cv2.Sobel(lab[..., c], cv2.CV_32F, 0, 1, ksize=3) / 8.0
        gx2 += w * gx * gx
        gy2 += w * gy * gy
        if c == 0:
            sx, sy = np.sign(gx), np.sign(gy)
    k = 2.5   # a step edge blurred over ~2.5 px gives ~ its full contrast
    gxs = np.sqrt(gx2) * k * np.where(sx == 0, 1, sx)
    gys = np.sqrt(gy2) * k * np.where(sy == 0, 1, sy)
    return np.sqrt(gx2 + gy2) * k, gxs, gys
