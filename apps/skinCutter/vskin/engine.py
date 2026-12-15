"""High-level pipeline used by the web server.

Project lifecycle:
    p = Project.from_photo(jpeg_bytes)   # flatten (fast)
    p.detect()                           # candidate cut shapes (slower)
    p.snap_polygon(...), p.snap_circle(...), p.pick(x, y)
    export.dxf(shapes, offsets)

All coordinates exchanged with the browser are millimetres in the flattened
image (x right, y down, origin top-left of the flattened image).
"""
from __future__ import annotations

import math
import threading
import time
import uuid

import cv2
import numpy as np

from . import fit, snap
from .grid import GridError, find_lattice, flatten
from .shapes import EdgeField, detect


MAX_INPUT_PX = 4200          # downscale huge photos first (keeps memory + time sane)


def decode_photo(data: bytes) -> np.ndarray:
    arr = np.frombuffer(data, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)       # applies EXIF orientation
    if img is None:
        raise GridError("could not read the image (use JPEG or PNG; HEIC is not supported)")
    h, w = img.shape[:2]
    s = MAX_INPUT_PX / max(h, w)
    if s < 1:
        img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    return img


def strength(score: float) -> float:
    """Map raw significance to a stable 0..100 scale (log)."""
    if score <= 25:
        return 0.0
    return float(np.clip(100 * math.log10(score / 25) / math.log10(40), 0, 100))


def _label(shape: dict) -> str:
    if shape["type"] == "circle":
        return f"Circle Ø{2 * shape['r']:.1f}"
    pts = np.asarray(shape["pts"], np.float32)
    (_, _), (w, h), _ = cv2.minAreaRect(pts)
    w, h = sorted([w, h])
    return f"{h:.1f} × {w:.1f}"


