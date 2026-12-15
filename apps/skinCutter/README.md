# Skin cutter

A small local web app that turns a phone photo of a laptop (with the 1″ grid sheet laid on it) into a
millimetre DXF cut path for vinyl skins.

```
photo ──► find the 1″ grid ──► flatten (perspective + lens + sheet bend) ──► true-mm image
      ──► suppress grid lines in the edge map ──► outlines (auto, click-to-pick, or rough-draw + snap)
      ──► global / per-cut offset ──► DXF (mm, closed polylines + circles, layer CUT)
```

## Run it

### On cg (NixOS, old config)

1. Copy this folder into the config repo as `apps/skinCutter/` (so `apps/skinCutter/vskin/server.py` exists).
2. Copy `nix/skinCutter.nix` to `nixOSConfiguration/services/skinCutter.nix`. It gets picked up by the
   `listFilesRecursive` import automatically.
3. In `hosts/cg.nix` add `skinCutter.enable = true;`
4. `git add` both. Flakes only see files tracked by git. Then rebuild as usual.
5. Open `http://cg:8460` (or the machine's IP) from any browser on the LAN, phones included.

Options: `skinCutter.port` (default 8460), `skinCutter.openFirewall` (default true).

### Anywhere else

```sh
nix-shell -p "python3.withPackages (p: with p; [ numpy scipy opencv4 shapely ezdxf ])" \
  --run "python -m vskin.server --port 8460"
# or: pip install numpy scipy opencv-python-headless shapely ezdxf && python -m vskin.server
```

Run the command from this folder. `--dev` re-reads the HTML/CSS/JS on every page load.

## Using it

1. **Photo.** Drop a photo (or click *Choose photo*; phones get the camera). The grid fit shows how well the
   sheet was measured. Under about 0.2 mm is normal.
2. **Outlines.** The main outline is found automatically when it can be. Everything detected is shown
   by strength. Drag **Sensitivity** to show fainter or fewer outlines. **Click any outline to turn its cut
   off (grey dashed) or back on.**
3. **Missing or wrong edges.** Use a tool on the left:
   * **Pick (W):** click inside a feature. `[` and `]` step through smaller and larger outlines around that point. Enter adds it.
   * **Rectangle (R):** drag roughly around a rectangular edge. The sides snap to the real edges and the
     corner radii are fitted.
   * **Polygon (P):** click the corners roughly. Enter, double-click, or clicking the first point finishes it.
     Each side snaps to the nearest strong straight edge.
   * **Circle (C):** drag from the centre to the edge. Snaps to a true circle.
   * **Snap (S)** off keeps shapes exactly as drawn. **Snap reach** sets how far a side may move.
   * Draw close to the edge you mean. If two parallel edges are both in reach (for example the lid's
     chamfer), the closer one wins.
4. **Offset.** The global offset applies to the vinyl: negative stops short of every edge, positive hangs
   over. Holes grow or shrink to match; nesting decides what is a hole. Select a cut to add an
   extra offset just for it (for example just the logo).
5. **Export DXF (Ctrl+E).** Writes millimetres (`$INSUNITS = 4`), y-up, origin at the bottom-left of the cuts.
   **Save (Ctrl+S)** writes a `.vskin` project with the flattened photo inside, and **Open** restores it.

Keys: `V` select, `W` pick, `R` rect, `P` polygon, `C` circle, `S` snap, `F` fit, `1/2/3` photo, no-grid
and edges views, `Ctrl+Z` / `Ctrl+Shift+Z` undo and redo, `Delete` removes a drawn cut, space-drag or middle-drag pans, the wheel zooms.

## Photo tips

* Shoot from above with the whole laptop and plenty of grid in frame. Steep angles work (a 45° shot
  flattened fine) but lose detail.
* Keep the sheet pressed flat. Where it lifts off the surface, the scale there is wrong.
* Use soft light and no flash. Glare hides edges.
* If an edge keeps landing on a grid line, turn the sheet 15–30°.

## How accurate is it?

Measured on the 17 test photos:

* **Grid fit** (how well the flattened image matches the printed grid): 0.09–0.19 mm RMS on every photo.
* **Snapping repeatability:** drawing the rough rectangle up to ±3 mm off in random directions gave the
  same result within ±0.03 mm.
* **Same lid, different photos:** length agreed within about 0.3 mm. Width differed by up to about
  2 mm, because the lid's chamfered rim gives two parallel edges about 4.6 mm apart and the snap can
  pick the inner one. Zoom in and check the outline sits on the edge you want.
* **Auto-detected outer outline:** right on about 6–7 of the 17 test photos. Silver lids under the
  frosted sheet and heavy glare are the hard cases. When it misses, one rough rectangle fixes it.

## Layout

```
vskin/grid.py     grid detection (vanishing points, inch-line hierarchy, lattice growth) + mesh flattening
vskin/degrid.py   grid-line removal for the "No grid" view + periodic suppression of grid edges
vskin/shapes.py   edge field and closed-outline candidates
vskin/fit.py      sub-pixel snapping; circle / lines-and-fillets / free-form fitting
vskin/snap.py     snap rough polygons and circles, main outline (GrabCut-seeded)
vskin/engine.py   per-photo project: process, detect, pick, snap
vskin/export.py   offsets (shapely) + DXF (ezdxf)
vskin/server.py   stdlib HTTP server. The page is one gzipped response of about 17 KB.
static/           index.html, app.css, app.js (no frameworks)
nix/              NixOS module
tests/            regression and browser tests (Playwright)
```
