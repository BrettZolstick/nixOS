"use strict";
/* Skin cutter - client. Plain JS, no dependencies.
   World units are millimetres in the flattened photo (x right, y down). */

const $ = (id) => document.getElementById(id);
const cv = $("cv"), ctx = cv.getContext("2d"), stage = $("stage");

const COL = {
  cut: "#ff5c9a", cutDim: "rgba(255,92,154,.38)", fill: "rgba(255,92,154,.10)",
  off: "rgba(200,220,212,.55)", sel: "#f4c84a", hov: "#ffffff", draft: "#f4c84a", sheet: "rgba(169,193,184,.45)",
};

const S = {
  id: null, meta: null, imgBlob: null,
  views: { photo: null, clean: null, edges: null }, view: "photo",
  shapes: [], sensitivity: 45, global: -0.5, reach: 5, dim: 0.30,
  tool: "select", snap: true, sel: null, hover: null,
  offsets: new Map(), pick: null, draft: null, busy: false,
  undo: [], redo: [],
};
const cam = { z: 1, tx: 0, ty: 0 };
let dpr = window.devicePixelRatio || 1;

/* ------------------------------------------------------------ api */
async function api(path, body, opts = {}) {
  const init = { method: body === undefined ? "GET" : "POST" };
  if (body instanceof Blob) { init.body = body; init.headers = { "Content-Type": body.type || "application/octet-stream" }; }
  else if (body !== undefined) { init.body = JSON.stringify(body); init.headers = { "Content-Type": "application/json" }; }
  let r = await fetch(path, init);
  if (r.status === 410 && S.imgBlob && !opts.noRetry) {        // server forgot us: re-open and retry once
    await reopen();
    return api(path.replace(/[0-9a-f]{12}/, S.id), body, { ...opts, noRetry: true });
  }
  if (opts.raw) { if (!r.ok) throw new Error((await r.json()).error || r.statusText); return r; }
  const j = await r.json().catch(() => ({ error: r.statusText }));
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}

async function reopen() {
  const proj = await buildProject();
  const j = await api("/api/open", proj, { noRetry: true });
  S.id = j.id;
}

/* ------------------------------------------------------------ toasts / hints */
function toast(msg, kind = "", ms = 4200) {
  const el = document.createElement("div");
  el.className = "toast " + kind;
  el.textContent = msg;
  $("toasts").append(el);
  setTimeout(() => el.remove(), ms);
}
const HINTS = {
  select: "Click an outline to turn its cut on or off. Alt-click selects without toggling. Drag to pan, scroll to zoom.",
  pick: "Click inside a feature to outline it. [ and ] step to a smaller or larger outline.",
  rect: "Drag roughly around a rectangular edge. It snaps to the real edges.",
  poly: "Click each corner roughly. Enter or click the first point to finish, Backspace to undo a point.",
  circle: "Drag from the centre of a round feature out to its edge.",
};
function setHint() { $("hint").textContent = S.id ? HINTS[S.tool] : ""; }

/* ------------------------------------------------------------ geometry helpers */
function shapePts(s) {
  if (s.type === "circle") {
    const n = Math.max(48, Math.min(360, Math.round(s.r * 6)));
    const a = [];
    for (let i = 0; i < n; i++) { const t = i / n * Math.PI * 2; a.push([s.cx + s.r * Math.cos(t), s.cy + s.r * Math.sin(t)]); }
    return a;
  }
  return s.pts;
}
function bboxOf(s) {
  if (s._bb) return s._bb;
  if (s.type === "circle") return (s._bb = [s.cx - s.r, s.cy - s.r, s.cx + s.r, s.cy + s.r]);
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const [x, y] of s.pts) { if (x < x0) x0 = x; if (y < y0) y0 = y; if (x > x1) x1 = x; if (y > y1) y1 = y; }
  return (s._bb = [x0, y0, x1, y1]);
}
function pathOf(g) {
  if (g._p) return g._p;
  const p = new Path2D();
  if (g.type === "circle") p.arc(g.cx, g.cy, g.r, 0, Math.PI * 2);
  else { const a = g.pts; p.moveTo(a[0][0], a[0][1]); for (let i = 1; i < a.length; i++) p.lineTo(a[i][0], a[i][1]); p.closePath(); }
  return (g._p = p);
}
function distTo(s, x, y) {
  if (s.type === "circle") return Math.abs(Math.hypot(x - s.cx, y - s.cy) - s.r);
  const a = s.pts; let best = Infinity;
  for (let i = 0, n = a.length; i < n; i++) {
    const [x1, y1] = a[i], [x2, y2] = a[(i + 1) % n];
    const dx = x2 - x1, dy = y2 - y1, L = dx * dx + dy * dy;
    let t = L ? ((x - x1) * dx + (y - y1) * dy) / L : 0; t = t < 0 ? 0 : t > 1 ? 1 : t;
    const d = Math.hypot(x - x1 - t * dx, y - y1 - t * dy);
    if (d < best) best = d;
  }
  return best;
}
const fmt = (v, d = 1) => (Math.round(v * 10 ** d) / 10 ** d).toFixed(d);

/* ------------------------------------------------------------ shape sets */
const isManual = (s) => s.source !== "auto" && s.source !== "outline";
const isVisible = (s) => isManual(s) || s.strength >= 100 - S.sensitivity;
const visibleShapes = () => S.shapes.filter(isVisible);
const cutShapes = () => S.shapes.filter((s) => isVisible(s) && s.enabled);
const byId = (id) => S.shapes.find((s) => s.id === id);

