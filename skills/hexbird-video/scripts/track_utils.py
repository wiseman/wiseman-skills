# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy"]
# ///
"""Reusable Web Mercator, track cleaning, MLAT smoothing, and data.js diff utilities.

Can be imported by a project's film_assets.py / build_film.py, or run directly to compare
two data.js builds track by track:

    uv run "$VIDEO/scripts/track_utils.py" compare OLD_data.js NEW_data.js
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np

EARTH_EQUATORIAL_CIRCUMFERENCE_M = 40075016.686
METERS_PER_NM = 1852.0


def norm_xy(lon, lat):
    """Project (lon, lat) in degrees to normalized Web Mercator [0, 1] x [0, 1]."""
    lon_arr = np.asarray(lon, dtype=float)
    lat_arr = np.asarray(lat, dtype=float)
    mx = (lon_arr + 180.0) / 360.0
    my = (1.0 - np.arcsinh(np.tan(np.radians(lat_arr))) / math.pi) / 2.0
    return mx, my


def inv_norm_xy(mx, my):
    """Inverse of norm_xy: normalized Web Mercator [0, 1] -> (lon, lat) in degrees."""
    mx_arr = np.asarray(mx, dtype=float)
    my_arr = np.asarray(my, dtype=float)
    lon = mx_arr * 360.0 - 180.0
    lat = np.degrees(np.arctan(np.sinh(math.pi * (1.0 - 2.0 * my_arr))))
    return lon, lat


def tfr_radius_norm(radius_nm: float, center_lat: float) -> float:
    """Convert a nautical-mile circle radius at center_lat into normalized Web Mercator units."""
    earth_circ = EARTH_EQUATORIAL_CIRCUMFERENCE_M * math.cos(math.radians(center_lat))
    return (radius_nm * METERS_PER_NM) / earth_circ


def smooth_mlat(t, lat, lon, is_mlat, sigma: float = 10.0, gap_sec: float = 60.0):
    """Gaussian-weighted local linear regression of position against time, for MLAT fixes only.

    MLAT positions jitter along track on unevenly spaced timestamps (3-10 s apart). A local
    linear fit preserves constant-velocity straight flight without lag while averaging jitter
    over roughly +/-2*sigma. Fixes across a gap larger than gap_sec are never mixed, and
    one-sided run endpoints are left untouched rather than extrapolated.
    """
    t = np.asarray(t, dtype=float)
    lat = np.asarray(lat, dtype=float)
    lon = np.asarray(lon, dtype=float)
    is_mlat = np.asarray(is_mlat, dtype=bool)
    out_lat, out_lon = lat.copy(), lon.copy()
    if len(t) < 4 or not is_mlat.any():
        return out_lat, out_lon

    seg = np.concatenate([[0], np.cumsum(np.diff(t) > gap_sec)])
    for i in np.flatnonzero(is_mlat):
        j0 = np.searchsorted(t, t[i] - 3.0 * sigma, "left")
        j1 = np.searchsorted(t, t[i] + 3.0 * sigma, "right")
        idx = np.arange(j0, j1)
        idx = idx[seg[idx] == seg[i]]
        if len(idx) < 4:
            continue
        dt = t[idx] - t[i]
        if dt.min() > -1.0 or dt.max() < 1.0:
            continue  # one-sided window (end of a run): never extrapolate
        w = np.exp(-0.5 * (dt / sigma) ** 2)
        sw = w.sum()
        swt = (w * dt).sum()
        swtt = (w * dt * dt).sum()
        det = sw * swtt - swt * swt
        if det <= 1e-9:
            continue
        for src, dst in ((lat, out_lat), (lon, out_lon)):
            sy = (w * src[idx]).sum()
            sty = (w * dt * src[idx]).sum()
            dst[i] = (swtt * sy - swt * sty) / det
    return out_lat, out_lon


def clean_outliers(t, lat, lon, max_kt: float = 700.0, mlat=None, sigma: float = 10.0):
    """Drop implausible speed spikes (> max_kt over < 900 s), then smooth.

    MLAT fixes receive smooth_mlat (local linear fit against time). Non-MLAT interior fixes
    separated by < 60 s receive a two-pass 0.25/0.5/0.25 binomial pass.
    """
    t = np.asarray(t, dtype=float)
    lat = np.asarray(lat, dtype=float)
    lon = np.asarray(lon, dtype=float)
    if len(t) < 2:
        return t, lat, lon

    kept = [0]
    for i in range(1, len(t)):
        j = kept[-1]
        dt = t[i] - t[j]
        if dt <= 0:
            continue
        dlat_nm = (lat[i] - lat[j]) * 60.0
        dlon_nm = (lon[i] - lon[j]) * 60.0 * math.cos(math.radians(lat[i]))
        dist_nm = math.hypot(dlat_nm, dlon_nm)
        spd_kt = dist_nm / (dt / 3600.0)
        if spd_kt > max_kt and dt < 900.0:
            continue
        kept.append(i)

    m = np.array(kept, dtype=int)
    t, lat, lon = t[m], lat[m].astype(float), lon[m].astype(float)
    is_mlat = np.zeros(len(t), dtype=bool) if mlat is None else np.asarray(mlat, dtype=bool)[m]
    if is_mlat.any():
        lat, lon = smooth_mlat(t, lat, lon, is_mlat, sigma=sigma)

    if len(t) >= 3:
        for _ in range(2):
            slat, slon = lat.copy(), lon.copy()
            for i in range(1, len(t) - 1):
                if is_mlat[i]:
                    continue
                if (t[i] - t[i - 1] < 60.0) and (t[i + 1] - t[i] < 60.0):
                    slat[i] = 0.25 * lat[i - 1] + 0.5 * lat[i] + 0.25 * lat[i + 1]
                    slon[i] = 0.25 * lon[i - 1] + 0.5 * lon[i] + 0.25 * lon[i + 1]
            lat, lon = slat, slon
    return t, lat, lon


def pack_track(
    t,
    lat,
    lon,
    *,
    min_dt: float = 15.0,
    min_dist_deg: float = 0.0004,
    t_min: float | None = None,
    t_max: float | None = None,
    mlat=None,
    max_kt: float = 700.0,
) -> dict[str, list[float]]:
    """Filter, sort, clean, smooth, downsample, and project a track into data.js format."""
    t = np.asarray(t, dtype=float)
    lat = np.asarray(lat, dtype=float)
    lon = np.asarray(lon, dtype=float)
    mask = np.isfinite(t) & np.isfinite(lat) & np.isfinite(lon)
    if t_min is not None:
        mask &= t >= t_min
    if t_max is not None:
        mask &= t <= t_max
    t, lat, lon = t[mask], lat[mask], lon[mask]
    if len(t) == 0:
        return {"t": [], "x": [], "y": []}

    order = np.argsort(t)
    is_mlat = None if mlat is None else np.asarray(mlat, dtype=bool)[mask][order]
    t, lat, lon = clean_outliers(t[order], lat[order], lon[order], max_kt=max_kt, mlat=is_mlat)

    out_t, out_lat, out_lon = [t[0]], [lat[0]], [lon[0]]
    for i in range(1, len(t)):
        dt = t[i] - out_t[-1]
        d = math.hypot(lat[i] - out_lat[-1], lon[i] - out_lon[-1])
        is_last = i == len(t) - 1
        gap_next = (i + 1 < len(t)) and (t[i + 1] - t[i] > 300.0)
        if is_last or gap_next or dt >= min_dt or d >= min_dist_deg * 8.0:
            if dt > 0:
                out_t.append(t[i])
                out_lat.append(lat[i])
                out_lon.append(lon[i])

    mx, my = norm_xy(out_lon, out_lat)
    return {
        "t": [round(float(v), 1) for v in out_t],
        "x": [round(float(v), 7) for v in mx],
        "y": [round(float(v), 7) for v in my],
    }


def film_time(rows: Sequence[Sequence[float]], sim: float) -> float:
    """Return the film timestamp at which a piecewise-linear [film_t, sim] clock reaches sim."""
    for (t0, s0), (t1, s1) in zip(rows, rows[1:]):
        if s0 <= sim <= s1 and s1 > s0:
            return round(t0 + (sim - s0) * (t1 - t0) / (s1 - s0), 2)
    raise ValueError(f"sim={sim} not covered by any increasing segment in rows")


def load_data_js(path: str | Path) -> dict:
    """Parse a `window.FILM = {...};` file into a Python dict."""
    text = Path(path).read_text(encoding="utf-8")
    return json.loads(text[text.index("{") : text.rindex("}") + 1])


def jitter_kt(track: dict, t0: float | None = None, t1: float | None = None) -> float | None:
    """Median absolute fix-to-fix speed change (kt) between consecutive drawn points."""
    t = np.asarray(track["t"], dtype=float)
    lon, lat = inv_norm_xy(track["x"], track["y"])
    if t0 is not None and t1 is not None:
        m = (t >= t0) & (t <= t1)
        t, lat, lon = t[m], lat[m], lon[m]
    if len(t) < 3:
        return None
    d = np.hypot(np.diff(lat) * 60.0, np.diff(lon) * 60.0 * np.cos(np.radians(lat[1:])))
    dt = np.diff(t)
    ok = (dt > 0) & (dt < 60.0)
    adjacent = ok[1:] & ok[:-1]
    speeds = np.divide(d * 3600, dt, out=np.zeros_like(d), where=ok)
    return round(float(np.median(np.abs(np.diff(speeds)[adjacent]))), 1) if adjacent.any() else None


def _at_times(track, times, gap_sec):
    """Only compare fixes or interpolations inside a continuous segment."""
    t = np.asarray(track["t"], dtype=float)
    if not np.all(np.diff(t) > 0):
        raise ValueError("Track times must increase")
    i = np.searchsorted(t, times).clip(1, len(t) - 1)
    valid = np.isin(times, t) | ((times > t[0]) & (times < t[-1]) & (t[i] - t[i - 1] <= gap_sec))
    return valid, *inv_norm_xy(np.interp(times, t, track["x"]), np.interp(times, t, track["y"]))


def max_shift_nm(old_track: dict, new_track: dict, gap_sec: float = 120.0) -> float | None:
    """Sample both sets of vertices, excluding gaps and non-overlapping time ranges."""
    if not len(old_track["t"]) or not len(new_track["t"]):
        return None
    times = np.union1d(old_track["t"], new_track["t"])
    a, loa, la = _at_times(old_track, times, gap_sec)
    b, lob, lb = _at_times(new_track, times, gap_sec)
    if not (a & b).any():
        return None
    dlon = (lob - loa + 180) % 360 - 180
    disp = np.hypot(lb - la, dlon * np.cos(np.radians((la + lb) / 2))) * 60
    return float(disp[a & b].max())


def compare_data_js(
    old_path: str | Path, new_path: str | Path, groups: Iterable[str] = ("tracks", "holds")
) -> list[str]:
    """Compare two data.js files and return human-readable summary lines."""
    old, new = load_data_js(old_path), load_data_js(new_path)
    lines: list[str] = []
    for key in ("plates", "tfrs", "vfr_tracks", "places", "drain"):
        if key in old or key in new:
            lines.append(f"{key} identical: {old.get(key) == new.get(key)}")
    for grp in groups:
        for k in sorted(old.get(grp, {}).keys() - new.get(grp, {}).keys()):
            lines.append(f"{grp}/{k} REMOVED")
        if grp not in new:
            continue
        for k, new_tr in new[grp].items():
            old_tr = old.get(grp, {}).get(k)
            if old_tr is None:
                lines.append(f"{k:12s} NEW ({len(new_tr['t'])} pts, median|dspeed| {jitter_kt(new_tr)} kt)")
                continue
            shift = max_shift_nm(old_tr, new_tr)
            distance = "unavailable (no shared coverage)" if shift is None else f"{shift:.2f} NM"
            lines.append(
                f"{k:12s} pts {len(old_tr['t']):5d}->{len(new_tr['t']):5d}  "
                f"median|dspeed| {jitter_kt(old_tr)}->{jitter_kt(new_tr)} kt  max shift {distance}"
            )
    return lines


def pack_csv(path):
    """Project per-aircraft UTC epoch fixes from CSV into the film track format."""
    fixes = {}
    with Path(path).open(encoding="utf-8", newline="") as source:
        for row in csv.DictReader(source):
            flag = (row.get("mlat") or "0").lower()
            if flag not in ("1", "0", "true", "false") or not row["id"].strip():
                raise ValueError("Each fix needs an aircraft id and a valid MLAT flag")
            fixes.setdefault(row["id"], []).append(
                (float(row["t"]), float(row["lat"]), float(row["lon"]), flag in ("1", "true"))
            )
    if not fixes:
        raise ValueError("No track fixes")
    tracks = {}
    for aircraft, points in fixes.items():
        t, lat, lon, mlat = zip(*points)
        tracks[aircraft] = pack_track(t, lat, lon, mlat=mlat)
    return tracks


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Hexbird video track utilities")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_cmp = sub.add_parser("compare", help="Compare two data.js builds track by track")
    p_cmp.add_argument("old_data", help="Path to baseline data.js")
    p_cmp.add_argument("new_data", help="Path to updated data.js")
    pack = sub.add_parser("pack", help="Project id,t,lat,lon[,mlat] CSV to a new data.js file")
    pack.add_argument("csv")
    pack.add_argument("output", type=Path)
    args = parser.parse_args(argv)
    if args.cmd == "pack":
        data = json.dumps({"tracks": pack_csv(args.csv)}, allow_nan=False)
        with args.output.open("x", encoding="utf-8") as out:
            out.write("window.FILM = " + data + ";\n")

    if args.cmd == "compare":
        for line in compare_data_js(args.old_data, args.new_data):
            print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
