# /// script
# requires-python = ">=3.11"
# ///
"""Label aircraft for GPS-interference source location from ADS-B Exchange snapshot files.

Snapshots: ADSBX-style aircraft.json dumps (bz2), one per ~16 s, named
  <root>/<YYYY-MM-DD>/aircraft-YYYYMMDD-HHMMSS.json.bz2   (or <root>/<YYYY>/<YYYY-MM-DD>/...; "now" in ms or s).
One file per event. There are no blocks and no per-block cohorts: an aircraft that is jammed stays in the data for
as long as it is seen (the per-block cohorts used until 17 Nov 2026 dropped every aircraft already jammed).

Measure (--measure)
  nacp (default)  affected = fresh report (seen < 20 s) with NACp < 6; healthy needs NACp >= 8
  nic             affected = fresh report with NIC < 7 (the threshold Stanford use); healthy needs NIC >= 7
  any             affected = gpsOkBefore present, or fresh report with NACp < 6 or NIC < 5; healthy needs NACp >= 8, NIC >= 6
A healthy row also needs a fresh ADS-B position (type adsb_icao, seen_pos < 10 s) and no gpsOkBefore. Everything else
is censored and counted by reason.

Eligibility (which aircraft count)
  --mode burst (default): the jamming starts inside the window. Aircraft seen >= 3 times in the --lookback seconds
      before --start are eligible if every one of those reports was healthy enough (the old cohort rule), and are left
      out for the whole event otherwise (already degraded, or avionics that always report poor quality). Aircraft that
      arrive later become eligible after 3 healthy rows in a row.
  --mode continuous: the jamming is already on (hours-long jamming). Aircraft become eligible after 3 healthy rows in
      a row at any time in the loaded window, or at once if they are in --ok-set (ok_set.py: aircraft that reported
      good quality somewhere in a longer window).
  Once eligible an aircraft stays eligible.

Positions (all at the snapshot instant; MLAT is never used)
  healthy   the reported ADS-B position
  affected  from the aircraft's own track between its last good ADS-B fix before and first good fix after:
              dr      dead reckoning with the speed and track the aircraft kept reporting, with the miss at the far end
                      spread evenly in time (used when speed/track samples are <= 90 s apart and the miss is small)
              interp  straight line between the two fixes (--interp linear) or a cubic using speed and track at both
                      ends (--interp hermite)
              dr_fwd / extrap   forward from the last good fix (<= 10 min) when there is no later fix
            else censored ("affected, position unknown"). Fixes up to an hour apart are bridged; an aircraft with no
            later fix is followed for 10 minutes. Each affected row carries gap (s between the two fixes), since and until (s from the
            last good fix and to the next),
            dalt (altitude range across the gap, ft), clo (dead-reckoning miss at the far fix, NM) and lag (1 = within --lag-flag s of the aircraft's recovery).
Also written
  transitions   every entry (last healthy row before >= k affected rows) and exit (first healthy row after), with
                position, altitude, vertical rate, and flags for those next to a switch-on or switch-off
  switches      detected switch-on and switch-off times; recovery_lag_s: seconds from a switch-off to each jammed
                aircraft's first healthy row. The switch-off is taken as the last snapshot before the count of affected
                aircraft falls, so the lag is measured from when recoveries begin and is, if anything, too short
  censoring     totals by reason; position: counts by source and the dead-reckoning miss (closure) in NM
Output: <out>/<id>.json, same shape as before (instants -> rows) so the fitters read it.

Examples
  uv run label_snapshots.py --root ~/data/adsbx --date 2026-11-09 --id nov09 --start 170750 --end 172700 \
      --bbox 49 59 -4 12 --out data/
  uv run label_snapshots.py --root snap --date 2023-12-25 --id baltic --start 150000 --end 160000 --mode continuous \
      --ok-set ok_1225.json --bbox 49.5 59.5 8.5 25.5 --out data/
"""

import argparse
import bz2
import calendar
import collections
import functools
import glob
import json
import math
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor


def _load(path):
    with open(path) as fh:
        return json.load(fh)


def _dump(obj, path):
    with open(path, "w") as fh:
        json.dump(obj, fh)