/* ------------------------------------------------------------ history */
function snapshot() {
  return { shapes: S.shapes.map((s) => ({ ...s })), global: S.global, sensitivity: S.sensitivity };
}
function commit() {
  S.undo.push(snapshot()); if (S.undo.length > 80) S.undo.shift();
  S.redo.length = 0; syncUndo();
}
function restore(st) {
  S.shapes = st.shapes; S.global = st.global; S.sensitivity = st.sensitivity;
  if (S.sel && !byId(S.sel)) S.sel = null;
  syncControls(); changed();
}
function undo() { if (!S.undo.length) return; S.redo.push(snapshot()); restore(S.undo.pop()); syncUndo(); }
function redo() { if (!S.redo.length) return; S.undo.push(snapshot()); restore(S.redo.pop()); syncUndo(); }
function syncUndo() { $("btnUndo").disabled = !S.undo.length; $("btnRedo").disabled = !S.redo.length; }

/* ------------------------------------------------------------ offsets (server, debounced) */
let offTimer = 0, offSeq = 0, offKey = "";
function scheduleOffsets() {
  clearTimeout(offTimer);
  offTimer = setTimeout(runOffsets, 70);
}
async function runOffsets() {
  const cuts = cutShapes();
  const payload = cuts.map((s) => s.type === "circle"
    ? { id: s.id, type: "circle", cx: s.cx, cy: s.cy, r: s.r, offset: s.offset || 0 }
    : { id: s.id, type: "path", pts: s.pts, offset: s.offset || 0 });
  const key = S.global + "|" + payload.map((p) => p.id + ":" + p.offset).join(",");
  if (key === offKey) return;
  const seq = ++offSeq;
  if (!payload.length) { S.offsets = new Map(); offKey = key; draw(); renderList(); return; }
  try {
    const j = await api("/api/offset", { shapes: payload, global: S.global });
    if (seq !== offSeq) return;
    offKey = key;
    S.offsets = new Map(j.results.map((r) => [r.id, r]));
    draw(); renderList();
  } catch (e) { toast(e.message, "bad"); }
}

/* ------------------------------------------------------------ view / camera */
function resize() {
  dpr = window.devicePixelRatio || 1;
  const r = stage.getBoundingClientRect();
  cv.width = Math.max(1, Math.round(r.width * dpr));
  cv.height = Math.max(1, Math.round(r.height * dpr));
  draw();
}
function fit() {
  if (!S.meta) return;
  const r = stage.getBoundingClientRect();
  // fit the main outline if there is one, else the grid sheet, else the image
  let bb = null;
  const main = S.shapes.find((s) => s.source === "outline");
  if (main) bb = bboxOf(main);
  else if (S.meta.sheet_mm) {
    const xs = S.meta.sheet_mm.map((p) => p[0]), ys = S.meta.sheet_mm.map((p) => p[1]);
    bb = [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
  } else bb = [0, 0, S.meta.width_mm, S.meta.height_mm];
  const pad = 40, w = bb[2] - bb[0], h = bb[3] - bb[1];
  cam.z = Math.min((r.width - pad * 2) / w, (r.height - pad * 2 - 40) / h);
  cam.tx = r.width / 2 - (bb[0] + w / 2) * cam.z;
  cam.ty = (r.height - 40) / 2 - (bb[1] + h / 2) * cam.z;
  draw();
}
function zoomAt(f, sx, sy) {
  const nz = Math.min(80, Math.max(0.2, cam.z * f));
  const k = nz / cam.z;
  cam.tx = sx - (sx - cam.tx) * k; cam.ty = sy - (sy - cam.ty) * k; cam.z = nz;
  draw();
}
const toWorld = (sx, sy) => [(sx - cam.tx) / cam.z, (sy - cam.ty) / cam.z];
const toScreen = (x, y) => [x * cam.z + cam.tx, y * cam.z + cam.ty];

/* ------------------------------------------------------------ drawing */
let drawQueued = false;
function draw() { if (!drawQueued) { drawQueued = true; requestAnimationFrame(render); } }
function render() {
  drawQueued = false;
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, cv.width, cv.height);
  $("zoomLabel").textContent = Math.round(cam.z / (S.meta ? 96 / 25.4 : 1) * 100) + "%";
  if (!S.meta) return;
  const z = cam.z, px = 1 / z;
  ctx.setTransform(dpr * z, 0, 0, dpr * z, dpr * cam.tx, dpr * cam.ty);
  const img = S.views[S.view] || S.views.photo;
  if (img) {
    ctx.imageSmoothingQuality = z > 3 ? "low" : "high";
    ctx.drawImage(img, 0, 0, S.meta.width_mm, S.meta.height_mm);
    if (S.dim > 0) { ctx.fillStyle = `rgba(9,22,19,${S.dim})`; ctx.fillRect(0, 0, S.meta.width_mm, S.meta.height_mm); }
  }
  // measured grid area
  if (S.meta.sheet_mm && S.meta.sheet_mm.length > 2) {
    ctx.beginPath(); const a = S.meta.sheet_mm; ctx.moveTo(a[0][0], a[0][1]);
    for (let i = 1; i < a.length; i++) ctx.lineTo(a[i][0], a[i][1]); ctx.closePath();
    ctx.setLineDash([6 * px, 6 * px]); ctx.lineWidth = px; ctx.strokeStyle = COL.sheet; ctx.stroke(); ctx.setLineDash([]);
  }
  const vis = visibleShapes();
  // vinyl preview: material = even-odd fill of the offset cut paths
  const fillPath = new Path2D();
  let anyFill = false;
  for (const s of vis) { if (!s.enabled) continue; const o = S.offsets.get(s.id); if (o && o.ok) { fillPath.addPath(pathOf(o)); anyFill = true; } }
  if (anyFill) { ctx.fillStyle = COL.fill; ctx.fill(fillPath, "evenodd"); }
  // disabled outlines
  ctx.setLineDash([5 * px, 4 * px]); ctx.lineWidth = 1.2 * px; ctx.strokeStyle = COL.off;
  for (const s of vis) if (!s.enabled) ctx.stroke(pathOf(s));
  ctx.setLineDash([]);
  // enabled: detected edge (thin) + actual cut path (bold)
  for (const s of vis) {
    if (!s.enabled) continue;
    const o = S.offsets.get(s.id);
    if (o && o.ok && (S.global || s.offset)) { ctx.lineWidth = 1 * px; ctx.strokeStyle = COL.cutDim; ctx.stroke(pathOf(s)); }
    ctx.lineWidth = 2 * px; ctx.strokeStyle = COL.cut;
    ctx.stroke(o && o.ok ? pathOf(o) : pathOf(s));
  }
  const hov = S.hover && byId(S.hover), sel = S.sel && byId(S.sel);
  if (hov && hov !== sel) { ctx.lineWidth = 3 * px; ctx.strokeStyle = COL.hov; ctx.globalAlpha = .85; ctx.stroke(pathOf(hov)); ctx.globalAlpha = 1; }
  if (sel) {
    ctx.lineWidth = 3 * px; ctx.strokeStyle = COL.sel; ctx.stroke(pathOf(sel));
    if (sel.type === "circle") { ctx.beginPath(); ctx.arc(sel.cx, sel.cy, 2.5 * px, 0, 7); ctx.fillStyle = COL.sel; ctx.fill(); }
  }
  // pick preview
  if (S.pick) {
    const p = S.pick.list[S.pick.i];
    ctx.setLineDash([7 * px, 4 * px]); ctx.lineWidth = 2.5 * px; ctx.strokeStyle = COL.sel; ctx.stroke(pathOf(p)); ctx.setLineDash([]);
    ctx.beginPath(); ctx.arc(S.pick.x, S.pick.y, 3 * px, 0, 7); ctx.fillStyle = COL.sel; ctx.fill();
  }
  drawDraft(px);
}
function drawDraft(px) {
  const d = S.draft; if (!d) return;
  ctx.lineWidth = 1.5 * px; ctx.strokeStyle = COL.draft; ctx.setLineDash([6 * px, 4 * px]);
  if (d.kind === "rect" && d.b) {
    ctx.strokeRect(Math.min(d.a[0], d.b[0]), Math.min(d.a[1], d.b[1]), Math.abs(d.b[0] - d.a[0]), Math.abs(d.b[1] - d.a[1]));
  } else if (d.kind === "circle" && d.b) {
    ctx.beginPath(); ctx.arc(d.a[0], d.a[1], Math.hypot(d.b[0] - d.a[0], d.b[1] - d.a[1]), 0, 7); ctx.stroke();
  } else if (d.kind === "poly" && d.pts.length) {
    ctx.beginPath(); ctx.moveTo(d.pts[0][0], d.pts[0][1]);
    for (const p of d.pts.slice(1)) ctx.lineTo(p[0], p[1]);
    if (d.cur) ctx.lineTo(d.cur[0], d.cur[1]);
    ctx.stroke();
    ctx.setLineDash([]);
    for (const [i, p] of d.pts.entries()) {
      ctx.beginPath(); ctx.arc(p[0], p[1], (i === 0 ? 4.5 : 3) * px, 0, 7);
      ctx.fillStyle = i === 0 ? COL.draft : "#132925"; ctx.fill(); ctx.stroke();
    }
  }
  ctx.setLineDash([]);
}