class Project:
    def __init__(self):
        self.id = uuid.uuid4().hex[:12]
        self.created = time.time()
        self.touched = time.time()
        self.flat: np.ndarray | None = None
        self.ppm = 5.0
        self.coverage = None
        self.valid = None
        self.meta = {}
        self._field: EdgeField | None = None
        self._lock = threading.Lock()
        self.candidates = []          # raw candidates (px contours) for pick
        self.flat_jpeg = b""
        self._edges_png = None
        self._clean_jpeg = None
        self.origin_inch = (0.0, 0.0)

    # ------------------------------------------------------------------ setup
    @classmethod
    def from_photo(cls, data: bytes) -> "Project":
        img = decode_photo(data)
        p = cls()
        t = time.time()
        lat, _ = find_lattice(img)
        fl = flatten(img, lat)
        p.flat = fl.image
        p.ppm = fl.ppm
        p.coverage = fl.coverage
        p.valid = fl.valid
        p.origin_inch = fl.origin_inch
        h, w = fl.image.shape[:2]
        p.meta = dict(ppm=fl.ppm, width_mm=w / fl.ppm, height_mm=h / fl.ppm, width_px=w, height_px=h,
                      grid_rms_mm=round(fl.rms_mm, 3), grid_nodes=fl.nodes,
                      sheet_mm=fl.sheet_poly_mm, photo_px=[img.shape[1], img.shape[0]], origin_inch=list(fl.origin_inch),
                      seconds=round(time.time() - t, 2))
        ok, buf = cv2.imencode(".jpg", fl.image, [cv2.IMWRITE_JPEG_QUALITY, 90, cv2.IMWRITE_JPEG_PROGRESSIVE, 1])
        p.flat_jpeg = buf.tobytes()
        return p

    @classmethod
    def from_flat(cls, jpeg: bytes, meta: dict) -> "Project":
        """Re-open a saved project (flattened image + metadata)."""
        p = cls()
        img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise GridError("project image is damaged")
        p.flat = img
        p.flat_jpeg = jpeg
        p.ppm = float(meta["ppm"])
        p.meta = dict(meta)
        h, w = img.shape[:2]
        p.valid = (cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) > 0).astype(np.uint8) * 255
        # treat the pure fill colour outside the photo as invalid
        fill = np.all(np.abs(img.astype(int) - [24, 22, 20]) <= 3, axis=2)
        p.valid[fill] = 0
        p.valid = cv2.erode(p.valid, np.ones((5, 5), np.uint8))
        cov = np.zeros((h, w), np.uint8)
        sheet = meta.get("sheet_mm")
        if sheet:
            cv2.fillPoly(cov, [(np.asarray(sheet) * p.ppm).astype(np.int32)], 255)
        p.coverage = cov
        p.origin_inch = tuple(meta.get("origin_inch", (0.0, 0.0)))
        return p

    @property
    def field(self) -> EdgeField:
        with self._lock:
            if self._field is None:
                self._field = EdgeField(self.flat, self.valid, self.coverage, self.ppm)
            return self._field

    # ------------------------------------------------------------- detection
    def detect(self) -> list:
        f = self.field
        ppm = self.ppm
        shapes = []
        main = snap.main_outlines(f, self.flat, self.valid, self.coverage)
        roi = None
        main_polys = []
        for k, (shape, support) in enumerate(main):
            pts = fit.shape_points(shape)
            main_polys.append(pts)
            perim = float(np.sum(np.hypot(*np.diff(np.vstack([pts, pts[:1]]), axis=0).T))) * ppm
            sc = support / f.noise * math.sqrt(perim / 4.0)
            shapes.append(self._pack(shape, sc, "outline", strength_override=100 - 8 * k))
        if main_polys:
            a = main_polys[0]
            m = 4 * ppm
            roi = (a[:, 0].min() * ppm - m, a[:, 1].min() * ppm - m, a[:, 0].max() * ppm + m, a[:, 1].max() * ppm + m)
        self.candidates = detect(f, roi=roi)
        main_area = abs(fit.polygon_area(main_polys[0])) if main_polys else None
        circles = [s for s in shapes if s["type"] == "circle"]
        dist_map = None
        if main_polys:
            line = np.full(self.flat.shape[:2], 255, np.uint8)
            cv2.polylines(line, [(main_polys[0] * ppm).round().astype(np.int32)], True, 0, 1)
            dist_map = cv2.distanceTransform(line, cv2.DIST_L2, 3)
        n_fit = 0
        for c in self.candidates:
            if n_fit >= 160:
                break
            if main_area is not None and c["area"] / ppm / ppm > 0.9 * main_area:
                continue                 # same as (or bigger than) the main outline
            shape = self._fit(c)
            if shape is None or _too_thin(shape, 2.0) or _jagged(shape):
                continue
            n_fit += 1
            pts = fit.shape_points(shape)
            if main_polys and (not _inside(pts, main_polys[0]) or _hugs(pts, dist_map, ppm, 3.0)):
                continue
            if shape["type"] == "circle" and any(
                    math.hypot(shape["cx"] - o["cx"], shape["cy"] - o["cy"]) < 0.5 * o["r"]
                    and abs(shape["r"] - o["r"]) < 0.3 * o["r"] for o in circles):
                continue
            # clean geometry (lines/arcs, circles) ranks above ragged free-form outlines
            sc = c["score"] * (0.7 if shape.get("kind") == "free" else 1.0)
            shapes.append(self._pack(shape, sc, "auto"))
        return shapes

    def _fit(self, c):
        try:
            q, w = fit.snap(self.field.grad, c["contour"], search=c["bridge"] + 3)
            return fit.clean_shape(q, w, self.ppm)
        except Exception:
            return None

    def _pack(self, shape: dict, score: float, source: str, strength_override=None) -> dict:
        d = dict(shape)
        d["id"] = uuid.uuid4().hex[:10]
        d["source"] = source
        d["strength"] = round(strength(score) if strength_override is None else strength_override, 1)
        d["label"] = _label(shape)
        if d["type"] == "circle":
            d["cx"], d["cy"], d["r"] = round(d["cx"], 4), round(d["cy"], 4), round(d["r"], 4)
        return d

    # ------------------------------------------------------------------ tools
    def snap_polygon(self, pts_mm, search_mm: float = 5.0) -> dict | None:
        res = snap.snap_polygon(self.field, np.asarray(pts_mm, float) * self.ppm, search_px=search_mm * self.ppm,
                                max_angle=4.0, prefer_near=True)
        if res is None:
            return None
        shape, support = res
        return self._pack(shape, 1000, "snap", strength_override=100)

    def snap_circle(self, cx, cy, r, search_mm: float = 3.0) -> dict | None:
        ppm = self.ppm
        res = snap.snap_circle(self.field, cx * ppm, cy * ppm, r * ppm, search_mm * ppm)
        if res is None:
            return None
        shape, support = res
        # second, tighter pass
        res2 = snap.snap_circle(self.field, shape["cx"] * ppm, shape["cy"] * ppm, shape["r"] * ppm, 1.0 * ppm)
        if res2 is not None:
            shape = res2[0]
        return self._pack(shape, 1000, "snap", strength_override=100)

    def pick(self, x_mm: float, y_mm: float, limit: int = 8) -> list:
        """Detected outlines that contain the point, smallest first."""
        if not self.candidates:
            self.candidates = detect(self.field)
        px, py = x_mm * self.ppm, y_mm * self.ppm
        hits = []
        for c in self.candidates:
            bx, by, bw, bh = c["bbox"]
            if not (bx <= px <= bx + bw and by <= py <= by + bh):
                continue
            if cv2.pointPolygonTest(c["contour"].astype(np.float32), (px, py), False) >= 0:
                hits.append(c)
        hits.sort(key=lambda c: c["area"])
        out = []
        for c in hits:
            if out and any(abs(c["area"] / o[0] - 1) < 0.08 for o in out):
                continue
            shape = self._fit(c)
            if shape is None:
                continue
            out.append((c["area"], self._pack(shape, c["score"], "pick", strength_override=100)))
            if len(out) >= limit:
                break
        return [o[1] for o in out]

    # ------------------------------------------------------------- previews
    def edges_png(self) -> bytes:
        if self._edges_png is None:
            img = self.field.edge_preview()
            ok, buf = cv2.imencode(".png", img, [cv2.IMWRITE_PNG_COMPRESSION, 3])
            self._edges_png = buf.tobytes()
        return self._edges_png

    def clean_jpeg(self) -> bytes:
        if self._clean_jpeg is None:
            from .degrid import remove_grid
            clean, _, _ = remove_grid(self.flat, self.ppm, self.origin_inch, self.coverage)
            ok, buf = cv2.imencode(".jpg", clean, [cv2.IMWRITE_JPEG_QUALITY, 88, cv2.IMWRITE_JPEG_PROGRESSIVE, 1])
            self._clean_jpeg = buf.tobytes()
        return self._clean_jpeg


