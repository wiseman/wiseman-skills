# Map plates, tracks, and canvas rendering

Technical patterns for deterministic, jitter-free aviation map rendering in HyperFrames.

## 1. Multi-tier basemap plates

Live tile servers are non-deterministic and slow inside headless render workers. Instead,
stitch static plates ahead of time in `film_assets.py` from whichever basemap fits the
story — dark-graded Esri World Imagery is a reliable default, and any Web Mercator
XYZ/WMTS source (dark OSM/Carto, FAA VFR sectionals, shaded relief, or Sentinel/NISAR
overlays) works with the exact same stitching and crossfade code.

Default Esri World Imagery URL:

```text
https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}
```

- Cache raw tiles in `data/tiles/<provider>/{z}/{x}_{y}.jpg` (or `.png`) so re-grading or
  bounding-box tweaks never re-download tiles.
- Pick 2–4 zoom tiers matching your camera's `world_px_width` range:
  - Continental (`z=6`, ~50° lon): `world_px_width ~ 14,000`
  - Regional (`z=8`, ~13° lon): `world_px_width ~ 53,000`
  - Metro / basin (`z=11`, ~1.8° lon): `world_px_width ~ 380,000`
  - Airport / runways (`z=14`, ~0.2° lon): `world_px_width ~ 1,500,000–3,500,000`
- **Grade once in Python** when using bright satellite imagery (no CSS `filter:` on
  plates, which slows Chromium capture):
  - Default satellite grade: saturation `0.48–0.50`, brightness `0.52–0.56`, subtle cool
    shift (`R * 0.94`, `B * 1.07`), contrast `1.10`, JPEG quality `85`. Adjust or skip
    grading for dark cartographic tiles or charts.
- Store each plate's exact cropped bounds in normalized Web Mercator `[0, 1]`:
  `{w, h, mx0, my0, mx1, my1}`.
- At render time, position each plate with `transform-origin: 0 0`:
  ```js
  const sc = ((m.mx1 - m.mx0) * z) / m.w;
  p.node.style.transform = `translate(${sx(m.mx0)}px, ${sy(m.my0)}px) scale(${sc})`;
  ```
  Crossfade higher-resolution plates in smoothly as `z` crosses each tier threshold so
  transitions are invisible and plate edges never enter the frame.

## 2. Normalized Web Mercator projection

Project every coordinate once at build time into `[0, 1] × [0, 1]`:

```python
mx = (lon + 180.0) / 360.0
my = (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0
```

At render time, mapping any normalized point `(mx, my)` to screen pixels is two
multiplications:

```js
const sx = (mx) => (mx - cx) * z + W / 2;
const sy = (my) => (my - cy) * z + H / 2;
```

For circular TFR rings of radius `radius_nm` centered at `center_lat`:

```python
earth_circ = 40075016.686 * math.cos(math.radians(center_lat))
r_norm = (radius_nm * 1852.0) / earth_circ
```

Draw with `ctx.arc(sx(r.x), sy(r.y), r.r * z, 0, Math.PI * 2)`. Use **solid strokes**
(never dashed lines) on TFR rings — dashed circles shimmer ("marching ants") during
smooth zoom moves.

## 3. Track cleaning and MLAT smoothing

Raw ADS-B/MLAT/TIS-B tracks have two distinct artifacts:

1. **Outlier jumps:** Bad MLAT fixes can jump 50–100+ NM in a few seconds. Drop any fix
   whose implied groundspeed from the previous kept fix exceeds `max_kt` (default `700`
   kt) over `dt < 900 s`.
2. **MLAT along-track jitter:** MLAT fixes arrive unevenly (3–10 s apart) with position
   noise that makes fix-to-fix speed swing wildly (e.g., 80–980 kt on a steady approach),
   causing the aircraft dot to lurch on screen.
   - **Do not** run index-based binomial smoothing (`0.25 / 0.5 / 0.25`) on MLAT fixes:
     averaging by array index over uneven timestamps shifts points along the track and
     *adds* speed jitter.
   - Instead, detect MLAT fixes from `message_type` / `source_type` / `mt` and apply
     **Gaussian-weighted local linear regression against time** (`sigma = 10 s`),
     implemented in [scripts/track_utils.py](../scripts/track_utils.py):
     - Never mix fixes across a gap `> 60 s`.
     - Require at least 4 fixes in `±3σ` and fixes on both sides (`dt.min() <= -1 s` and
       `dt.max() >= 1 s`) so run endpoints are never extrapolated.
     - A local *linear* fit preserves constant-velocity straight flight with zero lag
       while averaging out jitter.
   - Apply 2-pass binomial smoothing only to interior **non-MLAT** fixes `< 60 s` apart.

After changing smoothing or downsampling parameters, run:

```bash
uv run "$VIDEO/scripts/track_utils.py" compare old_data.js new_data.js
```

to verify that median `|dspeed|` jitter dropped without shifting real track geometry.

## 4. Gap handling and beat-boundary hygiene

- **Set `maxGap` per track type:**
  - Continuous ADS-B airliners / helicopters: `300–600 s` (or `1800–2400 s` for
    continental multi-stop flights).
  - Intermittent radar-only / TIS-B targets (e.g., a CAP fighter seen in 6 bursts over
    95 minutes): use a **short** `maxGap` (e.g., `120 s`) so the renderer never draws a
    fake straight line across a 90-minute gap.
- **Fade tracks out BEFORE `S.sim` jumps:** If Beat 2 ends on Monday and Beat 3 starts on
  Wednesday, fade Beat 2's tracks to `alpha = 0` at `b2.end - 0.55` (before the `SIM`
  clock jumps at `b3.start`), or stale trails will briefly snap to Wednesday positions.
- **Piecewise-linear clock retiming:** When a beat needs to skip an overnight stay or
  slow down during a radio call, build `SIM` rows with a helper `film_time(rows, sim)` so
  place labels and visual triggers automatically lock to the exact second the track
  reaches each waypoint.

## 5. Two-canvas layering and label collision repulsion

Keep aircraft labels strictly **above** city/airport place labels by rendering them on a
dedicated top canvas (`#map-labels-canvas`, `z-index: 4`) above `.map-place` (`z-index: 2`):

1. During `drawTrack()`, push `{px, py, label, color, alpha, side}` into `pendingLabels`.
2. After all tracks are drawn, call `flushAircraftLabels()`:
   - Sort `pendingLabels` top-to-bottom (`py`, then `px`).
   - Place each pill to the right of the head dot (or left if `side === "left"` or near
     the right edge).
   - If a pill overlaps an already-placed pill, push it down (`ly = o.y + o.h + 6`) and
     clamp inside `[36, H - 160]`.
   - If displaced (`|ly + 14 - py| > 6`), draw a thin `2px` leader line in the aircraft's
     color from `(px, py)` to the pill edge.
   - Show a colored dot inside the pill only when another aircraft is within `90px` or the
     label was displaced — keeps uncrowded labels clean.

## 6. HyperFrames seek-safety checklist

- One paused GSAP timeline per composition: `window.__timelines[id] = tl`.
- Pass `immediateRender: false` on every chained `tl.fromTo(...)` tween after the first.
- Listen for `window.addEventListener("hf-seek", render)` and invoke `render()` once at
  initialization so frame 0 is never blank.
- Add `data-layout-allow-overflow` on oversized plates/canvases and `data-layout-ignore`
  on decorative shades, week strip, and bottom credit so `hyperframes lint` stays clean.