/* ------------------------------------------------------------ hit testing */
function hitTest(x, y) {
  const tol = 7 / cam.z;
  let best = null, bd = tol;
  for (const s of visibleShapes()) {
    const b = bboxOf(s);
    if (x < b[0] - tol || x > b[2] + tol || y < b[1] - tol || y > b[3] + tol) continue;
    const d = distTo(s, x, y);
    // prefer smaller shapes when distances tie (inner features over the outline)
    if (d < bd - 1e-9 || (Math.abs(d - bd) < 1e-9 && best && (b[2] - b[0]) < (bboxOf(best)[2] - bboxOf(best)[0]))) { bd = d; best = s; }
  }
  return best;
}

/* ------------------------------------------------------------ pointer input */
const ptrs = new Map();
let gesture = null, spaceDown = false;
cv.addEventListener("pointerdown", (e) => {
  if (!S.meta || S.busy) return;
  cv.setPointerCapture(e.pointerId);
  ptrs.set(e.pointerId, [e.offsetX, e.offsetY]);
  if (ptrs.size === 2) { gesture = { kind: "pinch", d0: pinchDist(), z0: cam.z, c: pinchCenter() }; S.draft = S.draft && S.draft.kind === "poly" ? S.draft : null; return; }
  const [x, y] = toWorld(e.offsetX, e.offsetY);
  const panning = e.button === 1 || spaceDown || e.button === 2;
  if (panning) { gesture = { kind: "pan", sx: e.offsetX, sy: e.offsetY, tx: cam.tx, ty: cam.ty }; stage.classList.add("panning"); return; }
  if (e.button !== 0) return;
  const t = S.tool;
  if (t === "select") {
    gesture = { kind: "maybe", sx: e.offsetX, sy: e.offsetY, tx: cam.tx, ty: cam.ty, x, y, alt: e.altKey, shift: e.shiftKey };
  } else if (t === "pick") {
    gesture = { kind: "maybe", sx: e.offsetX, sy: e.offsetY, tx: cam.tx, ty: cam.ty, x, y, pick: true };
  } else if (t === "rect" || t === "circle") {
    S.draft = { kind: t, a: [x, y], b: null };
    gesture = { kind: "draw" };
  } else if (t === "poly") {
    gesture = { kind: "maybe", sx: e.offsetX, sy: e.offsetY, tx: cam.tx, ty: cam.ty, x, y, poly: true };
  }
});
cv.addEventListener("pointermove", (e) => {
  if (!S.meta) return;
  if (ptrs.has(e.pointerId)) ptrs.set(e.pointerId, [e.offsetX, e.offsetY]);
  const [x, y] = toWorld(e.offsetX, e.offsetY);
  $("coords").textContent = `x ${fmt(x)}  y ${fmt(y)} mm`;
  if (gesture && gesture.kind === "pinch" && ptrs.size === 2) {
    const c = pinchCenter(), f = pinchDist() / gesture.d0;
    const nz = Math.min(80, Math.max(0.2, gesture.z0 * f));
    const [wx, wy] = toWorld(gesture.c[0], gesture.c[1]);
    cam.z = nz; cam.tx = c[0] - wx * nz; cam.ty = c[1] - wy * nz; gesture.c = c; draw(); return;
  }
  if (gesture && gesture.kind === "maybe" && Math.hypot(e.offsetX - gesture.sx, e.offsetY - gesture.sy) > 4) {
    gesture.kind = "pan"; stage.classList.add("panning");
  }
  if (gesture && gesture.kind === "pan") {
    cam.tx = gesture.tx + (e.offsetX - gesture.sx); cam.ty = gesture.ty + (e.offsetY - gesture.sy); draw(); hideTip(); return;
  }
  if (gesture && gesture.kind === "draw" && S.draft) { S.draft.b = [x, y]; draw(); return; }
  if (S.draft && S.draft.kind === "poly") { S.draft.cur = [x, y]; draw(); }
  if (S.tool === "select" && !gesture) {
    const h = hitTest(x, y);
    const id = h ? h.id : null;
    stage.classList.toggle("over-shape", !!h);
    if (id !== S.hover) { S.hover = id; draw(); markListHover(); }
    if (h) showTip(e.offsetX, e.offsetY, h); else hideTip();
  }
});
function endPointer(e) {
  ptrs.delete(e.pointerId);
  if (!gesture) return;
  const g = gesture;
  if (g.kind === "pinch") { if (ptrs.size === 0) gesture = null; return; }
  gesture = null;
  stage.classList.remove("panning");
  if (e.type === "pointercancel") { S.draft = S.tool === "poly" ? S.draft : null; draw(); return; }
  const [x, y] = toWorld(e.offsetX, e.offsetY);
  if (g.kind === "maybe") {
    if (g.pick) doPick(g.x, g.y);
    else if (g.poly) polyClick(g.x, g.y, e.offsetX, e.offsetY);
    else selectClick(g.x, g.y, g.alt);
  } else if (g.kind === "draw" && S.draft) {
    const d = S.draft; d.b = [x, y];
    const sz = d.kind === "rect" ? Math.min(Math.abs(d.b[0] - d.a[0]), Math.abs(d.b[1] - d.a[1])) : Math.hypot(d.b[0] - d.a[0], d.b[1] - d.a[1]);
    if (sz * cam.z < 6) { S.draft = null; draw(); return; }
    submitDraft();
  }
}
cv.addEventListener("pointerup", endPointer);
cv.addEventListener("pointercancel", endPointer);
cv.addEventListener("pointerleave", () => { $("coords").textContent = ""; hideTip(); if (S.hover) { S.hover = null; draw(); markListHover(); } });
cv.addEventListener("contextmenu", (e) => e.preventDefault());
cv.addEventListener("dblclick", (e) => { if (S.tool === "poly" && S.draft && S.draft.pts.length >= 3) { e.preventDefault(); finishPoly(); } });
cv.addEventListener("wheel", (e) => {
  if (!S.meta) return;
  e.preventDefault();
  if (S.pick && e.altKey) { stepPick(e.deltaY > 0 ? 1 : -1); return; }
  const f = Math.exp(-(e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY) * 0.0015);
  zoomAt(f, e.offsetX, e.offsetY);
}, { passive: false });
function pinchDist() { const [a, b] = [...ptrs.values()]; return Math.hypot(a[0] - b[0], a[1] - b[1]) || 1; }
function pinchCenter() { const [a, b] = [...ptrs.values()]; return [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]; }

