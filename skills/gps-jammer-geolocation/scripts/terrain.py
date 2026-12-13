# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy", "pillow", "requests"]
# ///
"""Terrain line of sight for source_fit.py --terrain: can an aircraft see a transmitter on the ground at a grid cell?

fetch   downloads public elevation tiles (Mapzen/AWS "terrarium" PNGs, about 500 m pixels at zoom 8; no account needed),
        and writes a regular lat/lon grid of heights in metres (sea = 0) as a .npz file. Use the aircraft bbox, so the
        whole path from any candidate source to any aircraft is covered; outside the file the ground is taken as sea level.
        uv run terrain.py fetch --bbox 27 40 -114 -99 --out dem_wsmr.npz

Used by source_fit.py:
  horizon_tables(dem, glat, glon, z0_m)   for each candidate cell, the highest terrain elevation angle (4/3 earth) seen
                                          from an antenna at z0_m, by bearing (5 deg) and out to each range (64 steps to 500 km)
  visible(psi, glat, glon, z0_m, lat, lon, alt_m)   True where the aircraft's elevation angle is above that
Over open sea this reduces to the smooth-earth radio horizon. Aircraft altitudes are pressure altitudes, taken as heights
above sea level. Tiles are cached under ~/.cache/terrarium (or --cache).
"""

import argparse
import math
import os
import numpy as np

KRE = 6371.0 * 4 / 3  # km, 4/3 earth
NAZ = 72
RMAX = 500.0
DR = 1.5
RB = np.geomspace(1.5, RMAX, 64)  # ranges at which the running maximum is stored, km