S, N, W, E = 29.0, 44.0, -130.0, -110.0
KEYS = (
    "hex",
    "flight",
    "t",
    "lat",
    "lon",
    "alt_baro",
    "gs",
    "track",
    "type",
    "seen",
    "seen_pos",
    "nac_p",
    "nic",
    "gpsOkBefore",
    "gpsOkLat",
    "gpsOkLon",
)
F = collections.namedtuple("F", "now lat lon alt gs trk typ seen seen_pos nacp nic g")
NARROW = (
    "A318",
    "A319",
    "A320",
    "A321",
    "A19N",
    "A20N",
    "A21N",
    "BCS1",
    "BCS3",
    "B712",
    "B752",
    "B753",
    "E170",
    "E190",
    "E195",
    "E290",
    "E295",
    "E75L",
    "E75S",
    "CRJ2",
    "CRJ7",
    "CRJ9",
    "CRJX",
    "MD82",
    "MD83",
    "MD88",
    "MD90",
    "F100",
    "F70",
    "SU95",
)


def epoch(v):
    return v / 1000 if v and v > 1e11 else v


def file_epoch(path):
    b = os.path.basename(path).split("-")
    d, t = b[1], b[2][:6]
    return calendar.timegm(
        (int(d[:4]), int(d[4:6]), int(d[6:]), int(t[:2]), int(t[2:4]), int(t[4:]), 0, 0, 0)
    )


def type_class(t):
    """narrow (single-aisle jet airliners), wide (twin-aisle), other."""
    t = (t or "").upper()
    if t in NARROW or t[:3] in ("B73", "B37", "B38", "B39"):
        return "narrow"
    if t[:3] in (
        "A30",
        "A31",
        "A33",
        "A34",
        "A35",
        "A38",
        "B74",
        "B76",
        "B77",
        "B78",
        "MD1",
        "IL9",
        "A12",
    ) or t in ("B748", "A3ST"):
        return "wide"
    return "other"


def load(path, bbox=None):
    """One snapshot -> (HHMMSS, now, [dict per aircraft in the bbox]). Reads the key `ac` or `aircraft`."""
    s, n, w, e = bbox or (S, N, W, E)
    try:
        with bz2.open(path, "rt") as fh:
            d = json.load(fh)
    except Exception:
        return None
    now = epoch(d.get("now")) or file_epoch(path)
    rows = []
    for a in d.get("ac") or d.get("aircraft") or []:
        la = a.get("lat")
        lo = a.get("lon")
        # where the aircraft is, for the bbox: its last good GPS position if it has lost GPS (its current one may be MLAT and wrong)
        ref = (a.get("gpsOkLat"), a.get("gpsOkLon")) if a.get("gpsOkLat") is not None else (la, lo)
        if ref[0] is None or ref[1] is None or not (s <= ref[0] <= n and w <= ref[1] <= e):
            continue
        rows.append({k: a.get(k) for k in KEYS})
    return os.path.basename(path).split("-")[2][:6], now, rows