function showTip(sx, sy, s) {
  const tip = $("tip");
  const state = s.enabled ? "click to skip this cut" : "click to cut";
  tip.innerHTML = `${s.label}${s.type === "circle" ? "" : " mm"}<small>${state}</small>`;
  tip.hidden = false;
  const r = stage.getBoundingClientRect();
  tip.style.left = Math.min(sx + 14, r.width - tip.offsetWidth - 8) + "px";
  tip.style.top = Math.max(8, sy - 34) + "px";
}
function hideTip() { $("tip").hidden = true; }

/* ------------------------------------------------------------ tools */
function setTool(t) {
  if (S.tool === t) return;
  S.tool = t; S.draft = null; cancelPick();
  stage.dataset.tool = t;
  document.querySelectorAll(".tool[data-tool]").forEach((b) => b.classList.toggle("active", b.dataset.tool === t));
  stage.classList.remove("over-shape"); hideTip();
  if (S.hover) { S.hover = null; markListHover(); }
  setHint(); draw();
}
function selectClick(x, y, alt) {
  const h = hitTest(x, y);
  if (!h) { if (S.sel) { S.sel = null; changed(false); } return; }
  if (!alt) { commit(); h.enabled = !h.enabled; }
  S.sel = h.id;
  changed(!alt);
  showTip(...toScreen(x, y), h);
}
function polyClick(x, y, sx, sy) {
  if (!S.draft || S.draft.kind !== "poly") S.draft = { kind: "poly", pts: [] };
  const d = S.draft;
  if (d.pts.length >= 3) {
    const [fx, fy] = toScreen(...d.pts[0]);
    if (Math.hypot(fx - sx, fy - sy) < 10) { finishPoly(); return; }
  }
  d.pts.push([x, y]); draw();
}
function finishPoly() {
  const d = S.draft;
  if (!d || d.pts.length < 3) return;
  // dedupe a double-click's extra point
  const pts = d.pts.filter((p, i, a) => i === 0 || Math.hypot(p[0] - a[i - 1][0], p[1] - a[i - 1][1]) * cam.z > 3);
  d.pts = pts; d.cur = null;
  submitDraft();
}
async function submitDraft() {
  const d = S.draft; if (!d) return;
  let raw, req;
  if (d.kind === "rect") {
    const [x0, x1] = [Math.min(d.a[0], d.b[0]), Math.max(d.a[0], d.b[0])];
    const [y0, y1] = [Math.min(d.a[1], d.b[1]), Math.max(d.a[1], d.b[1])];
    raw = { type: "path", pts: [[x0, y0], [x1, y0], [x1, y1], [x0, y1]] };
    req = { kind: "poly", pts: raw.pts, search: S.reach };
  } else if (d.kind === "poly") {
    raw = { type: "path", pts: d.pts.slice() };
    req = { kind: "poly", pts: raw.pts, search: S.reach };
  } else {
    const r = Math.hypot(d.b[0] - d.a[0], d.b[1] - d.a[1]);
    raw = { type: "circle", cx: d.a[0], cy: d.a[1], r };
    req = { kind: "circle", cx: raw.cx, cy: raw.cy, r, search: Math.min(S.reach, Math.max(1, r * 0.6)) };
  }
  let shape = null;
  if (S.snap) {
    try { shape = (await api(`/api/snap/${S.id}`, req)).shape; } catch (e) { toast(e.message, "bad"); }
    if (!shape) toast("No clear edge found nearby, so the shape was kept as drawn.", "", 3500);
  }
  if (!shape) shape = { ...raw, source: "draw", strength: 100, id: Math.random().toString(16).slice(2, 12), label: labelFor(raw) };
  S.draft = null;
  addShape(shape);
}
function labelFor(s) {
  if (s.type === "circle") return "Circle Ø" + fmt(2 * s.r);
  const b = bboxOf(s), w = b[2] - b[0], h = b[3] - b[1];
  return `${fmt(Math.max(w, h))} × ${fmt(Math.min(w, h))}`;
}
function addShape(s) {
  // already in the list (e.g. picked an auto-detected outline)? turn that one on instead
  const b = bboxOf(s), tol = 0.6;
  const twin = S.shapes.find((o) => o.type === s.type && bboxOf(o).every((v, i) => Math.abs(v - b[i]) < tol));
  if (twin) {
    commit(); twin.enabled = true;
    if (!isVisible(twin)) twin.source = "pick";
    S.sel = twin.id; changed(); return;
  }
  commit();
  s.enabled = true; s.offset = s.offset || 0;
  if (s.source === "auto" || s.source === "outline") s.source = "snap";
  S.shapes.push(s);
  S.sel = s.id;
  changed();
}