def fetch(bbox, out, zoom=8, step=0.01, cache=None):
    import requests
    from PIL import Image

    s, n, w, e = bbox
    cache = os.path.expanduser(cache or "~/.cache/terrarium")
    os.makedirs(cache, exist_ok=True)
    nt = 2**zoom
    xt = lambda lon: (lon + 180) / 360 * nt
    yt = lambda lat: (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * nt
    x0, x1 = int(math.floor(xt(w))), int(math.floor(xt(e)))
    y0, y1 = int(math.floor(yt(n))), int(math.floor(yt(s)))
    mosaic = np.zeros(((y1 - y0 + 1) * 256, (x1 - x0 + 1) * 256), np.float32)
    for x in range(x0, x1 + 1):
        for y in range(y0, y1 + 1):
            fn = os.path.join(cache, f"{zoom}_{x}_{y}.png")
            if not os.path.exists(fn):
                r = requests.get(
                    f"https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{zoom}/{x % nt}/{y}.png",
                    timeout=60,
                )
                r.raise_for_status()
                open(fn, "wb").write(r.content)
            a = np.asarray(Image.open(fn).convert("RGB"), np.float32)
            mosaic[(y - y0) * 256 : (y - y0 + 1) * 256, (x - x0) * 256 : (x - x0 + 1) * 256] = (
                a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768
            )
    lats = np.arange(s, n + 1e-9, step)
    lons = np.arange(w, e + 1e-9, step)
    px = np.clip(((lons + 180) / 360 * nt - x0) * 256, 0, mosaic.shape[1] - 1).astype(int)
    py = np.clip(
        ((1 - np.arcsinh(np.tan(np.radians(lats))) / math.pi) / 2 * nt - y0) * 256, 0, mosaic.shape[0] - 1
    ).astype(int)
    Z = np.maximum(mosaic[np.ix_(py, px)], 0).astype(np.float32)
    # highest ground in each output cell (a transmitter on a hill top), from the pixels around the sampled one
    k = max(1, int(round(0.5 * step / (360 / nt / 256))))
    M = mosaic.copy()
    for dy in range(-k, k + 1):
        for dx in range(-k, k + 1):
            if dy or dx:
                np.maximum(M, np.roll(np.roll(mosaic, dy, 0), dx, 1), out=M)
    Zmax = np.maximum(M[np.ix_(py, px)], 0).astype(np.float32)
    np.savez_compressed(out, lat0=s, lon0=w, step=step, Z=Z, Zmax=Zmax)
    print(
        f"{out}: {Z.shape[0]} x {Z.shape[1]} cells, {step} deg, highest {Zmax.max():.0f} m, {((x1 - x0 + 1) * (y1 - y0 + 1))} tiles at zoom {zoom}"
    )


def load_dem(path):
    d = np.load(path)
    return {
        "lat0": float(d["lat0"]),
        "lon0": float(d["lon0"]),
        "step": float(d["step"]),
        "Z": d["Z"],
        "Zmax": d["Zmax"] if "Zmax" in d else d["Z"],
    }


def elevation(dem, lat, lon):
    """Ground height in metres (nearest cell; 0 outside the file)."""
    i = np.rint((np.asarray(lat) - dem["lat0"]) / dem["step"]).astype(int)
    j = np.rint((np.asarray(lon) - dem["lon0"]) / dem["step"]).astype(int)
    ok = (i >= 0) & (i < dem["Z"].shape[0]) & (j >= 0) & (j < dem["Z"].shape[1])
    out = np.zeros(np.shape(i), np.float32)
    out[ok] = dem["Z"][i[ok], j[ok]]
    return out


def cell_top(dem, glat, glon, step):
    """Highest ground (m) within each grid cell of size `step` degrees: where a transmitter meant to be seen would stand."""
    top = {"lat0": dem["lat0"], "lon0": dem["lon0"], "step": dem["step"], "Z": dem["Zmax"]}
    out = np.zeros(len(glat), np.float32)
    n = max(1, int(round(step / dem["step"])))
    offs = (np.arange(n) - (n - 1) / 2) * dem["step"]
    for dy in offs:
        for dx in offs:
            np.maximum(out, elevation(top, np.asarray(glat) + dy, np.asarray(glon) + dx), out=out)
    return out


def ground_around(dem, glat, glon, radius_km, n=9):
    """Average ground height (m) within radius_km of each point (a square of n x n samples): the typical ground a
    transmitter near there stands on, which changes slowly from one grid cell to the next."""
    out = np.zeros(len(glat), np.float64)
    offs = np.linspace(-radius_km, radius_km, n) / 111.2
    kx = np.maximum(np.cos(np.radians(np.asarray(glat, float))), 0.2)
    for dy in offs:
        for dx in offs:
            out += elevation(dem, np.asarray(glat) + dy, np.asarray(glon) + dx / kx)
    return (out / n**2).astype(np.float32)


def horizon_tables(dem, glat, glon, z0_m, chunk=100, near_km=0.0, with_range=False):
    """psi[cell, bearing bin, range step]: largest tangent of the terrain elevation angle out to that range.
    near_km: ground that stands above the antenna counts in full only beyond 2 x near_km, not at all within near_km / 2,
    and in proportion between. The ground within a few km of a transmitter decides most of its sky, and it differs from
    one grid cell to the next and within a cell, so it cannot be known for a candidate position. (A sharp cut-off made a
    hill come and go between neighbouring cells; the taper does not.)
    with_range: also return at[cell, bearing bin, range step], the range (km) of the terrain point that sets psi."""
    r = np.arange(DR, RMAX + 1e-9, DR)
    az = np.radians(np.arange(NAZ) * 360 / NAZ)
    keep = np.searchsorted(r, RB, side="right") - 1
    out = np.empty((len(glat), NAZ, len(RB)), np.float32)
    bulge = (r**2 / (2 * KRE))[None, None, :]
    at = np.empty(out.shape, np.float32) if with_range else None
    ri = np.arange(len(r))[None, None, :]
    for i in range(0, len(glat), chunk):
        la0 = np.radians(np.asarray(glat[i : i + chunk], float))[:, None, None]
        lo0 = np.radians(np.asarray(glon[i : i + chunk], float))[:, None, None]
        dl = (r / 6371.0)[None, None, :]
        a = az[None, :, None]
        la = np.arcsin(np.sin(la0) * np.cos(dl) + np.cos(la0) * np.sin(dl) * np.cos(a))
        lo = lo0 + np.arctan2(np.sin(a) * np.sin(dl) * np.cos(la0), np.cos(dl) - np.sin(la0) * np.sin(la))
        z = elevation(dem, np.degrees(la), np.degrees(lo)) / 1000.0
        up = z - np.asarray(z0_m[i : i + chunk], float)[:, None, None] / 1000.0
        if near_km > 0:
            up = np.where(up > 0, up * np.clip((r - near_km / 2) / (1.5 * near_km), 0, 1)[None, None, :], up)
        tan = (up - bulge) / r[None, None, :]
        run = np.maximum.accumulate(tan, axis=2)
        out[i : i + chunk] = run[:, :, keep]
        if with_range:
            at[i : i + chunk] = r[np.maximum.accumulate(np.where(tan >= run, ri, 0), axis=2)][:, :, keep]
    return (out, at) if with_range else out


def smooth_tables(tab, nlat, nlon, m=1):
    """Average a table from horizon_tables over each cell's (2m+1) x (2m+1) neighbours on an nlat x nlon grid (cells in
    row order). The transmitter is somewhere round the candidate, not at the cell centre, so the candidate's horizon is the
    typical one of its neighbourhood: this is what makes it change slowly from cell to cell."""
    t = tab.reshape(nlat, nlon, *tab.shape[1:])
    acc = np.zeros(t.shape, np.float32)
    cnt = np.zeros((nlat, nlon) + (1,) * (t.ndim - 2), np.float32)
    for di in range(-m, m + 1):
        for dj in range(-m, m + 1):
            a0, a1 = max(0, di), nlat + min(0, di)
            b0, b1 = max(0, dj), nlon + min(0, dj)
            acc[a0 - di : a1 - di, b0 - dj : b1 - dj] += t[a0:a1, b0:b1]
            cnt[a0 - di : a1 - di, b0 - dj : b1 - dj] += 1
    return (acc / cnt).reshape(tab.shape)


def _geom(glat, glon, lat, lon):
    p1, p2 = np.radians(np.asarray(glat, float))[:, None], np.radians(np.asarray(lat, float))[None, :]
    dl = np.radians(np.asarray(lon, float)[None, :] - np.asarray(glon, float)[:, None])
    h = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    d = np.maximum(2 * 6371.0 * np.arcsin(np.sqrt(np.clip(h, 0, 1))), 0.05)
    b = (
        np.degrees(
            np.arctan2(
                np.sin(dl) * np.cos(p2), np.cos(p1) * np.sin(p2) - np.sin(p1) * np.cos(p2) * np.cos(dl)
            )
        )
        % 360
    )
    return (
        d,
        np.rint(b / (360 / NAZ)).astype(int) % NAZ,
        np.clip(np.searchsorted(RB, d, side="right") - 1, 0, len(RB) - 1),
    )


def horizon_fraction(psi, at, glat, glon, z0_m, lat, lon, alt_m):
    """(cells, rows) float32: where each aircraft is against the terrain horizon seen from each cell, on the scale the
    smooth-earth model uses (distance as a fraction of the radio horizon): below 1 the aircraft is in view, 1 is grazing,
    above 1 it is in shadow. The measure is the angle a ray must bend over the terrain point that sets the horizon to
    reach the aircraft. A smooth earth that needed the same bend at the same distance would have the aircraft at this
    fraction of its horizon; over the sea it is that fraction. So an edge of 1.04 means the same thing behind a ridge as
    beyond the sea horizon, and a jammer strong enough to reach a little into shadow is fitted by the same number."""
    d, ab, rb = _geom(glat, glon, lat, lon)
    c = np.arange(psi.shape[0])[:, None]
    tan = (
        np.asarray(alt_m, float)[None, :] / 1000.0
        - np.asarray(z0_m, float)[:, None] / 1000.0
        - d**2 / (2 * KRE)
    ) / d
    with np.errstate(invalid="ignore", divide="ignore", over="ignore"):
        bend = (
            (psi[c, ab, rb] - tan) * d / np.maximum(d - at[c, ab, rb], 0.02 * d)
        )  # the angle at the source, turned into the bend at the terrain point
        u = 1 / np.sqrt(np.maximum(1 - 2 * bend * KRE / d, 1e-4))
    u = np.where(np.isfinite(u), u, 0.0)
    return np.where(d < RB[0], 0.0, np.where(d > RMAX, 99.0, np.minimum(u, 99.0))).astype(np.float32)


def visible(psi, glat, glon, z0_m, lat, lon, alt_m):
    """(cells, rows) bool: aircraft above the terrain horizon seen from each cell (a hard test; see horizon_fraction)."""
    d, ab, rb = _geom(glat, glon, lat, lon)
    tan = (
        np.asarray(alt_m, float)[None, :] / 1000.0
        - np.asarray(z0_m, float)[:, None] / 1000.0
        - d**2 / (2 * KRE)
    ) / d
    lim = psi[np.arange(psi.shape[0])[:, None], ab, rb]
    # nearer than the first stored range there is no terrain in between; beyond the last, nothing is visible
    return ((tan > lim) | (d < RB[0])) & (d <= RMAX)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["fetch"])
    ap.add_argument("--bbox", nargs=4, type=float, required=True, metavar=("S", "N", "W", "E"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--zoom", type=int, default=8)
    ap.add_argument("--step", type=float, default=0.01)
    ap.add_argument("--cache")
    a = ap.parse_args()
    fetch(a.bbox, a.out, a.zoom, a.step, a.cache)