def _inside(pts: np.ndarray, outer: np.ndarray) -> bool:
    c = pts.mean(0)
    return cv2.pointPolygonTest(outer.astype(np.float32), (float(c[0]), float(c[1])), False) >= 0


def _too_thin(shape, min_mm: float = 1.2) -> bool:
    if shape["type"] == "circle":
        return shape["r"] * 2 < min_mm
    (_, _), (w, h), _ = cv2.minAreaRect(np.asarray(shape["pts"], np.float32))
    return min(w, h) < min_mm


def _hugs(pts: np.ndarray, dist_map: np.ndarray, ppm: float, dist_mm: float) -> bool:
    """True if most of an outline runs within dist_mm of the main outline."""
    q = np.clip((pts * ppm).astype(int), 0, [dist_map.shape[1] - 1, dist_map.shape[0] - 1])
    d = dist_map[q[:, 1], q[:, 0]] / ppm
    return float(np.mean(d < dist_mm)) > 0.5


def _jagged(shape, limit: float = 10.0) -> bool:
    """Very ragged or stringy free-form outlines are almost always noise."""
    if shape["type"] == "circle" or shape.get("kind") != "free":
        return False
    p = np.asarray(shape["pts"], float)
    perim = float(np.sum(np.hypot(*np.diff(np.vstack([p, p[:1]]), axis=0).T)))
    area = abs(fit.polygon_area(p))
    return perim * perim / (4 * math.pi * max(area, 1e-6)) > limit