/* pick tool */
async function doPick(x, y) {
  try {
    const j = await api(`/api/pick/${S.id}`, { x, y });
    if (!j.shapes.length) { cancelPick(); toast("No closed outline around that point. Try the rectangle, polygon or circle tool.", "", 3500); return; }
    S.pick = { x, y, list: j.shapes, i: 0 };
    updatePickBar(); draw();
  } catch (e) { toast(e.message, "bad"); }
}
function stepPick(d) {
  if (!S.pick) return;
  S.pick.i = Math.max(0, Math.min(S.pick.list.length - 1, S.pick.i + d));
  updatePickBar(); draw();
}
function updatePickBar() {
  const p = S.pick, bar = $("pickbar");
  if (!p) { bar.hidden = true; return; }
  const s = p.list[p.i];
  $("pickInfo").textContent = `${s.label}${s.type === "circle" ? "" : " mm"}  (${p.i + 1} of ${p.list.length})`;
  $("pickSmaller").disabled = p.i === 0; $("pickLarger").disabled = p.i === p.list.length - 1;
  bar.hidden = false;
}
function acceptPick() { if (!S.pick) return; const s = S.pick.list[S.pick.i]; cancelPick(); addShape(s); }
function cancelPick() { S.pick = null; $("pickbar").hidden = true; draw(); }