def snapshot_files(root, t0, t1):
    """Snapshot files with a file-name time in [t0, t1] (epoch s), from <root>/<date>/ or <root>/<year>/<date>/."""
    out = []
    for day in range(int(t0 // 86400), int(t1 // 86400) + 1):
        d = time.strftime("%Y-%m-%d", time.gmtime(day * 86400))
        for pat in (os.path.join(root, d, "*.bz2"), os.path.join(root, d[:4], d, "*.bz2")):
            fs = glob.glob(pat)
            if fs:
                out += fs
                break
    out = [(file_epoch(f), f) for f in out]
    return [f for t, f in sorted(out) if t0 <= t <= t1]


def load_window(root, t0, t1, bbox, workers=8, every=1):
    files = snapshot_files(root, t0, t1)[::every]
    if not files:
        sys.exit(
            f"no snapshot files between {time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(t0))} and "
            f"{time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(t1))} under {root}"
        )
    fn = functools.partial(load, bbox=tuple(bbox))
    if workers > 1 and len(files) > 16:
        with ProcessPoolExecutor(workers) as ex:
            snaps = list(ex.map(fn, files, chunksize=4))
    else:
        snaps = [fn(f) for f in files]
    return sorted((x for x in snaps if x), key=lambda x: x[1])


def fresh_pos(s):
    return s.lat is not None and s.seen_pos is not None and s.seen_pos < 10


def quality(s, measure):
    """'bad' (affected), 'good' (healthy, with a usable ADS-B position), or the reason the sample is censored."""
    fresh = s.seen is not None and s.seen < 20
    if measure == "nacp":
        bad = fresh and s.nacp is not None and s.nacp < 6
    elif measure == "nic":
        bad = fresh and s.nic is not None and s.nic < 7
    else:
        bad = s.g is not None or (
            fresh and ((s.nacp is not None and s.nacp < 6) or (s.nic is not None and s.nic < 5))
        )
    if bad:
        return "bad"
    if not fresh:
        return "not fresh"
    if measure == "nic":
        if s.nic is None:
            return "quality missing"
    else:
        if s.nacp is None:
            return "quality missing"
        if s.nacp < 8:
            return "NACp 6-7"
        if measure == "any" and (s.nic is None or s.nic < 6):
            return "NIC below 6"
    if s.g is not None:
        return "gpsOkBefore set, quality not low"
    if s.lat is None:
        return "no position"
    if not fresh_pos(s):
        return "stale position"
    if s.typ != "adsb_icao":
        return "not an ADS-B position"
    return "good"


def pre_ok(s, measure):
    """The old cohort rule for the lookback window: quality fine, whether or not the position is fresh."""
    if s.g is not None:
        return False
    if measure == "nic":
        return s.nic is not None and s.nic >= 7
    return s.nacp is not None and s.nacp >= 8 and (measure != "any" or (s.nic is not None and s.nic >= 6))


def good_fix(r):
    """Old dict-row test, kept for scripts that import it."""
    sp = r["seen_pos"]
    return (
        (r["type"] or "") == "adsb_icao"
        and r["lat"] is not None
        and sp is not None
        and sp < 10
        and r["gpsOkBefore"] is None
        and (r["nac_p"] or 0) >= 8
        and (r["nic"] or 0) >= 6
    )


def dead_reckon(lat, lon, gs, trk, secs):
    if gs is None or trk is None:
        return lat, lon
    d = gs * secs / 3600 / 60  # degrees of arc
    return (
        lat + d * math.cos(math.radians(trk)),
        lon + d * math.sin(math.radians(trk)) / max(0.2, math.cos(math.radians(lat))),
    )


def nm_between(a, b, c, d):
    p1, p2 = math.radians(a), math.radians(c)
    dl = math.radians(d - b)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 3440.065 * math.asin(math.sqrt(min(1, h)))


def _vel(gs, trk):
    """East, north speed in NM/s."""
    return gs / 3600 * math.sin(math.radians(trk)), gs / 3600 * math.cos(math.radians(trk))


def _to_ll(lat0, lon0, e, n):
    return lat0 + n / 60, lon0 + e / 60 / max(0.2, math.cos(math.radians(lat0 + n / 120)))


def _enu(lat0, lon0, lat, lon):
    return (lon - lon0) * 60 * math.cos(math.radians((lat0 + lat) / 2)), (lat - lat0) * 60


def dr_path(f0, f1, vel, max_step=90):
    """Dead-reckoned path from fix f0 towards f1 using velocity samples [(t, gs, trk)] with t0 < t < t1.
    Returns (times, east, north, closure_nm) with the far-end miss NOT yet removed, or None if the samples leave a hole
    longer than max_step s. f1 may be None (forward only; closure None)."""
    t0, la0, lo0, gs0, tr0 = f0[:5]
    t1 = f1[0] if f1 else None
    pts = [(t0, gs0, tr0)] if gs0 is not None and tr0 is not None else []
    pts += [v for v in vel if v[0] > t0 and (t1 is None or v[0] < t1)]
    if f1 and f1[3] is not None and f1[4] is not None:
        pts.append((t1, f1[3], f1[4]))
    if len(pts) < 2 or pts[0][0] > t0 + max_step:
        return None
    T, Ee, Nn = [t0], [0.0], [0.0]
    e = n = 0.0
    pt = t0
    pv = _vel(pts[0][1], pts[0][2])
    for t, gs, trk in pts:
        if t <= pt:
            pv = _vel(gs, trk)
            continue
        if t - pt > max_step:
            return None
        v = _vel(gs, trk)
        dt = t - pt
        e += (pv[0] + v[0]) / 2 * dt
        n += (pv[1] + v[1]) / 2 * dt
        T.append(t)
        Ee.append(e)
        Nn.append(n)
        pt, pv = t, v
    if f1:
        if t1 - pt > max_step:
            return None
        if t1 > pt:
            e += pv[0] * (t1 - pt)
            n += pv[1] * (t1 - pt)
            T.append(t1)
            Ee.append(e)
            Nn.append(n)
        fe, fn = _enu(la0, lo0, f1[1], f1[2])
        return T, Ee, Nn, (fe - e, fn - n)
    return T, Ee, Nn, None


def _at(T, X, t):
    if t <= T[0]:
        return X[0]
    for i in range(1, len(T)):
        if t <= T[i]:
            f = (t - T[i - 1]) / (T[i] - T[i - 1]) if T[i] > T[i - 1] else 0
            return X[i - 1] + f * (X[i] - X[i - 1])
    return X[-1]


def hermite(f0, f1, now):
    t0, la0, lo0, gs0, tr0 = f0[:5]
    t1, la1, lo1, gs1, tr1 = f1[:5]
    T = t1 - t0
    s = (now - t0) / T
    pe, pn = _enu(la0, lo0, la1, lo1)
    if None in (gs0, tr0, gs1, tr1):
        return _to_ll(la0, lo0, s * pe, s * pn)
    v0 = _vel(gs0, tr0)
    v1 = _vel(gs1, tr1)
    h10 = s**3 - 2 * s**2 + s
    h01 = -2 * s**3 + 3 * s**2
    h11 = s**3 - s**2
    return _to_ll(
        la0, lo0, h10 * T * v0[0] + h01 * pe + h11 * T * v1[0], h10 * T * v0[1] + h01 * pn + h11 * T * v1[1]
    )


def track_position(fixes, now, max_gap=1500, max_extrap=600):
    """Straight-line ADS-B-only position (the method used until 17 Nov 2026; kept for comparison).
    fixes: [(t, lat, lon, gs, track)]. Returns ((lat, lon), 'interp' | 'extrap') or (None, None)."""
    before = [f for f in fixes if f[0] <= now]
    after = [f for f in fixes if f[0] > now]
    if before and after and after[0][0] - before[-1][0] <= max_gap:
        (t0, a0, o0), (t1, a1, o1) = before[-1][:3], after[0][:3]
        f = (now - t0) / (t1 - t0)
        return (a0 + f * (a1 - a0), o0 + f * (o1 - o0)), "interp"
    if (
        before
        and now - before[-1][0] <= max_extrap
        and before[-1][3] is not None
        and before[-1][4] is not None
    ):
        t0, a0, o0, gs, trk = before[-1][:5]
        return dead_reckon(a0, o0, gs, trk, now - t0), "extrap"
    return None, None


class Positioner:
    """Positions of one aircraft while it has no good ADS-B fix. fixes: [(t, lat, lon, gs, trk)] sorted; vel: [(t, gs, trk)]."""

    def __init__(self, fixes, vel, method="dr", max_gap=3600, max_extrap=600, max_closure=(5.0, 0.10)):
        self.fixes, self.vel, self.method, self.max_gap, self.max_extrap, self.max_closure = (
            fixes,
            vel,
            method,
            max_gap,
            max_extrap,
            max_closure,
        )
        self.ft = [f[0] for f in fixes]
        self.cache = {}

    def bracket(self, now):
        import bisect

        i = bisect.bisect_right(self.ft, now)
        return (self.fixes[i - 1] if i else None), (self.fixes[i] if i < len(self.fixes) else None)

    def at(self, now):
        """-> (lat, lon), src, gap_s, closure_nm (None unless dead reckoning was tried) or (None, None, None, None)."""
        f0, f1 = self.bracket(now)
        if f0 is None:
            return None, None, None, None
        if f1 is not None and f1[0] - f0[0] <= self.max_gap:
            gap = f1[0] - f0[0]
            key = (f0[0], f1[0])
            clo = None
            if self.method == "dr":
                if key not in self.cache:
                    self.cache[key] = dr_path(f0, f1, self.vel)
                p = self.cache[key]
                if p:
                    T, Ee, Nn, (ce, cn) = p
                    clo = math.hypot(ce, cn)
                    length = sum(math.hypot(Ee[i] - Ee[i - 1], Nn[i] - Nn[i - 1]) for i in range(1, len(T)))
                    if clo <= max(self.max_closure[0], self.max_closure[1] * length):
                        s = (now - f0[0]) / gap
                        return (
                            _to_ll(f0[1], f0[2], _at(T, Ee, now) + s * ce, _at(T, Nn, now) + s * cn),
                            "dr",
                            gap,
                            clo,
                        )
            if self.method in ("dr", "hermite"):
                return hermite(f0, f1, now), "interp", gap, clo
            s = (now - f0[0]) / gap
            return (f0[1] + s * (f1[1] - f0[1]), f0[2] + s * (f1[2] - f0[2])), "interp", gap, clo
        if now - f0[0] <= self.max_extrap:
            if self.method == "dr":
                key = (f0[0], None)
                if key not in self.cache:
                    self.cache[key] = dr_path(
                        f0, None, [v for v in self.vel if v[0] <= f0[0] + self.max_extrap]
                    )
                p = self.cache[key]
                if p and p[0][-1] >= now - 90:
                    T, Ee, Nn, _ = p
                    ex = max(
                        0.0, now - T[-1]
                    )  # beyond the last speed/track sample: carry on at the last velocity
                    ve = (Ee[-1] - Ee[-2]) / (T[-1] - T[-2]) if len(T) > 1 else 0.0
                    vn = (Nn[-1] - Nn[-2]) / (T[-1] - T[-2]) if len(T) > 1 else 0.0
                    return (
                        _to_ll(f0[1], f0[2], _at(T, Ee, now) + ve * ex, _at(T, Nn, now) + vn * ex),
                        "dr_fwd",
                        now - f0[0],
                        None,
                    )
            if f0[3] is not None and f0[4] is not None:
                return dead_reckon(f0[1], f0[2], f0[3], f0[4], now - f0[0]), "extrap", now - f0[0], None
        return None, None, None, None


def hhmmss(date, s):
    """'HHMMSS' or 'HHMM' on date (YYYY-MM-DD), or 'YYYYMMDD-HHMMSS' -> epoch seconds."""
    if "-" in s:
        d, s = s.split("-")
        date = f"{d[:4]}-{d[4:6]}-{d[6:]}"
    s = s.ljust(6, "0")
    y, m, dd = map(int, date.split("-"))
    return calendar.timegm((y, m, dd, int(s[:2]), int(s[2:4]), int(s[4:6]), 0, 0, 0))


def runs_of(states, max_step=40):
    """states: [(t, y, idx)] with y in (0, 1) -> runs [{'y', 'pts': [(t, idx)]}], broken where labelled samples are > max_step s apart."""
    runs = []
    for t, y, i in states:
        if runs and runs[-1]["y"] == y and t - runs[-1]["pts"][-1][0] <= max_step:
            runs[-1]["pts"].append((t, i))
        else:
            runs.append({"y": y, "pts": [(t, i)]})
    return runs


def transitions_of(samples, q, k=3, max_step=40, min_alt=0):
    """Stable entries and exits of one aircraft. samples: [F]; q: quality per sample. Returns [dict] (no flags yet)."""
    st = [(s.now, 1 if q[i] == "bad" else 0, i) for i, s in enumerate(samples) if q[i] in ("bad", "good")]
    out = []
    runs = runs_of(st, max_step)
    for a, b in zip(runs, runs[1:]):
        ta, tb = a["pts"][-1][0], b["pts"][0][0]
        if a["y"] == b["y"] or tb - ta > 60 or len(a["pts"]) < k or len(b["pts"]) < k:
            continue
        entry = a["y"] == 0
        i = a["pts"][-1][1] if entry else b["pts"][0][1]
        s = samples[i]
        if not isinstance(s.alt, (int, float)) or s.alt < min_alt:
            continue
        w = [x for x in samples[max(0, i - 4) : i + 5] if isinstance(x.alt, (int, float))]
        rate = (
            (w[-1].alt - w[0].alt) / max((w[-1].now - w[0].now) / 60, 1e-6)
            if len(w) >= 2 and w[-1].now > w[0].now
            else 0.0
        )
        out.append(
            {
                "kind": "entry" if entry else "exit",
                "t": round(s.now, 1),
                "t_switch": round((ta + tb) / 2, 1),
                "lat": round(s.lat, 4),
                "lon": round(s.lon, 4),
                "alt": s.alt,
                "rate_fpm": round(rate),
                "gs": s.gs,
                "track": s.trk,
                "n_before": len(a["pts"]),
                "n_after": len(b["pts"]),
            }
        )
    return out


def find_switches(times, counts, window=90, min_level=6):
    """Switch-offs and switch-ons from the count of affected aircraft per snapshot.
    Switch-off: the count falls to half its level of the previous 3 minutes within `window` s; its time is the last snapshot
    still at >= 80% of that level. Switch-on is the mirror image; its time is the first snapshot at >= 80% of the level of
    the following 3 minutes. Returns {'on': [t], 'off': [t]}."""
    import bisect
    import statistics

    def offs(T, C):
        out = []
        i = 0
        while i < len(T):
            ref = statistics.median(C[bisect.bisect_left(T, T[i] - 180) : i + 1])
            if ref >= min_level and C[i] >= 0.8 * ref:
                j = next(
                    (j for j in range(i + 1, bisect.bisect_right(T, T[i] + window)) if C[j] <= 0.5 * ref),
                    None,
                )
                if j is not None:
                    k = max(m for m in range(i, j) if C[m] >= 0.8 * ref)
                    out.append(T[k])
                    i = j
                    continue
            i += 1
        return out

    off = offs(times, counts)
    tr = [-t for t in reversed(times)]
    on = sorted(-t for t in offs(tr, list(reversed(counts))))
    return {"on": on, "off": off}


def build(
    root,
    date,
    bid,
    start,
    end,
    bbox,
    out,
    min_alt=8000,
    measure="nacp",
    mode="burst",
    lookback=720,
    post=600,
    ok_set=None,
    every=1,
    interp="dr",
    k=3,
    lag_flag=None,
    workers=8,
):
    t_start, t_end = hhmmss(date, start), hhmmss(date, end)
    if t_end <= t_start:
        t_end += 86400
    snaps = load_window(root, t_start - lookback, t_end + post, bbox, workers, every)
    ok = set(_load(ok_set)["ok_nic" if measure == "nic" else "ok_nacp"]) if ok_set else None
    series = collections.defaultdict(list)
    info = {}
    for ts, now, rows in snaps:
        for r in rows:
            alt = r["alt_baro"]
            series[r["hex"]].append(
                F(
                    now,
                    r["lat"],
                    r["lon"],
                    alt if isinstance(alt, (int, float)) else None,
                    r["gs"],
                    r["track"],
                    r["type"] or "",
                    r["seen"],
                    r["seen_pos"],
                    r["nac_p"],
                    r["nic"],
                    epoch(r["gpsOkBefore"]),
                )
            )
            if r["flight"] or r["t"] or r["hex"] not in info:
                o = info.get(r["hex"], ("", ""))
                info[r["hex"]] = ((r["flight"] or "").strip() or o[0], r["t"] or o[1])
    snap_ts = [(ts, now) for ts, now, _ in snaps]
    del snaps
    # pass 1: per-aircraft quality, eligibility, fixes, transitions
    ac = {}
    n_chronic = 0
    for hx, ss in series.items():
        q = [quality(s, measure) for s in ss]
        pre = [s for s in ss if s.now < t_start]
        elig = None
        if mode == "burst" and len(pre) >= 3:
            if all(pre_ok(s, measure) for s in pre):
                elig = t_start
            else:
                n_chronic += 1
                continue
        elif mode == "continuous" and ok is not None and hx in ok:
            elig = ss[0].now
        if elig is None:
            run = 0
            for s, qq in zip(ss, q):
                run = run + 1 if qq == "good" else 0
                if run >= 3:
                    elig = s.now
                    break
            if elig is None:
                continue
        fixes = [(s.now - s.seen_pos, s.lat, s.lon, s.gs, s.trk) for s, qq in zip(ss, q) if qq == "good"]
        vel = [
            (s.now - s.seen, s.gs, s.trk)
            for s in ss
            if s.gs is not None and s.trk is not None and s.seen is not None and s.seen < 20
        ]
        i0 = next((i for i, s in enumerate(ss) if s.now >= elig - 1e-6), None)
        if i0 is None:
            continue
        tr = transitions_of(ss[i0:], q[i0:], k)
        goods = [s.now for s, qq in zip(ss, q) if qq == "good"]
        ac[hx] = {
            "ss": ss,
            "q": q,
            "elig": elig,
            "pos": Positioner(sorted(fixes), sorted(vel), interp),
            "tr": tr,
            "goods": goods,
        }
    # switches and recovery lag
    times = [now for _, now in snap_ts]
    tindex = {round(now, 3): i for i, now in enumerate(times)}
    counts = [0] * len(times)
    for a in ac.values():
        for s, qq in zip(a["ss"], a["q"]):
            if qq == "bad" and s.now >= a["elig"] and s.alt is not None and s.alt >= min_alt:
                counts[tindex[round(s.now, 3)]] += 1
    sw = find_switches(times, counts)
    import bisect

    lags = []
    never = 0
    for t_off in sw["off"]:
        for a in ac.values():
            i = bisect.bisect_right([s.now for s in a["ss"]], t_off + 1e-3) - 1
            if (
                i < 0
                or a["q"][i] != "bad"
                or abs(a["ss"][i].now - t_off) > 1
                or a["ss"][i].alt is None
                or a["ss"][i].alt < min_alt
            ):
                continue
            j = bisect.bisect_right(a["goods"], t_off)
            if j < len(a["goods"]) and a["goods"][j] - t_off <= 900:
                lags.append(round(a["goods"][j] - t_off, 1))
            else:
                never += 1
    qt = lambda v, p: sorted(v)[int(p * (len(v) - 1))]
    lag_stats = {"n": len(lags), "not_recovered_in_15_min": never}
    if lags:
        lag_stats.update(
            {"q50": qt(lags, 0.5), "q75": qt(lags, 0.75), "q90": qt(lags, 0.9), "max": max(lags)}
        )
    if lags:
        lag_stats["values"] = sorted(lags)[:: max(1, len(lags) // 200)]
    L = lag_flag if lag_flag is not None else (lag_stats["q50"] if len(lags) >= 10 else 35.0)
    # pass 2: rows
    inst = {
        round(now, 3): {"ts": ts, "now": now, "rows": [], "cen": collections.Counter()}
        for ts, now in snap_ts
        if t_start <= now <= t_end
    }
    src_n = collections.Counter()
    closures = {}
    trans = []
    cens_tot = collections.Counter()
    for hx, a in ac.items():
        cs, typ = info.get(hx, ("", ""))
        cls = type_class(typ)
        for t in a["tr"]:
            if not (t_start - 1 <= t["t"] <= t_end + post):
                continue
            t = dict(t, hex=hx, cs=cs, type=typ, cls=cls)
            t["near_on"] = (
                int(any(-90 <= t["t_switch"] - x <= 60 for x in sw["on"])) if t["kind"] == "entry" else 0
            )
            t["near_off"] = (
                int(any(-30 <= t["t_switch"] - x <= 300 for x in sw["off"])) if t["kind"] == "exit" else 0
            )
            trans.append(t)
        for s, qq in zip(a["ss"], a["q"]):
            if s.now < a["elig"] - 1e-6:
                continue
            I = inst.get(round(s.now, 3))
            if I is None or s.alt is None or s.alt < min_alt:
                continue
            if qq == "bad":
                pos, src, gap, clo = a["pos"].at(s.now)
                if pos is None:
                    I["cen"]["affected, position unknown"] += 1
                    continue
                f0, f1 = a["pos"].bracket(s.now)
                alts = [
                    x.alt
                    for x in a["ss"]
                    if x.alt is not None and f0[0] - 20 <= x.now <= (f1[0] if f1 else s.now) + 20
                ]
                j = bisect.bisect_right(a["goods"], s.now)
                lag = int(j < len(a["goods"]) and a["goods"][j] - s.now <= L)
                if clo is not None:
                    closures[(hx, round(f0[0]))] = clo
                src_n[src] += 1
                row = {
                    "y": 1,
                    "src": src,
                    "gap": round(gap),
                    "dalt": round(max(alts) - min(alts)) if alts else 0,
                    "lag": lag,
                    "since": round(s.now - f0[0]),
                    "until": round(f1[0] - s.now) if f1 else None,
                    "clo": None if clo is None else round(clo, 1),
                }
            elif qq == "good":
                pos = (s.lat, s.lon)
                row = {"y": 0, "src": "adsb"}
            else:
                I["cen"][qq] += 1
                continue
            trk = s.trk if s.trk is not None else -1
            row.update(
                {
                    "hex": hx,
                    "cs": cs,
                    "type": typ,
                    "cls": cls,
                    "lat": round(pos[0], 4),
                    "lon": round(pos[1], 4),
                    "alt": s.alt,
                    "cl": f"{round(pos[0])}:{round(pos[1])}:{int(trk // 45) if trk >= 0 else 'x'}",
                }
            )
            I["rows"].append(row)
    instants = []
    for key in sorted(inst):
        I = inst[key]
        cens_tot.update(I["cen"])
        instants.append(
            {
                "ts": I["ts"],
                "now": I["now"],
                "n": len(I["rows"]),
                "affected": sum(r["y"] for r in I["rows"]),
                "censored": dict(I["cen"]),
                "rows": I["rows"],
            }
        )
    if not instants:
        sys.exit("no snapshots inside the event window")
    peak = max(instants, key=lambda x: x["affected"])
    cl = sorted(closures.values())
    res = {
        "burst": bid,
        "day": date,
        "measure": measure,
        "mode": mode,
        "window": [t_start, t_end],
        "lookback": lookback,
        "post": post,
        "every": every,
        "interp": interp,
        "cohort": len(ac),
        "left_out_degraded_before_start": n_chronic,
        "peak_ts": peak["ts"],
        "switches": sw,
        "recovery_lag_s": lag_stats,
        "lag_flag_s": L,
        "censoring": dict(cens_tot),
        "position": {
            "by_src": dict(src_n),
            "dr_closure_nm": (
                {
                    "n": len(cl),
                    "q50": round(qt(cl, 0.5), 2),
                    "q90": round(qt(cl, 0.9), 2),
                    "max": round(cl[-1], 2),
                }
                if cl
                else None
            ),
        },
        "transitions": sorted(trans, key=lambda t: t["t"]),
        "instants": instants,
    }
    os.makedirs(out, exist_ok=True)
    fn = os.path.join(out, f"{bid}.json")
    _dump(res, fn)
    n_rows = sum(x["n"] for x in instants)
    n_aff = sum(x["affected"] for x in instants)
    print(
        json.dumps(
            {
                "file": fn,
                "eligible_aircraft": len(ac),
                "left_out_degraded_before_start": n_chronic,
                "instants": len(instants),
                "rows": n_rows,
                "affected_rows": n_aff,
                "affected_aircraft": len({r["hex"] for x in instants for r in x["rows"] if r["y"]}),
                "peak": [peak["ts"], peak["affected"], peak["n"]],
                "censored_share": round(sum(cens_tot.values()) / max(1, n_rows + sum(cens_tot.values())), 3),
                "censoring": dict(cens_tot),
                "position": res["position"],
                "switches": {
                    kk: [time.strftime("%H:%M:%S", time.gmtime(t)) for t in v] for kk, v in sw.items()
                },
                "recovery_lag_s": {kk: v for kk, v in lag_stats.items() if kk != "values"},
                "lag_flag_s": L,
                "transitions": dict(
                    collections.Counter(
                        t["kind"] + (" at switch" if t["near_on"] or t["near_off"] else "") for t in trans
                    )
                ),
            },
            indent=1,
        )
    )
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--root", required=True, help="snapshot root directory containing YYYY-MM-DD subdirectories"
    )
    ap.add_argument("--date", required=True)
    ap.add_argument("--id", required=True, help="event identifier (output file name)")
    ap.add_argument(
        "--start", required=True, metavar="HHMMSS", help="start of the event window (UTC, on --date)"
    )
    ap.add_argument(
        "--end",
        required=True,
        metavar="HHMMSS",
        help="end of the event window (next day if earlier than --start)",
    )
    ap.add_argument(
        "--lookback", type=float, default=720, help="seconds read before --start (eligibility; default 720)"
    )
    ap.add_argument(
        "--post-s",
        type=float,
        default=600,
        help="seconds read after --end (later good fixes, recovery lag; default 600)",
    )
    ap.add_argument("--measure", choices=["nacp", "nic", "any"], default="nacp")
    ap.add_argument("--mode", choices=["burst", "continuous"], default="burst")
    ap.add_argument(
        "--ok-set",
        help="ok_set.py output (continuous mode): these aircraft are eligible from their first sample",
    )
    ap.add_argument(
        "--bbox",
        nargs=4,
        type=float,
        default=[29, 44, -130, -110],
        metavar=("S", "N", "W", "E"),
        help="area to keep aircraft from (much larger than the affected area, so unaffected aircraft count)",
    )
    ap.add_argument("--min-alt", type=float, default=8000)
    ap.add_argument("--every", type=int, default=1, help="use every Nth snapshot (long windows)")
    ap.add_argument(
        "--interp",
        choices=["dr", "hermite", "linear"],
        default="dr",
        help="how affected aircraft are placed between good fixes",
    )
    ap.add_argument("--k", type=int, default=3, help="samples needed either side of an entry or exit")
    ap.add_argument(
        "--lag-flag",
        type=float,
        help="flag affected rows this many s before a recovery (default: measured median lag, else 35)",
    )
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--out", default=".")
    a = ap.parse_args()
    build(
        os.path.expanduser(a.root),
        a.date,
        a.id,
        a.start,
        a.end,
        a.bbox,
        a.out,
        a.min_alt,
        a.measure,
        a.mode,
        a.lookback,
        a.post_s,
        a.ok_set,
        a.every,
        a.interp,
        a.k,
        a.lag_flag,
        a.workers,
    )


if __name__ == "__main__":
    main()
