# /// script
# requires-python = ">=3.11"
# ///
"""Hold-out test of how well label_snapshots.py places an aircraft that has no good ADS-B fix.

For aircraft that stayed healthy through the window, hide their fixes for a gap (several lengths, several start times),
place them inside the gap with each method (dr, hermite, linear), and compare with the fixes that were hidden. The
speed and track samples inside the gap are kept, as they are for a jammed aircraft (which keeps reporting them from its
inertial system or Mode S replies); for healthy aircraft they come from GPS, so the dr result is the best case. Compare
the hold-out's dead-reckoning miss ("closure") with the miss on the really jammed aircraft (label_snapshots.py prints
it): if the jammed aircraft miss by more, their positions are worse than this table says.

Writes a JSON table used by source_fit.py to add position error to simulated events:
  errors[method][gap bin][phase] = sorted sample of errors in NM (phase: level = altitude range < 1,500 ft, else vert)
  and for dr, errors_by_closure[closure bin] = sorted sample of errors in NM.

usage: uv run position_holdout.py --root SNAP --date 2026-11-09 --start 165500 --end 173600 --bbox 49 59 -4 12 --out fit/nov09_holdout.json
"""

import label_snapshots as L
import argparse
import collections
import json
import os
import random


def _load(path):
    with open(path) as fh:
        return json.load(fh)


def _dump(obj, path):
    with open(path, "w") as fh:
        json.dump(obj, fh)


GAPS = (180, 360, 720, 1080, 1440)
CLO_BINS = (1, 3, 8, 1e9)


def gap_bin(g):
    return next(b for b in GAPS if g <= b * 1.25) if g <= GAPS[-1] * 1.25 else GAPS[-1]


def clo_bin(c):
    return next(b for b in CLO_BINS if c <= b)


def run(root, date, start, end, bbox, measure="nacp", workers=8, every=1, max_aircraft=1500, seed=1):
    t0, t1 = L.hhmmss(date, start), L.hhmmss(date, end)
    if t1 <= t0:
        t1 += 86400
    snaps = L.load_window(root, t0, t1, bbox, workers, every)
    series = collections.defaultdict(list)
    for ts, now, rows in snaps:
        for r in rows:
            alt = r["alt_baro"]
            series[r["hex"]].append(
                L.F(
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
                    L.epoch(r["gpsOkBefore"]),
                )
            )
    rng = random.Random(seed)
    hexes = sorted(series)
    rng.shuffle(hexes)
    err = {
        m: collections.defaultdict(lambda: collections.defaultdict(list)) for m in ("dr", "hermite", "linear")
    }
    by_clo = collections.defaultdict(list)
    closures = collections.defaultdict(list)
    used = collections.Counter()
    n_ac = 0
    for hx in hexes:
        ss = series[hx]
        q = [L.quality(s, measure) for s in ss]
        if "bad" in q or q.count("good") < 30 or any(s.g is not None for s in ss):
            continue
        fixes = sorted(
            (s.now - s.seen_pos, s.lat, s.lon, s.gs, s.trk, s.alt) for s, qq in zip(ss, q) if qq == "good"
        )
        vel = sorted(
            (s.now - s.seen, s.gs, s.trk)
            for s in ss
            if s.gs is not None and s.trk is not None and s.seen is not None and s.seen < 20
        )
        n_ac += 1
        if n_ac > max_aircraft:
            break
        for gap in GAPS:
            for _ in range(2):
                lo = rng.uniform(fixes[0][0] + 30, max(fixes[0][0] + 31, fixes[-1][0] - gap - 30))
                hi = lo + gap
                if hi > fixes[-1][0] - 30:
                    continue
                kept = [f[:5] for f in fixes if f[0] <= lo or f[0] >= hi]
                hidden = [f for f in fixes if lo < f[0] < hi]
                if len(hidden) < 3:
                    continue
                alts = [f[5] for f in fixes if lo - 20 <= f[0] <= hi + 20 and f[5] is not None]
                phase = "level" if alts and max(alts) - min(alts) < 1500 else "vert"
                for frac in (0.25, 0.5, 0.75):
                    tgt = lo + frac * gap
                    tr = min(hidden, key=lambda f: abs(f[0] - tgt))
                    if abs(tr[0] - tgt) > 20:
                        continue
                    for m in err:
                        pos, src, g, clo = L.Positioner(kept, vel, m).at(tr[0])
                        if pos is None or src not in ("dr", "interp"):
                            continue
                        e = L.nm_between(pos[0], pos[1], tr[1], tr[2])
                        err[m][gap][phase].append(e)
                        if m == "dr":
                            used[src] += 1
                            if src == "dr":
                                by_clo[clo_bin(clo)].append(e)
                            if frac == 0.5 and clo is not None:
                                closures[gap].append(clo)
    q = lambda v, p: sorted(v)[int(p * (len(v) - 1))]
    table = []
    for m in err:
        for gap in GAPS:
            for phase in ("level", "vert"):
                v = err[m][gap][phase]
                if len(v) >= 10:
                    table.append((m, gap, phase, len(v), q(v, 0.5), q(v, 0.9), q(v, 0.99)))
    samp = lambda v: [round(x, 2) for x in sorted(rng.sample(v, min(len(v), 400)))]
    out = {
        "date": date,
        "window": [start, end],
        "bbox": bbox,
        "aircraft": min(n_ac, max_aircraft),
        "table": [
            dict(
                zip(
                    ("method", "gap_s", "phase", "n", "q50", "q90", "q99"),
                    [r[0], r[1], r[2], r[3], round(r[4], 2), round(r[5], 2), round(r[6], 2)],
                )
            )
            for r in table
        ],
        "dr_used": dict(used),
        "holdout_dr_closure_nm": {
            str(g): {"n": len(v), "q50": round(q(v, 0.5), 2), "q90": round(q(v, 0.9), 2)}
            for g, v in closures.items()
            if v
        },
        "errors": {
            m: {str(g): {ph: samp(v) for ph, v in d.items() if len(v) >= 10} for g, d in err[m].items()}
            for m in err
        },
        "errors_by_closure": {str(b): samp(v) for b, v in by_clo.items() if len(v) >= 10},
    }
    return out, table


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for k in ("root", "date", "start", "end", "out"):
        ap.add_argument("--" + k, required=True)
    ap.add_argument("--bbox", nargs=4, type=float, required=True)
    ap.add_argument("--measure", default="nacp")
    ap.add_argument("--every", type=int, default=1)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--max-aircraft", type=int, default=1500)
    a = ap.parse_args()
    out, table = run(
        os.path.expanduser(a.root),
        a.date,
        a.start,
        a.end,
        a.bbox,
        a.measure,
        a.workers,
        a.every,
        a.max_aircraft,
    )
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    _dump(out, a.out)
    print(
        f"aircraft {out['aircraft']}; dr rows placed by: {out['dr_used']}; hold-out dr closure by gap: {out['holdout_dr_closure_nm']}"
    )
    print(f"{'method':8} {'gap':>5} {'phase':6} {'n':>6} {'median':>7} {'p90':>6} {'p99':>6}  (NM)")
    for m, g, ph, n, a50, a90, a99 in table:
        print(f"{m:8} {g // 60:>3}min {ph:6} {n:>6} {a50:>7.2f} {a90:>6.2f} {a99:>6.2f}")
    print(
        "dr error by closure bin (NM):",
        {
            b: (len(v), v[len(v) // 2], v[int(0.9 * (len(v) - 1))])
            for b, v in out["errors_by_closure"].items()
        },
    )