/* ------------------------------------------------------------ panel */
function changed(offsets = true) {
  draw(); renderList(); renderInspector();
  if (offsets) scheduleOffsets();
  const n = cutShapes().length;
  $("btnExport").disabled = !n; $("btnSave").disabled = !S.id;
}
function renderList() {
  const vis = visibleShapes().sort((a, b) => (isManual(b) - isManual(a)) || (b.source === "outline") - (a.source === "outline") || b.strength - a.strength);
  const n = S.shapes.filter((s) => !isManual(s)).length;
  const cuts = cutShapes();
  $("cutCount").textContent = S.id ? `${cuts.length} cut${cuts.length === 1 ? "" : "s"}` : "";
  $("sensNote").textContent = S.id ? `Showing ${vis.filter((s) => !isManual(s)).length} of ${n} detected outlines. Higher shows fainter ones.` : "Higher shows fainter outlines.";
  const ul = $("list");
  if (!vis.length) { ul.innerHTML = `<li class="empty-note">${S.id ? "Nothing shown. Raise the sensitivity, or draw a shape with the tools on the left." : "Outlines appear here once a photo is loaded."}</li>`; return; }
  const html = [];
  for (const s of vis) {
    const o = S.offsets.get(s.id);
    const kind = s.source === "outline" ? "outline" : o && o.hole ? "hole" : s.type === "circle" ? "circle" : isManual(s) ? "drawn" : "shape";
    const off = s.offset ? ` ${s.offset > 0 ? "+" : ""}${fmt(s.offset)}` : "";
    html.push(`<li data-id="${s.id}" class="${s.enabled ? "" : "off"} ${s.id === S.sel ? "sel" : ""} ${s.id === S.hover ? "hov" : ""}">` +
      `<span class="chk" data-act="toggle" title="${s.enabled ? "Skip this cut" : "Cut this"}"></span>` +
      `<span class="lname">${s.label}${s.type === "circle" ? "" : " <small>mm</small>"}</span>` +
      `<span class="lmeta">${kind}${off}</span></li>`);
  }
  ul.innerHTML = html.join("");
}
function markListHover() {
  document.querySelectorAll("#list li[data-id]").forEach((li) => li.classList.toggle("hov", li.dataset.id === S.hover));
}
function renderInspector() {
  const el = $("inspector"), s = S.sel && byId(S.sel);
  if (!s) { el.hidden = true; return; }
  const o = S.offsets.get(s.id);
  const role = s.source === "outline" ? "Outer outline" : o && o.hole ? "Hole in the vinyl" : o ? "Outer edge of vinyl" : s.type === "circle" ? "Circle" : "Shape";
  const eff = (S.global + (s.offset || 0));
  el.hidden = false;
  el.innerHTML =
    `<div class="ititle"><b>${s.label}${s.type === "circle" ? "" : " mm"}</b><span class="kind">${role}</span></div>` +
    `<div class="irow"><span>Extra offset for this cut</span><label class="num"><input type="number" step="0.1" id="localOff" value="${fmt(s.offset || 0)}"><span>mm</span></label></div>` +
    `<div class="irow"><span>Total offset</span><b>${eff > 0 ? "+" : ""}${fmt(eff)} mm</b></div>` +
    `<div class="iactions">` +
    `<button class="btn sm" id="insToggle">${s.enabled ? "Skip this cut" : "Cut this"}</button>` +
    (isManual(s) ? `<button class="btn ghost sm" id="insDelete"><svg><use href="#i-trash"/></svg>Delete</button>` : "") +
    `</div>`;
  $("localOff").addEventListener("change", (e) => {
    const v = parseFloat(e.target.value); if (!isFinite(v)) return;
    commit(); s.offset = Math.max(-20, Math.min(20, v)); changed();
  });
  $("insToggle").onclick = () => { commit(); s.enabled = !s.enabled; changed(); };
  const del = $("insDelete");
  if (del) del.onclick = deleteSelected;
}
function deleteSelected() {
  const s = S.sel && byId(S.sel); if (!s) return;
  commit();
  if (isManual(s)) S.shapes = S.shapes.filter((x) => x !== s); else s.enabled = false;
  S.sel = null; changed();
}
$("list").addEventListener("click", (e) => {
  const li = e.target.closest("li[data-id]"); if (!li) return;
  const s = byId(li.dataset.id); if (!s) return;
  if (e.target.dataset.act === "toggle") { commit(); s.enabled = !s.enabled; }
  S.sel = s.id;
  changed(e.target.dataset.act === "toggle");
});
$("list").addEventListener("dblclick", (e) => {
  const li = e.target.closest("li[data-id]"); if (!li) return;
  const s = byId(li.dataset.id); if (!s) return;
  const b = bboxOf(s), r = stage.getBoundingClientRect();
  const w = b[2] - b[0], h = b[3] - b[1];
  cam.z = Math.min(40, Math.min((r.width - 160) / w, (r.height - 200) / h));
  cam.tx = r.width / 2 - (b[0] + w / 2) * cam.z; cam.ty = r.height / 2 - (b[1] + h / 2) * cam.z; draw();
});
$("list").addEventListener("pointerover", (e) => {
  const li = e.target.closest("li[data-id]");
  const id = li ? li.dataset.id : null;
  if (id !== S.hover) { S.hover = id; draw(); }
});
$("list").addEventListener("pointerleave", () => { S.hover = null; draw(); });

function syncControls() {
  $("sens").value = S.sensitivity; $("sensOut").textContent = S.sensitivity;
  $("globalRange").value = Math.max(-3, Math.min(3, S.global)); $("globalNum").value = fmt(S.global);
}
let sensCommitted = false;
$("sens").addEventListener("input", (e) => {
  if (!sensCommitted) { commit(); sensCommitted = true; }
  S.sensitivity = +e.target.value; $("sensOut").textContent = S.sensitivity; changed();
});
$("sens").addEventListener("change", () => { sensCommitted = false; });
let globCommitted = false;
$("globalRange").addEventListener("input", (e) => {
  if (!globCommitted) { commit(); globCommitted = true; }
  S.global = +e.target.value; $("globalNum").value = fmt(S.global); changed();
});
$("globalRange").addEventListener("change", () => { globCommitted = false; });
$("globalNum").addEventListener("change", (e) => {
  const v = parseFloat(e.target.value); if (!isFinite(v)) { syncControls(); return; }
  commit(); S.global = Math.max(-20, Math.min(20, v)); syncControls(); changed();
});
$("dim").addEventListener("input", (e) => { S.dim = e.target.value / 100; draw(); });
document.querySelectorAll("[data-reach]").forEach((b) => b.addEventListener("click", () => {
  S.reach = +b.dataset.reach;
  document.querySelectorAll("[data-reach]").forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-checked", x === b); });
}));
document.querySelectorAll("[data-view]").forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));
async function setView(v) {
  if (!S.id) return;
  document.querySelectorAll("[data-view]").forEach((x) => { x.classList.toggle("on", x.dataset.view === v); x.setAttribute("aria-checked", x.dataset.view === v); });
  S.view = v;
  if (!S.views[v]) {
    const path = v === "clean" ? "clean.jpg" : "edges.png";
    $("hint").textContent = v === "clean" ? "Removing the grid lines…" : "Loading the edge map…";
    try {
      const r = await api(`/api/img/${S.id}/${path}`, undefined, { raw: true });
      S.views[v] = await createImageBitmap(await r.blob());
    } catch (e) { toast(e.message, "bad"); }
    setHint();
  }
  draw();
}
document.querySelectorAll(".tool[data-tool]").forEach((b) => b.addEventListener("click", () => setTool(b.dataset.tool)));
$("btnSnap").addEventListener("click", toggleSnap);
function toggleSnap() {
  S.snap = !S.snap;
  const b = $("btnSnap"); b.classList.toggle("on", S.snap); b.setAttribute("aria-pressed", S.snap);
  toast(S.snap ? "Snapping on: drawn shapes lock onto the photo's edges." : "Snapping off: shapes are kept exactly as drawn.", "", 2200);
}
$("btnUndo").onclick = undo; $("btnRedo").onclick = redo;
$("zoomIn").onclick = () => { const r = stage.getBoundingClientRect(); zoomAt(1.25, r.width / 2, r.height / 2); };
$("zoomOut").onclick = () => { const r = stage.getBoundingClientRect(); zoomAt(0.8, r.width / 2, r.height / 2); };
$("zoomFit").onclick = fit;
$("pickSmaller").onclick = () => stepPick(-1);
$("pickLarger").onclick = () => stepPick(1);
$("pickAdd").onclick = acceptPick;

/* ------------------------------------------------------------ loading a photo */
function busy(steps) {
  S.busy = true;
  $("busy").hidden = false;
  $("busySteps").innerHTML = steps.map((t, i) => `<li data-i="${i}">${t}</li>`).join("");
  return (i) => document.querySelectorAll("#busySteps li").forEach((li) => {
    const k = +li.dataset.i; li.className = k < i ? "done" : k === i ? "now" : "";
  });
}
function unbusy() { S.busy = false; $("busy").hidden = true; }

async function loadPhoto(file) {
  if (!file) return;
  if (!/^image\//.test(file.type) && !/\.(jpe?g|png|webp)$/i.test(file.name)) { toast("That file isn't a photo. Use a JPEG or PNG.", "bad"); return; }
  const step = busy(["Uploading the photo", "Finding the grid and flattening", "Finding edges"]);
  step(0);
  try {
    const t = setTimeout(() => step(1), 350);
    const j = await api("/api/process", file);
    clearTimeout(t);
    step(2);
    await setProject(j.id, j.meta);
    $("empty").hidden = true; fit();
    const d = await api(`/api/detect/${S.id}`, {});
    S.shapes = d.shapes.map((s) => ({ ...s, enabled: true, offset: 0 }));
    // start with roughly the strongest handful of features showing
    const st = S.shapes.filter((s) => s.source === "auto").map((s) => s.strength).sort((a, b) => b - a);
    S.sensitivity = st.length ? Math.round(Math.min(80, Math.max(30, 100 - st[Math.min(5, st.length - 1)] + 0.5))) : 45;
    syncControls();
    S.undo = []; S.redo = []; syncUndo();
    const base = file.name.replace(/\.[^.]+$/, "");
    if (base && $("projName").value === "laptop-skin") $("projName").value = base.replace(/[^\w .-]/g, "");
    fit(); changed();
    const main = S.shapes.find((s) => s.source === "outline");
    toast(main ? `Found the outline: ${main.label} mm. Check it, then switch off anything you don't want to cut.`
      : "No clear outline found. Draw one with the rectangle or polygon tool.", main ? "ok" : "", 6000);
  } catch (e) {
    toast(e.message.replace(/^\w/, (c) => c.toUpperCase()), "bad", 8000);
  } finally { unbusy(); }
}
async function setProject(id, meta) {
  document.body.classList.add("has-project");
  S.id = id; S.meta = meta; S.sel = null; S.hover = null; S.pick = null; S.draft = null;
  S.offsets = new Map(); offKey = "";
  const r = await api(`/api/img/${id}/flat.jpg`, undefined, { raw: true });
  S.imgBlob = await r.blob();
  S.views = { photo: await createImageBitmap(S.imgBlob), clean: null, edges: null };
  setView("photo");
  const q = meta.grid_rms_mm, nodes = meta.grid_nodes;
  const warn = q > 0.35 ? ` <span class="warn">Loose fit; keep the sheet flatter or shoot more squarely.</span>` : "";
  $("quality").innerHTML = `Grid matched at <b>${nodes}</b> crossings, within <b>${fmt(q, 2)} mm</b>. ` +
    `Detail: <b>${fmt(meta.ppm, 1)} px per mm</b>.${warn}`;
  setHint();
}

/* ------------------------------------------------------------ project files */
function blobToB64(blob) {
  return new Promise((res, rej) => { const fr = new FileReader(); fr.onload = () => res(fr.result.split(",")[1]); fr.onerror = rej; fr.readAsDataURL(blob); });
}
async function buildProject() {
  return {
    format: "vskin", version: 1, name: $("projName").value, saved: new Date().toISOString(),
    meta: S.meta, image: await blobToB64(S.imgBlob),
    settings: { global: S.global, sensitivity: S.sensitivity, reach: S.reach },
    shapes: S.shapes.map(({ _p, _bb, ...s }) => s),
  };
}
function download(blob, name) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob); a.download = name;
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}
const fileBase = () => ($("projName").value.trim() || "laptop-skin").replace(/[^\w .-]/g, "");
async function saveProject() {
  if (!S.id) return;
  const p = await buildProject();
  download(new Blob([JSON.stringify(p)], { type: "application/json" }), fileBase() + ".vskin");
  toast(`Saved ${fileBase()}.vskin`, "ok");
}
async function openProject(file) {
  if (!file) return;
  const step = busy(["Reading the project", "Loading the photo"]);
  step(0);
  try {
    const p = JSON.parse(await file.text());
    if (p.format !== "vskin") throw new Error("That file isn't a skin-cutter project (.vskin).");
    step(1);
    const j = await api("/api/open", p);
    await setProject(j.id, j.meta);
    S.shapes = p.shapes || [];
    S.global = p.settings?.global ?? 0; S.sensitivity = p.settings?.sensitivity ?? 45;
    $("projName").value = p.name || file.name.replace(/\.[^.]+$/, "");
    S.undo = []; S.redo = []; syncUndo(); syncControls();
    $("empty").hidden = true; fit(); changed();
    toast(`Opened ${file.name}`, "ok");
  } catch (e) { toast(e.message, "bad", 7000); }
  finally { unbusy(); }
}
async function exportDxf() {
  const cuts = cutShapes();
  if (!cuts.length) { toast("Turn on at least one cut first.", "bad"); return; }
  try {
    const shapes = cuts.map((s) => s.type === "circle" ? { id: s.id, type: "circle", cx: s.cx, cy: s.cy, r: s.r, offset: s.offset || 0 }
      : { id: s.id, type: "path", pts: s.pts, offset: s.offset || 0 });
    const r = await api("/api/export", { shapes, global: S.global, name: fileBase() }, { raw: true });
    download(await r.blob(), fileBase() + ".dxf");
    const bad = [...S.offsets.values()].filter((o) => !o.ok).length;
    toast(`Exported ${fileBase()}.dxf with ${cuts.length - bad} cut path${cuts.length - bad === 1 ? "" : "s"} in millimetres.` +
      (bad ? ` ${bad} hole${bad === 1 ? " was" : "s were"} too small after the offset and left out.` : ""), "ok", 6000);
  } catch (e) { toast(e.message, "bad"); }
}

$("btnChoose").onclick = $("btnNew").onclick = () => $("filePhoto").click();
$("btnOpen").onclick = $("btnOpen2").onclick = () => $("fileProj").click();
$("btnSave").onclick = saveProject;
$("btnExport").onclick = exportDxf;
$("filePhoto").addEventListener("change", (e) => { loadPhoto(e.target.files[0]); e.target.value = ""; });
$("fileProj").addEventListener("change", (e) => { openProject(e.target.files[0]); e.target.value = ""; });

// drag & drop anywhere
let dragDepth = 0;
window.addEventListener("dragenter", (e) => { e.preventDefault(); dragDepth++; $("drop").classList.add("hot"); });
window.addEventListener("dragleave", () => { if (--dragDepth <= 0) { dragDepth = 0; $("drop").classList.remove("hot"); } });
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("drop", (e) => {
  e.preventDefault(); dragDepth = 0; $("drop").classList.remove("hot");
  const f = e.dataTransfer.files[0]; if (!f) return;
  if (/\.(vskin|json)$/i.test(f.name)) openProject(f); else loadPhoto(f);
});
window.addEventListener("paste", (e) => {
  const f = [...(e.clipboardData?.files || [])].find((x) => x.type.startsWith("image/"));
  if (f) loadPhoto(f);
});

/* ------------------------------------------------------------ keyboard */
window.addEventListener("keydown", (e) => {
  const typing = /^(INPUT|TEXTAREA)$/.test(document.activeElement?.tagName) && document.activeElement.type !== "range";
  const mod = e.ctrlKey || e.metaKey;
  if (mod && e.key.toLowerCase() === "s") { e.preventDefault(); saveProject(); return; }
  if (mod && e.key.toLowerCase() === "o") { e.preventDefault(); $("fileProj").click(); return; }
  if (mod && e.key.toLowerCase() === "e") { e.preventDefault(); exportDxf(); return; }
  if (typing) return;
  if (mod && e.key.toLowerCase() === "z") { e.preventDefault(); e.shiftKey ? redo() : undo(); return; }
  if (mod && e.key.toLowerCase() === "y") { e.preventDefault(); redo(); return; }
  if (mod) return;
  if (e.key === " ") { spaceDown = true; e.preventDefault(); return; }
  const k = e.key.toLowerCase();
  const tools = { v: "select", w: "pick", r: "rect", p: "poly", c: "circle" };
  if (tools[k]) { setTool(tools[k]); return; }
  if (k === "s") { toggleSnap(); return; }
  if (k === "f") { fit(); return; }
  if (k === "1") setView("photo"); else if (k === "2") setView("clean"); else if (k === "3") setView("edges");
  else if (k === "+" || k === "=") $("zoomIn").click(); else if (k === "-") $("zoomOut").click();
  else if (k === "[") stepPick(-1); else if (k === "]") stepPick(1);
  else if (e.key === "Enter") { if (S.pick) acceptPick(); else if (S.draft?.kind === "poly") finishPoly(); }
  else if (e.key === "Escape") { if (S.pick) cancelPick(); else if (S.draft) { S.draft = null; draw(); } else if (S.sel) { S.sel = null; changed(false); } }
  else if (e.key === "Backspace" && S.draft?.kind === "poly") { S.draft.pts.pop(); if (!S.draft.pts.length) S.draft = null; draw(); }
  else if (e.key === "Delete" || e.key === "Backspace") deleteSelected();
});
window.addEventListener("keyup", (e) => { if (e.key === " ") spaceDown = false; });
window.addEventListener("beforeunload", (e) => { if (S.undo.length) { e.preventDefault(); e.returnValue = ""; } });

/* ------------------------------------------------------------ start */
new ResizeObserver(resize).observe(stage);
stage.dataset.tool = S.tool;
syncControls(); renderList();
